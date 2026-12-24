"""Round-trip real stdio, SDK, dispatch, command framing, Lua 5.1 and SQLite offline."""
import asyncio
import json
from contextlib import closing, asynccontextmanager
from unittest.mock import patch

from mcp.server.stdio import stdio_server
from civ_mcp import tuner_client, server
from civ_mcp.connection import GameConnection
from civ_mcp.runtime_journal import RuntimeJournal
from test_player_choices import ChoiceConn, GOV, GameState, make_ctx


class Loopback:
    def __init__(self, reader):
        self.reader = reader

    def write(self, data):
        self.reader.feed_data(data)

    async def drain(self):
        pass


class Offline(GameConnection):
    def __init__(self, mode):
        super().__init__()
        self.lua = ChoiceConn().lua
        self.mode = mode
        self.dropped = False

    async def connect(self):
        self._reader, self._writer = asyncio.StreamReader(), self
        self.lua_states = {2: "GameCore_Tuner", 3: "InGame"}
        self.gamecore_index, self.ingame_index = 2, 3

    def is_closing(self):
        return False

    def close(self):
        pass

    async def wait_closed(self):
        pass

    def write(self, data):
        self.command = data

    async def drain(self):
        stream = asyncio.StreamReader()
        stream.feed_data(self.command)
        stream.feed_eof()
        cmd = await tuner_client.recv_message(stream)
        assert cmd.tag == tuner_client.TAG_COMMAND and cmd.payload.startswith(("CMD:3:", "CMD:2:"))
        rows = []
        self.lua.globals().print = rows.append
        self.lua.execute(cmd.payload[6:])
        if self.mode in {"lost", "cancel"} and not self.dropped and self.lua.eval("#submissions") == 1:
            self.dropped = True
            if self.mode == "cancel":
                raise asyncio.CancelledError
            raise ConnectionError("lost submission reply")
        for row in rows:
            await tuner_client.send_message(Loopback(self._reader), cmd.tag, "O\0InGame: " + row)


async def replay(work):
    # The inherited ensure_connected() logs the game name even for a loopback.
    with patch("civ_mcp.connection.log.info"), patch("civ_mcp.server.log.info"), patch("mcp.server.lowlevel.server.logger.info"):
        await _exercise(work)


