"""Coastal raid through public GameState/server, with only the native engine simulated."""
import asyncio
import json

import pytest

from civ_api import GameState, parse_command, server
from test_pillage import PillageConn
from test_server import make_ctx

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class RaidConn(PillageConn):
    def __init__(self, setup=""):
        super().__init__()
        self.lua.execute("""
u=units[196608]
u.GetComponentID=function() return {player=0,id=u.id,type=0} end
u.GetMaxDamage=function() return 100 end
u.GetDamage=function() return damage end
GameInfo.Units={[1]={UnitType='UNIT_PRIVATEER',Domain='DOMAIN_SEA'},
 [2]={UnitType='UNIT_BUILDER',FormationClass='FORMATION_CLASS_CIVILIAN'}}
GameInfo.Improvements={[4]={ImprovementType='IMPROVEMENT_MINE'},
 [5]={ImprovementType='IMPROVEMENT_BARBARIAN_CAMP',BarbarianCamp=true},
 [6]={ImprovementType='IMPROVEMENT_GOODY_HUT',Goody=1}}
GameInfo.Districts={[2]={DistrictType='DISTRICT_CAMPUS'}}
UnitOperationTypes.COASTAL_RAID=-14
UnitOperationTypes.PARAM_X=22;UnitOperationTypes.PARAM_Y=23
GameInfo.UnitOperations.UNITOPERATION_COASTAL_RAID={Hash=-14}
UnitOperationResults={PLOTS='plots'}
gold,faith,damage,tech,science,culture=20.25,7,20,1,5,15
Players[0].GetTreasury=function() return {GetGoldBalance=function() return gold end} end
Players[0].GetReligion=function() return {GetFaithBalance=function() return faith end} end
Players[0].GetTechs=function() return {GetResearchingTech=function() return tech end,
 GetResearchProgress=function(_,i) assert(i==tech);return science end} end
Players[0].GetCulture=function() return {GetProgressingCivic=function() return 0 end,
 GetCulturalProgress=function(_,i) assert(i==0);return culture end} end
function event()
 local handlers={}
 return {Add=function(f) handlers[f]=true end,Remove=function(f) handlers[f]=nil end,
 Fire=function(...) for f in pairs(handlers) do f(...) end end,Empty=function() return next(handlers)==nil end}
end
Events={UnitOperationStarted=event(),UnitCaptured=event()}
visible,detected,allowed=true,true,true
PlayersVisibility={[0]={IsVisible=function(_,x,y) return visible end,IsUnitVisible=function() return detected end}}
plot.GetX=function() return 20 end
Map.GetPlot=function(x,y) if x==20 and y==17 then return plot end end
Map.GetPlotByIndex=function(i) if i==77 then return plot end end
civilian={GetX=function() return 20 end,GetY=function() return 17 end,
 GetType=function() assert(detected);return 2 end,GetOwner=function() assert(detected);return 1 end,
 GetID=function() return 65537 end}
Map.GetUnitsAt=function(x,y)
 assert(x==20 and y==17)
 if occupied then return {Units=function() local done=false;return function()
   if not done then done=true;return civilian end end end} end
end
CombatManager={IsAttackChangeWarState=function(a,x,y)
 assert(a.player==0 and a.id==196608 and x==20 and y==17)
 return wars
end}
plots={77}
UnitManager.GetOperationTargets=function(actor,op) assert(actor==u and op==-14);return {plots=plots} end
UnitManager.CanStartOperation=function(actor,op,exclude,p)
 assert(actor==u and op==-14 and exclude==nil and p[22]==20 and p[23]==17)
 checked=p
 if oncheck then oncheck() end
 return allowed
end
function apply()
 Events.UnitOperationStarted.Fire(0,u.id,-14)
 improvement_pillaged=true;gold=gold+31.5;damage=damage-5;science=science+7;culture=culture+2
end
UnitManager.RequestOperation=function(actor,op,p)
 table.insert(submissions,{op=op,id=actor.id,x=p[22],y=p[23]})
 assert(actor==u and op==-14 and p==checked and p[22]==20 and p[23]==17)
 if not deferred then apply() end
 if fail_request then error('interrupted') end
end
""" + setup)
        self.game = GameState(self)
        self.ctx = make_ctx(game=self.game)

    def raid(self, x=20):
        return asyncio.run(server.unit_action(self.ctx, 196608, "coastal_raid", x, 17))

    def choices(self):
        return json.loads(asyncio.run(server.get_coastal_raid_targets(self.ctx, 196608)))


