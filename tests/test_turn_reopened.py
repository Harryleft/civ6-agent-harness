"""Same-turn native reopening through public GameState and real Lua 5.1."""
import asyncio
import re

import pytest
from civ_api import GameState
from civ_api import LuaError
from lupa.lua51 import LuaError as NativeLuaError
from civ_api import build_turn_readiness_query
from test_end_turn import GameStateConn, clock
from test_end_turn_native import NativeTurn


class ReopenedConn(GameStateConn):
    def __init__(self):
        super().__init__()
        self.turn=57;self.seed=-1896272000;self.advance=False
        self.native=NativeTurn()
        self.delay_events=False;self.lose_reply=False
        self.native.lua.execute('''
turn=57;seed=-1896272000
native_watchers=0
local function event()
 local handlers={}
 return {Add=function(fn) if not handlers[fn] then native_watchers=native_watchers+1 end;handlers[fn]=true end,
 Remove=function(fn) if handlers[fn] then native_watchers=native_watchers-1 end;handlers[fn]=nil end,
 Fire=function(...) for fn in pairs(handlers) do fn(...) end end}
end
Events={}
for _,name in ipairs({'LocalPlayerTurnEnd','LocalPlayerTurnBegin','LocalPlayerTurnUnready',
 'LocalPlayerChanged','UnitOperationDeactivated','UnitOperationsCleared','EndTurnBlockingChanged',
 'UnitOperationStarted','UnitOperationAdded',
 'GameCoreEventPlaybackComplete'}) do Events[name]=event() end
EndTurnBlockingTypes.ENDTURN_BLOCKING_UNITS=23669119
GameInfo={UnitOperations={UNITOPERATION_AUTOMATE_EXPLORE={Hash=-1676983098},UNITOPERATION_SKIP_TURN={Hash=10}}}
unit={id=262146,ready=false,moves=3,activity=1225574625,
 GetID=function(self) return self.id end,GetOwner=function() return 0 end,
 GetX=function() return 35 end,GetY=function() return 18 end,
 IsReadyToMove=function(self) return self.ready end,GetMovesRemaining=function(self) return self.moves end}
units={unit};ActivityTypes.ACTIVITY_HOLD=75236491
UnitManager.GetUnit=function(owner,id) if owner==0 and (id==unit.id or id==unit.id%65536) then return unit end end
UnitManager.GetActivityType=function(u) return u.activity end
UnitManager.CanStartOperation=function() return true end
UnitManager.RequestOperation=function(u,op)
 assert(op==10);unit_requests=(unit_requests or 0)+1
 u.ready=false;u.activity=75236491;u.moves=0;first_ready=nil;blocker=0
end
UI.RequestAction=function() requests=requests+1 end
''')

    def emit_reopen(self,change=""):
        self.native.lua.execute('''
Events.LocalPlayerTurnEnd.Fire()
Events.UnitOperationDeactivated.Fire(0,262146,-1676983098,1)
Events.UnitOperationsCleared.Fire(0,262146,0,0)
Events.LocalPlayerTurnBegin.Fire()
unit.ready=true;first_ready=unit;blocker=23669119
Events.EndTurnBlockingChanged.Fire(0,23669119)
Events.GameCoreEventPlaybackComplete.Fire()
'''+change)

    def run_native(self,source):
        self.native.rows.clear()
        try: self.native.lua.execute(source)
        except NativeLuaError as exc: raise LuaError(str(exc)) from exc
        return [r for r in self.native.rows if r!='---END---']

    async def execute_write(self,source):
        if 'ACTION_ENDTURN' in source:
            self.calls.append(source)
            rows=self.run_native(source)
            if self.native.lua.eval('requests')==1:
                if not self.delay_events: self.emit_reopen()
            else:
                self.turn+=1;self.native.lua.execute(f'turn={self.turn}')
                self.native.lua.execute('Events.LocalPlayerTurnBegin.Fire()')
            if self.lose_reply:
                self.lose_reply=False;raise OSError('native request reply lost')
            return rows
        if 'TURN_EVENT_HISTORY|' in source or 'TURN_REOPENED|' in source or 'ACTION_SCOPE|' in source or '__civmcpReadinessRequest' in source:
            return self.run_native(source)
        if 'TURN_LOCAL|' in source:
            return self.run_native(build_turn_readiness_query())
        return await super().execute_write(source)


