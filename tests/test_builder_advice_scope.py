"""Builder hints are complete observations, not action or priority guarantees."""
import asyncio

import pytest

from civ_api import GameState
from civ_api import narrate_builder_tasks
from test_builder_lifecycle import advice_conn
from test_resource_hint_visibility import ResourceConn


def test_moves_do_not_prove_builder_ready_or_task_reachable():
    conn=ResourceConn()
    conn.lua.execute('''
GameInfo.Units[99]={UnitType='UNIT_BUILDER'}
local builder={GetType=function()return 99 end,GetBuildCharges=function()return 2 end,
 GetX=function()return 2 end,GetY=function()return 0 end,GetID=function()return 65537 end,
 GetMovesRemaining=function()return 2 end,IsReadyToMove=function()return false end}
Players[0].GetUnits=function()return {Members=function()return ipairs({builder})end}end
''')
    report=asyncio.run(GameState(conn).get_builder_tasks())
    assert report.builders[0].ready is False
    text=narrate_builder_tasks(report)
    assert 'idle builders' not in text and 'IDLE BUILDERS' not in text
    assert 'ready no' in text and 'hex distance' in text
    assert 'URGENT' not in text and 'HIGH:' not in text


def test_builder_uses_loaded_resource_rules_and_includes_water_plots():
    conn = ResourceConn()
    conn.lua.execute("""
visible=true
GameInfo.Resources[7].ResourceType='RESOURCE_COPPER'
GameInfo.Improvements=rows({
 {Index=1,ImprovementType='IMPROVEMENT_MINE',Domain='DOMAIN_LAND'},
 {Index=2,ImprovementType='IMPROVEMENT_FISHING_BOATS',Domain='DOMAIN_SEA'}})
GameInfo.Improvement_ValidResources=rows({
 {ResourceType='RESOURCE_COPPER',ImprovementType='IMPROVEMENT_MINE'},
 {ResourceType='RESOURCE_COPPER',ImprovementType='IMPROVEMENT_FISHING_BOATS'}})
GameInfo.Improvement_ValidBuildUnits=rows({
 {UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_MINE'},
 {UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_FISHING_BOATS'}})
plots[2].GetResourceType=function()return 7 end
plots[2].IsWater=function()return true end
plots[3].IsWater=function()return true end
""")
    tasks = asyncio.run(GameState(conn).get_builder_tasks()).tasks
    assert [(t.x, t.improvement) for t in tasks] == [
        (1, 'IMPROVEMENT_MINE'), (2, 'IMPROVEMENT_FISHING_BOATS'), (3, 'REPAIR')]


@pytest.mark.parametrize("water", [False, True])
def test_industry_replacement_tracks_the_builders_current_native_permission(water):
    conn = ResourceConn()
    conn.lua.execute("""
visible=true
GameInfo.Resources[7].ResourceType='RESOURCE_INCENSE'
GameInfo.Improvements=rows({
 {Index=1,Hash=10,ImprovementType='IMPROVEMENT_PLANTATION',Domain='DOMAIN_LAND'},
 {Index=2,Hash=20,ImprovementType='IMPROVEMENT_INDUSTRY',Domain='DOMAIN_LAND'}})
GameInfo.Improvement_ValidResources=rows({
 {ResourceType='RESOURCE_INCENSE',ImprovementType='IMPROVEMENT_INDUSTRY'}})
GameInfo.Improvement_ValidBuildUnits=rows({
 {UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_INDUSTRY'}})
plots[1].GetImprovementType=function() return 1 end
plots[1].IsImprovementPillaged=function() return false end
GameInfo.Units[99]={UnitType='UNIT_BUILDER'}
builder={GetType=function()return 99 end,GetBuildCharges=function()return 2 end,
 GetX=function()return bx end,GetY=function()return 0 end,GetID=function()return 65537 end,
 GetMovesRemaining=function()return 2 end,IsReadyToMove=function()return true end}
Players[0].GetUnits=function()return {Members=function()return ipairs({builder})end}end
UnitOperationTypes={BUILD_IMPROVEMENT=3,PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
UnitManager.CanStartOperation=function(u,op,_,p)
 assert(u==builder and op==3 and p.x==1 and p.y==0 and p.imp==20)
 return allowed
end
""")
    if water:
        conn.lua.execute("""
plots[1].IsWater=function()return true end
GameInfo.Resources[7].ResourceType='RESOURCE_WHALES'
GameInfo.Improvements[1].ImprovementType='IMPROVEMENT_FISHING_BOATS'
GameInfo.Improvement_ValidResources=rows({
 {ResourceType='RESOURCE_WHALES',ImprovementType='IMPROVEMENT_INDUSTRY'}})
""")
    for setup, expected in (("bx=1; allowed=true", True), ("allowed=false", False),
                            ("bx=2; allowed=true", False),
                            ("bx=1; builder.IsReadyToMove=function()return false end", False)):
        conn.lua.execute(setup)
        report = asyncio.run(GameState(conn).get_builder_tasks())
        eligible = [t for t in report.tasks if t.improvement == "IMPROVEMENT_INDUSTRY"]
        assert bool(eligible) == expected
        if eligible:
            assert eligible[0].eligibility_note == "NATIVE_CURRENT_TILE_ELIGIBLE"