def test_parser_and_read_only_visible_targets():
    assert parse_command("unit coastal-raid-targets 196608").tool == "get_coastal_raid_targets"
    cmd = parse_command("unit coastal-raid 196608 20 17")
    assert cmd.tool == "unit_action" and cmd.arguments == dict(unit_id=196608, action="coastal_raid", target_x=20, target_y=17)
    c = RaidConn()
    assert c.choices() == {"status": "observed", "data": {"unit_id": 196608, "turn": 41,
                           "targets": [{"x": 20, "y": 17, "owner": 1, "improvement": "IMPROVEMENT_MINE"}]}}
    c.lua.execute("turn=42;plots={}")
    assert c.choices()["data"] == {"unit_id": 196608, "turn": 42, "targets": []}
    assert c.lua.eval("#submissions") == 0 and c.game.pending_action_summary is None


@pytest.mark.parametrize("unit", ["UNIT_PRIVATEER", "UNIT_ENGLISH_SEADOG", "UNIT_OTTOMAN_BARBARY_CORSAIR",
                                  "UNIT_NORWEGIAN_LONGSHIP", "UNIT_SUBMARINE", "UNIT_GERMAN_UBOAT"])
def test_native_permission_not_a_type_list_or_fixed_movement_cost(unit):
    c = RaidConn()
    c.lua.globals().GameInfo.Units[1].UnitType = unit
    result = c.raid()
    assert result.outcome["status"] == "confirmed", result
    assert result.startswith("COASTAL_RAID_CONFIRMED|unit:196608|at:20,17|damaged:improvement:4")
    assert "gold:31.5,faith:0,hp:5,moves:0,science:7,culture:2" in result
    assert c.lua.eval("#submissions==1 and units[196608]==u and Events.UnitOperationStarted.Empty()")


@pytest.mark.parametrize("change", [
    "allowed=false", "allowed=nil", "wars={1}", "wars=false", "CombatManager=nil",
    "visible=false", "visible=nil", "plots={}", "plots={77,77}", "plots={[2]=77}", "plots=nil",
    "busy=true", "u.id=262144", "Events.UnitOperationStarted=nil", "improvement=-1",
    "Game.GetWinningTeam=function() return 0 end",
    "oncheck=function() turn=42 end", "oncheck=function() seed=45 end",
    "oncheck=function() u.x=18 end", "oncheck=function() u.id=262144 end",
    "oncheck=function() improvement=5 end", "oncheck=function() visible=false end",
])
def test_no_submission_if_permission_target_or_scope_is_unproven(change):
    c = RaidConn(change)
    result = c.raid()
    assert result.outcome["status"] == "not_submitted", result
    assert c.lua.eval("#submissions") == 0 and c.game.pending_action_summary is None


