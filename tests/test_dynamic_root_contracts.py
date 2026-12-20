"""Dynamic registration roots stay explicit without treating them as used code."""
import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from civ_api import GameState, __version__, cli, knowledge, lua, planning, server

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((ROOT / "tests/contracts/dynamic_roots.json").read_text(encoding="utf-8"))


def test_mcp_registrations_and_game_state_dispatch_match_snapshot():
    tools = sorted(tool.name for tool in server.mcp._tool_manager.list_tools())
    assert tools == CONTRACT["mcp_tools"]
    targets = {name: target for name in tools
               if (target := getattr(getattr(server, name), "__game_state_method__", None)) is not None}
    assert targets == CONTRACT["mcp_game_state_targets"]
    assert all(callable(getattr(GameState, target)) for target in targets.values())
    methods = sorted(name for name, value in GameState.__dict__.items()
                     if not name.startswith("_") and callable(value))
    assert methods == CONTRACT["game_state_methods"]


def test_lua_and_python_exports_match_snapshot():
    assert len(lua.__all__) == len(set(lua.__all__))
    assert sorted(lua.__all__) == CONTRACT["lua_exports"]
    assert all(hasattr(lua, name) for name in lua.__all__)
    assert isinstance(__version__, str)
    assert callable(planning.verify_victory_bounds)
    assert CONTRACT["console_scripts"] == {"civ-mcp": "civ_mcp.server:main", "civ6": "civ_mcp.cli:main"}
    assert callable(server.main) and callable(cli.main)


def test_portable_knowledge_exec_roots_and_reviewed_bytes_match_snapshot():
    for contract in CONTRACT["portable_knowledge"].values():
        path = ROOT / contract["source"]
        raw = path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == contract["sha256"]
        module = knowledge._portable_module(path, raw)
        assert all(hasattr(module, symbol) for symbol in contract["public_symbols"])
    assert CONTRACT["portable_knowledge"]["query"]["sha256"] == knowledge._STOCK_QUERY_SHA256


def test_snapshot_and_exact_whitelist_have_no_unreviewed_drift():
    result = subprocess.run(
        [sys.executable, "scripts/sync_public_contracts.py", "--check"],
        check=False, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_static_cleanup_candidates_are_not_hidden_in_the_whitelist():
    whitelist = (ROOT / "scripts/whitelist_vulture.py").read_text(encoding="utf-8")
    tree = ast.parse(whitelist)
    referenced = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    referenced |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    candidates = {
        "append_rows", "append_section", "current_slots", "get_latest_autosave",
        "GIT_DESCRIBE", "GIT_SHA", "HILLS_WITH_MINE", "list_autosaves",
        "load_save_from_frontend", "MAIN_ROW", "restore_display", "select",
        "TAG_HELP", "threat_row",
    }
    assert candidates.isdisjoint(referenced)