def test_kampung_on_empty_coast_uses_current_builder_permission():
    conn = ResourceConn()
    conn.lua.execute("""
visible=true
GameInfo.Units[99]={UnitType='UNIT_BUILDER'}
GameInfo.Improvements=rows({{Index=2,Hash=20,ImprovementType='IMPROVEMENT_KAMPUNG',Domain='DOMAIN_SEA'}})
GameInfo.Improvement_ValidBuildUnits=rows({{UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_KAMPUNG'}})
plots[2].IsWater=function() return true end
local builder={GetType=function()return 99 end,GetBuildCharges=function()return 3 end,
 GetX=function()return 2 end,GetY=function()return 0 end,GetID=function()return 65537 end,
 GetMovesRemaining=function()return 1 end,IsReadyToMove=function()return true end}
Players[0].GetUnits=function()return {Members=function()return ipairs({builder})end}end
UnitOperationTypes={BUILD_IMPROVEMENT=3,PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
UnitManager.CanStartOperation=function(u,op,_,p)
 return u==builder and op==3 and p.x==2 and p.y==0 and p.imp==20
end
""")
    report = asyncio.run(GameState(conn).get_builder_tasks())
    assert [(t.x, t.y, t.nearest_builder_id) for t in report.tasks if t.improvement == "IMPROVEMENT_KAMPUNG"] == [(2, 0, 65537)]


def test_ley_line_without_improvement_rules_is_not_a_builder_job():
    conn = ResourceConn()
    conn.lua.execute("""
visible=true
GameInfo.Resources[7].ResourceType='RESOURCE_LEY_LINE'
GameInfo.Resources[7].ResourceClassType='RESOURCECLASS_LEY_LINE'
""")
    report = asyncio.run(GameState(conn).get_builder_tasks())
    assert not any((t.x, t.y) == (1, 0) for t in report.tasks)
    assert any(t.improvement == 'REPAIR' for t in report.tasks)


@pytest.mark.parametrize("outcome", ["true", "false", "nil"])
@pytest.mark.parametrize("site", [1, 2])
def test_static_advice_does_not_override_native_current_tile_denial(site, outcome):
    conn = ResourceConn()
    conn.lua.globals().site = site
    conn.lua.execute("""
visible=true
GameInfo.Improvements[2].Hash=20
GameInfo.Units[99]={UnitType='UNIT_BUILDER'}
local builder={GetType=function()return 99 end,GetBuildCharges=function()return 2 end,
 GetX=function()return site end,GetY=function()return 0 end,GetID=function()return 65537 end,
 GetMovesRemaining=function()return 2 end,IsReadyToMove=function()return true end}
Players[0].GetUnits=function()return {Members=function()return ipairs({builder})end}end
UnitOperationTypes={BUILD_IMPROVEMENT=3,PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
UnitManager.CanStartOperation=function(u,op,_,p)
 assert(u==builder and op==3 and p.x==site and p.y==0 and p.imp==20)
 return %s
end
""" % outcome)
    tasks = asyncio.run(GameState(conn).get_builder_tasks()).tasks
    current = [t for t in tasks if t.x == site]
    assert len(current) == int(outcome != "false")
    if current:
        expected = "NATIVE_CURRENT_TILE_ELIGIBLE" if outcome == "true" else "NATIVE_ELIGIBILITY_UNCHECKED"
        assert current[0].eligibility_note == expected
        if site == 1:
            assert current[0].resource_class == "strategic"
    assert any(t.x == 3 - site for t in tasks)


