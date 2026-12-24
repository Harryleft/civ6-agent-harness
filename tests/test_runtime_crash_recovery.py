"""The stdio Runtime's write-ahead boundary survives a hard Python exit."""

import asyncio
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from civ_api import checkpoints, game_launcher, server
from civ_api import RuntimeJournal
from test_server import FakeLogger, TestSaveTools as SaveTools, app_of


_CHILD = r"""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lupa.lua51 import LuaRuntime
from civ_mcp import server, tuner_client

root, mode = Path(sys.argv[1]), sys.argv[2]
wire = root / "native-frames.json"
original = {"unit_id": 17, "action": "skip"}

async def exercise():
    with patch.object(server, "runtime_directory", lambda: root):
        async with server.lifespan(None) as app:
            app.logger = SimpleNamespace(log_tool_call=noop)
            ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))
            async def status():
                return json.loads(await server.get_runtime_status(ctx))

            conn = app.game.conn
            conn._reader = object()
            conn._writer = SimpleNamespace(close=lambda:None, wait_closed=noop, is_closing=lambda:False)
            frames = []
            async def receive(_):
                return SimpleNamespace(payload="O\0Game: " + frames.pop(0))

            async def send(_, tag, message):
                assert tag == tuner_client.TAG_COMMAND
                lua = LuaRuntime()
                emitted = []
                lua.globals().print = emitted.append
                lua.execute(message.split(":", 2)[2])
                if mode in {"submitted", "delivered"}:
                    assert app.journal.requests()[0]["arguments"] == original
                    wire.write_text(json.dumps(emitted))
                    if mode == "submitted":
                        os._exit(71)
                else:
                    frames.extend(json.loads(wire.read_text()))
                frames.extend(emitted)

            async def native_action():
                return " ".join(await conn._locked_execute(7, 'print("ACTION_APPLIED")', 2))

            if mode in {"submitted", "delivered"}:
                with patch.object(tuner_client, "send_message", send), patch.object(tuner_client, "recv_message", receive):
                    result = await server._logged(ctx, "unit_action", original, native_action)
                assert result == "ACTION_APPLIED" and result.runtime_receipt == 1
                assert (await status())["crash_recovery"]["status"] == "settled"
                os._exit(72)

            prior = (await status())["crash_recovery"]
            async def forbidden():
                raise AssertionError("Detached original request was replayed")

            blocked = await server._logged(ctx, "unit_action", original, forbidden)
            assert blocked.outcome["data"]["submitted"] is False
            if prior["status"] == "settled":
                receipt = prior["receipt"]
                assert receipt["result"] == "ACTION_APPLIED"
                assert receipt["requests"][0]["arguments"] == original
                assert (await server.ack_runtime_result(ctx, receipt["journal_id"] + 1)).outcome["status"] == "not_submitted"
                assert (await status())["crash_recovery"] == prior
                acknowledged = await server.ack_runtime_result(ctx, receipt["journal_id"])
                assert acknowledged.outcome["data"]["acknowledged"] == receipt["journal_id"]
                assert (await status())["crash_recovery"] is None
            else:
                assert prior["status"] == "pending"
                assert prior["requests"][0]["arguments"] == original
                assert (await server.ack_runtime_result(ctx, prior["requests"][0]["journal_id"])).outcome["status"] == "not_submitted"
                async def query():
                    return " ".join(await conn._locked_execute(7, 'print("FRESH_QUERY")', 2))
                with patch.object(tuner_client, "send_message", send), patch.object(tuner_client, "recv_message", receive):
                    assert await server._logged(ctx, "get_game_overview", {}, query) == "FRESH_QUERY"
                assert (await status())["crash_recovery"] == {
                    **prior, "requests": [dict(row, state="unknown") for row in prior["requests"]]}
                assert app.journal.epoch > prior["requests"][0]["controller_epoch"]

async def noop(*args):
    pass

asyncio.run(exercise())
"""


@pytest.mark.parametrize(("phase", "code"), [("submitted", 71), ("delivered", 72)])
def test_hard_exit_restores_request_or_exact_delivery(tmp_path, phase, code):
    def child(mode):
        return subprocess.run([sys.executable, "-B", "-c", _CHILD, str(tmp_path), mode],
                              capture_output=True, text=True, timeout=20)

    original = child(phase)
    assert original.returncode == code, original.stderr
    restarted = child("inspect")
    assert restarted.returncode == 0, restarted.stderr


