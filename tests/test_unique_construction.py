"""Unique combat units can spend their last build charge and remain available."""
import asyncio

import pytest

from civ_api import GameState, lua, observe_units_response
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_tile_actions import TileActionConn


FORT = "IMPROVEMENT_ROMAN_FORT"


def test_legion_unknown_builds_are_distinct_from_spent_builds_and_melee():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_ROMAN_LEGION'
unitInfo.RangedCombat=0
unitInfo.BuildCharges=1
unit.GetBuildCharges=function() return builds end
UnitOperationTypes.BUILD_IMPROVEMENT='build'
UnitOperationTypes.PARAM_IMPROVEMENT_TYPE='improvement'
GameInfo.Improvements=function()
 local fort={ImprovementType='IMPROVEMENT_ROMAN_FORT',Hash=106}
 return function() local row=fort;fort=nil;return row end
end
local canStart=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(u,op,unused,p)
 if op=='build' then return builds==1 and p.improvement==106 end
 return canStart(u,op,unused,p)
end
""")
    state = state_for(conn)
    rows = asyncio.run(conn.execute_write(lua.build_units_query()))
    report = observe_units_response(rows)
    assert not report.complete and not report.value
    conn.lua.execute("builds=1")
    legion, = asyncio.run(state.get_units())
    assert legion.valid_improvements == [FORT] and legion.targets
    conn.lua.execute("builds=0")
    spent, = asyncio.run(state.get_units())
    assert spent.unit_id == legion.unit_id and spent.build_charges == 0
    assert spent.valid_improvements == [] and spent.targets == legion.targets
    result = asyncio.run(state.attack_unit(spent.unit_id, 19, 16))
    assert "damage dealt:5" in result
    assert len(conn.operations) == 1


@pytest.fixture(params=[
    ("UNIT_ROMAN_LEGION", FORT, -1),
    ("UNIT_MAORI_TOA", "IMPROVEMENT_MAORI_PA", -1),
    ("UNIT_PORTUGUESE_NAU", "IMPROVEMENT_FEITORIA", 3),
])
def specialist(request, fast_action_confirmation):
    unit, improvement, owner = request.param
    conn = TileActionConn()
    native = conn.lua.globals()
    native.actor_type, native.special, native.site_owner = unit, improvement, owner
    conn.lua.execute("""
GameInfo.Units[1]={UnitType=actor_type,Combat=50,BuildCharges=1}
local project={Index=6,Hash=106,ImprovementType=special}
GameInfo.Improvements=rows({project},{[special]=project,[6]=project})
buildCost.UnitType=actor_type
buildCost.ImprovementType=special
plot.owner=site_owner
u.charges=1
""")
    return conn, GameState(conn), improvement


def test_last_charge_outside_territory_confirms_once_and_keeps_unit(specialist):
    conn, state, improvement = specialist
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(196608, improvement))
    conn.lua.execute("applyTile(submissions[1].op,submissions[1].params)")
    result = asyncio.run(state.improve_tile(196608, improvement))
    assert result == "IMPROVED|unit:196608|at:19,17|charges:1->0"
    assert conn.lua.eval("units[196608]==u and plot.improvement==6")
    conn.lua.execute("turn=turn+1")
    assert asyncio.run(state.improve_tile(196608, improvement)).startswith("ALREADY_IMPROVED|")
    conn.lua.execute("plot.improvement=-1")
    assert "TILE_ACTION_REFUSED" in asyncio.run(state.improve_tile(196608, improvement))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "u.charges=0", "u.GetType=function()return 2 end", "u.GetY=function()return 18 end",
    "plot.owner=2", "plot.index=79", "plot.improvement=5", "plot.pillaged=true", "turn=turn+1",
    "busy=true", "u.allowed=false",
])
def test_build_rechecks_permission_source_and_plot_after_observers(specialist, change):
    conn, state, improvement = specialist
    conn.lua.execute("""
local add=Events.UnitOperationStarted.Add
Events.UnitOperationStarted.Add=function(f)
 add(f)
 """ + change + """
end
""")
    result = asyncio.run(state.improve_tile(196608, improvement))
    assert result.outcome["status"] == "not_submitted", result
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "u.GetType=function()return 2 end",
    "units[196608]=nil;Events.UnitRemovedFromMap.Fire(0,196608)",
])
def test_spent_build_is_not_proof_of_original_combat_unit_survival(specialist, change):
    conn, state, improvement = specialist
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(196608, improvement))
    conn.lua.execute("applyTile(submissions[1].op,submissions[1].params);" + change)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(196608, improvement))
    assert conn.lua.eval("#submissions") == 1


def test_false_native_return_stays_pending_even_if_plot_changes(specialist):
    conn, state, improvement = specialist
    conn.lua.execute("""
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...) send(...);return false end
""")
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(196608, improvement))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("unreadable", ["nil", "false", "error('unavailable')"])
def test_unknown_nau_charges_do_not_hide_a_spent_ship_or_create_another_one(unreadable):
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_PORTUGUESE_NAU'; unitInfo.Domain='DOMAIN_SEA'
unitInfo.RangedCombat=0; unitInfo.BuildCharges=2
unit.GetBuildCharges=function() return %s end
local spent=setmetatable({GetID=function() return 1245193 end,
 GetBuildCharges=function() return 0 end},{__index=unit})
Players[0].GetUnits=function() return {Members=function() return ipairs({unit,spent}) end} end
""" % unreadable)
    rows = asyncio.run(conn.execute_write(lua.build_units_query()))
    report = observe_units_response(rows)
    assert not report.complete
    assert [(u.unit_id, u.build_charges) for u in report.value] == [(1245193, 0)]
    assert report.value[0].targets
    assert conn.operations == []
