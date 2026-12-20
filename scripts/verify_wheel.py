"""Verify a built wheel's entry points, bytes and isolated imports without a game."""

from __future__ import annotations

import configparser
import hashlib
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((ROOT / "tests/contracts/dynamic_roots.json").read_text(encoding="utf-8"))

IMPORT_CHECK = r'''
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
contract = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
sys.path.insert(0, str(root))
import civ_mcp
from civ_mcp import cli, knowledge, lua, planning, server
from civ_mcp.game_state import GameState

assert Path(civ_mcp.__file__).resolve().is_relative_to(root), civ_mcp.__file__
assert sorted(tool.name for tool in server.mcp._tool_manager.list_tools()) == contract["mcp_tools"]
assert sorted(lua.__all__) == contract["lua_exports"]
assert len(lua.__all__) == len(set(lua.__all__))
assert callable(cli.main) and callable(server.main)
assert isinstance(civ_mcp.__version__, str) and callable(planning.verify_victory_bounds)
for name, target in contract["mcp_game_state_targets"].items():
    assert getattr(getattr(server, name), "__game_state_method__") == target
    assert callable(getattr(GameState, target))
for name, item in contract["portable_knowledge"].items():
    path = knowledge._portable_path(root / "absent-checkout", name)
    assert path is not None and path.is_file(), (name, path)
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == item["sha256"]
    module = knowledge._portable_module(path, raw)
    assert all(hasattr(module, symbol) for symbol in item["public_symbols"])
print(json.dumps({"mcp_tools": len(contract["mcp_tools"]), "lua_exports": len(contract["lua_exports"]),
                  "portable_modules": len(contract["portable_knowledge"])}))
'''


def find_wheel(argument: str) -> Path:
    path = Path(argument).resolve()
    if path.is_dir():
        wheels = sorted(path.glob("*.whl"))
        if len(wheels) != 1:
            raise ValueError(f"Expected exactly one wheel in {path}, found {len(wheels)}")
        return wheels[0]
    if not path.is_file():
        raise ValueError(f"Wheel does not exist: {path}")
    return path


def verify(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        for item in CONTRACT["portable_knowledge"].values():
            raw = archive.read(item["wheel_path"])
            assert hashlib.sha256(raw).hexdigest() == item["sha256"], item["wheel_path"]
        entry_name = next(name for name in names if name.endswith(".dist-info/entry_points.txt"))
        parser = configparser.ConfigParser()
        parser.read_string(archive.read(entry_name).decode("utf-8"))
        actual = dict(parser["console_scripts"])
        assert actual == CONTRACT["console_scripts"], actual
        with tempfile.TemporaryDirectory(prefix="civ6-wheel-contract-") as temporary:
            archive.extractall(temporary)
            result = subprocess.run(
                [sys.executable, "-I", "-c", IMPORT_CHECK, temporary, str(ROOT / "tests/contracts/dynamic_roots.json")],
                check=False, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60,
            )
            if result.returncode:
                print(result.stdout, end="")
                print(result.stderr, end="", file=sys.stderr)
                raise RuntimeError(f"Isolated wheel import failed with exit {result.returncode}")
    print(f"Wheel public API passed: {wheel.name}: {result.stdout.strip()}")


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("Usage: python scripts/verify_wheel.py WHEEL_OR_DIRECTORY", file=sys.stderr)
        return 2
    try:
        verify(find_wheel(args[0]))
    except (AssertionError, KeyError, OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"Wheel contract failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
