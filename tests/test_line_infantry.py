"""Line Infantry through the public API using native Lua 5.1 doubles."""
import asyncio

import pytest

from civ_api import GameState
from test_unit_formations import FormationConn


@pytest.mark.parametrize("action", ["corps", "army"])
def test_cross_era_candidate_is_unknown_until_fresh_same_type_pair(action):
    conn = FormationConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_LINE_INFANTRY'},[2]={UnitType='UNIT_INFANTRY'}}
-- Native target list still contains the full ID of a unit upgraded in place.
units[196609].kind=2
""")
    if action == "army":
        conn.lua.execute("units[196608].military=MilitaryFormationTypes.CORPS_FORMATION")
    state = GameState(conn)
    report = asyncio.run(state.get_unit_formations(196608))
    assert report["data"]["actions"][action] == {"allowed": None, "targets": None}
    assert report["status"] == "partial" and action in report["unknown_fields"]
    assert "DIFFERENT_UNIT_TYPES" in asyncio.run(state.change_unit_formation(196608, action, 196609))
    assert conn.lua.eval("#submissions") == 0

    # The second in-place upgrade restores a same-type pair on the next turn.
    conn.lua.execute("turn=turn+1;units[196608].kind=2;keepTarget=true")
    option = asyncio.run(state.get_unit_formations(196608))["data"]["actions"][action]
    assert option["allowed"] and [t["id"] for t in option["targets"]] == [196609]
    assert asyncio.run(state.change_unit_formation(196608, action, 196609)) == (
        f"FORMATION_CONFIRMED|{action}|unit:196609"
    )
    assert conn.lua.eval("units[196608] == nil and #submissions == 1")


def test_line_infantry_can_still_escort_another_type():
    conn = FormationConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_LINE_INFANTRY'},[2]={UnitType='UNIT_BUILDER'}}
units[196609].kind=2
UnitManager.GetCommandTargets=function()return {units={}} end
""")
    state = GameState(conn)
    option = asyncio.run(state.get_unit_formations(196608))["data"]["actions"]["link"]
    assert option["allowed"] and [t["id"] for t in option["targets"]] == [196609]
    assert asyncio.run(state.change_unit_formation(196608, "link", 196609)).startswith("FORMATION_CONFIRMED|link|")
    data = asyncio.run(state.get_unit_formations(196608))["data"]
    assert data["escort_unit_count"] == 2 and data["military_formation"] == 0