def test_bound_reopened_turn_requires_explicit_confirmation_then_unit_choice_and_new_attempt(clock):
    conn=ReopenedConn();state=GameState(conn)
    first=asyncio.run(state.end_turn())
    assert 'LOCAL_COMPLETION_UNCONFIRMED' in first and state.turn_pending
    before=asyncio.run(state.get_turn_status())
    token=re.search('attempt_token=([a-f0-9]{32})',before).group(1)
    assert state.turn_pending
    assert 'End-turn outcome is pending' in asyncio.run(state.skip_unit(262146))
    confirmed=asyncio.run(state.end_turn())
    assert 'REOPENED_LOCAL' in confirmed and 'no turn advanced' in confirmed
    assert 'ENDTURN_BLOCKING_UNITS' in confirmed and '262146' in confirmed
    assert "interrupted_spy" not in confirmed.outcome["data"]
    assert not state.turn_pending and conn.native.lua.eval('requests')==1
    assert 'SKIPPED|' in asyncio.run(state.skip_unit(262146))
    assert conn.native.lua.eval('unit_requests')==1
    assert 'Turn 57 -> 58' in asyncio.run(state.end_turn())
    assert conn.native.lua.eval('requests')==2
    assert conn.native.lua.eval('__civmcpTurnAttempt.token')!=token
    assert conn.native.lua.eval('native_watchers')==0


@pytest.mark.parametrize('change',[
    '__civmcpTurnAttempt.token="another"','__civmcpTurnAttempt.schema=1',
    '__civmcpTurnAttempt.entered=false','__civmcpTurnAttempt.returned=nil',
    '__civmcpTurnAttempt.unit=2','unit.id=327682','unit.GetOwner=function() return 1 end',
    'unit.ready=false','unit.ready=nil','unit.IsReadyToMove=function() error("unit read failed") end',
    'first_ready=nil','blocker=0','sent=true','sent=nil','unready=true','unready=nil',
    'processing=true','processing=nil','core_busy=true','core_busy=nil','allowed=false','allowed=nil',
    'active=false','active=nil','complete=false','complete=nil',
    'seed=1','turn=58',"civ='CIVILIZATION_ROME'",'local_player=1',
    'UI.HasSentTurnComplete=function() error("sent read failed") end',
    'Events.LocalPlayerTurnUnready.Fire()','Events.LocalPlayerChanged.Fire(0,1)',
])
def test_ambiguous_reopened_receipt_or_native_facts_preserve_owner_and_single_submit(change,clock):
    conn=ReopenedConn();state=GameState(conn)
    asyncio.run(state.end_turn())
    conn.native.lua.execute(change)
    for _ in range(2):
        assert 'REOPENED_LOCAL' not in asyncio.run(state.end_turn())
        assert state.turn_pending
    assert conn.native.lua.eval('requests')==1
    assert 'End-turn outcome is pending' in asyncio.run(state.skip_unit(262146))


@pytest.mark.parametrize('event',[
    '',
    'Events.LocalPlayerTurnBegin.Fire()',
    'Events.LocalPlayerTurnEnd.Fire();Events.LocalPlayerTurnBegin.Fire()',
    'Events.LocalPlayerTurnEnd.Fire();Events.UnitOperationDeactivated.Fire(1,262146,-1676983098,1);Events.UnitOperationsCleared.Fire(0,262146,0,0);Events.LocalPlayerTurnBegin.Fire()',
    'Events.LocalPlayerTurnEnd.Fire();Events.UnitOperationDeactivated.Fire(0,327682,-1676983098,1);Events.UnitOperationsCleared.Fire(0,262146,0,0);Events.LocalPlayerTurnBegin.Fire()',
    'Events.LocalPlayerTurnEnd.Fire();Events.UnitOperationDeactivated.Fire(0,262146,999,1);Events.UnitOperationsCleared.Fire(0,262146,0,0);Events.LocalPlayerTurnBegin.Fire()',
    'Events.LocalPlayerTurnEnd.Fire();Events.UnitOperationDeactivated.Fire(0,262146,-1676983098,1);Events.UnitOperationsCleared.Fire(0,327682,0,0);Events.LocalPlayerTurnBegin.Fire()',
])
def test_current_blocker_and_playback_without_exact_request_cycle_do_not_retire(event,clock):
    conn=ReopenedConn();conn.delay_events=True;state=GameState(conn)
    asyncio.run(state.end_turn())
    conn.native.lua.execute(event+'\nunit.ready=true;first_ready=unit;blocker=23669119;Events.EndTurnBlockingChanged.Fire(0,23669119);Events.GameCoreEventPlaybackComplete.Fire()')
    assert 'REOPENED_LOCAL' not in asyncio.run(state.end_turn())
    assert state.turn_pending and conn.native.lua.eval('requests')==1


