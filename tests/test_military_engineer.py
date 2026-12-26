"""Exercise Military Engineer commands and in-place operations with offline Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, lua, observe_units_response, parse_command, patch_runtime, server
from test_improvement_candidates_lua import builder_conn
from test_royal_contribution import ContributionConn
from test_server import app_of, make_ctx
from test_tile_actions import RouteConn

run = asyncio.run


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .012)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)


def action(state, name):
    ctx = make_ctx()
    app_of(ctx).game = state
    return run(server.unit_action(ctx, 196608, name))


class EngineerConn(ContributionConn):
    def __init__(self, building=False):
        super().__init__()
        self.lua.globals().building = building
        self.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_MILITARY_ENGINEER';builder.charges=2;royal=false
local name=building and 'DISTRICT_CITY_CENTER' or 'DISTRICT_BATH'
GameInfo.Districts[2]={DistrictType=name,Index=2,Hash=22}
GameInfo.Districts[22]=GameInfo.Districts[2]
GameInfo.Buildings[33]={BuildingType='BUILDING_FLOOD_BARRIER',Index=3,Hash=33,PrereqDistrict='DISTRICT_CITY_CENTER'}
current=building and 33 or 22
local function rule(row)
 return function() local seen=false;return function() if not seen then seen=true;return row end end end
end
link={UnitType='UNIT_MILITARY_ENGINEER',PercentProductionPerCharge=20,DistrictType='DISTRICT_BATH'}
GameInfo.District_BuildChargeProductions=rule(link)
GameInfo.Building_BuildChargeProductions=rule({UnitType='UNIT_MILITARY_ENGINEER',PercentProductionPerCharge=20,BuildingType='BUILDING_FLOOD_BARRIER'})
GameInfo.UnitCommands.UNITCOMMAND_DISTRICT_PRODUCTION={Hash=61}
GameInfo.UnitCommands.UNITCOMMAND_BUILDING_PRODUCTION={Hash=62}
plot.GetX=function()return 19 end;plot.GetY=function()return 17 end
district.IsComplete=function() return building or complete==true end
district.IsPillaged=function() return false end
city.GetBuildings=function()return {HasBuilding=function(_,i) assert(i==3);return complete==true end}end
bq.GetDistrictProgress=function(_,i)assert(i==2);return progress end
bq.GetDistrictCost=function(_,i)assert(i==2);return cost end
bq.GetBuildingProgress=function(_,i)assert(i==3);return progress end
bq.GetBuildingCost=function(_,i)assert(i==3);return cost end
UnitManager.CanStartCommand=function(u,h,visible,results)
 assert(u==builder and visible==false and results==true)
 if h==(building and 62 or 61) then return allowed end
 return false
end
function advance()
 local h=building and 62 or 61
 emit('command',0,196608,h)
 local n=builder.charges;builder.charges=n-1
 emit('charges',0,196608,n-1,n)
 if n==1 then units[196608]=nil;emit('removed',0,196608) end
 if finish then complete=true;progress=0;current=0 else progress=300 end
end
UnitManager.RequestCommand=function(u,h,...)
 assert(u==builder and h==(building and 62 or 61) and select('#',...)==0)
 table.insert(submissions,h)
 if not deferred then advance() end
end
""")


@pytest.mark.parametrize("building,verb,target", [
    (False, "district_production", "DISTRICT_BATH"),
    (True, "building_production", "BUILDING_FLOOD_BARRIER"),
])
@pytest.mark.parametrize("finish", [False, True])
def test_engineer_advances_only_matching_production(building, verb, target, finish):
    conn = EngineerConn(building)
    if finish:
        conn.lua.execute("finish=true;builder.charges=1;progress=900")
    result = action(GameState(conn), verb)
    assert target in result and result.outcome["status"] == "confirmed"
    assert ("completed" if finish else "progress:100->300") in result
    assert ("charges:1->0" if finish else "charges:2->1") in result
    assert conn.lua.eval("#submissions") == 1
    assert conn.lua.eval("units[196608]==nil") is finish


@pytest.mark.parametrize("change", [
    "allowed=nil", "allowed=1", "allowed=false", "builder.charges=0", "builder.moves=0",
    "GameInfo.Units[1].UnitType='UNIT_BUILDER'", "cityOwner=1", "builder.id=262144",
    "link.UnitType='UNIT_BUILDER'", "current=44", "complete=true", "progress=nil",
    "districtType=8", "Events.UnitChargesChanged=nil", "busy=true",
])
def test_preflight_never_spends_on_unverified_target_or_actor(change):
    conn = EngineerConn()
    conn.lua.execute(change)
    state = GameState(conn)
    result = action(state, "district_production")
    assert "REFUSED" in result and result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0 and state.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "advance();cityID=65540", "advance();districtID=11", "advance();current=44",
    "advance();turn=42", "advance();seed=99", "advance();builder.id=262144",
    "advance();progress=100", "advance();builder.charges=2", "advance();cost=2000",
    "emit('command',0,196608,62);progress=300;builder.charges=1;emit('charges',0,196608,1,2)",
    "emit('command',0,196608,61);progress=300;builder.charges=1",
    "advance();units[196608]=nil;emit('removed',0,196608)",
])
def test_partial_or_mismatched_engineer_effect_stays_pending(change):
    conn = EngineerConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in action(state, "district_production")
    conn.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in action(state, "district_production")
    assert state.pending_action_summary and conn.lua.eval("#submissions") == 1


