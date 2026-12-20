"""Explicit abandonment through the named CLI, real dispatcher and isolated process/save seams."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.types import CallToolResult, TextContent

from civ_api import checkpoints, game_launcher, server
from civ_api import CommandError, parse_command
from civ_api import DebugSession
from civ_api import Evidence
from civ_api import RuntimeJournal
from test_server import TestSaveTools as SaveTools, app_of, isolated_server


BASELINE = "benchmark_turn_1"


def test_abbreviated_execute_cannot_abandon_a_run():
    with pytest.raises(CommandError):
        parse_command(f"game restart-run {BASELINE} --exe")


@pytest.fixture
def ready(tmp_path, monkeypatch):
    import subprocess

    def local_git(args, **kwargs):
        assert args[0] == "git"
        return subprocess.CompletedProcess(args, 0, stdout="isolated")
    monkeypatch.setattr(subprocess, "run", local_git)
    ctx, game = SaveTools().prepare_menu_load()
    app = app_of(ctx)
    app.journal = RuntimeJournal(tmp_path / "runtime")
    app.journal.claim()
    filename = BASELINE + ".Civ6Save"
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "saves" / filename
    (tmp_path / filename).write_bytes(fixture.read_bytes())
    conn = game.conn
    conn.is_connected = True
    conn.identity = ("sumeria", 719665280)
    conn.overview_turn = 1
    conn.reconnect_states = [0]
    read, write = conn.execute_read, conn.execute_write

    async def read_turn(query, timeout=None):
        if "TURN_STATE|" in query:
            return ["TURN_STATE|1|1|1", *conn.world_rows(1)]
        return await read(query, timeout)

    async def write_turn(query, timeout=None):
        if "TURN_UI_READY|" in query:
            return ["TURN_UI_READY|1|1|0|1|0|1", *conn.world_rows(1)]
        return await write(query, timeout)

    conn.execute_read, conn.execute_write = read_turn, write_turn
    calls = []
    async def stop():
        calls.append("stop")
        return game_launcher.ProcessResult(True, "stopped")
    async def start():
        calls.append("start")
        return game_launcher.ProcessResult(True, "started")
    monkeypatch.setattr(game_launcher, "stop_game", stop)
    monkeypatch.setattr(game_launcher, "start_game", start)
    try:
        yield ctx, app, calls
    finally:
        app.journal.close()


def pending(app, token):
    request = app.journal.record(app.session_id, "unit_action", {"unit_id": 7, "action": "skip"}, token)
    app.journal.submitting(request)
    app.journal.unknown(request)
    return request


class Client:
    def __init__(self, ctx):
        self.ctx = ctx
        self.calls = []

    async def list_tools(self):
        return SimpleNamespace(tools=await server.mcp.list_tools(), model_dump=lambda **_: {})

    async def call_tool(self, name, arguments, meta=None):
        self.calls.append(name)
        self.ctx.request_context.meta = SimpleNamespace(**(meta or {}))
        tool = server.mcp._tool_manager.get_tool(name)
        result = await tool.run(arguments, context=self.ctx)
        if isinstance(result, CallToolResult):
            return result
        return CallToolResult(content=[TextContent(type="text", text=result)])


def test_restart_run_requires_explicit_intent_and_retains_every_abandoned_request(ready, tmp_path):
    ctx, app, calls = ready
    marker = checkpoints.current_run()
    assert checkpoints.verified_checkpoint("MySave").run_id == marker.run_id
    token = "3" * 32
    request = pending(app, token)
    client = Client(ctx)
    events = []
    cli = DebugSession(client, Evidence(Path.cwd(), ["isolated"], str(tmp_path / "evidence")),
                       {"tool_calls": 0}, events.append, False)

    async def scenario():
        await cli.start()
        cli.transport_unknown = {"tool": "unit_action", "arguments": {"unit_id": 7, "action": "skip"},
                                 "client_request_id": token, "request_sequence": 1}
        await cli.command("game restart-run " + BASELINE)
        assert events[-1]["event"] == "dry_run"
        assert not calls and "restart_run" not in client.calls
        assert checkpoints.current_run() == marker and len(app.journal.requests()) == 1
        assert (await server.restart_run(ctx, BASELINE, False)).outcome["status"] == "not_submitted"
        assert app.journal.delivery() is None

        with pytest.raises(CommandError):
            await cli.command('call restart_run {"baseline":"benchmark_turn_1","abandon_current_run":true}')
        await cli.command("game restart-run MySave --execute")
        assert not calls and app.journal.delivery() is None
        assert cli.transport_unknown["client_request_id"] == token
        assert "abandonment" not in cli.transport_unknown
        assert [row["journal_id"] for row in app.journal.requests()] == [request]

        await cli.command("game restart-run " + BASELINE + " --execute")
        assert calls == ["stop", "start"] and len(app.game.conn.load_calls) == 1
        assert cli.transport_unknown is None
        assert app.journal.requests() == [] and app.journal.delivery() is None
        proof = json.loads((cli.evidence.path / "transport-recovered.json").read_text())
        assert proof["lost_write"]["client_request_id"] == token
        receipt = proof["runtime_receipt"]
        assert receipt["retirement_reason"] == "abandoned_run" and not receipt["checkpoint_recovery"]
        assert receipt["outcome"]["data"]["run_restarted"] is True
        old, new = receipt["requests"]
        assert old["journal_id"] == request and old["arguments"] == {"unit_id": 7, "action": "skip"}
        assert new["tool"] == "restart_run" and new["arguments"]["baseline"] == BASELINE
        assert app.journal._db.execute("SELECT state, retirement_reason FROM pending WHERE id=?", (request,)).fetchone() == ("retired", "abandoned_run")
        archived, = app.journal._db.execute("SELECT receipt FROM retirement WHERE id=?", (receipt["journal_id"],)).fetchone()
        assert json.loads(archived) == receipt
        run = checkpoints.current_run()
        assert run.run_id == receipt["outcome"]["data"]["run_id"] and run.run_id != marker.run_id
        assert run.identity == ("sumeria", 719665280) and checkpoints.verified_checkpoint("MySave") is None

    asyncio.run(scenario())


def test_restart_run_rejects_checkpoint_as_baseline(ready):
    ctx, app, calls = ready
    result = asyncio.run(server.restart_run(ctx, "MySave", True))
    assert result.outcome["status"] == "not_submitted" and app.game.conn.disconnect_calls == 0 and not calls
    assert parse_command("game restart-run MySave").dry_run


@pytest.mark.parametrize("same_run", [True, False])
def test_recover_rejects_both_originals_before_touching_unknown_owner(ready, same_run):
    ctx, app, calls = ready
    assert checkpoints.begin_baseline_run(BASELINE if same_run else "benchmark_gold_tun_1") is None
    run = checkpoints.current_run()
    original_id = pending(app, "5" * 32)
    original = app.journal.requests()
    result = asyncio.run(server.restart_and_load(ctx, BASELINE))
    assert result.outcome["status"] == "not_submitted" and "game restart-run" in result
    assert calls == [] and app.game.conn.disconnect_calls == 0 and not app.game.conn.load_calls
    assert app.journal.requests() == original and original[0]["journal_id"] == original_id
    assert app.journal.delivery() is None
    assert checkpoints.current_run() == run


@pytest.mark.parametrize("reader", ["get_decision_context", "get_game_snapshot"])
def test_detached_request_cannot_certify_a_fresh_frame(ready, reader):
    ctx, app, calls = ready
    request = pending(app, "d" * 32)

    async def verify():
        result = await getattr(server, reader)(ctx)
        body = json.loads(result)
        assert body["status"] == "blocked" and body["next_command"] == "pending"
        assert not body.get("sections") and not body.get("data")
        assert [r["journal_id"] for r in app.journal.requests()] == [request]
        assert not calls

    asyncio.run(verify())