async def _exercise(work):
    service = server.mcp._mcp_server
    cases = {
        "change": "", "keep": "government=2", "transition": "anarchyTurns=3",
        "lost": "", "repeat": "deferred=true", "untagged": "deferred=true", "rollback": "",
        "conflict": "culture.GetCurrentGovernment=function() if considered then turn=turn+1 end return government end",
        "throw": "fail_request=true", "deny": "unlocked=false",
    }
    for mode, setup in cases.items():
        conn = Offline(mode)
        conn.lua.execute(setup)
        replies = asyncio.Queue()

        class Output:
            async def write(self, text):
                replies.put_nowait(json.loads(text))

            async def flush(self):
                pass

        def encode(obj):
            return (json.dumps({"jsonrpc": "2.0", **obj}) + "\n").encode()

        async def reply():
            return await asyncio.wait_for(replies.get(), timeout=10)

        with closing(RuntimeJournal(work / ("packet-" + mode))) as journal:
            state = GameState(conn)
            state.record_native_action = journal.record_native_action
            app = make_ctx(game=state, journal=journal).request_context.lifespan_context
            if mode == "rollback":
                journal.claim()
                journal._db.execute("CREATE TEMP TRIGGER refuse BEFORE INSERT ON delivery "
                                    "BEGIN SELECT RAISE(ABORT, 'test rollback'); END")

            @asynccontextmanager
            async def isolated(_):
                yield app

            async def source():
                yield encode({"method": "initialize", "id": 0,
                              "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                         "clientInfo": {"name": "check", "version": "1"}}})
                assert "result" in await reply()
                yield encode({"method": "notifications/initialized"})
                for i in range(1, 3 if mode in {"repeat", "lost", "untagged"} else 2):
                    args = {"government_type": GOV}
                    yield encode({"id": i, "method": "tools/call",
                                  "params": {"name": "change_government", "arguments": args,
                                             "_meta": {} if mode == "untagged" and i == 2 else {"civ6/requestId": f"{i:032x}"}}})
                    msg = await reply()
                    assert msg["id"] == i
                    reply_body = msg["result"]
                    receipt = journal.delivery()
                    if mode == "throw":
                        assert reply_body["isError"] and receipt is None
                        assert journal.requests()[0]["state"] == "unknown"
                        continue
                    assert not reply_body["isError"]
                    data = reply_body["structuredContent"]
                    assert reply_body["content"] == [{"type": "text", "text": data["result"]}]
                    phase = data["outcome"]
                    if mode in {"rollback", "conflict"} or (mode in {"repeat", "lost", "untagged"} and i == 1):
                        assert phase["status"] == "unknown" and "runtime_receipt" not in data and receipt is None
                        row, = journal.requests()
                        assert row["state"] == ("submitting" if mode == "rollback" else "unknown")
                        if mode in {"repeat", "untagged"}:
                            conn.lua.execute("applyGovernment()")
                        continue

                    expected = {"deny": "not_submitted", "transition": "started"}.get(mode, "confirmed")
                    assert phase["status"] == expected, (mode, phase)
                    rid = 1 if mode == "untagged" else i
                    assert data == {"runtime_receipt": rid, "result": receipt["result"], "outcome": receipt["outcome"]}
                    assert receipt["journal_id"] == rid and receipt["tool"] == "change_government"
                    rows = receipt["requests"]
                    states = ["unknown", "recorded"] if i == 2 else ["submitting"]
                    assert [r["state"] for r in rows] == states[:rid]
                    for k, r in enumerate(rows, 1):
                        assert r["arguments"] == args and r["client_request_id"] == f"{k:032x}"
                        assert r["session_id"] == app.session_id and r["controller_epoch"] == journal.epoch
                    if mode != "deny":
                        fields = {"action": "change_government", "entity": ["player", 0], "submitted": True,
                                  "target": GOV, "request_id": rows[0]["action_request_id"]}
                        if mode == "transition":
                            fields.update(anarchy_until=44, remaining=3)
                        assert phase == {"version": 1, "kind": "action", "code": None, "status": expected, "data": fields}
                    assert not journal.acknowledge(rid + 1) and journal.delivery() == receipt
                    assert journal.acknowledge(rid) and journal.delivery() is None and not journal.requests()

            output = Output()
            with patch.object(service, "lifespan", isolated), patch("civ_mcp.game_state.ACTION_CONFIRM_TIMEOUT", 0.1):
                async with stdio_server(stdin=server._checked_lines(source(), output), stdout=output) as (reader, writer):
                    await service.run(reader, writer, service.create_initialization_options())
            await conn.disconnect()
            assert conn.lua.eval("#submissions") == int(mode not in {"deny", "keep"})
            assert conn.lua.eval("considerationCalls") == int(mode not in {"deny", "throw"})
            assert conn.dropped == (mode == "lost") and replies.empty()
    print("Government stdio → SDK → framed Lua → SQLite → stdio:", len(cases), "offline scenarios")

    # The SDK itself suppresses replies to cancelled requests. Invoke its
    # registered tool directly so we can inspect the unwound journal.
    conn = Offline("cancel")
    with closing(RuntimeJournal(work / "packet-cancel")) as journal:
        ctx = make_ctx(game=GameState(conn), journal=journal)
        tool = server.mcp._tool_manager.get_tool("change_government")
        try:
            await tool.run({"government_type": GOV}, context=ctx)
        except asyncio.CancelledError:
            assert conn.dropped and conn.lua.eval("#submissions == 1 and considerationCalls == 1")
            row, = journal.requests()
            assert row["state"] == "unknown" and journal.delivery() is None
        else:
            raise AssertionError("cancellation did not propagate")
        finally:
            await conn.disconnect()
    print("Government cancellation after framed send retained unknown owner")
