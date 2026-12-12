"""Builder hints are complete observations, not action or priority guarantees."""
import asyncio

import pytest

from civ_api import GameState
from civ_api import narrate_builder_tasks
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
