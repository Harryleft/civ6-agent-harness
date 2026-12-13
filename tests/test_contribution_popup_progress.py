"""Pending contributions can release native popup holds through real MCP dispatch."""
from civ_api import patch_runtime

import asyncio
import json
from contextlib import asynccontextmanager

import anyio
from mcp import ClientSession
import pytest

from civ_api import game_launcher, server
from civ_api import GameLogger
from test_royal_contribution import ContributionConn


class PopupContributionConn(ContributionConn):
    is_connected = True

    def __init__(self):
        super().__init__()
        self.lua_states = {11: "ProjectBuiltPopup"}
        self.lua.execute('''
deferred=true;popup_visible=true;popup_closes=0;raw_writes=0
native_context="InGame"
local popup={IsHidden=function() return not popup_visible end}
ContextPtr={
 GetID=function() return native_context end,
 IsHidden=popup.IsHidden,
 LookUpControl=function(_,path)
  if path=="/InGame/ProjectBuiltPopup" then return popup end
  if path=="/InGame/DiplomacyDealView" and incoming_trade_visible then
   return {IsHidden=function() return false end}
  end
 end,
}
NotificationManager={GetList=function() return {} end}
EndTurnBlockingTypes={};PlayerOperations={}
InterfaceModeTypes={CINEMATIC=7,SELECTION=0}
UI.GetInterfaceMode=function() return 0 end
function Close()
 popup_closes=popup_closes+1
 if close_fails then error("native close unavailable") end
 popup_visible=false
 -- Releasing the native event hold can deliver the already submitted command.
 if release_on_close then applyContribution() end
end
''')

    async def execute_write(self, source):
        self.lua.globals().native_context = "InGame"
        return await super().execute_write(source)

    async def execute_in_state(self, index, source, timeout=5):
        assert index == 11
        self.lua.globals().native_context = "ProjectBuiltPopup"
        return await super().execute_write(source)

    async def disconnect(self):
        pass


@pytest.fixture
def memory_client(monkeypatch, tmp_path):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .008)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)

    async def no_os_dialogs():
        return []

    monkeypatch.setattr(game_launcher, "dismiss_crash_dialogs", no_os_dialogs)
    log_path = tmp_path / "contribution-popup.jsonl"
    monkeypatch.setattr(server, "GameLogger", lambda: GameLogger(log_path))

    @asynccontextmanager
    async def client(conn):
        monkeypatch.setattr(server, "GameConnection", lambda: conn)
        client_write, server_read = anyio.create_memory_object_stream(10)
        server_write, client_read = anyio.create_memory_object_stream(10)
        lowlevel = server.mcp._mcp_server
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lowlevel.run, server_read, server_write, lowlevel.create_initialization_options())
            async with ClientSession(client_read, client_write) as session:
                await session.initialize()
                yield session
            tasks.cancel_scope.cancel()

    return client


async def acknowledge_popup(session, closed):
    # A completed popup has its own delivery while the contribution stays pending.
    receipt_id = closed.structuredContent["runtime_receipt"]
    snapshot = await session.call_tool("get_runtime_status", {})
    assert not snapshot.isError, snapshot.content
    status = json.loads(snapshot.content[0].text)
    assert [row["tool"] for row in status["crash_recovery"]["receipt"]["requests"]] == ["dismiss_popup"]
    assert status["pending"]["action"]
    ack = await session.call_tool("ack_runtime_result", {"receipt_id": receipt_id})
    assert not ack.isError


def test_popup_release_delivers_the_queued_command_without_resubmission(memory_client):
    async def scenario():
        conn = PopupContributionConn()
        conn.lua.execute('release_on_close=true')
        original = {"unit_id": 196608, "action": "sacrifice_charges"}
        async with memory_client(conn) as session:
            first = await session.call_tool("unit_action", original)
            assert "COMMAND_NOT_OBSERVED" in first.content[0].text
            assert conn.lua.eval('builder.charges') == 6
            closed = await session.call_tool("dismiss_popup", {})
            assert "Dismissed: ProjectBuiltPopup" in closed.content[0].text
            await acknowledge_popup(session, closed)
            assert "SACRIFICED" not in closed.content[0].text
            assert conn.lua.eval('popup_closes') == 1
            confirmed = await session.call_tool("unit_action", original)
            assert confirmed.content[0].text.startswith("SACRIFICED|unit:196608|charges:6")
            assert "progress:100->220" in confirmed.content[0].text
            assert conn.lua.eval('#submissions') == 1
    asyncio.run(scenario())


@pytest.mark.parametrize("setup,expected", [
    ('close_fails=true', 'outcome unknown'),
    ('Close=nil', 'outcome unknown'),
    ('popup_visible=false', 'No popups to dismiss'),
    ('popup_visible=false;incoming_trade_visible=true', 'Check trade pending'),
])
def test_failed_or_absent_popup_never_retires_or_replays_the_contribution(setup, expected, memory_client):
    async def scenario():
        conn = PopupContributionConn()
        original = {"unit_id": 196608, "action": "sacrifice_charges"}
        async with memory_client(conn) as session:
            await session.call_tool("unit_action", original)
            token = conn.lua.eval('__civmcpContribution.token')
            conn.lua.execute(setup)
            closed = await session.call_tool("dismiss_popup", {})
            assert expected in closed.content[0].text
            assert "SACRIFICED" not in closed.content[0].text
            still_pending = await session.call_tool("unit_action", original)
            assert "OUTCOME_UNKNOWN" in still_pending.content[0].text
            assert conn.lua.eval('#submissions') == 1
            assert conn.lua.eval('__civmcpContribution.token') == token
    asyncio.run(scenario())