@pytest.mark.parametrize('cancel_at',['submit','confirm'])
def test_cancelled_reopened_native_response_keeps_original_owner_without_replay(cancel_at,clock):
    class CancelledConn(ReopenedConn):
        cancelled=False
        async def execute_write(self,source):
            rows=await super().execute_write(source)
            if not self.cancelled and (('ACTION_ENDTURN' in source) if cancel_at=='submit' else ('TURN_REOPENED|' in source)):
                self.cancelled=True;raise asyncio.CancelledError()
            return rows
    conn=CancelledConn();state=GameState(conn)
    if cancel_at=='confirm': asyncio.run(state.end_turn())
    with pytest.raises(asyncio.CancelledError): asyncio.run(state.end_turn())
    assert state.turn_pending
    assert 'REOPENED_LOCAL' in asyncio.run(state.end_turn())
    assert not state.turn_pending and conn.native.lua.eval('requests')==1


@pytest.mark.parametrize('event',[
    'Events.LocalPlayerTurnUnready.Fire()',
    'Events.LocalPlayerChanged.Fire(0,1)',
    'blocker=0;Events.EndTurnBlockingChanged.Fire(23669119,0);blocker=23669119;Events.EndTurnBlockingChanged.Fire(0,23669119)',
])
def test_scope_unknown_during_invalidating_event_keeps_settled_proof_uncertain(event,clock):
    conn=ReopenedConn();state=GameState(conn);asyncio.run(state.end_turn())
    conn.native.lua.execute('originalSeedRead=GameConfiguration.GetValue;GameConfiguration.GetValue=function() return nil end;'+event)
    conn.native.lua.execute('GameConfiguration.GetValue=originalSeedRead')
    assert 'REOPENED_LOCAL' not in asyncio.run(state.end_turn())
    assert state.turn_pending and conn.native.lua.eval('requests')==1

@pytest.mark.parametrize(("native_events", "expected", "listening"), [
    ("", [], True),
    ("Events.LocalPlayerTurnEnd.Fire()", ["LocalPlayerTurnEnd@original"], True),
    ("Events.LocalPlayerTurnUnready.Fire()", ["LocalPlayerTurnUnready@original"], False),
    ("Events.LocalPlayerTurnEnd.Fire(); Events.LocalPlayerTurnUnready.Fire()",
     ["LocalPlayerTurnEnd@original", "LocalPlayerTurnUnready@original"], False),
    ("Events.LocalPlayerTurnEnd.Fire(); Events.LocalPlayerTurnBegin.Fire(); Events.LocalPlayerTurnUnready.Fire()",
     ["LocalPlayerTurnEnd@original", "LocalPlayerTurnBegin@original", "LocalPlayerTurnUnready@original"], False),
    ("Events.LocalPlayerChanged.Fire(0,1)", ["LocalPlayerChanged@original"], False),
    ("for i=1,12 do Events.LocalPlayerTurnEnd.Fire() end", ["LocalPlayerTurnEnd@original"] * 8, False),
])
def test_native_turn_events_are_request_scoped_diagnostics_and_cannot_retire_turn(native_events, expected, listening, clock):
    conn = ReopenedConn()
    conn.delay_events = True
    state = GameState(conn)
    asyncio.run(state.end_turn())
    conn.native.lua.execute(native_events)
    report = asyncio.run(state.get_turn_status())
    history = report.outcome["data"]["native_event_history"]
    assert history["request_entered"] is True and history["request_returned_nonfalse"] is True
    assert history["listeners_installed"] is True and history["events"] == expected
    assert history["listening"] is listening
    assert history["turn"] == 57 and tuple(history["world"]) == ("CIVILIZATION_SUMERIA", -1896272000, 0)
    assert history["token"] == conn.native.lua.eval("__civmcpAdvance.token")
    assert "pending" == asyncio.run(state.end_turn()).outcome["status"]
    assert state.turn_pending and conn.native.lua.eval("requests") == 1