@pytest.mark.parametrize("plot_seen,unit_seen,war,blocked", [
    (True, True, True, True), (False, True, True, False),
    (True, False, True, False), (True, True, False, False),
])
def test_repair_advice_respects_visible_occupants(plot_seen, unit_seen, war, blocked):
    from civ_api import narrate_cities
    conn = ResourceConn()
    g = conn.lua.globals()
    g.plot_seen, g.unit_seen, g.war = plot_seen, unit_seen, war
    conn.lua.execute("""
PlayersVisibility={[0]={IsVisible=function()return plot_seen end,IsUnitVisible=function()return unit_seen end}}
Players[0].GetDiplomacy=function()return {IsAtWarWith=function()return war end}end
Map.GetUnitsAt=function(x,y)
 if x~=3 then return end
 return {Units=function()
  local nextUnit={GetOwner=function()return 2 end}
  return function()local result=nextUnit;nextUnit=nil;return result end
 end}
end
""")
    city, tasks = conn.advice()
    report = narrate_cities([city])
    assert ("visible hostile occupant" in report) == blocked
    assert "MINE (3,0)" in report
    repair = next(t for t in tasks if t.improvement == "REPAIR")
    assert (repair.eligibility_note == "VISIBLE_HOSTILE_OCCUPANT") == blocked
    if blocked:
        assert "send builder" not in report and repair.nearest_builder_id == -1


@pytest.mark.parametrize("improvement", ["IMPROVEMENT_SKI_RESORT", "IMPROVEMENT_MOUNTAIN_ROAD"])
def test_adjacent_improvements_name_the_visible_target_and_stationary_builder(improvement):
    conn = advice_conn("1")
    conn.lua.globals().imp = improvement
    conn.lua.execute("""
GameInfo.Improvements=rows({{Index=9,Hash=91,ImprovementType=imp}})
GameInfo.Improvements_XP2={[imp]={BuildOnAdjacentPlot=true}}
GameInfo.Improvement_ValidBuildUnits=rows({{UnitType='UNIT_BUILDER',ImprovementType=imp}})
GameInfo.UnitOperations={UNITOPERATION_BUILD_IMPROVEMENT_ADJACENT={Hash=36}}
UnitOperationTypes={BUILD_IMPROVEMENT=3,PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
plots[1].IsMountain=function()return true end
plots[1].IsImprovementPillaged=function()return false end
Map.GetAdjacentPlot=function(x,y,d) if x==2 and y==0 and d==0 then return plots[1] end end
PlayersVisibility={[0]={IsVisible=function(_,x,y)return seen and x==1 and y==0 end}}
checks=0
UnitManager.CanStartOperation=function(u,op,_,p,check)
 if op==36 then checks=checks+1 end
 return u:GetX()==2 and op==36 and p.x==1 and p.y==0 and p.imp==91 and check==nil and allowed
end
""")
    game = GameState(conn)
    for setup, expected in [("seen=false;allowed=true", False), ("seen=true;allowed=false", False),
                            ("allowed=true", True), ("allowed=nil", False)]:
        conn.lua.execute(setup)
        report = asyncio.run(game.get_builder_tasks())
        eligible = [t for t in report.tasks if t.improvement == improvement]
        assert [(t.x, t.y, t.distance, t.nearest_builder_id) for t in eligible] == (
            [(1, 0, 1, 65537)] if expected else [])
        if expected:
            assert f"unit improve 65537 {improvement} --x 1 --y 0" in narrate_builder_tasks(report)
        if not conn.lua.globals().seen:
            assert conn.lua.globals().checks == 0
    assert conn.lua.globals().native_requests == 0


def test_ready_builder_can_replace_a_healthy_nonresource_improvement_but_must_repair_damage():
    conn = advice_conn("1")
    conn.lua.execute("""
plots[2].GetImprovementType=function()return 1 end
plots[2].IsImprovementPillaged=function()return damaged end
GameInfo.Improvements=rows({{Index=1,Hash=10,ImprovementType='IMPROVEMENT_MINE'},
 {Index=2,Hash=20,ImprovementType='IMPROVEMENT_WIND_FARM',Buildable=false}})
GameInfo.Improvement_ValidResources=rows({})
GameInfo.Improvement_ValidBuildUnits=rows({{UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_WIND_FARM'}})
UnitOperationTypes={BUILD_IMPROVEMENT=3,PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
UnitManager.CanStartOperation=function(u,op,_,p,check)
 return op==3 and p.x==2 and p.y==0 and p.imp==20 and check==true
end
""")
    game = GameState(conn)
    conn.lua.execute("damaged=false")
    report = asyncio.run(game.get_builder_tasks())
    assert [(t.improvement, t.resource_class) for t in report.tasks if t.x == 2] == [
        ("IMPROVEMENT_WIND_FARM", "replacement")]
    assert "replace" in narrate_builder_tasks(report)
    conn.lua.execute("damaged=true")
    assert [t.improvement for t in asyncio.run(game.get_builder_tasks()).tasks if t.x == 2] == ["REPAIR"]