@pytest.mark.parametrize("change,status", [
    ("visible=false;plot.GetOwner=function() error('hidden') end", "observed"),
    ("allowed=false", "observed"), ("wars={1}", "observed"),
    ("allowed=nil", "partial"), ("visible=nil", "partial"), ("plots=nil", "unknown"),
])
def test_candidate_absence_and_unknown_are_distinct(change, status):
    c = RaidConn(change)
    choices = c.choices()
    assert choices["status"] == status
    assert choices["data"] is None or choices["data"]["targets"] == []
    assert c.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change,expected", [
    ("improvement=-1;district_type=2;buildings[7]=false", "buildings[7]=true"),
    ("improvement=-1;district_type=2", "district_pillaged=true"),
    ("improvement=5;plot_owner=-1", "improvement=-1"),
    ("improvement=6;plot_owner=-1", "improvement=-1"),
])
def test_confirm_specific_target_change_without_guessing_reward(change, expected):
    c = RaidConn(change + """
function apply()
 Events.UnitOperationStarted.Fire(0,u.id,-14)
 tech=2;gold=nil;""" + expected + """
end""")
    result = c.raid()
    effect = {"buildings[7]=true": "damaged:building:7", "district_pillaged=true": "damaged:district:2",
              "improvement=-1": "removed:camp" if "improvement=5" in change else "removed:village"}[expected]
    assert effect in result and "gold:unknown" in result and "science:unknown" in result, result
    assert c.lua.eval("#submissions") == 1


def test_visible_capture_requires_original_civilian_event_and_target_readback():
    c = RaidConn("improvement=-1;occupied=true;deferred=true")
    assert c.choices()["data"]["targets"][0]["civilian"]["id"] == 65537
    assert c.raid().outcome["status"] == "unknown"
    c.lua.execute("Events.UnitOperationStarted.Fire(0,196608,-14);occupied=false;Events.UnitCaptured.Fire(1,65538,1,0)")
    assert asyncio.run(c.game.confirm_pending_action(wait=False)).outcome["status"] == "unknown"
    c.lua.execute("Events.UnitCaptured.Fire(1,65537,1,0)")
    assert "captured:1:65537" in c.raid()
    assert c.lua.eval("#submissions==1 and Events.UnitCaptured.Empty()")


def test_hidden_civilian_cannot_be_exposed_or_targeted():
    c = RaidConn("improvement=-1;occupied=true;detected=false")
    assert c.choices()["data"]["targets"] == []
    assert c.raid().outcome["status"] == "not_submitted"
    assert c.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "gold=100;u.moves=0", "Events.UnitOperationStarted.Fire(0,196608,-14);gold=100;u.moves=0",
    "improvement_pillaged=true", "Events.UnitOperationStarted.Fire(1,196608,-14);improvement_pillaged=true",
    "apply();visible=false", "apply();u.id=262144", "apply();units[196608]=nil", "apply();plot_owner=2",
    "apply();turn=42", "apply();seed=42", "apply();u.x=18", "apply();busy=true",
])
def test_unproven_raid_never_reports_success_or_replays(change):
    c = RaidConn("deferred=true")
    first = c.raid()
    assert first.outcome["status"] == "unknown"
    c.lua.execute(change)
    again = asyncio.run(c.game.confirm_pending_action(wait=False))
    assert again.outcome["status"] == "unknown" and c.game.pending_action_summary
    assert c.lua.eval("#submissions") == 1


@pytest.mark.parametrize("setup", ["deferred=true", "fail_request=true"])
def test_delayed_effect_or_lost_ack_confirms_original_once(setup):
    c = RaidConn(setup)
    first = c.raid()
    assert first.outcome["status"] == "unknown", first
    if setup == "deferred=true":
        c.lua.execute("apply()")
    second = c.raid()
    assert second.outcome["status"] == "confirmed", second
    assert second.outcome["data"]["request_id"] == first.outcome["data"]["request_id"]
    assert c.lua.eval("#submissions") == 1 and c.game.pending_action_summary is None


@pytest.mark.parametrize("change", ["plots={}", "wars={1}", "checked[22]=21"])
def test_native_permission_cannot_redirect_the_raid_or_bypass_war_check(change):
    c = RaidConn("oncheck=function() " + change + " end")
    result = c.raid()
    assert c.lua.eval("#submissions") == 0, result
    assert result.outcome["status"] == "not_submitted"