def test_new_debug_session_saves_exact_settled_receipt_before_acknowledgement(tmp_path):
    from mcp import StdioServerParameters

    from civ_api import devtools_debug as debug
    from civ_api import Evidence

    journal = tmp_path / "runtime"
    original = subprocess.run([sys.executable, "-B", "-c", _CHILD, str(journal), "delivered"],
                              capture_output=True, text=True, timeout=20)
    assert original.returncode == 72, original.stderr
    project = Path(__file__).resolve().parents[1]
    driver = ("import sys; from pathlib import Path; from civ_mcp import server; "
              "server.runtime_directory = lambda: Path(sys.argv[1]); server.main()")
    params = StdioServerParameters(command=sys.executable, args=["-B", "-c", driver, str(journal)], cwd=project)
    evidence = Evidence(project, ["crashed-runtime-stdio-test"], str(tmp_path / "evidence"))
    state, events = {}, []
    commands = io.StringIO("pending\npending --ack 1\npending\nquit\n")
    assert asyncio.run(debug.serve(evidence, state, offline=True, timeout=10, source=commands,
                                   emit=events.append, server=params)) == "PASS"
    before, after = [event["runtime"]["crash_recovery"] for event in events if event["event"] == "pending"]
    receipt = json.loads((evidence.path / "runtime-recovered-1.json").read_text())
    assert receipt == before["receipt"] and receipt["result"] == "ACTION_APPLIED"
    assert after is None and RuntimeJournal(journal).delivery() is None


def test_only_verified_native_checkpoint_retires_crashed_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "checkpoints")
    (tmp_path / "MySave.Civ6Save").write_bytes(b"isolated completed checkpoint")
    monkeypatch.setitem(checkpoints._BASELINES, "test_origin", ("0" * 64, ("rome", 4242, 1)))
    assert checkpoints.begin_baseline_run("test_origin") is None
    checkpoints.mark_complete("MySave")
    assert checkpoints.record_checkpoint("MySave", ("rome", 4242), 12) is None
    directory = tmp_path / "runtime"
    original = RuntimeJournal(directory)
    original.claim()
    original_id = original.record("dead-runtime", "end_turn", {})
    original.close()
    ctx, game = SaveTools().prepare_menu_load()
    app = app_of(ctx)
    app.journal = RuntimeJournal(directory)
    app.logger = FakeLogger()
    context_turn = game.conn.overview_turn
    game.conn.overview_turn = context_turn + 1

    async def yes():
        return game_launcher.ProcessResult(True, "confirmed process operation")

    monkeypatch.setattr(game_launcher, "stop_game", yes)
    monkeypatch.setattr(game_launcher, "start_game", yes)

    async def recover():
        assert "OUTCOME_UNKNOWN" in await server.restart_and_load(ctx, "MySave")
        assert app.journal.delivery() is None and app.journal.requests()[0]["journal_id"] == original_id
        game.conn.overview_turn = context_turn
        game.conn.frontend = True
        successful = await server.restart_and_load(ctx, "MySave")
        assert successful.outcome["data"]["checkpoint_verified"] is True
        delivery = app.journal.delivery()
        assert delivery["journal_id"] == successful.runtime_receipt and delivery["checkpoint_recovery"] is True
        assert delivery["requests"][0]["journal_id"] == original_id
        assert app.journal.requests() == []
        assert (await server.ack_runtime_result(ctx, successful.runtime_receipt)).outcome["status"] == "observed"

    try:
        asyncio.run(recover())
    finally:
        app.journal.close()
    db = sqlite3.connect(directory / "pending.sqlite3")
    try:
        assert db.execute("SELECT retired_by FROM pending WHERE id = ?", (original_id,)).fetchone()[0] > original_id
    finally:
        db.close()


def test_active_process_lease_and_unavailable_journal_stop_before_action(tmp_path):
    ctx, _ = SaveTools().prepare_menu_load()
    app = app_of(ctx)
    app.journal = RuntimeJournal(tmp_path)
    active = RuntimeJournal(tmp_path)
    active.claim()

    async def forbidden():
        raise AssertionError("Action reached native code without the journal lease")

    try:
        blocked = asyncio.run(server._logged(ctx, "end_turn", {}, forbidden))
        assert blocked.outcome["data"]["submitted"] is False
        assert active.requests() == []
    finally:
        active.close()
        app.journal.close()


