"""Offline builder work through the same field and construction paths as engineers."""
import asyncio

import pytest

from civ_api import GameState, narrate_builder_tasks, narrate_units, parse_command
from test_builder_lifecycle import advice_conn
from test_military_engineer import EngineerConn, FieldConn, action, quick_confirmation, roster  # noqa: F401


def field():
    conn = FieldConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType="UNIT_BUILDER"
GameInfo.UnitOperations.UNITOPERATION_HARVEST_RESOURCE={Hash=71}
GameInfo.UnitOperations.UNITOPERATION_PLANT_FOREST={Hash=72}
GameInfo.Features={FEATURE_FOREST={Index=17}}
GameInfo.Resources[4]={ResourceType="RESOURCE_WHEAT"}
visible=true;plot.resource=4
plot.GetResourceType=function(p)return p.resource end
Players[0].GetResources=function()return {IsResourceVisible=function(_,i)return i==4 and visible end}end
local check,send=UnitManager.CanStartOperation,UnitManager.RequestOperation
UnitManager.CanStartOperation=function(actor,h,unused,v,mode)
 if h~=71 and h~=72 then return check(actor,h,unused,v,mode) end
 assert(actor==u and unused==nil and v==false and mode==99)
 return u.allowed
end
UnitManager.RequestOperation=function(actor,h,...)
 if h~=71 and h~=72 then return send(actor,h,...) end
 assert(actor==u and select('#',...)==0)
 table.insert(submissions,h)
 Events.UnitOperationStarted.Fire(0,u.id,h)
 if deferred then return end
 if h==71 then plot.resource=-1 else plot.feature=17 end
 u.charges=u.charges-1
 Events.UnitChargesChanged.Fire(0,u.id,u.charges,u.charges+1)
 if u.charges==0 then units[u.id]=nil;Events.UnitRemovedFromMap.Fire(0,u.id) end
 Events.UnitOperationDeactivated.Fire(0,u.id,h)
end
""")
    return conn


def construction(wonder):
    conn = EngineerConn()
    conn.lua.globals().wonder = wonder
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_BUILDER'
local function one(row) return function()return coroutine.wrap(function()coroutine.yield(row)end)end end
PlayerConfigurations[0].GetCivilizationTypeName=function()return civ end
PlayerConfigurations[0].GetLeaderTypeName=function()return leader end
GameInfo.CivilizationTraits=one({CivilizationType="CIVILIZATION_AZTEC",TraitType="TRAIT_CIVILIZATION_LEGEND_FIVE_SUNS"})
GameInfo.LeaderTraits=one({LeaderType="LEADER_QIN",TraitType="FIRST_EMPEROR_TRAIT"})
civ="CIVILIZATION_AZTEC";leader="LEADER_MONTEZUMA"
GameInfo.Districts[2].DistrictType='DISTRICT_CAMPUS'
if wonder then
 civ="CIVILIZATION_CHINA";leader="LEADER_QIN"
 GameInfo.UnitCommands.UNITCOMMAND_WONDER_PRODUCTION={Hash=63}
 GameInfo.Buildings[33].BuildingType='BUILDING_PYRAMIDS'
 GameInfo.Buildings[33].IsWonder=true
 GameInfo.Buildings[3]=GameInfo.Buildings[33]
 current=33;wonderIndex=3
 plot.GetWonderType=function()return wonderIndex end
 plot.IsWonderComplete=function()return complete==true end
 UnitManager.CanStartCommand=function(u,h,v,r)return u==builder and h==63 and v==false and r==true and allowed end
 UnitManager.RequestCommand=function(u,h,...)
  assert(u==builder and h==63 and select('#',...)==0)
  table.insert(submissions,h)
  if deferred then return end
  emit('command',0,196608,h)
  local n=builder.charges;builder.charges=n-1
  emit('charges',0,196608,n-1,n)
  if n==1 then units[196608]=nil;emit('removed',0,196608) end
  if finish then complete=true;progress=0;current=0 else progress=250 end
 end
end
""")
    return conn


