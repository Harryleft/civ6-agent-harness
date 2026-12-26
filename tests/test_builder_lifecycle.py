"""Builder charge observations and action lifecycles use only offline Lua natives."""
import asyncio
import pytest
from civ_api import GameState, lua, narrate_builder_tasks, observe_units_response
from test_improvement_candidates_lua import builder_conn
from test_resource_hint_visibility import ResourceConn


UNKNOWN_CHARGES = ["nil", "error('charges unavailable')", "-1", "1.5", "0/0", "'3'", "false"]


@pytest.mark.parametrize("value", UNKNOWN_CHARGES)
def test_unreadable_builder_charges_do_not_become_an_observed_zero(value):
    conn = builder_conn()
    conn.lua.execute("unit.GetBuildCharges=function() return " + value + " end")
    rows = asyncio.run(conn.execute_write(lua.build_units_query()))
    report = observe_units_response(rows)
    assert not report.complete
    assert report.value == []


def advice_conn(value, *, healthy=False):
    conn = ResourceConn()
    conn.lua.globals().with_healthy = healthy
    conn.lua.execute("""
GameInfo.Units[99]={UnitType='UNIT_BUILDER'}
local builder={GetType=function()return 99 end,GetBuildCharges=function()return %s end,
 GetX=function()return 2 end,GetY=function()return 0 end,GetID=function()return 65537 end,
 GetMovesRemaining=function()return 2 end,IsReadyToMove=function()return true end}
local healthy=setmetatable({GetID=function()return 65538 end,
 GetBuildCharges=function()return 2 end},{__index=builder})
Players[0].GetUnits=function()return {Members=function()
 return ipairs(with_healthy and {builder,healthy} or {builder})end}end
""" % value)
    return conn


@pytest.mark.parametrize("value", UNKNOWN_CHARGES)
@pytest.mark.parametrize("healthy", [False, True])
def test_unknown_builder_charges_keep_advice_partial_and_preserve_healthy_units(value, healthy):
    conn = advice_conn(value, healthy=healthy)
    report = asyncio.run(GameState(conn).get_builder_tasks())
    assert not report.rows_complete
    assert [b.unit_id for b in report.builders] == ([65538] if healthy else [])
    assert any(t.improvement == "REPAIR" for t in report.tasks)
    text = narrate_builder_tasks(report)
    assert "incomplete" in text
    assert "No builders with charges available" not in text
    assert conn.lua.eval("native_requests") == 0


def test_known_zero_charges_are_distinct_from_unreadable_charges():
    conn = builder_conn()
    conn.lua.execute("unit.GetBuildCharges=function()return 0 end")
    assert asyncio.run(GameState(conn).get_units())[0].build_charges == 0
    report = asyncio.run(GameState(advice_conn("0")).get_builder_tasks())
    assert report.rows_complete and not report.builders


def test_unknown_builder_does_not_discard_healthy_roster_rows():
    conn = builder_conn()
    conn.lua.execute("""
unit.GetBuildCharges=function()return nil end
local healthy=setmetatable({GetID=function()return 1245193 end,
 GetBuildCharges=function()return 4 end},{__index=unit})
Players[0].GetUnits=function()return {Members=function()return ipairs({unit,healthy})end}end
""")
    rows = asyncio.run(conn.execute_write(lua.build_units_query()))
    report = observe_units_response(rows)
    assert not report.complete
    assert [(u.unit_id, u.build_charges) for u in report.value] == [(1245193, 4)]