def test_legacy_journal_survives_read_only_inspection_and_correlation_migration(tmp_path):
    journal = RuntimeJournal(tmp_path)
    legacy = sqlite3.connect(journal.path)
    with legacy:
        legacy.execute("CREATE TABLE pending (id INTEGER PRIMARY KEY AUTOINCREMENT, epoch INTEGER NOT NULL, "
                       "session TEXT NOT NULL, tool TEXT NOT NULL, arguments TEXT NOT NULL, retired_by INTEGER)")
        legacy.execute("INSERT INTO pending (epoch, session, tool, arguments) VALUES (5, 'old', 'end_turn', '{}')")
        legacy.execute("CREATE TABLE epochs (id INTEGER PRIMARY KEY AUTOINCREMENT)")
        legacy.execute("INSERT INTO epochs VALUES (5)")
        legacy.execute("DELETE FROM epochs")
    legacy.close()
    original, = journal.requests()
    assert original["state"] == "unknown"
    assert "client_request_id" not in original and "action_request_id" not in original
    try:
        assert journal.claim() == 6 and journal.requests() == [original]
        token = "a" * 32
        journal.record("fresh", "restart_and_load", {"save_name": "checkpoint"}, token)
        stored, fresh = journal.requests()
        assert stored == original and fresh["client_request_id"] == token
    finally:
        journal.close()


def test_stdio_write_metadata_reaches_the_original_durable_receipt(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    driver = ("import sys; from pathlib import Path; from civ_mcp import server; "
              "server.runtime_directory = lambda: Path(sys.argv[1]); server.main()")
    params = StdioServerParameters(command=sys.executable, args=["-B", "-c", driver, str(tmp_path)])
    token = "e" * 32

    async def scenario():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            response = await session.call_tool("restart_and_load", {}, meta={"civ6/requestId": token})
            result = response.structuredContent
            assert result["outcome"]["status"] == "not_submitted"
            status = await session.call_tool("get_runtime_status", {})
            runtime = json.loads(status.content[0].text)
            delivery = runtime["crash_recovery"]["receipt"]
            original, = delivery["requests"]
            assert original["client_request_id"] == token and original["session_id"] == runtime["session_id"]
            assert result["runtime_receipt"] == delivery["journal_id"] == original["journal_id"]

    asyncio.run(scenario())


def test_raw_stdio_rejects_ambiguous_envelopes_before_claim(tmp_path):
    """Send JSON before dict construction, which would erase the duplicate keys."""
    directory = tmp_path / "runtime-journal"
    journal = RuntimeJournal(directory)
    try:
        epoch = journal.claim()
        n = journal.record("old", "unit_action", {})
        journal.submitting(n)
        journal.deliver("unit_action", "complete", {n})
    finally:
        journal.close()

    async def exercise():
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-B", str(Path(__file__).with_name("fake_debug_server.py")),
            "--receipt", str(tmp_path / "engine.json"),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        async def exchange(line):
            proc.stdin.write(line + b"\n")
            await proc.stdin.drain()
            return json.loads(await asyncio.wait_for(proc.stdout.readline(), 10))
        try:
            init = await exchange(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"1"}}}')
            assert "result" in init
            proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            request = b'{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"ack_runtime_result","arguments":{"receipt_id":1}}}'
            for malformed in [
                request.replace(b'"receipt_id":1', b'"receipt_id":2,"receipt_id":1'),
                request.replace(b'"receipt_id":1', br'"receipt_id":2,"receipt_\u0069d":1'),
                request.replace(b'"arguments":', b'"arguments":{"receipt_id":2},"arguments":'),
                request.replace(b'"name":', b'"name":"get_runtime_status","name":'),
                request.replace(b'"params":', b'"params":{},"params":'),
                request.replace(b'"id":2', b'"id":3,"id":2'),
                request.replace(b'"params":', b'"extra":{"a":1,"a":1},"params":'),
                request.replace(b'"params":', b'"extra":NaN,"params":'),
                request.replace(b'"params":', b'"extra":1e400,"params":'),
                request.replace(b'"params":', br'"extra":"\ud800","params":'),
                request.replace(b'"params":', b'"extra":"\xff","params":'),
                b'{"jsonrpc":',
            ]:
                bad = await exchange(malformed)
                assert journal.delivery() is not None, (malformed, bad)
                assert bad["id"] is None and bad["error"]["code"] == -32700
            for invalid in [
                request.replace(b'"params":', b'"result":{},"params":'),
                request.replace(b'"params":', b'"error":{"code":1,"message":"failed"},"params":'),
                request.replace(b'"name":', b'"_meta":{"civ6/requestId":"bad"},"name":'),
                request.replace(b'"name":', b'"meta":{"civ6/requestId":"bad"},"name":'),
                request.replace(b'"arguments":{"receipt_id":1}', b'"arguments":null'),
                request.replace(b'"id":2', b'"id":true'),
                request.replace(b'"id":2', b'"id":1.0'),
                request.replace(b'"id":2,', b''),
            ]:
                bad = await exchange(invalid)
                assert journal.delivery() is not None, (invalid, bad)
                assert bad["error"]["code"] == -32600
            for args in [b'"receipt_id":true', b'"receipt_id":1.0', b'"receipt_id":"1"',
                         b'"receipt_id":1,"journal_id":2']:
                refused = await exchange(request.replace(b'"receipt_id":1', args))
                assert journal.delivery() is not None, (args, refused)
                assert refused["id"] == 2 and refused["result"]["isError"] is True
            from contextlib import closing
            with closing(sqlite3.connect(journal.path)) as db:
                assert db.execute("SELECT seq FROM sqlite_sequence WHERE name='epochs'").fetchone() == (epoch,)
            ok = await exchange(request)
            assert ok["result"]["structuredContent"]["outcome"]["data"]["acknowledged"] == 1
            assert journal.delivery() is None
        finally:
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), 10)

    asyncio.run(exercise())


