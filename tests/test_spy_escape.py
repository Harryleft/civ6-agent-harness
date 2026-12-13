"""Full native spy identity and single escape choice via public GameState/Lua."""
import asyncio
import pytest
from test_unit_readiness import ReadyConn
from civ_api import GameState
from civ_api import narrate

run = asyncio.run


class EscapeConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
units={};spy=addUnit(2949124,true,0,0)
spy.GetType=function() return 1 end;spy.GetName=function() return "Spy" end
spy.GetSpyOperation=function() return 1 end
spy.GetExperience=function() return {GetLevel=function() return 2 end,GetExperiencePoints=function() return 50 end} end
Players[0].GetID=function() return 0 end
Game.GetPlayers=function() return {Players[0]} end
Players[0].GetUnits=function() return {Members=function() return pairs(units) end,FindID=function(_,id) return units[id] end} end
GameInfo.Units={[1]={UnitType="UNIT_SPY"}}
GameInfo.UnitOperations=setmetatable({}, {__call=function() local done=false;return function() if not done then done=true;return {Index=1,OperationType="UNITOPERATION_SPY_STEAL_TECH_BOOST"} end end end})
Locale={Lookup=function(s) return s end}
blocked=true;dismissed=false;pending_spy=2949124;dangerous_reads=0;escape_deferred=false;escape_requests={};has_harbor=true;city_missing=false
EndTurnBlockingTypes={ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=7}
NotificationManager={GetList=function() return blocked and {91} or {} end,
 Find=function() return {IsDismissed=function() return dismissed end,GetEndTurnBlocking=function() return 7 end} end}
Players[0].GetDiplomacy=function() return {GetNextEscapingSpyID=function()
 dangerous_reads=dangerous_reads+1;if not blocked or dismissed then error("dangerous lookup without gate") end;return pending_spy end,
 GetNumSpiesCaptured=function() return 0 end,
 GetNumSpiesOffMap=function() return 0 end,GetNthOffMapSpy=function() return nil end} end
city={GetID=function() return 65537 end,GetOwner=function() return 1 end,GetName=function() return "Orebo" end,
 GetDistricts=function() return {HasDistrict=function(_,i) return i==0 or (i==2 and has_harbor) end} end}