@pytest.mark.parametrize("verb,label", [
    ("harvest_resource","RESOURCE_WHEAT"), ("plant_forest","FEATURE_FOREST"),
    ("repair_route","ROUTE_REPAIRED"), ("clear_contamination","CONTAMINATION_CLEARED"),
])
def test_field_actions_have_one_native_effect_even_after_lost_reply(verb, label):
    conn = field()
    conn.lua.execute("u.charges=1")
    state = GameState(conn)
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in action(state, verb)
    result = action(state, verb)
    assert label in result and result.outcome["status"] == "confirmed"
    assert ("charges:1->1" if verb=="repair_route" else "charges:1->0") in result
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("wonder,verb,item", [
    (True, "wonder_production", "BUILDING_PYRAMIDS"), (False, "district_production", "DISTRICT_CAMPUS")])
@pytest.mark.parametrize("finish", [False, True])
def test_builder_production_reads_site_and_progress_or_completion(wonder, verb, item, finish):
    conn = construction(wonder)
    if finish:
        conn.lua.execute("builder.charges=1;finish=true")
    result = action(GameState(conn), verb)
    assert item in result and "city:65539" in result
    assert ("completed" if finish else ("progress:100->250" if wonder else "progress:100->300")) in result
    assert ("charges:1->0" if finish else "charges:2->1") in result
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("verb", ["harvest_resource", "plant_forest", "wonder_production"])
def test_new_commands_use_existing_unit_action(verb):
    intent = parse_command(f"unit {verb.replace('_', '-')} 196608 --dry-run")
    assert intent.tool == "unit_action" and intent.arguments == {"unit_id": 196608, "action": verb}


@pytest.mark.parametrize("verb,setup", [
    ("harvest_resource", "visible=false"), ("harvest_resource", "plot.resource=-1"),
    ("harvest_resource", "u.allowed=nil"), ("harvest_resource", "u.moves=0"),
    ("harvest_resource", "u.charges=0"), ("plant_forest", "plot.feature=17"),
    ("plant_forest", "u.allowed=false"), ("plant_forest", "u.charges=0"),
    ("harvest_resource", "GameInfo.Units[1].UnitType='UNIT_MILITARY_ENGINEER'"),
    ("plant_forest", "GameInfo.Units[1].UnitType='UNIT_MILITARY_ENGINEER'"),
])
def test_no_permission_or_wrong_worker_cannot_do_builder_field_work(verb, setup):
    conn = field()
    conn.lua.execute(setup)
    unit = roster(conn, "u")
    assert verb.upper() not in unit.valid_improvements
    result = action(GameState(conn), verb)
    assert result.outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("verb,change", [
    ("harvest_resource", "plot.resource=5"), ("plant_forest", "plot.feature=18"),
    ("harvest_resource", "plot.resource=-1;turn=42"), ("plant_forest", "plot.feature=17;u.id=262144"),
    ("harvest_resource", "plot.resource=-1;u.charges=3"),
])
def test_target_and_remaining_charges_must_match_the_same_submission(verb, change):
    conn = field()
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, verb)
    conn.lua.execute("""
Events.UnitOperationStarted.Fire(0,u.id,submissions[1])
Events.UnitChargesChanged.Fire(0,u.id,2,3)
u.charges=2
""" + change)
    assert "OUTCOME_UNKNOWN" in action(state, verb)
    assert state.pending_action_summary and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("wonder,change", [
    (True, 'leader="LEADER_QIN_ALT"'), (False, 'civ="CIVILIZATION_CHINA"'),
    (True, "GameInfo.Units[1].UnitType='UNIT_MILITARY_ENGINEER'"),
    (True, "GameInfo.Buildings[33].IsWonder=false"),
    (True, "wonderIndex=4"), (True, "wonderIndex=-1"), (True, "current=22"),
    (True, "allowed=false"), (False, "allowed=nil"), (False, "complete=true"),
])
def test_production_needs_correct_trait_actor_site_and_native_permission(wonder, change):
    conn = construction(wonder)
    verb = "wonder_production" if wonder else "district_production"
    conn.lua.execute(change)
    assert verb.upper() not in roster(conn, "builder").valid_improvements
    result = action(GameState(conn), verb)
    assert result.outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0


def test_builder_cannot_use_engineer_flood_barrier_command():
    conn = EngineerConn(True)
    conn.lua.execute("GameInfo.Units[1].UnitType='UNIT_BUILDER'")
    assert action(GameState(conn), "building_production").outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", ["wonderIndex=4", "current=22", "cityID=65540", "turn=42",
                                    "progress=100", "builder.charges=2", "cost=1100"])
