"""Real GameState and Lua 5.1; only the engine/transport adapter is simulated."""
import asyncio

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState, game_launcher


pytestmark = pytest.mark.usefixtures('fast_action_confirmation')


@pytest.fixture(autouse=True)
def no_crash_dialogs(monkeypatch):
    async def no_os_dialogs():
        return []

    monkeypatch.setattr(game_launcher, 'dismiss_crash_dialogs', no_os_dialogs)


class MovementConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lose_observation = True
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
x, y, turn, seed = 19, 17, 54, 719665280
local listeners = {}
otherEvents, submissions, armedAtSubmit = 0, 0, false
local other = function() otherEvents = otherEvents + 1 end
listeners[other] = true
Events = {UnitOperationSegmentComplete = {
    Add=function(handler) listeners[handler] = true end,
    Remove=function(handler) listeners[handler] = nil end,
    Fire=function(owner, id)
        local callbacks = {}
        for handler in pairs(listeners) do table.insert(callbacks, handler) end
        for _, handler in ipairs(callbacks) do handler(owner, id, 177, 9) end
    end,
}}
function listenerCount()
    local count = 0
    for _ in pairs(listeners) do count = count + 1 end
    return count
end
Game = {GetWinningTeam=function() return -1 end,GetLocalPlayer=function() return 0 end, GetCurrentGameTurn=function() return turn end}
GameConfiguration = {GetValue=function() return seed end}
PlayerConfigurations = {[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}}
unit = {
    GetID=function() return 851974 end,
    GetX=function() return x end, GetY=function() return y end,
    GetType=function() return 1 end, GetMovesRemaining=function() return 1 end,
}
Players = {[0]={IsAlive=function() return true end,GetUnits=function() return {FindID=function() return unit end} end}}
GameInfo = {Units={[1]={FormationClass="FORMATION_CLASS_LAND_COMBAT"}}}
UnitOperationTypes = {MOVE_TO=1, PARAM_X=2, PARAM_Y=3, PARAM_MODIFIERS=4}
UnitOperationMoveModifiers={ATTACK=16,MOVE_IGNORE_UNEXPLORED_DESTINATION=16384}
UnitManager = {
    GetUnit=function() return unit end,
    CanStartOperation=function() return true end,
    RequestOperation=function()
        submissions = submissions + 1
        armedAtSubmit = listenerCount() == 2
    end,
}
UI = {IsGameCoreBusy=function() return false end}
-- Isolated map/path facts for the explicit source and requested target.
plot_owner=-1
local function plot(px,py)
    return {GetIndex=function() return px+1000*py end,
            GetX=function() return px end,GetY=function() return py end,
            GetOwner=function() return plot_owner end,
            IsCity=function() return false end,IsWater=function() return false end,IsMountain=function() return false end,
            IsImpassable=function() return false end}
end
Map = {GetUnitsAt=function() return nil end, GetPlot=plot,
       GetPlotByIndex=function(index) return plot(index%1000,math.floor(index/1000)) end}
PlayersVisibility={[0]={IsVisible=function() return true end}}
UnitManager.GetMoveToPathEx=function(u,destination)
    return {plots={u:GetX()+1000*u:GetY(),destination},turns={1,1}}
end
''')

    async def execute_write(self, code):
        if 'ACTION_' not in code:
            # This fixture exercises movement witnesses, so explicitly certify
            # an empty popup scope. A lost popup reply correctly blocks moves.
            if "INFORMATION_POPUPS" in code:
                return ["INFORMATION_POPUPS|DONE"]
            if "DISMISSED|" in code:
                return []
            raise AssertionError("移动夹具收到未支持的 Lua 请求")
        if 'ACTION_IDENTITY|' in code and self.lose_observation:
            self.lose_observation = False
            raise ConnectionError("lost observation")
        self.rows.clear()
        self.lua.execute(code)
        return [row for row in self.rows if row != "---END---"]


@pytest.mark.parametrize('change', [None, 'wrong_event', 'no_event', 'no_zoc', 'wrong_queue', 'busy'])
def test_stationary_zoc_segment_requires_exact_native_request_and_queue(change):
    from civ_api import server
    from test_server import app_of, make_ctx

    conn = MovementConn()
    conn.lose_observation = False
    conn.lua.execute('''
