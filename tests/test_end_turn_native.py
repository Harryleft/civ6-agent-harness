"""Execute native preconditions atomically in an isolated Lua 5.1 context."""
import pytest
from lupa.lua51 import LuaRuntime
from civ_api import build_end_turn, build_interturn_receipts_query


class NativeTurn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
turn, active, complete, processing, sent, allowed, unready, blocker, mode = 78, true, true, false, false, true, false, 0, 4
requests, mode_changes = 0, 0
seed,civ,local_player=1,'CIVILIZATION_SUMERIA',0
PlayerConfigurations=setmetatable({}, {__index=function() return {GetCivilizationTypeName=function() return civ end} end})
GameConfiguration={GetValue=function() return seed end}
auto_end, range_block, tactical, first_ready, range_notice, core_busy = false, false, true, nil, nil, false
units, cities, queued_targets, paths = {}, {}, {}, {}
local p = {IsAlive=function() return true end,IsTurnActive=function() return active end, IsTurnActiveComplete=function() return complete end,
           CanUnreadyTurn=function() return unready end,
 GetUnits=function() return {GetFirstReadyUnit=function() return first_ready end,Members=function() return ipairs(units) end} end,
 GetCities=function() return {Members=function() return ipairs(cities) end} end}
function makeUnit(id,x,y,moves)
 return {GetID=function() return id end, GetX=function() return x end,GetY=function() return y end,
 GetMovesRemaining=function() return moves end, IsReadyToMove=function() return false end}
end
function makePlot(x,y) return {GetX=function() return x end,GetY=function() return y end} end
plots={[1]=makePlot(21,18),[2]=makePlot(20,18),[3]=makePlot(19,18)}
Map={GetPlotByIndex=function(index) return plots[index] end}
UnitManager={GetQueuedDestination=function(u) return queued_targets[u:GetID()] end,
 GetMoveToPathEx=function(u) return paths[u:GetID()] end, GetActivityType=function() return 1225574625 end}
ActivityTypes={ACTIVITY_OPERATION=1225574625}
UserConfiguration={IsAutoEndTurn=function() return auto_end end,IsCityRangeAttackTurnBlocking=function() return range_block end}
Game = {GetWinningTeam=function() return -1 end,GetLocalPlayer=function() return local_player end, GetCurrentGameTurn=function() return turn end,IsAllowTacticalCommands=function() return tactical end}
Players = {[0]=p}
UI = {IsProcessingMessages=function() return processing end, HasSentTurnComplete=function() return sent end,
      CanEndTurn=function() return allowed end, GetInterfaceMode=function() return mode end,IsGameCoreBusy=function() return core_busy end,
      SetInterfaceMode=function(value) mode=value; mode_changes=mode_changes+1 end,
      RequestAction=function() requests=requests+1 end}