Cities={GetPlotPurchaseCity=function() if not city_missing then return city end end}
CityManager={GetCityAt=function() return city end}
GameInfo.Districts={DISTRICT_CITY_CENTER={Index=0,TravelTime=4},DISTRICT_AERODROME={Index=1,TravelTime=1},DISTRICT_HARBOR={Index=2,TravelTime=2},DISTRICT_COMMERCIAL_HUB={Index=3,TravelTime=3}}
UnitOperationTypes.PARAM_X0=1;UnitOperationTypes.PARAM_Y0=2
UnitManager.CanStartOperation=function() return true end
PlayerOperations={SET_ESCAPE_ROUTE=22,PARAM_DISTRICT_TYPE="district"}
removal_handlers={}
Events={UnitRemovedFromMap={
 Add=function(handler) table.insert(removal_handlers,handler);if event_on_arm then handler(0,2949124) end end,
 Remove=function(handler) for i=#removal_handlers,1,-1 do if removal_handlers[i]==handler then table.remove(removal_handlers,i) end end end}}
function emitRemoval(owner,id)
 local copy={};for _,handler in ipairs(removal_handlers) do table.insert(copy,handler) end
 for _,handler in ipairs(copy) do handler(owner,id) end
end
UI.RequestPlayerOperation=function(owner,operation,params)
 table.insert(escape_requests,{owner=owner,operation=operation,district=params.district})
 if fail_request then error("native failure after entry") end
 if remove_on_request then units[2949124]=nil;emitRemoval(owner,2949124) end
 if not escape_deferred then blocked=false end
 if fail_after_removal then error("request did not return after removal") end
end
ContextPtr={LookUpControl=function() return {SetHide=function() end} end}
''')


def test_query_exposes_real_escaping_identity_and_only_native_legal_routes():
    conn = EscapeConn();state = GameState(conn)
    spies = run(state.get_spies())
    assert len(spies) == 1 and spies[0].unit_id == 2949124
    assert spies[0].is_escaping and spies[0].status == "escaping"
    assert spies[0].available_ops == [] and spies[0].current_mission == "none"
    assert set(spies[0].escape_routes) == {"DISTRICT_HARBOR", "DISTRICT_CITY_CENTER"}
    text = narrate.narrate_spies(spies)
    assert "ESCAPING" in text and "DISTRICT_HARBOR" in text
    assert "DISTRICT_AERODROME" not in text
    assert conn.lua.eval('#escape_requests') == 0


@pytest.fixture
def quick_escape(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, "ACTION_CONFIRM_TIMEOUT", .012)
    monkeypatch.setattr(module, "ACTION_CONFIRM_INTERVAL", .001)


@pytest.mark.parametrize('setup', [
    'NotificationManager.GetList=function()return {[2]=91}end',
    'NotificationManager.GetList=function()return {91,91}end',
    'NotificationManager.GetList=function()return nil end',
    'NotificationManager.GetList=nil', 'EndTurnBlockingTypes=nil',
    'NotificationManager.Find=function() return nil end',
    'NotificationManager.Find=function() return {IsDismissed=function() return nil end} end',
])
def test_unknown_notification_gate_does_not_probe_native_escaping_id(setup):
    from civ_api import LuaError
    conn = EscapeConn();state = GameState(conn);conn.lua.execute(setup)
    with pytest.raises(LuaError, match="unknown"):
        run(state.get_spies())
    assert run(state.spy_escape(2949124, "DISTRICT_CITY_CENTER")).startswith("Error:")
    assert conn.lua.eval('dangerous_reads') == 0
    assert conn.lua.eval('#escape_requests') == 0


@pytest.mark.parametrize('exception', [OSError, asyncio.CancelledError])
@pytest.mark.parametrize('remove', [False, True])
def test_lost_reply_and_cancel_only_confirm_original_route(exception, remove, quick_escape):
    class LostConn(EscapeConn):
        lost = False
        async def execute_write(self, source):
            rows = await super().execute_write(source)
            if 'UI.RequestPlayerOperation(me,PlayerOperations.SET_ESCAPE_ROUTE,params)' in source and not self.lost:
                self.lost = True
                raise exception('lost callback reply')
            return rows
    conn = LostConn();state = GameState(conn)
    if remove:
        conn.lua.execute("remove_on_request=true")
    if exception is asyncio.CancelledError:
        with pytest.raises(asyncio.CancelledError):
            run(state.spy_escape(2949124, "DISTRICT_HARBOR"))
    else:
        assert "OUTCOME_UNKNOWN" in run(state.spy_escape(2949124, "DISTRICT_HARBOR"))
    assert state.pending_action_summary
    assert "ESCAPE_ROUTE_CONFIRMED" in run(state.spy_escape(2949124, "DISTRICT_HARBOR"))
    assert conn.lua.eval('#escape_requests') == 1


@pytest.mark.parametrize('route', ['', 'DISTRICT_CAMPUS', 'DISTRICT_HARBOR"];print("bad")'])
def test_invalid_route_fails_before_any_native_lookup(route):
    conn = EscapeConn();state = GameState(conn)
    with pytest.raises(ValueError, match='Unknown spy escape route'):
        run(state.spy_escape(2949124, route))
    assert conn.lua.eval('dangerous_reads') == 0
    assert conn.lua.eval('#escape_requests') == 0


def test_another_escaping_spy_does_not_require_replaying_the_first_choice(quick_escape):
    conn = EscapeConn();state = GameState(conn);conn.lua.execute('escape_deferred=true')
    assert "OUTCOME_UNKNOWN" in run(state.spy_escape(2949124, 'DISTRICT_HARBOR'))
    conn.lua.execute('pending_spy=3670029;other=addUnit(3670029,true,0,0);other.GetType=spy.GetType')
    assert "ESCAPE_ROUTE_CONFIRMED" in run(state.spy_escape(2949124, 'DISTRICT_HARBOR'))
    assert conn.lua.eval('#escape_requests') == 1
    assert state.pending_action_summary is None


@pytest.mark.parametrize('event', [
    'emitRemoval(0,4)', 'emitRemoval(0,3014660)', 'emitRemoval(1,2949124)',
    'seed=99;emitRemoval(0,2949124);seed=719665280',
])
def test_unattributed_or_other_world_removal_cannot_confirm_missing_original(event, quick_escape):
    conn = EscapeConn();state = GameState(conn);conn.lua.execute('escape_deferred=true')
    assert 'OUTCOME_UNKNOWN' in run(state.spy_escape(2949124, 'DISTRICT_CITY_CENTER'))
    conn.lua.execute(event+';units[2949124]=nil;blocked=false')
    assert 'OUTCOME_UNKNOWN' in run(state.spy_escape(2949124, 'DISTRICT_CITY_CENTER'))
    assert state.pending_action_summary and conn.lua.eval('#escape_requests') == 1


def test_unavailable_native_removal_observer_is_zero_submission():
    conn = EscapeConn();state = GameState(conn);conn.lua.execute('Events=nil')
    assert run(state.spy_escape(2949124, 'DISTRICT_CITY_CENTER')).startswith('Error:')
    assert state.pending_action_summary is None and conn.lua.eval('#escape_requests') == 0


@pytest.mark.parametrize("change", [
    "blocked=false", "pending_spy=3670029", "spy.GetOwner=function() return 1 end",
    "spy.GetX=function() return 18 end", "city.GetID=function() return 131073 end",
    "city.GetOwner=function() return 2 end", "has_harbor=false",
    "GameInfo.Districts.DISTRICT_HARBOR.Index=0", "turn=42", "busy=true",
    "Game.GetWinningTeam=function() return 2 end", "return false",
])
def test_escape_is_revalidated_after_observer_registration(change, quick_escape):
    conn = EscapeConn()
    conn.lua.execute("local e=Events.UnitRemovedFromMap;local add=e.Add;e.Add=function(h) add(h);"+change+" end")
    state = GameState(conn)
    assert run(state.spy_escape(2949124, "DISTRICT_HARBOR")).startswith("Error:")
    assert state.pending_action_summary is None
    assert conn.lua.eval("#escape_requests+#removal_handlers") == 0


@pytest.mark.parametrize("setup", [
    "spy.GetX=function()return 19.5 end",
    "GameInfo.Districts.DISTRICT_HARBOR.Index=0",
    "GameInfo.Districts.DISTRICT_CITY_CENTER.Index=-1",
    "EndTurnBlockingTypes.ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=7.5",
    "local list=NotificationManager.GetList;NotificationManager.GetList=function(...) seed=11;return list(...) end",
])
def test_escape_invalid_route_or_scope_cannot_select_a_different_exit(setup, quick_escape):
    conn=EscapeConn()
    conn.lua.execute(setup)
    run(GameState(conn).spy_escape(2949124, "DISTRICT_HARBOR"))
    assert conn.lua.eval("#escape_requests")==0


@pytest.mark.parametrize("result", ["false", "0", "'rejected'"])
def test_refused_escape_with_disappearing_gate_keeps_the_original_request(result, quick_escape):
    conn = EscapeConn()
    conn.lua.execute("""
    local request=UI.RequestPlayerOperation
    hidden=false
    ContextPtr.LookUpControl=function() return {SetHide=function()hidden=true end} end
    UI.RequestPlayerOperation=function(...) request(...);return """ + result + " end")
    game=GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in run(game.spy_escape(2949124,"DISTRICT_HARBOR"))
    assert game.pending_action_summary and conn.lua.eval("#escape_requests==1 and not hidden")


@pytest.mark.parametrize("change", [
    "busy=true", "NotificationManager.GetList=function()return {91}end;NotificationManager.Find=function()return {IsDismissed=function()return false end, GetEndTurnBlocking=function()return 1.5 end}end",
    "pending_spy=3670029;other=addUnit(3670029,true,0,0);other.GetType=function()seed=0;return 1 end;blocked=true",
])
def test_escape_readback_requires_a_stable_gate_and_world(change,quick_escape):
    conn=EscapeConn()
    conn.lua.execute("escape_deferred=true")
    game=GameState(conn)
    assert "OUTCOME_UNKNOWN" in run(game.spy_escape(2949124,"DISTRICT_HARBOR"))
    conn.lua.execute("blocked=false;"+change)
    assert "OUTCOME_UNKNOWN" in run(game.spy_escape(2949124,"DISTRICT_HARBOR"))
    assert game.pending_action_summary and conn.lua.eval("#escape_requests")==1


def test_conflicting_route_readback_never_certifies_an_exit(quick_escape):
    class Conflicting(EscapeConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if any(r.startswith("SPY_ESCAPE_CONFIRMED|") for r in rows):
                return rows + ["SPY_ESCAPE_UNCONFIRMED|GATE_UNKNOWN"]
            return rows

    conn = Conflicting()
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in run(game.spy_escape(2949124, "DISTRICT_CITY_CENTER"))
    assert game.pending_action_summary and conn.lua.eval("#escape_requests") == 1