def test_stdio_requires_complete_typed_calls():
    class Sink:
        def __init__(self):
            self.errors = []

        async def write(self, text):
            self.errors.append(json.loads(text)["error"]["code"])

        async def flush(self):
            pass

    async def exercise():
        base = b'{"jsonrpc":"2.0","id":"7","method":"tools/call","params":{"name":"end_turn"}}'
        args = b'"arguments":{"k":[null,1,true,-0.0,{"x":"\\u4e2d"}]},'
        meta = b'"_meta":{"civ6/requestId":"' + b'a' * 32 + b'","progressToken":1},'
        valid = base.replace(b'"name":', meta + args + b'"name":') + b"\r\n"
        bad = [base.replace(b'"name":', value + b',"name":') + b"\n" for value in (
            b'"arguments":null', b'"arguments":false', b'"arguments":[]',
            b'"_meta":null', b'"_meta":{"civ6/requestId":null}',
        )]

        async def lines():
            for line in [*bad, valid, base + b"\n", base]:
                yield line

        sink = Sink()
        accepted = [line async for line in server._checked_lines(lines(), sink)]
        assert accepted == [valid.decode(), base.decode() + "\n"]
        assert sink.errors == [-32600] * len(bad) + [-32700]

    asyncio.run(exercise())


@pytest.mark.parametrize("field, changed", [
    ("id", "1"), ("name", "end_turn"), ("arguments", {"x": [True, -0.0]}),
    ("arguments", {"x": [1.0, -0.0]}), ("arguments", {"x": [1, 0.0]}),
    ("arguments", {"x": [1]}), ("arguments", {"y": [1, -0.0]}), ("meta", None),
])
def test_call_rejects_sdk_projection_drift(monkeypatch, field, changed):
    from mcp import types

    frame = {"jsonrpc": "2.0", "method": "tools/call", "id": 1,
             "params": {"name": "unit_action", "arguments": {"x": [1, -0.0]},
                        "_meta": {"civ6/requestId": "a" * 32}}}
    line = json.dumps(frame)
    assert server._valid_call(frame, line)
    packet = types.JSONRPCMessage.model_validate_json(line)
    if field == "id":
        packet.root.id = changed
    else:
        packet.root.params["_meta" if field == "meta" else field] = changed
    monkeypatch.setattr(types.JSONRPCMessage, "model_validate_json", lambda _: packet)
    assert not server._valid_call(frame, line)