def test_wonder_progress_after_interruption_cannot_confirm_a_changed_site(change):
    conn = construction(True)
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, "wonder_production")
    assert state.pending_recovery_facts["action"]["next_command"] == "unit wonder-production 196608"
    conn.lua.execute("emit('command',0,196608,63);emit('charges',0,196608,1,2);builder.charges=1;progress=250;" + change)
    assert "OUTCOME_UNKNOWN" in action(state, "wonder_production")
    assert state.pending_action_summary and conn.lua.eval("#submissions") == 1


def test_last_builder_charge_requires_its_own_event_even_for_completed_wonder():
    conn = construction(True)
    conn.lua.execute("deferred=true;builder.charges=1")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in action(state, "wonder_production")
    conn.lua.execute("""
emit('command',0,196608,63);units[196608]=nil;emit('removed',0,196608)
complete=true;current=0;emit('charges',0,196608,8,9)
""")
    assert "OUTCOME_UNKNOWN" in action(state, "wonder_production")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("mode,names", [
    ("field", {"REPAIR_ROUTE", "CLEAR_CONTAMINATION", "HARVEST_RESOURCE", "PLANT_FOREST"}),
    ("wonder", {"WONDER_PRODUCTION"}), ("district", {"DISTRICT_PRODUCTION"}),
])
def test_builder_roster_and_tasks_agree_without_submitting(mode, names):
    conn = field() if mode=="field" else construction(mode=="wonder")
    unit = roster(conn, "u" if mode=="field" else "builder")
    text = narrate_units([unit])
    assert set(unit.valid_improvements) == names
    assert all(name.lower() in text for name in names)
    conn.lua.execute("""
GameInfo.Improvement_ValidResources=function()return function()end end
GameInfo.Improvement_ValidBuildUnits=function()return function()end end
GameInfo.Improvements=function()return function()end end
Players[0].GetCities=function()return {Members=function()return ipairs({})end}end
""")
    state = GameState(conn)
    report = asyncio.run(state.get_builder_tasks())
    assert {(t.improvement,t.nearest_builder_id,t.distance) for t in report.tasks} == {(n,196608,0) for n in names}
    assert all(name.lower() in narrate_builder_tasks(report) for name in names)
    conn.lua.execute("units[196608].ready=false")
    assert not asyncio.run(state.get_builder_tasks()).tasks
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("allowed,note", [
    ("true", "NATIVE_CURRENT_TILE_ELIGIBLE"),
    ("false", "NATIVE_CURRENT_TILE_DENIED"),
    ("nil", "NATIVE_ELIGIBILITY_UNCHECKED"),
])
def test_pillaged_improvement_reports_current_native_repair_permission(allowed, note):
    conn = advice_conn("1")
    conn.lua.execute("""
local u;for _,actor in Players[0]:GetUnits():Members() do u=actor end
u.GetX=function()return 3 end
GameInfo.Improvements[1].Hash=106
GameInfo.UnitOperations={UNITOPERATION_REPAIR={Hash=32}}
UnitOperationTypes={PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
UnitManager.CanStartOperation=function(actor,op,_,params,check)
 assert(actor==u and op==32 and params.x==3 and params.y==0 and params.imp==106 and check==true)
 return %s
end
Map.GetPlotDistance=function(ax,ay,bx,by)return math.abs(ax-bx) end
""" % allowed)
    report = asyncio.run(GameState(conn).get_builder_tasks())
    repair, = [t for t in report.tasks if t.improvement == "REPAIR"]
    assert repair.eligibility_note == note
    assert conn.lua.eval("native_requests") == 0


@pytest.mark.parametrize("verb,change", [
    ("harvest_resource","visible=false"), ("plant_forest","plot.feature=11"),
    ("repair_route","damaged=false"), ("clear_contamination","fallout=0"),
])
def test_in_place_work_must_recheck_the_site_after_native_permission(verb, change):
    conn = field()
    conn.lua.execute("""
local calls,allowed=0,UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(...)
 calls=calls+1
 if calls==2 then """ + change + """ end
 return allowed(...)
end
""")
    assert action(GameState(conn), verb).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0