def test_read_only_options_do_not_consume_pending_or_retry_from_a_different_target():
    c = RaidConn("deferred=true")
    first = c.raid()
    assert first.outcome["status"] == "unknown"
    assert c.choices()["data"]["targets"][0]["x"] == 20
    assert c.game.pending_action_kind == "coastal_raid"
    assert "OUTCOME_UNKNOWN" in c.raid(21)
    assert c.lua.eval("#submissions") == 1
    c.lua.execute("apply()")
    assert c.raid().outcome["data"]["request_id"] == first.outcome["data"]["request_id"]


def test_privateer_native_detection_and_turn_refresh_are_separate_from_raid():
    from test_attack_mode_lua import CandidateAttackConn, state_for
    c = CandidateAttackConn()
    c.lua.execute("""
unitInfo.UnitType='UNIT_PRIVATEER';unitInfo.Domain='DOMAIN_SEA'
unitInfo.Combat=40;unitInfo.RangedCombat=50;unitInfo.Range=2;allowed.range=true
enemyInfo.UnitType='UNIT_PRIVATEER'
unit.GetName=function() return 'Privateer' end
unit.IsReadyToMove=function() return moves>0 end
detected=false
PlayersVisibility[0].IsUnitVisible=function() return detected end
turn=41;Game.GetCurrentGameTurn=function() return turn end
""")
    game = state_for(c)
    ship, = asyncio.run(game.get_units())
    assert (ship.unit_type, ship.unit_id, ship.targets) == ("UNIT_PRIVATEER", 1245192, [])
    c.lua.execute("detected=true")
    assert "UNIT_PRIVATEER" in asyncio.run(game.get_units())[0].targets[0]
    assert "RANGE_ATTACK|" in asyncio.run(game.attack_unit(ship.unit_id, 19, 16))
    assert c.operations == [("range", {"x": 19, "y": 16})]
    c.lua.execute("moves=0;attacks=0")
    spent, = asyncio.run(game.get_units())
    assert spent.ready_to_move is False and spent.targets == []
    c.lua.execute("turn=42;moves=4;attacks=1;unit.GetMaxMoves=function() return 4 end")
    refreshed, = asyncio.run(game.get_units())
    assert refreshed.unit_id == ship.unit_id and refreshed.ready_to_move and refreshed.targets


def test_privateer_replacement_upgrade_retires_the_original_full_id():
    from test_upgrade_replacement import ReplacementConn
    c = ReplacementConn()
    c.lua.execute("GameInfo.Units[28].UnitType='UNIT_PRIVATEER';GameInfo.Units[47].UnitType='UNIT_SUBMARINE'")
    game = GameState(c)
    result = asyncio.run(game.upgrade_unit(655363))
    assert "UPGRADED|unit:1245193" in result and "old_unit:655363,replacement:confirmed" in result
    assert asyncio.run(game.upgrade_unit(655363)).outcome["status"] == "not_submitted"
    assert c.lua.eval("#submissions==1 and units[655363]==nil and units[1245193]:GetType()==47")


@pytest.mark.parametrize("value", ["false", "1", "'yes'", "{}"])
def test_contradictory_native_result_remains_pending_even_with_a_damage_delta(value):
    c = RaidConn("local send=UnitManager.RequestOperation;UnitManager.RequestOperation=function(...) send(...);return " + value + " end")
    assert c.raid().outcome["status"] == "unknown"
    assert c.raid().outcome["status"] == "unknown"
    assert c.lua.eval("#submissions") == 1


def test_target_report_distinguishes_plunder_hint_from_observed_net_changes():
    c = RaidConn("GameInfo.Improvements[4].PlunderType='PLUNDER_GOLD';gold=nil")
    choice, = c.choices()["data"]["targets"]
    assert choice["plunder_type_hint"] == "PLUNDER_GOLD"
    c.lua.execute("function apply() Events.UnitOperationStarted.Fire(0,u.id,-14);improvement_pillaged=true end")
    assert "gold:unknown" in c.raid()