def test_unknown_permission_for_another_improvement_cannot_revive_a_denied_resource_job():
    conn = advice_conn("1")
    conn.lua.execute("""
visible=true
plots[2].GetResourceType=function()return 7 end
GameInfo.Improvements[2].Hash=20
GameInfo.Improvement_ValidBuildUnits=rows({
 {UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_OIL_WELL'},
 {UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_MINE'}})
UnitOperationTypes={BUILD_IMPROVEMENT=3,PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
UnitManager.CanStartOperation=function(u,op,_,p)
 if p.imp==20 then return false end
end
""")
    report = asyncio.run(GameState(conn).get_builder_tasks())
    assert [(t.x, t.improvement) for t in report.tasks if t.resource == "OIL"] == [(1, "IMPROVEMENT_OIL_WELL")]


def test_remote_road_damage_survives_other_tile_jobs_and_local_permission_is_respected():
    conn = advice_conn("1")
    conn.lua.execute("""
for _,plot in ipairs(plots) do
 plot.GetRouteType=function()return 3 end
 plot.IsRoutePillaged=function()return plot:GetX()~=1 end
end
GameInfo.UnitOperations={UNITOPERATION_REPAIR_ROUTE={Hash=35}}
OperationResultsTypes={NO_TARGETS=99}
UnitManager.CanStartOperation=function(u,op,_,p,mode)
 return op==35 and p==false and mode==99 and allowed
end
""")
    game = GameState(conn)
    for permission in (True, False):
        conn.lua.globals().allowed = permission
        report = asyncio.run(game.get_builder_tasks())
        repairs = [t for t in report.tasks if t.improvement == "REPAIR_ROUTE"]
        assert sorted(t.x for t in repairs) == ([2, 3] if permission else [3])
        assert next(t.eligibility_note for t in repairs if t.x == 3) == "NATIVE_ELIGIBILITY_UNCHECKED"
        assert "build REPAIR_ROUTE" not in narrate_builder_tasks(report)
        assert any(t.x == 3 and t.improvement == "REPAIR" for t in report.tasks)


@pytest.mark.parametrize("feature,improvement,hills", [
    ("FEATURE_FOREST", "IMPROVEMENT_LUMBER_MILL", True),
    ("FEATURE_JUNGLE", "IMPROVEMENT_LUMBER_MILL", False),
    ("FEATURE_GEOTHERMAL_FISSURE", "IMPROVEMENT_GEOTHERMAL_PLANT", True),
    ("FEATURE_FLOODPLAINS", "IMPROVEMENT_FARM", False),
    ("FEATURE_FLOODPLAINS_GRASSLAND", "IMPROVEMENT_FARM", False),
    ("FEATURE_FLOODPLAINS_PLAINS", "IMPROVEMENT_FARM", False),
])
def test_remote_feature_advice_reads_loaded_links_and_feature_unlocks(feature, improvement, hills):
    conn = advice_conn("2")
    g = conn.lua.globals()
    g.feature, g.imp, g.hills = feature, improvement, hills
    conn.lua.execute("""
GameInfo.Features[4]={FeatureType=feature}
plots[1].GetFeatureType=function()return 4 end
plots[1].IsHills=function()return hills end
GameInfo.Improvements=rows({{Index=1,Hash=10,ImprovementType=imp,Domain='DOMAIN_LAND'}})
GameInfo.Improvement_ValidBuildUnits=rows({{UnitType='UNIT_BUILDER',ImprovementType=imp}})
GameInfo.Improvement_ValidFeatures=rows({{ImprovementType=imp,FeatureType=feature,
 PrereqCivic=feature=='FEATURE_JUNGLE' and 'CIVIC_MERCANTILISM' or nil}})
GameInfo.Civics={CIVIC_MERCANTILISM={Index=5}}
Players[0].GetCulture=function()return {HasCivic=function(_,id)return id~=5 or unlocked end} end
""")
    game = GameState(conn)
    for g.unlocked in (False, True):
        report = asyncio.run(game.get_builder_tasks())
        expected = ("PREREQUISITE_CIVIC_LOCKED" if feature == "FEATURE_JUNGLE" and not g.unlocked
                    else "NATIVE_ELIGIBILITY_UNCHECKED")
        assert [(t.improvement, t.eligibility_note) for t in report.tasks if t.x == 1] == [(improvement, expected)]
    conn.lua.execute("GameInfo.Improvement_ValidFeatures=rows({})")
    assert not any(t.x == 1 for t in asyncio.run(game.get_builder_tasks()).tasks)
    assert g.native_requests == 0


def test_unmapped_resource_never_prints_a_fictitious_build_order():
    conn = ResourceConn()
    conn.lua.execute("visible=true; GameInfo.Improvement_ValidResources=rows({})")
    report = asyncio.run(GameState(conn).get_builder_tasks())
    text = narrate_builder_tasks(report)
    assert "OIL — improvement unknown" in text
    assert "build UNKNOWN" not in text
