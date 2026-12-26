"""Nubia scenario builders through GameState and offline Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, lua, observe_units_response
from test_tile_actions import TileActionConn


def priestess(civilization, improvement):
    conn = TileActionConn()
    conn.lua.globals().civ = civilization
    conn.lua.globals().unique = improvement
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return civ end
GameInfo.Units[1]={UnitType="UNIT_HIGH_PRIESTESS",BuildCharges=1,Domain="DOMAIN_LAND"}
u.charges=1
remove_unit=true
Locale={Lookup=function(s) return s end}
u.GetName=function() return "High Priestess" end
u.GetGreatPerson=function() return nil end
u.GetMaxMoves=function() return 4 end
u.GetMaxDamage=function() return 100 end
u.GetDamage=function() return 0 end
local own={Index=6,Hash=106,ImprovementType=unique}
local other={Index=7,Hash=107,ImprovementType=unique=="IMPROVEMENT_SPHINX"
 and "IMPROVEMENT_PYRAMID" or "IMPROVEMENT_SPHINX"}
GameInfo.Improvements=rows({own,other},{[unique]=own,[other.ImprovementType]=other})
buildCost.UnitType="UNIT_HIGH_PRIESTESS"
buildCost.ImprovementType=unique
GameInfo.Improvement_ValidBuildUnits=rows({buildCost,
 {UnitType=buildCost.UnitType,ImprovementType=other.ImprovementType,ConsumesCharge=true,ValidRepairOnly=false}})
UnitOperationTypes.BUILD_IMPROVEMENT=31
UnitManager.CanStartOperation=function(unit,op,_,params)
 return op==31 and params.improvement==own.Hash and masonry==true and unit.moves>0 and (unit.charges or 0)>0
end
""")
    return conn


def test_priestess_unknown_build_charge_is_not_exhaustion():
    conn = priestess("CIVILIZATION_NUBIA", "IMPROVEMENT_PYRAMID")
    conn.lua.execute("masonry=true; u.charges=nil")
    rows = asyncio.run(conn.execute_write(lua.build_units_query()))
    report = observe_units_response(rows)
    assert not report.complete and not report.value
    conn.lua.execute("u.charges=0")
    assert asyncio.run(GameState(conn).get_units())[0].build_charges == 0


@pytest.mark.parametrize("civ,unique,foreign", [
    ("CIVILIZATION_EGYPT", "IMPROVEMENT_SPHINX", "IMPROVEMENT_PYRAMID"),
    ("CIVILIZATION_NUBIA", "IMPROVEMENT_PYRAMID", "IMPROVEMENT_SPHINX"),
])
def test_priestess_unlock_then_build_once_despite_lost_reply(civ, unique, foreign):
    conn = priestess(civ, unique)
    state = GameState(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.unit_type == "UNIT_HIGH_PRIESTESS" and unit.build_charges == 1
    assert unit.valid_improvements == []
    assert "TILE_ACTION_REFUSED" in asyncio.run(state.improve_tile(unit.unit_id, unique))
    conn.lua.execute("masonry=true; u.moves=0")
    assert asyncio.run(state.get_units())[0].valid_improvements == []
    conn.lua.execute("turn=turn+1; u.moves=4")
    assert asyncio.run(state.get_units())[0].valid_improvements == [unique]
    assert "TILE_ACTION_REFUSED" in asyncio.run(state.improve_tile(unit.unit_id, foreign))
    assert conn.lua.eval("#submissions") == 0
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(unit.unit_id, unique))
    assert asyncio.run(state.improve_tile(unit.unit_id, unique)) == "IMPROVED|unit:196608|at:19,17|charges:1->0"
    assert "UNIT_ID_CHANGED" in asyncio.run(state.improve_tile(unit.unit_id, unique))
    assert conn.lua.eval("#submissions==1 and plot.improvement==GameInfo.Improvements[unique].Index")
    assert asyncio.run(state.get_units()) == []
