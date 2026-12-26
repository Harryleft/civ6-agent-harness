"""Australia Scenario prospectors, with the public queries and Lua 5.1 witnesses."""
import asyncio

import pytest

from civ_api import GameState, lua, observe_units_response, public_reports
from test_improvement_candidates_lua import builder_conn
from test_resource_hint_visibility import ResourceConn
from test_tile_actions import TileActionConn


@pytest.mark.parametrize("resource,improvement,kind", [
    ("RESOURCE_GOLD", "IMPROVEMENT_MINE", "LUXURY"),
    ("RESOURCE_STONE", "IMPROVEMENT_QUARRY", "BONUS"),
    ("RESOURCE_OIL", "IMPROVEMENT_OIL_WELL", "STRATEGIC"),
])
def test_resource_worker_uses_scenario_build_links(resource, improvement, kind):
    conn = ResourceConn()
    conn.lua.globals().res = resource
    conn.lua.globals().imp = improvement
    conn.lua.globals().kind = "RESOURCECLASS_" + kind
    conn.lua.execute("""
visible=true
Players[0].GetDiplomacy=function()return {} end
Map.GetGridSize=function()return 4,1 end
Map.GetPlotCount=function()return 1 end
Map.GetPlotByIndex=function()return plots[1] end
PlayersVisibility={[0]={IsVisible=function()return true end,IsRevealed=function()return true end}}
resource_read.GetResourceAmount=function()return 0 end
GameInfo.Units.UNIT_PROSPECTOR={UnitType="UNIT_PROSPECTOR",BuildCharges=3}
GameInfo.Resources=rows({{Index=7,ResourceType=res,Name=res,ResourceClassType=kind}})
GameInfo.Improvement_ValidResources=rows({{ResourceType=res,ImprovementType=imp}})
link={UnitType="UNIT_PROSPECTOR",ImprovementType=imp,ValidRepairOnly=false}
GameInfo.Improvement_ValidBuildUnits=rows({link})
""")

    def search():
        rows = asyncio.run(conn.execute_read(public_reports.build("map-search")))
        return public_reports.parse(rows, section="map-search")["data"]["locations"][0]

    assert search()["work_unit"] == "UNIT_PROSPECTOR"
    if resource == "RESOURCE_GOLD":
        assert asyncio.run(GameState(conn).get_empire_resources())[1][0].work_unit == "UNIT_PROSPECTOR"
    conn.lua.execute("link.ValidRepairOnly=true")
    assert search()["work_unit"] is None
    assert conn.lua.eval("native_requests") == 0


def test_missing_prospector_charges_are_not_exhaustion():
    conn = builder_conn("UNIT_PROSPECTOR")
    conn.lua.execute("unitInfo.BuildCharges=3; unit.GetBuildCharges=function() return nil end")
    report = observe_units_response(asyncio.run(conn.execute_write(lua.build_units_query())))
    assert not report.complete and not report.value

    conn.lua.execute("""
unit.GetBuildCharges=function() return 4 end
local mine={ImprovementType="IMPROVEMENT_MINE",Hash=102}
GameInfo.Improvements=function()
 local seen=false; return function() if not seen then seen=true;return mine end end
end
moves=0
""")
    state = GameState(conn)
    spent = asyncio.run(state.get_units())[0]
    assert spent.unit_type == "UNIT_PROSPECTOR" and spent.build_charges == 4
    assert not spent.valid_improvements
    conn.lua.execute("moves=2")
    assert asyncio.run(state.get_units())[0].valid_improvements == ["IMPROVEMENT_MINE"]
    assert not conn.operations


@pytest.mark.parametrize("target,charges", [
    ("IMPROVEMENT_MINE", 4), ("IMPROVEMENT_QUARRY", 3),
    ("IMPROVEMENT_OIL_WELL", 2), ("IMPROVEMENT_AIRSTRIP", 1),
])
def test_prospector_retry_confirms_one_build_including_last_charge(target, charges):
    conn = TileActionConn()
    conn.lua.globals().target = target
    conn.lua.globals().u.charges = charges
    conn.lua.execute("""
GameInfo.Units[1].UnitType="UNIT_PROSPECTOR"
local info={Index=6,Hash=106,ImprovementType=target}
GameInfo.Improvements=rows({info},{[target]=info,[6]=info})
buildCost.UnitType="UNIT_PROSPECTOR"
buildCost.ImprovementType=target
remove_unit=true
u.allowed=false
""")
    state = GameState(conn)
    assert "TILE_ACTION_REFUSED" in asyncio.run(state.improve_tile(196608, target))
    assert conn.lua.eval("#submissions") == 0
    conn.lua.execute("turn=turn+1; u.allowed=true")
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(196608, target))
    assert asyncio.run(state.improve_tile(196608, target)) == (
        f"IMPROVED|unit:196608|at:19,17|charges:{charges}->{charges-1}"
    )
    assert conn.lua.eval("#submissions") == 1
    assert conn.lua.eval("units[196608]==nil") == (charges == 1)
