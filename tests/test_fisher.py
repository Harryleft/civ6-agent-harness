"""Australia scenario fishing jobs and charge use through the offline Lua boundary."""

import asyncio

import pytest

from civ_api import GameState, lua, observe_units_response
from test_improvement_candidates_lua import builder_conn
from test_resource_hint_visibility import ResourceConn
from test_tile_actions import TileActionConn


BOATS = "IMPROVEMENT_FISHING_BOATS"


def fishing_coast():
    conn = ResourceConn()
    conn.lua.execute("""
visible=true
PlayersVisibility={[0]={IsVisible=function() return true end,IsRevealed=function() return true end}}
Map.GetGridSize=function() return 4,1 end
GameInfo.Resources=rows({{Index=7,ResourceType='RESOURCE_FISH',ResourceClassType='RESOURCECLASS_BONUS'}})
plots[1].IsWater=function() return true end
GameInfo.Improvements=rows({GameInfo.Improvements[1],
 {Index=2,Hash=20,ImprovementType='IMPROVEMENT_FISHING_BOATS',Domain='DOMAIN_SEA'}})
GameInfo.Improvement_ValidResources=rows({
 {ResourceType='RESOURCE_FISH',ImprovementType='IMPROVEMENT_FISHING_BOATS'}})
GameInfo.Improvement_ValidBuildUnits=rows({
 {UnitType='UNIT_FISHER',ImprovementType='IMPROVEMENT_FISHING_BOATS'}})
GameInfo.Units[99]={UnitType='UNIT_FISHER'}
GameInfo.Units.UNIT_FISHER=GameInfo.Units[99]
fisher={GetType=function()return 99 end,GetBuildCharges=function()return 2 end,
 GetX=function()return x end,GetY=function()return 0 end,GetID=function()return 65537 end,
 GetMovesRemaining=function()return 1 end,IsReadyToMove=function()return true end}
Players[0].GetUnits=function()return {Members=function()return ipairs({fisher})end}end
UnitOperationTypes={BUILD_IMPROVEMENT=3,PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='imp'}
x=2
UnitManager.CanStartOperation=function(u,op,_,p)
 return allowed and u==fisher and op==3 and p.x==1 and p.y==0 and p.imp==20
end
""")
    return conn


def test_fishing_resource_actor_follows_loaded_rules():
    conn = fishing_coast()
    game = GameState(conn)
    assert asyncio.run(game.get_empire_resources())[1][0].work_unit == "UNIT_FISHER"
    conn.lua.execute("GameInfo.Improvement_ValidBuildUnits=rows({"
                     "{UnitType='UNIT_BUILDER',ImprovementType='IMPROVEMENT_FISHING_BOATS'}})")
    assert asyncio.run(game.get_empire_resources())[1][0].work_unit == "UNIT_BUILDER"


def test_fisher_gets_boats_only_and_native_denial_overrides_resource_hint():
    conn = fishing_coast()
    game = GameState(conn)
    for setup, note in (("x=2", "NATIVE_ELIGIBILITY_UNCHECKED"),
                        ("x=1;allowed=true", "NATIVE_CURRENT_TILE_ELIGIBLE"),
                        ("allowed=false", None)):
        conn.lua.execute(setup)
        report = asyncio.run(game.get_builder_tasks())
        assert [b.unit_id for b in report.builders] == [65537]
        assert [(t.x, t.improvement, t.eligibility_note) for t in report.tasks
                if t.nearest_builder_id == 65537] == ([(1, BOATS, note)] if note else [])
        if note is None:
            assert not any(t.x == 1 for t in report.tasks)
    assert conn.lua.eval("native_requests") == 0


def test_fisher_roster_rechecks_moves_and_does_not_treat_unknown_charges_as_spent():
    conn = builder_conn("UNIT_FISHER")
    conn.lua.execute("""
GameInfo.Improvements=function()
 local boat={ImprovementType='IMPROVEMENT_FISHING_BOATS',Hash=101}
 return function()local row=boat;boat=nil;return row end
end
moves=0
""")
    game = GameState(conn)
    assert not asyncio.run(game.get_units())[0].valid_improvements
    conn.lua.execute("moves=1")
    fisher = asyncio.run(game.get_units())[0]
    assert (fisher.unit_type, fisher.unit_id, fisher.valid_improvements) == ("UNIT_FISHER", 1245192, [BOATS])
    conn.lua.execute("unit.GetBuildCharges=function()return nil end")
    report = observe_units_response(asyncio.run(conn.execute_write(lua.build_units_query())))
    assert not report.complete and not report.value


@pytest.mark.usefixtures("fast_action_confirmation")
def test_fisher_refusal_then_construction_and_last_charge_after_lost_reply():
    conn = TileActionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_FISHER'
local boats={Index=6,Hash=106,ImprovementType='IMPROVEMENT_FISHING_BOATS',Domain='DOMAIN_SEA'}
GameInfo.Improvements=rows({boats},{IMPROVEMENT_FISHING_BOATS=boats,[6]=boats})
buildCost.UnitType='UNIT_FISHER'
buildCost.ImprovementType=boats.ImprovementType
u.charges=2;u.allowed=false
""")
    game = GameState(conn)

    def build():
        return asyncio.run(game.improve_tile(196608, BOATS))

    assert "TILE_ACTION_REFUSED" in build()
    assert conn.lua.eval("#submissions==0 and u.charges==2")
    conn.lua.execute("u.allowed=true")
    assert build().endswith("charges:2->1")
    assert build().startswith("ALREADY_IMPROVED|")
    conn.lua.execute("""
turn=turn+1;remove_unit=true
plot=setmetatable({x=20,index=78,improvement=-1},{__index=plot})
u.GetX=function()return 20 end
Map.GetPlot=function(x,y) if x==20 and y==17 then return plot end end
UnitManager.CanStartOperation=function(_,op,_,p)return op==31 and p.x==20 and p.y==17 end
""")
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in build()
    assert build().endswith("at:20,17|charges:1->0")
    assert conn.lua.eval("#submissions==2 and plot.improvement==6 and units[196608]==nil")
