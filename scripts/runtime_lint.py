"""Offline checks for the Civ6 runtime boundaries."""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CONNECTION_OWNERS = {
    ("src/civ_mcp/server.py", "lifespan"),
    ("src/civ_mcp/game_launcher.py", "restart_and_load"),
    ("scripts/hotseat_probe.py", "execute"),
    ("scripts/hotseat_endurance.py", "snapshot"),
    ("scripts/hotseat_endurance.py", "checkpoint"),
}
TUNER_CALLS = {"connect", "handshake", "execute_lua", "send_message", "recv_message",
               "recv_message_timeout", "drain_messages", "interactive_repl"}
MCP_CLIENT_CALLS = {"mcp.ClientSession", "mcp.client.session.ClientSession", "mcp.client.stdio.stdio_client"}
HOTSEAT_DISPATCH = {("scripts/hotseat_agent.py", "begin_hotseat_turn"),
                    ("scripts/hotseat_agent.py", "hotseat_actions")}


def applies(path: str) -> bool:
    return path.endswith(".py") and path.startswith(("src/civ_mcp/", "scripts/"))


def is_main_guard(test: ast.expr) -> bool:
    return (isinstance(test, ast.Compare) and len(test.comparators) == 1
            and isinstance(test.ops[0], ast.Eq)
            and isinstance(test.left, ast.Name) and test.left.id == "__name__"
            and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value == "__main__")


class RuntimeRules(ast.NodeVisitor):
    def __init__(self, path: str, tree: ast.Module):
        self.path = path
        self.aliases: dict[str, str] = {}
        self.scope: list[str] = []
        self.main = False
        self.issues: list[str] = []
        module = PurePosixPath(path).with_suffix("")
        package = ".".join(module.parts[1:-1]) if path.startswith("src/") else ""
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    self.aliases[local] = alias.name if alias.asname else local
                    self._planning_import(node, alias.name)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = package.split(".")
                    parts = parts[:len(parts) - node.level + 1]
                    base = ".".join([*parts, *([base] if base else [])])
                for alias in node.names:
                    self.aliases[alias.asname or alias.name] = f"{base}.{alias.name}"
                    self._planning_import(node, f"{base}.{alias.name}")

    def qualified(self, expression: ast.expr) -> str:
        if isinstance(expression, ast.Name):
            return self.aliases.get(expression.id, expression.id)
        if isinstance(expression, ast.Attribute):
            return f"{self.qualified(expression.value)}.{expression.attr}"
        return ""

    def violation(self, node: ast.AST, code: str, remedy: str):
        self.issues.append(f"{self.path}:{node.lineno}:{node.col_offset + 1}: {code} {remedy}")

    def visit_FunctionDef(self, node: ast.FunctionDef):
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in (*node.args.defaults, *node.args.kw_defaults):
            if default is not None:
                self.visit(default)
        self.scope.append(node.name)
        for instruction in node.body:
            self.visit(instruction)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_If(self, node: ast.If):
        if self.scope or not is_main_guard(node.test):
            self.generic_visit(node)
            return
        previous = self.main
        self.main = True
        for instruction in node.body:
            self.visit(instruction)
        self.main = previous
        for instruction in node.orelse:
            self.visit(instruction)

    def _planning_import(self, node, module):
        # An architectural check on direct dependencies, not a Python sandbox.
        if not self.path.startswith("src/civ_mcp/planning/"):
            return
        banned = ("civ_mcp.connection", "civ_mcp.server", "civ_mcp.tuner_client",
                  "civ_mcp.game_launcher", "civ_mcp.actions", "mcp", "socket", "subprocess")
        if any(module == name or module.startswith(name + ".") for name in banned):
            self.violation(node, "CIV606", "Keep planning offline. Pass observations as data through civ6 plan.")

    def visit_Call(self, node: ast.Call):
        name = self.qualified(node.func)
        owner = ".".join(self.scope)
        if self.path.startswith("scripts/"):
            if (name in MCP_CLIENT_CALLS and (self.path, owner) != ("scripts/hotseat_client.py", "main")
                    or name == "civ_mcp.server.mcp._tool_manager.call_tool" and (self.path, owner) not in HOTSEAT_DISPATCH):
                self.violation(node, "CIV605", "Use the named civ6 CLI instead of opening an MCP client or dispatching internal tools.")
        if name == "civ_mcp.connection.GameConnection" and (self.path, owner) not in CONNECTION_OWNERS:
            self.violation(node, "CIV601", "Reuse the existing Runtime connection; use the named civ6 CLI from scripts.")
        if name.startswith("civ_mcp.tuner_client.") and name.rsplit(".", 1)[-1] in TUNER_CALLS:
            authorized_diagnostic = (self.path, owner) == ("scripts/test_connection.py", "check_connection") and name.endswith((".connect", ".handshake"))
            if self.path != "src/civ_mcp/connection.py" and not authorized_diagnostic:
                self.violation(node, "CIV602", "Keep direct FireTuner I/O in GameConnection; reuse its locked request path.")
        if (name.endswith(".mcp.tool") or name == "mcp.tool") and self.path != "src/civ_mcp/results.py":
            self.violation(node, "CIV603", "Register through result_tool with tool_annotations so structured receipts survive.")
        if name == "mcp.server.fastmcp.FastMCP" and (self.path != "src/civ_mcp/server.py" or self.scope):
            self.violation(node, "CIV603", "Reuse the existing Runtime server and its named civ6 commands.")
        if name == "asyncio.run" and not self.scope and not self.main:
            self.violation(node, "CIV604", "Put startup under if __name__ == '__main__' so importing a module stays inert.")
        self.generic_visit(node)


def inspect_source(path: str, source: bytes) -> list[str]:
    if not applies(path):
        return []
    tree = ast.parse(source, filename=path)
    rules = RuntimeRules(path, tree)
    rules.visit(tree)
    return sorted(rules.issues)


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=15)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="Read proposed files from the Git index")
    args = parser.parse_args(argv)
    if args.staged:
        names = [os.fsdecode(raw) for raw in git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split(b"\0") if raw]
    else:
        names = [path.relative_to(ROOT).as_posix() for base in ("src/civ_mcp", "scripts")
                 for path in (ROOT / base).rglob("*.py") if not path.is_symlink()]
    issues = []
    checked = 0
    for name in sorted(names):
        if not applies(name):
            continue
        try:
            source = git("show", ":" + name) if args.staged else (ROOT / name).read_bytes()
            issues.extend(inspect_source(name, source))
            checked += 1
        except (SyntaxError, ValueError, OSError, subprocess.SubprocessError) as exc:
            issues.append(f"{name}: {exc}")
    if issues:
        print("\n".join(issues), file=sys.stderr)
        return 1
    print(f"Runtime lint passed ({checked} Python files checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