@pytest.mark.parametrize("damage", [
    "__civmcpAdvance.events=nil", "__civmcpAdvance.token='other'",
    "__civmcpAdvance.original='other'", "seed=999",
])
def test_missing_or_unbound_native_event_history_is_unavailable(damage, clock):
    conn = ReopenedConn()
    conn.delay_events = True
    state = GameState(conn)
    asyncio.run(state.end_turn())
    conn.native.lua.execute(damage)
    report = asyncio.run(state.get_turn_status())
    assert report.outcome["data"]["native_event_history"] is None
    assert state.turn_pending and conn.native.lua.eval("requests") == 1


def test_native_event_diagnostic_keeps_unknown_request_return(clock):
    conn = ReopenedConn()
    conn.delay_events = True
    conn.native.lua.execute('UI.RequestAction=function() requests=requests+1; error("native return lost") end')
    state = GameState(conn)
    asyncio.run(state.end_turn())
    conn.native.lua.execute("Events.LocalPlayerTurnEnd.Fire(); Events.LocalPlayerTurnUnready.Fire()")
    report = asyncio.run(state.get_turn_status())
    assert report.outcome["data"]["native_event_history"]["request_returned_nonfalse"] is None
    assert asyncio.run(state.end_turn()).outcome["status"] == "pending"
    assert state.turn_pending and conn.native.lua.eval("requests") == 1


@pytest.mark.parametrize("mission, spy, expected", [
    (15, True, True), (14, True, False), (15, False, False),
])
def test_counterspy_reopening_requires_the_original_spy_and_operation(clock, mission, spy, expected):
    conn = ReopenedConn()
    conn.delay_events = True
    conn.native.lua.execute("""
local op={Index=15,Hash=-2005926703,OperationType='UNITOPERATION_SPY_COUNTERSPY'}
GameInfo.UnitOperations.UNITOPERATION_SPY_COUNTERSPY=op
GameInfo.UnitOperations[15]=op
GameInfo.Units={[1]={UnitType='UNIT_SPY'},[2]={UnitType='UNIT_SCOUT'}}
unit.GetType=function()return %d end
unit.GetSpyOperation=function()return %d end
unit.GetSpyOperationEndTurn=function()return 64 end
""" % (1 if spy else 2, mission))
    state = GameState(conn)
    asyncio.run(state.end_turn())
    conn.native.lua.execute("""
Events.LocalPlayerTurnEnd.Fire()
unit.GetSpyOperation=function()return -1 end
unit.GetSpyOperationEndTurn=function()return -1 end
Events.UnitOperationDeactivated.Fire(0,262146,-2005926703,1)
Events.UnitOperationsCleared.Fire(0,262146,0,0)
Events.LocalPlayerTurnBegin.Fire()
unit.ready=true;first_ready=unit;blocker=23669119
Events.EndTurnBlockingChanged.Fire(0,23669119)
Events.GameCoreEventPlaybackComplete.Fire()
""")
    result = asyncio.run(state.end_turn())
    assert ("REOPENED_LOCAL" in result) is expected
    if expected:
        assert "COUNTERSPY before its expected end on turn 64" in result
        data = result.outcome["data"]
        assert data["from_turn"] == data["to_turn"] == 57 and data["next_command"] == "spy list"
        assert data["interrupted_spy"] == {
            "player_id": 0, "unit_id": 262146, "mission": "COUNTERSPY", "turn": 57, "expected_end_turn": 64,
            "evidence": "native_operation_deactivated_and_cleared", "deactivation_data1": 1, "cause": "unknown",
        }
    else:
        assert "interrupted_spy" not in result.outcome["data"]
    assert state.turn_pending is not expected
    assert conn.native.lua.eval("requests") == 1


