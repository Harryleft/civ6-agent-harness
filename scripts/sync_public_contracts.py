"""Synchronize the reviewed public-entry snapshot and its Vulture whitelist.

The snapshot is a compatibility boundary, not evidence that every listed entry
is used. It deliberately excludes internal dead-code candidates. No game
connection is opened: importing the runtime only enumerates its registrations.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import hashlib
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "tests/contracts/dynamic_roots.json"
WHITELIST = ROOT / "scripts/whitelist_vulture.py"
sys.path.insert(0, str(ROOT / "src"))

from civ_mcp import cli, knowledge, lua, planning, server
from civ_mcp.actions import ActionLifecycle
from civ_mcp.game_state import GameState
from civ_mcp.lua import unit_transforms

WRITER_METHODS = {"drain", "wait_closed", "is_closing"}
DYNAMIC_PYTHON_ROOTS = (
    ("civ_mcp.actions.ActionLifecycle.blocks_mutations", "blocks_mutations", "attribute",
     "GameState._delegate reads ActionLifecycle.blocks_mutations", ActionLifecycle.blocks_mutations),
    ("civ_mcp.actions.ActionLifecycle.entrypoint", "entrypoint", "attribute",
     "GameState._delegate reads ActionLifecycle.entrypoint", ActionLifecycle.entrypoint),
    *[(f"civ_mcp.lua.unit_transforms.{name}", name, "function",
       "GameState._unit_transform selects this builder with getattr", getattr(unit_transforms, name))
      for name in ("build_upgrade", "build_upgrade_query", "build_delete", "build_delete_query")],
)


def callback_reason(relative: str, parents: tuple[str, ...], name: str) -> str | None:
    if name == "log_tool_call":
        return "GameLogger callback supplied by a test double"
    if name in WRITER_METHODS and parents and parents[-1] in {"FakeWriter", "Writer"}:
        return "asyncio StreamWriter protocol"
    if relative == "tests/test_cli_relay.py" and name in {"settimeout", "listen", "accept"}:
        return "socket listener/client protocol or monkeypatch callback"
    return None


def decorator_name(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = decorator_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def pytest_dynamic_roots() -> list[dict[str, str]]:
    roots = []
    for path in sorted((ROOT / "tests").glob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_bytes(), filename=relative)

        def visit(body, parents=(), relative=relative):
            for node in body:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                qualname = ".".join((*parents, node.name))
                if isinstance(node, ast.ClassDef):
                    visit(node.body, (*parents, node.name))
                    continue
                decorations = {decorator_name(d) for d in node.decorator_list}
                reason = None
                if decorations & {"fixture", "pytest.fixture"}:
                    reason = "pytest fixture collection and injection"
                else:
                    reason = callback_reason(relative, parents, node.name)
                if reason:
                    roots.append({"symbol": f"{relative}::{qualname}", "name": node.name, "reason": reason})
                visit(node.body, (*parents, node.name))

        visit(tree.body)
    return sorted(roots, key=lambda root: root["symbol"])


def public_symbols(path: Path) -> list[str]:
    tree = ast.parse(path.read_bytes(), filename=str(path))
    return [node.name for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and not node.name.startswith("_")]


def build_contract() -> dict:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject["project"]["scripts"]
    include = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    tools = sorted(tool.name for tool in server.mcp._tool_manager.list_tools())
    targets = {}
    for name in tools:
        target = getattr(getattr(server, name), "__game_state_method__", None)
        if target is not None:
            assert callable(getattr(GameState, target)), (name, target)
            targets[name] = target
    assert len(tools) == len(set(tools))
    assert len(lua.__all__) == len(set(lua.__all__))
    assert callable(cli.main) and callable(server.main)
    assert isinstance(__import__("civ_mcp").__version__, str)
    assert callable(planning.verify_victory_bounds)
    assert all(hasattr(lua, name) for name in lua.__all__)

    portable = {}
    for name in ("reader", "brief", "query"):
        source = f"civ6_knowledge/{name}.py"
        path = ROOT / source
        raw = path.read_bytes()
        symbols = public_symbols(path)
        module = knowledge._portable_module(path, raw)
        assert all(hasattr(module, symbol) for symbol in symbols), name
        portable[name] = {
            "source": source,
            "wheel_path": include[source],
            "sha256": hashlib.sha256(raw).hexdigest(),
            "public_symbols": symbols,
        }
    assert portable["query"]["sha256"] == knowledge._STOCK_QUERY_SHA256

    return {
        "schema_version": 1,
        "console_scripts": dict(sorted(scripts.items())),
        "python_exports": {
            "civ_mcp": ["__version__"],
            "civ_mcp.planning": ["verify_victory_bounds"],
        },
        "mcp_tools": tools,
        "mcp_game_state_targets": dict(sorted(targets.items())),
        "game_state_methods": sorted(name for name, value in GameState.__dict__.items()
                                     if not name.startswith("_") and callable(value)),
        "lua_exports": sorted(lua.__all__),
        "dynamic_python_roots": [
            {"symbol": symbol, "name": name, "form": form, "reason": reason}
            for symbol, name, form, reason, value in DYNAMIC_PYTHON_ROOTS if value is not None
        ],
        "portable_knowledge": portable,
        "pytest_dynamic_roots": pytest_dynamic_roots(),
    }


def render_contract(contract: dict) -> str:
    return json.dumps(contract, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def render_whitelist(contract: dict) -> str:
    lines = [
        "# ruff: noqa: B018, F821",
        '"""Vulture-only references for the reviewed dynamic public roots.',
        "",
        "Generated by scripts/sync_public_contracts.py; never execute this file.",
        "The JSON snapshot carries qualified names and reasons. Vulture suppresses",
        "by symbol name, so this file is not a claim that every same-named symbol",
        "is used. Internal deletion candidates must not be added here.",
        '"""',
        "",
        "# Console scripts, MCP registrations and portable exec modules.",
    ]
    names = set(contract["mcp_tools"])
    names.update(contract["python_exports"]["civ_mcp"])
    names.update(contract["python_exports"]["civ_mcp.planning"])
    names.update(module.rsplit(":", 1)[-1] for module in contract["console_scripts"].values())
    names.add("_spec_dispatch")
    for module in contract["portable_knowledge"].values():
        names.update(module["public_symbols"])
    lines.extend(f"{name}" for name in sorted(names))
    lines.extend(["", "# Explicit civ_mcp.lua re-exports, including dynamically generated DTOs."])
    lines.extend(f"{name}" for name in contract["lua_exports"])
    lines.extend(["", "# Public GameState methods reached through MCP/getattr/devtools dispatch."])
    lines.extend(f"_GameState.{name}" for name in contract["game_state_methods"])
    lines.extend(["", "# Other explicit getattr/delegate targets."])
    for root in contract["dynamic_python_roots"]:
        reference = f"_Dynamic.{root['name']}" if root["form"] == "attribute" else root["name"]
        lines.append(f"{reference}  # {root['symbol']}")
    lines.extend(["", "# Pytest fixtures and external callbacks; qualified identities are in JSON."])
    lines.extend(f"{root['name']}  # {root['symbol']}"
                 for root in contract["pytest_dynamic_roots"])
    return "\n".join(lines) + "\n"


def check(path: Path, expected: str) -> bool:
    actual = path.read_text(encoding="utf-8") if path.is_file() else ""
    if actual == expected:
        return True
    print("".join(difflib.unified_diff(actual.splitlines(keepends=True), expected.splitlines(keepends=True),
                                       fromfile=str(path), tofile=f"{path} (expected)")), file=sys.stderr)
    return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail instead of rewriting stale contracts")
    args = parser.parse_args(argv)
    contract = build_contract()
    outputs = ((CONTRACT, render_contract(contract)), (WHITELIST, render_whitelist(contract)))
    if args.check:
        valid = all(check(path, content) for path, content in outputs)
        if not valid:
            print("Run: python scripts/sync_public_contracts.py", file=sys.stderr)
            return 1
    else:
        for path, content in outputs:
            path.write_text(content, encoding="utf-8")
    print(f"Public entry contracts current: {len(contract['mcp_tools'])} MCP tools, "
          f"{len(contract['lua_exports'])} Lua exports, "
          f"{len(contract['pytest_dynamic_roots'])} pytest dynamic roots.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