unit.GetMovementMovesRemaining=function() return 1 end
unit.HasMovedIntoZOC=function() return true end
UnitManager.GetQueuedDestination=function() return 18018 end
UnitManager.RequestOperation=function()
 submissions=submissions+1
 Events.UnitOperationSegmentComplete.Fire(0,851974)
end
''')
    if change == 'wrong_event':
        conn.lua.execute('UnitManager.RequestOperation=function() submissions=submissions+1;Events.UnitOperationSegmentComplete.Fire(0,917510) end')
    elif change == 'no_event':
        conn.lua.execute('UnitManager.RequestOperation=function() submissions=submissions+1 end')
    elif change == 'no_zoc':
        conn.lua.execute('unit.HasMovedIntoZOC=function() return false end')
    elif change == 'wrong_queue':
        conn.lua.execute('UnitManager.GetQueuedDestination=function() return 18017 end')
    elif change == 'busy':
        conn.lua.execute('local request=UnitManager.RequestOperation;UnitManager.RequestOperation=function() request();UI.IsGameCoreBusy=function() return true end end')
    state = GameState(conn)
    ctx = make_ctx()
    app_of(ctx).game = state
    args = dict(unit_id=851974, action='move', target_x=18, target_y=18)
    result = asyncio.run(server.unit_action(ctx, **args))
    if change is None:
        assert 'BLOCKED (native segment complete in zone of control; no displacement)' in result
        assert 'now_at:19,17' in result
        assert state.pending_action_summary is None
        assert conn.lua.globals().__civmcpMoveSegment.closed is True
    else:
        assert 'OUTCOME_UNKNOWN' in result
        assert not state.popup_pending
        assert state.pending_action_summary is not None
        assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx, **args))
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("eligible,nearby", [(False, False), (True, True)])
def test_founding_uses_current_native_rules(eligible, nearby):
    from civ_api import lua

    conn = MovementConn()
    conn.lua.globals().eligible = eligible
    conn.lua.globals().nearby = nearby
    conn.lua.execute("""
OperationResultsTypes={ALL=1}
UnitOperationTypes.FOUND_CITY=10
UnitManager.CanStartOperation=function(actor,op,unused,loose)
 return loose or eligible, {}
end
UnitManager.RequestOperation=function() submissions=submissions+1 end
local city={GetX=function() return x+3 end,GetY=function() return y end,GetName=function() return 'Nearby' end}
Players[0].IsAlive=function() return true end
Players[0].GetCities=function() return {Members=function() return ipairs(nearby and {city} or {}) end} end
Map.GetPlotDistance=function() return 3 end
Locale={Lookup=function(value) return value end}
""")
    conn.lua.execute(lua.build_found_city(851974))
    assert conn.lua.globals().submissions == int(eligible)
    assert any(line.startswith("OK:FOUND_REQUESTED|" if eligible else "ERR:CANNOT_FOUND|") for line in conn.rows)


@pytest.mark.parametrize(("native_result", "expected"), [
    ("return false", "ERR:CANNOT_FOUND|Native rules refused founding"),
    ("return nil", "ERR:FOUND_ELIGIBILITY_UNKNOWN|"),
    ("error('unavailable')", "ERR:FOUND_ELIGIBILITY_UNKNOWN|"),
])
def test_founding_distinguishes_native_refusal_from_unavailable_check(native_result, expected):
    from civ_api import lua

    conn = MovementConn()
    conn.lua.execute("OperationResultsTypes={ALL=1};UnitOperationTypes.FOUND_CITY=10")
    conn.lua.execute(f"UnitManager.CanStartOperation=function() {native_result} end")
    conn.lua.execute("unit.GetMovesRemaining=function() return 0 end")
    conn.lua.execute(lua.build_found_city(851974))
    assert any(line.startswith(expected) for line in conn.rows)
    if native_result == "return false":
        assert any("0 movement points" in line for line in conn.rows)
    assert conn.lua.globals().submissions == 0