@pytest.mark.parametrize("opname,current,hash_value,expected", [
    ("SPY_STEAL_TECH_BOOST", -1, 1123456, True),
    ("SPY_SIPHON_FUNDS", -1, 1123456, True),
    ("SPY_LISTENING_POST", -1, 1123456, True),
    ("SPY_STEAL_TECH_BOOST", 47, 1123456, False),
    ("SPY_STEAL_TECH_BOOST", -1, 1123457, False),
    ("SPY_TRAVEL_NEW_CITY", -1, 1123456, False),
    ("SPY_UNKNOWN", -1, 1123456, False),
])
def test_interrupted_spy_requires_bound_operation_and_cleared_mission(clock, opname, current, hash_value, expected):
    conn = ReopenedConn()
    conn.delay_events = True
    conn.native.lua.execute("""
local op={Index=47,Hash=1123456,OperationType='UNITOPERATION_%s'}
GameInfo.UnitOperations[op.OperationType]=op
GameInfo.UnitOperations[47]=op
GameInfo.Units={[1]={UnitType='UNIT_SPY'}}
unit.GetType=function()return 1 end
unit.GetSpyOperation=function()return 47 end
""" % opname)
    state = GameState(conn)
    asyncio.run(state.end_turn())
    conn.native.lua.execute("""
Events.LocalPlayerTurnEnd.Fire()
unit.GetSpyOperation=function()return %d end
Events.UnitOperationDeactivated.Fire(0,262146,%d)
Events.UnitOperationsCleared.Fire(0,262146,0,0)
Events.LocalPlayerTurnBegin.Fire()
unit.ready=true;first_ready=unit;blocker=23669119
Events.EndTurnBlockingChanged.Fire(0,23669119)
Events.GameCoreEventPlaybackComplete.Fire()
""" % (current, hash_value))
    result = asyncio.run(state.end_turn())
    assert ("REOPENED_LOCAL" in result) is expected
    if expected:
        interruption = result.outcome["data"]["interrupted_spy"]
        assert interruption["mission"] == opname.removeprefix("SPY_")
        assert interruption["expected_end_turn"] is interruption["deactivation_data1"] is None
        assert "before its expected end" not in result
    assert state.turn_pending is not expected
    assert conn.native.lua.eval("requests") == 1


@pytest.mark.parametrize("damage", ["error", "unicode", "too_large", "negative_y", "no_x", "partial_owner",
                                    "|SPY|TRAVEL|64|1", "|SPY|UNKNOWN|64|1", "|SPY|COUNTERSPY|64",
                                    "|SPY|COUNTERSPY|-1|1", "|SPY|COUNTERSPY|64|bad"])
def test_corrupt_reopen_cannot_retire_attempt(clock, damage):
    conn = ReopenedConn()
    gs = GameState(conn)
    asyncio.run(gs.end_turn())
    original = conn.execute_write
    if damage == "negative_y": conn.native.lua.execute("unit.GetY=function() return -9999 end")
    if damage == "no_x": conn.native.lua.execute("unit.GetX=function() return nil end")

    async def broken(code):
        if "TURN_REOPENED|" in code and damage == "partial_owner":
            conn.native.lua.execute("unit.IsReadyToMove=function() __civmcpTurnAttempt=nil; return true end")
        rows = await original(code)
        if "TURN_REOPENED|" not in code: return rows
        if damage == "error": return rows + ["ERR:PARTIAL"]
        if damage == "unicode": return [rows[0].replace("262146", "２６２１４６")]
        if damage == "too_large": return [rows[0].replace("262146", "4294967296")]
        if damage.startswith("|"): return [rows[0] + damage]
        return rows

    conn.execute_write = broken
    assert "REOPENED_LOCAL" not in asyncio.run(gs.end_turn())
    assert gs.turn_pending and conn.native.lua.eval("requests")==1


@pytest.mark.parametrize("legacy", [False, True])
def test_scout_reopening_reports_stopped_exploration_only_with_native_evidence(clock, legacy):
    conn = ReopenedConn()
    conn.native.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_SCOUT'}}
unit.GetType=function() return 1 end
""")
    if legacy:
        original = conn.execute_write

        async def old_receipt(source):
            rows = await original(source)
            return [row.removesuffix("|AUTOMATE_EXPLORE") for row in rows]

        conn.execute_write = old_receipt
    state = GameState(conn)
    asyncio.run(state.end_turn())
    result = asyncio.run(state.end_turn())
    assert "REOPENED_LOCAL" in result and conn.native.lua.eval("requests") == 1
    data = result.outcome["data"]
    assert "interrupted_spy" not in data
    if legacy:
        assert "exploration_stopped" not in data and "Auto-exploration" not in result
    else:
        assert data["exploration_stopped"] == {
            "player_id": 0, "unit_id": 262146, "turn": 57,
            "evidence": "native_operation_deactivated_and_cleared", "cause": "unknown",
        }
        assert "Auto-exploration stopped" in result
