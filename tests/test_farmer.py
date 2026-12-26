"""Australia scenario farmers through the offline Lua 5.1 transport."""

import asyncio

import pytest

from civ_api import GameState, lua, observe_units_response
from test_builder_lifecycle import advice_conn
from test_improvement_candidates_lua import builder_conn
from test_tile_actions import TileActionConn, quick_confirmation


def farmer_advice(charges="5"):
    conn = advice_conn(charges)
    conn.lua.execute("""
GameInfo.Units[99].UnitType='UNIT_FARMER'
GameInfo.Units.UNIT_FARMER=GameInfo.Units[99]
GameInfo.Improvements=rows({
 {Index=1,Hash=10,ImprovementType='IMPROVEMENT_MINE',Domain='DOMAIN_LAND'},
 {Index=2,Hash=20,ImprovementType='IMPROVEMENT_FARM',Domain='DOMAIN_LAND'},
 {Index=3,Hash=30,ImprovementType='IMPROVEMENT_PLANTATION',Domain='DOMAIN_LAND',PrereqTech='TECH_IRRIGATION'},
 {Index=4,Hash=40,ImprovementType='IMPROVEMENT_LUMBER_MILL',Domain='DOMAIN_LAND',PrereqTech='TECH_INDUSTRIALIZATION'}})
GameInfo.Improvement_ValidBuildUnits=rows({
 {UnitType='UNIT_FARMER',ImprovementType='IMPROVEMENT_FARM'},
 {UnitType='UNIT_FARMER',ImprovementType='IMPROVEMENT_PLANTATION'},
 {UnitType='UNIT_FARMER',ImprovementType='IMPROVEMENT_LUMBER_MILL'},
 {UnitType='UNIT_PROSPECTOR',ImprovementType='IMPROVEMENT_MINE'}})
GameInfo.Improvement_ValidResources=rows({{ResourceType='RESOURCE_TEA',ImprovementType='IMPROVEMENT_PLANTATION'}})
GameInfo.Resources[7].ResourceType='RESOURCE_TEA'
GameInfo.Resources[7].ResourceClassType='RESOURCECLASS_LUXURY'
GameInfo.Technologies.TECH_IRRIGATION={Index=8}
Players[0].GetTechs=function()return {HasTech=function(_,i)return i~=8 end} end
UnitOperationTypes={BUILD_IMPROVEMENT=31,PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
UnitManager.CanStartOperation=function(u,op,_,p)
 return op==31 and u:GetID()==65537 and p.x==2 and p.y==0 and p.imp==allowed
end
""")
    return conn


def test_farmer_tasks_recheck_local_permission_and_remote_specialty():
    conn = farmer_advice()
    game = GameState(conn)
    for action, expected in [(20, ["IMPROVEMENT_FARM"]), (0, []), (40, ["IMPROVEMENT_LUMBER_MILL"])]:
        conn.lua.execute(f"turn=turn+1; allowed={action}")
        report = asyncio.run(game.get_builder_tasks())
        assert [(b.unit_id, b.charges) for b in report.builders] == [(65537, 5)]
        assert [(t.improvement, t.nearest_builder_id, t.eligibility_note) for t in report.tasks if t.x == 2] == [
            (imp, 65537, "NATIVE_CURRENT_TILE_ELIGIBLE") for imp in expected]
        assert all(t.nearest_builder_id == -1 for t in report.tasks if t.x != 2)
    conn.lua.execute("visible=true")
    tea = next(t for t in asyncio.run(game.get_builder_tasks()).tasks if t.x == 1)
    assert (tea.improvement, tea.nearest_builder_id, tea.eligibility_note) == (
        "IMPROVEMENT_PLANTATION", 65537, "PREREQUISITE_TECH_LOCKED")
    assert conn.lua.eval("native_requests") == 0