NotificationManager={GetFirstEndTurnBlocking=function() return blocker end,FindType=function() return range_notice end}
NotificationTypes={CITY_RANGE_ATTACK=15}
EndTurnBlockingTypes={NO_ENDTURN_BLOCKING=0}
InterfaceModeTypes={SELECTION=1}
ActionTypes={ACTION_ENDTURN=12}
''')

    def run(self):
        self.lua.execute(build_end_turn(78, ("CIVILIZATION_SUMERIA", 1, 0)))
        return self.rows


@pytest.mark.parametrize("setup,reason", [
    ("processing=true", "UI_PROCESSING"), ("sent=true", "ALREADY_SENT"),
    ("allowed=false", "CANNOT_END_TURN"), ("unready=true", "ALREADY_SENT"),
    ("active=false", "NOT_READY"), ("complete=false", "NOT_READY"),
    ("turn=79", "TURN_CHANGED"), ("blocker=3", "BLOCKED"),
    ("UI.CanEndTurn=nil", "UNKNOWN"), ("UI.HasSentTurnComplete=nil", "UNKNOWN"),
])
def test_changed_final_guard_submits_nothing(setup, reason):
    game = NativeTurn()
    game.lua.execute(setup)
    assert f"END_TURN|NOT_SUBMITTED|{reason}" in game.run()
    assert game.lua.globals().requests == 0
    assert game.lua.globals().mode_changes == 0


@pytest.mark.parametrize('setup', [
    'UserConfiguration.IsAutoEndTurn=nil;first_ready=makeUnit(2228231,21,18,1)',
    'auto_end=true;tactical=nil;first_ready=makeUnit(2228231,21,18,1)',
    'range_block=true;range_notice={IsDismissed=function() return nil end}',
    'units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2',
    'units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2;paths[2228231]={plots={},turns={}}',
    'units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2;UnitManager.GetMoveToPathEx=nil',
    'units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2;UnitManager.GetMoveToPathEx=function() error("path unavailable") end',
    'units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2;paths[2228231]={plots={1,3},turns={1,1}}',
    'units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2;paths[2228231]={plots={[1]=1,[3]=2},turns={1,1}}',
    'units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2;Players[0].GetCities=nil',
    'units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2;paths[2228231]={plots={1,2},turns={1,1}};core_busy=true',
])
def test_native_unknown_relevant_local_facts_never_submit_or_replace_queue(setup):
    game=NativeTurn();game.lua.execute(setup)
    assert 'END_TURN|NOT_SUBMITTED|READINESS_UNKNOWN' in game.run()
    assert game.lua.globals().requests==0 and game.lua.globals().mode_changes==0
    assert game.lua.eval('queued_targets[2228231]') in (None,2)


@pytest.mark.parametrize("setup", ["seed=nil", "civ='unknown'", "local_player=nil", "seed=0/0"])
def test_unknown_world_at_final_native_boundary_never_submits(setup):
    game = NativeTurn()
    game.lua.execute(setup)
    assert "END_TURN|NOT_SUBMITTED|WORLD_UNKNOWN" in game.run()
    assert game.lua.globals().requests == 0 and game.lua.globals().mode_changes == 0


@pytest.mark.parametrize("mutation", ["seed=2", "turn=79"])
def test_world_and_turn_are_rechecked_after_native_precondition_callbacks(mutation):
    game = NativeTurn()
    game.lua.execute('UI.CanEndTurn=function() ' + mutation + ';return true end')
    assert any(row.startswith("END_TURN|NOT_SUBMITTED|") for row in game.run())
    assert game.lua.globals().requests == 0 and game.lua.globals().mode_changes == 0

def test_production_receipts_require_next_turn_matching_world_owner_token_and_completed_order():
    game = NativeTurn()
    world = ("CIVILIZATION_SUMERIA", 1, 0)
    game.lua.execute("""
        Events={CityProductionCompleted={Add=function(cb) trained=cb end, Remove=function() end}}
        GameInfo={Units={[67]={UnitType="UNIT_BIPLANE"}},Projects={[28]={ProjectType="PROJECT_TRAIN_ATHLETES"}}}
    """)
    game.lua.execute(build_end_turn(78, world, request_token="original"))
    game.lua.execute("""
        trained(0,7,0,67,false)
        turn=79
        trained(1,8,0,67,false)
        trained(0,9,0,67,true)
        trained(0,10,1,67,false)
        trained(0,11,0,67,false)
        trained(0,11,3,28,false)
        trained(0,11,3,28,false)
        trained(0,12,3,28,true)
        trained(0,13,1,28,false)
    """)
    def read(token):
        game.rows.clear()
        game.lua.execute(build_interturn_receipts_query(token, world, 79))
        return [row for row in game.rows if row.startswith("COMPLETED|")]
    assert sorted(read("original")) == ["COMPLETED|11|PROJECT_TRAIN_ATHLETES", "COMPLETED|11|UNIT_BIPLANE"]
    assert read("other") == []
    game.lua.execute("seed=2")
    assert read("original") == []


def test_captured_unit_receipt_accepts_only_owned_unit_and_unambiguous_captor():
    game = NativeTurn()
    world = ("CIVILIZATION_SUMERIA", 1, 0)
    game.lua.execute("Events={UnitCaptured={Add=function(cb) captured=cb end,Remove=function() end}}")
    game.lua.execute(build_end_turn(78, world, request_token="original"))
    game.lua.execute("""
        captured(0,851973,0,63);captured(0,851973,0,63)
        captured(1,22,1,0);captured(0,23,0,0);captured(0,24,0,64)
        captured(0,25,0,1);captured(0,25,0,2)
        seed=2;captured(0,26,0,63);seed=1
        turn=79
    """)
    def read(token):
        game.rows.clear()
        game.lua.execute(build_interturn_receipts_query(token, world, 79))
        return [row for row in game.rows if row.startswith("CAPTURED|")]
    assert read("other") == []
    assert read("original") == ["CAPTURED|original|851973|63"]


def test_plunder_requires_new_scoped_notification_targeting_a_local_unit():
    game = NativeTurn()
    world = ("CIVILIZATION_SUMERIA", 1, 0)
    game.lua.execute("""
Events={NotificationAdded={Add=function(cb) added=cb end,Remove=function() end}}
PlayerComponentTypes={UNIT=1,CITY=2}
notifications={}
function notice(id,targetOwner,targetId,kind,t)
 notifications[id]={GetTypeName=function() return 'NOTIFICATION_TRADE_ROUTE_PLUNDERED' end,
 GetAddedTurn=function() return t end,IsTargetValid=function() return true end,
 GetTarget=function() return targetOwner,targetId,kind end}
end
NotificationManager.Find=function(owner,id) return notifications[id] end
notice(1,0,90000,1,78)
""")
    game.lua.execute(build_end_turn(78, world, request_token="original"))
    game.lua.execute("""
notice(2,0,90001,1,78);notice(3,1,90002,1,78);notice(4,0,90003,2,78)
notice(5,0,90004,1,77);notice(6,0,90005,1,78);notice(7,0,90006,1,78)
added(0,2);added(0,2);added(0,3);added(0,4);added(0,5);added(1,6)
seed=2;added(0,7);seed=1;turn=79
""")
    def read(token):
        game.rows.clear()
        game.lua.execute(build_interturn_receipts_query(token, world, 79))
        return [row for row in game.rows if row.startswith("PLUNDERED|")]
    assert read("other") == []
    assert read("original") == ["PLUNDERED|original|90001"]


def test_combat_death_receipt_binds_victim_owner_full_id_and_turn():
    game = NativeTurn()
    world = ("CIVILIZATION_SUMERIA", 1, 0)
    game.lua.execute("Events={UnitKilledInCombat={Add=function(cb) killed=cb end,Remove=function() end}}")
    game.lua.execute(build_end_turn(78, world, request_token="original"))
    game.lua.execute("""
        killed(0,393221,63,655369); killed(0,393221,63,655369)
        killed(63,20000,0,393221)
        seed=2; killed(0,65541,63,123); seed=1
        turn=80; killed(0,131077,63,123); turn=79
    """)
    for token, expected in (("other", []), ("original", ["COMBAT_DEATH|original|393221"])):
        game.rows.clear()
        game.lua.execute(build_interturn_receipts_query(token, world, 79))
        assert [r for r in game.rows if r.startswith("COMBAT_DEATH|")] == expected


@pytest.mark.parametrize("change", [
    "processing=true", "sent=true", "allowed=false", "blocker=2", "complete=false",
    "range_block=true;range_notice={IsDismissed=function() return false end}",
    "auto_end=true;first_ready=makeUnit(1,2,3,1)", "mode=4",
])
def test_mode_callback_cannot_bypass_submit_checks(change):
    game = NativeTurn()
    game.lua.execute("UI.SetInterfaceMode=function(m) mode=m; " + change + " end")
    assert any(line.startswith("END_TURN|NOT_SUBMITTED|") for line in game.run())
    assert game.lua.globals().requests == 0
    assert game.lua.eval("not __civmcpAdvance or not __civmcpAdvance.entered")


@pytest.mark.parametrize("x,y,moves", [("-9999","18","1"), ("21","-9999","1"), ("21","18","math.huge")])
def test_inconsistent_queued_unit_cannot_prove_clear(x, y, moves):
    game = NativeTurn()
    game.lua.execute(f"units={{makeUnit(1,{x},{y},{moves})}}")
    assert "END_TURN|NOT_SUBMITTED|READINESS_UNKNOWN" in game.run()
    assert game.lua.globals().requests == 0
