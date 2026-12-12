"""Run transaction ownership through the real lifecycle and framed collector."""

import asyncio

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import tuner_client
from civ_api import ActionIntent, ActionLifecycle, _ActionEvidence, _ActionScope, _PendingAction
from civ_api import GameConnection
from fake_tuner import FakeWriter, frame, make_reader


def pending(unit, scope, *, query='print("WITNESS")'):
    evidence = _ActionEvidence("test", "test", ("ACCEPTED",), None,
                               lambda rows, _: "PROVED" if "WITNESS" in rows else None)
    return _PendingAction("test", ("unit", unit), query, identity=scope.identity,
                          turn=scope.turn, owner=scope.owner, evidence=evidence)


def test_cancelled_native_command_then_late_frame_requires_fresh_original_evidence(monkeypatch):
    async def scenario():
        lua = LuaRuntime()
        lua.execute("""
            Game = {GetWinningTeam=function() return -1 end,GetLocalPlayer=function() return 0 end,GetCurrentGameTurn=function() return 8 end}
            PlayerConfigurations = {[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}}
            GameConfiguration = {GetValue=function() return 7 end}
            Players = {[0]={IsAlive=function() return true end}}
            mutations = 0
            ready = false
        """)
        writers = []
        first_dispatched = asyncio.Event()
        lost = []
        routed_late = []
        output_sink = None

        def native_print(value):
            output_sink(value)

        class LuaWire(FakeWriter):
            def __init__(self, reader):
                super().__init__()
                self.reader = reader

            def write(self, data):
                nonlocal output_sink
                super().write(data)
                tag, payload = self.messages()[-1]
                assert tag == tuner_client.TAG_COMMAND

                def emit(value):
                    message = frame(tag, "O\x00Game: " + value)
                    if len(writers) == 1:
                        lost.append(message)
                    else:
                        self.reader.feed_data(message)
                        if value.endswith("|OUT|WITNESS"):
                            routed_late.append(value)

                output_sink = emit
                lua.globals().print = native_print
                # Reproduce an engine callback retaining the first wrapper's
                # local print (its captured native sink follows the live wire).
                if len(writers) == 2 and len(self.messages()) == 1:
                    for message in lost:
                        self.reader.feed_data(message)
                    lua.execute("late()")
                lua.execute(payload.split(":", 2)[2])
                if len(writers) == 1:
                    first_dispatched.set()

        async def connect(*_):
            reader = make_reader()
            writer = LuaWire(reader)
            writers.append(writer)
            return reader, writer

        async def handshake(*_):
            return "APP:Civ6", ["0", "GameCore_Tuner", "1", "InGame"]

        monkeypatch.setattr(tuner_client, "connect", connect)
        monkeypatch.setattr(tuner_client, "handshake", handshake)
        scope = _ActionScope("CIVILIZATION_SUMERIA", 7, 8, 0)
        lifecycle = ActionLifecycle(GameConnection())
        original = pending(1, scope, query='if ready then print("WITNESS") end')
        intent = ActionIntent("test", original.entity)
        edit = 'mutations = mutations + 1; late = function() print("WITNESS") end; print("OK:ACCEPTED")'

        task = asyncio.create_task(lifecycle.submit(original, scope, edit, intent, timeout=5, interval=0))
        await asyncio.wait_for(first_dispatched.wait(), timeout=1)
        assert lua.globals().mutations == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert writers[0].closed and lifecycle.pending is original

        observed = await lifecycle.confirm(wait=False)
        assert observed.outcome["status"] == "unknown"
        assert "WITNESS" not in original.observed and lifecycle.pending is original
        assert len(writers) == 2
        assert len(routed_late) == 1
        assert routed_late[0].split("|")[1] not in writers[1].messages()[0][1]
        lua.globals().ready = True
        verified = await lifecycle.submit(pending(1, scope), scope, edit, intent, timeout=1, interval=0)
        assert verified.outcome["data"]["request_id"] == original.request_id
        assert verified == "PROVED" and lifecycle.pending is None
        assert lua.globals().mutations == 1

    asyncio.run(scenario())