def test_farmer_resource_hint_uses_specialty_even_without_active_farmer():
    conn = farmer_advice("0")
    conn.lua.execute("""
visible=true
resource_read.GetResourceAmount=function()return 0 end
Map.GetGridSize=function()return 4,1 end
PlayersVisibility={[0]={IsVisible=function()return true end,IsRevealed=function()return true end}}
""")
    game = GameState(conn)
    assert not asyncio.run(game.get_builder_tasks()).builders
    owned = asyncio.run(game.get_empire_resources())[1]
    assert [(r.name, r.work_unit) for r in owned] == [("TEA", "UNIT_FARMER")]


@pytest.mark.parametrize("charges", ["nil", "error('unavailable')"])
def test_unreadable_farmer_charges_keep_both_observations_incomplete(charges):
    conn = builder_conn("UNIT_FARMER")
    conn.lua.execute(f"unit.GetBuildCharges=function() return {charges} end")
    units = observe_units_response(asyncio.run(conn.execute_write(lua.build_units_query())))
    assert not units.complete and not units.value
    report = asyncio.run(GameState(farmer_advice(charges)).get_builder_tasks())
    assert not report.rows_complete and not report.builders


@pytest.mark.parametrize("target", ["IMPROVEMENT_FARM", "IMPROVEMENT_PLANTATION", "IMPROVEMENT_LUMBER_MILL"])
def test_farmer_build_once_then_observe_consumption(target, quick_confirmation):
    conn = TileActionConn()
    conn.lua.globals().target = target
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_FARMER'
buildCost.UnitType='UNIT_FARMER'
buildCost.ImprovementType=target
local imp=GameInfo.Improvements[6]
imp.ImprovementType=target
GameInfo.Improvements=rows({imp},{[target]=imp,[6]=imp})
u.charges=1;u.allowed=false
""")
    game = GameState(conn)
    assert "TILE_ACTION_REFUSED" in asyncio.run(game.improve_tile(196608, target))
    assert conn.lua.eval("#submissions") == 0
    conn.lua.execute("u.allowed=true; deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.improve_tile(196608, target))
    conn.lua.execute("remove_unit=true; applyTile(31,submissions[1].params)")
    result = asyncio.run(game.improve_tile(196608, target))
    assert result.startswith("IMPROVED|") and "charges:1->0" in result
    assert conn.lua.eval("#submissions") == 1


def test_farmer_distant_forest_shows_industrialization_lock():
    conn = farmer_advice()
    conn.lua.execute("""
GameInfo.Technologies.TECH_INDUSTRIALIZATION={Index=9}
Players[0].GetTechs=function()return {HasTech=function(_,i)return i~=9 end} end
GameInfo.Features[42]={FeatureType='FEATURE_FOREST'}
plots[1].IsHills=function()return false end
plots[1].GetFeatureType=function()return 42 end
""")
    task = next(t for t in asyncio.run(GameState(conn).get_builder_tasks()).tasks if t.x == 1)
    assert (task.improvement, task.nearest_builder_id, task.eligibility_note) == (
        "IMPROVEMENT_LUMBER_MILL", 65537, "PREREQUISITE_TECH_LOCKED")


@pytest.mark.parametrize("charges, expected", [(0, []), (4, ["IMPROVEMENT_FARM"])])
def test_farmer_candidates_require_charge_and_specialty_even_if_native_allows_more(charges, expected):
    conn = builder_conn("UNIT_FARMER")
    conn.lua.globals().charges = charges
    conn.lua.execute("""
unit.GetBuildCharges=function()return charges end
GameInfo.Improvement_ValidBuildUnits=function()
 local links={{UnitType='UNIT_FARMER',ImprovementType='IMPROVEMENT_FARM',ConsumesCharge=true},
              {UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_ZIGGURAT',ConsumesCharge=true}}
 local i=0;return function()i=i+1;return links[i] end
end
""")
    assert asyncio.run(GameState(conn).get_units())[0].valid_improvements == expected
    assert not conn.operations