def test_delayed_completion_requires_last_charge_and_observed_removal():
    conn = EngineerConn(True)
    conn.lua.execute("builder.charges=1;deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, "building_production")
    conn.lua.execute("emit('command',0,196608,62);units[196608]=nil;complete=true;current=0")
    assert "OUTCOME_UNKNOWN" in action(state, "building_production")
    conn.lua.execute("emit('charges',0,196608,0,1);emit('removed',0,196608)")
    assert "completed" in action(state, "building_production")
    assert conn.lua.eval("#submissions") == 1


class FieldConn(RouteConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
plot.route=17;damaged=true;fallout=7
plot.IsRoutePillaged=function()return damaged end
Game.GetFalloutManager=function()return {GetFalloutTurnsRemaining=function(_,i)assert(i==77);return fallout end}end
GameInfo.UnitOperations.UNITOPERATION_REPAIR_ROUTE={Hash=47}
GameInfo.UnitOperations.UNITOPERATION_CLEAR_CONTAMINATION={Hash=48}
OperationResultsTypes={NO_TARGETS=99}
UnitManager.CanStartOperation=function(unit,op,unused,visible,results)
 assert(unit==u and (op==47 or op==48) and unused==nil and visible==false and results==99)
 return unit.allowed
end
UnitManager.RequestOperation=function(unit,op,...)
 assert(select('#',...)==0)
 table.insert(submissions,op)
 Events.UnitOperationStarted.Fire(0,u.id,op)
 if deferred then return end
 if op==47 then damaged=false else
  fallout=0;u.charges=u.charges-1;Events.UnitChargesChanged.Fire(0,u.id,u.charges,u.charges+1)
  if u.charges==0 then units[u.id]=nil;Events.UnitRemovedFromMap.Fire(0,u.id) end
 end
 Events.UnitOperationDeactivated.Fire(0,u.id,op)
end
""")


@pytest.mark.parametrize("verb,setup,effect", [
    ("repair_route", "", "not damaged and plot.route==17 and u.charges==3 and stock[81]==5"),
    ("clear_contamination", "u.charges=1", "fallout==0 and units[196608]==nil"),
])
def test_field_action_lost_reply_confirms_once(verb, setup, effect):
    conn = FieldConn()
    conn.lua.execute(setup)
    conn.lose_reply = True
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, verb)
    assert action(state, verb).outcome["status"] == "confirmed"
    assert conn.lua.eval(effect) and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("verb,change", [
    ("repair_route", "damaged=nil"), ("repair_route", "plot.route=-1"),
    ("repair_route", "u.allowed=1"), ("clear_contamination", "fallout=nil"),
    ("clear_contamination", "u.charges=0"),
])
def test_field_action_refusal(verb, change):
    conn = FieldConn()
    conn.lua.execute(change)
    result = action(GameState(conn), verb)
    assert "REFUSED" in result and result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("verb,change", [
    ("repair_route", "damaged=false;plot.route=9;Events.UnitOperationDeactivated.Fire(0,u.id,47)"),
    ("repair_route", "damaged=false"),
    ("clear_contamination", "fallout=0"), ("clear_contamination", "u.charges=2"),
])
def test_partial_field_effect_cannot_confirm(verb, change):
    conn = FieldConn()
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, verb)
    conn.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in action(state, verb)
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("expr", ["nil", "false", "error('unknown')"])
def test_unknown_engineer_charges_are_not_reported_as_spent(expr):
    conn = builder_conn("UNIT_MILITARY_ENGINEER")
    conn.lua.execute("unit.GetBuildCharges=function() return " + expr + " end")
    report = observe_units_response(run(conn.execute_write(lua.build_units_query())))
    assert not report.complete and not report.value


@pytest.mark.parametrize("verb", ["district_production", "building_production", "repair_route", "clear_contamination"])
def test_unit_subcommands_bind_the_engineer(verb):
    intent = parse_command("unit " + verb.replace("_", "-") + " 196608")
    assert intent.tool == "unit_action" and intent.arguments == {"unit_id": 196608, "action": verb}


def roster(conn, actor):
    conn.lua.execute(f"""
local a={actor}
a.GetName=function()return 'Engineer' end
a.GetGreatPerson=function()return nil end
a.GetMaxMoves=function()return 3 end
a.GetMaxDamage=function()return 100 end
a.GetDamage=function()return 0 end
a.GetCombat=function()return 0 end
a.GetRangedCombat=function()return 0 end
Locale={{Lookup=function(v)return v end}}
Players[0].GetUnits=function()return {{Members=function()return pairs(units)end}}end
""")
    return run(GameState(conn).get_units())[0]


@pytest.mark.parametrize("building,expected", [(True, "BUILDING_PRODUCTION"), (False, "DISTRICT_PRODUCTION")])
def test_roster_production_matches_current_site_and_charges(building, expected):
    conn = EngineerConn(building)
    unit = roster(conn, "builder")
    assert unit.unit_id == 196608 and unit.build_charges == 2 and not unit.targets
    assert unit.valid_improvements == [expected]
    conn.lua.execute("allowed=1")
    assert not roster(conn, "builder").valid_improvements
    conn.lua.execute("allowed=true;builder.charges=0")
    assert not roster(conn, "builder").valid_improvements
    assert conn.lua.eval("#submissions") == 0


def test_roster_distinguishes_field_actions_from_buildable_improvements():
    from civ_api import narrate_units
    conn = FieldConn()
    unit = roster(conn, "u")
    assert unit.valid_improvements == ["REPAIR_ROUTE", "CLEAR_CONTAMINATION"]
    text = narrate_units([unit])
    assert "Can build: REPAIR_ROUTE" not in text
    assert "repair_route" in text and "clear_contamination" in text
    conn.lua.execute("fallout=0;damaged=false")
    assert not roster(conn, "u").valid_improvements
    assert conn.lua.eval("#submissions") == 0


def test_engineer_pending_is_bound_to_exact_command_and_full_native_id():
    conn = EngineerConn()
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, "district_production")
    assert state.pending_recovery_facts["action"]["next_command"] == "unit district-production 196608"
    conn.lua.execute("advance()")
    assert "no new action submitted" in action(state, "building_production")
    assert "no new action submitted" in run(state.district_production(262144))
    assert "progress:100->300" in action(state, "district_production")
    assert conn.lua.eval("#submissions") == 1


def test_engineer_consecutive_turns_refresh_cost_target_and_charges():
    conn = EngineerConn()
    state = GameState(conn)
    assert "charges:2->1" in action(state, "district_production")
    conn.lua.execute("turn=turn+1;cost=800;progress=710;finish=true")
    assert "completed" in action(state, "district_production")
    assert conn.lua.eval("#submissions==2 and units[196608]==nil")


@pytest.mark.parametrize("verb,setup", [("repair_route", "damaged=false"), ("clear_contamination", "fallout=0")])
def test_already_clean_or_repaired_tile_is_noop(verb, setup):
    conn = FieldConn()
    conn.lua.execute(setup)
    result = action(GameState(conn), verb)
    assert result.startswith("ALREADY_") and result.outcome["data"]["submitted"] is False
    assert conn.lua.eval("#submissions==0 and u.charges==3")


def test_engineer_railroad_and_road_last_charge_use_different_evidence():
    conn = RouteConn()
    conn.lua.execute("u.charges=1")
    state = GameState(conn)
    assert "charges:1->1" in action(state, "build_route")
    assert conn.lua.eval("stock[81]==4 and stock[82]==4 and plot.route==17")
    conn.lua.execute("turn=turn+1;plot.index=88;plot.route=-1;routeTarget=9;remove_unit=true")
    assert "charges:1->0" in action(state, "build_route")
    assert conn.lua.eval("units[196608]==nil and stock[81]==4 and stock[82]==4 and plot.route==9")


def test_engineer_acceleration_does_not_use_royal_society_project_command():
    conn = EngineerConn()
    conn.lua.execute("current=44;royal=true")
    state = GameState(conn)
    assert "NOT_A_BUILDER" in action(state, "sacrifice_charges")
    assert "REFUSED" in action(state, "district_production")
    assert conn.lua.eval("#submissions==0 and builder.charges==2 and progress==100")


def test_response_lost_after_native_acceleration_does_not_spend_twice():
    class LostReply(EngineerConn):
        async def execute_write(self, code):
            before = self.lua.eval("#submissions")
            rows = await super().execute_write(code)
            if self.lua.eval("#submissions") > before:
                raise OSError("reply lost")
            return rows

    conn = LostReply()
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, "district_production")
    assert "progress:100->300" in action(state, "district_production")
    assert conn.lua.eval("#submissions==1 and builder.charges==1")


def test_engineer_repair_improvement_requires_completion_not_only_restored_plot():
    conn = RouteConn()
    conn.lua.execute("plot.improvement=6;plot.pillaged=true;deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, "repair")
    conn.lua.execute("Events.UnitOperationStarted.Fire(0,u.id,32);plot.pillaged=false")
    assert "OUTCOME_UNKNOWN" in action(state, "repair")
    conn.lua.execute("Events.UnitOperationDeactivated.Fire(0,u.id,32)")
    assert "REPAIRED|unit:196608|at:19,17|charges:3->3" in action(state, "repair")
    assert conn.lua.eval("#submissions") == 1
