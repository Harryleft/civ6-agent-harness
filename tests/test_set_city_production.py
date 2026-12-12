"""Tests for set_city_production silent-failure detection.

The game's CityManager.RequestOperation is fire-and-forget; even when
CanStartOperation returned true, it can silently no-op if the queue is
in a degenerate state. The OK-path verification catches this.
"""

import asyncio

import pytest

from civ_api import GameState
from action_scope_support import scope_rows, with_action_identity


def test_nonempty_queue_without_current_item_reports_native_state_without_diagnosing_corruption():
    from civ_api import narrate_cities
    from test_resource_hint_visibility import ResourceConn

    conn = ResourceConn()
    conn.lua.execute("""
city.GetBuildQueue=function() return {
 GetSize=function() return 1 end, GetCurrentProductionTypeHash=function() return 0 end,
 GetTurnsLeft=function() return -1 end} end
""")
    cities, _ = asyncio.run(GameState(conn).get_cities())
    assert cities[0].currently_building == "QUEUE_CURRENT_ITEM_UNKNOWN"
    assert cities[0].production_turns_left == -1
    for compact in (True, False):
        report = narrate_cities(cities, compact=compact)
        assert "nonempty queue" in report and "current item hash is zero" in report
        assert "CORRUPTED" not in report and "INVALID QUEUE" not in report


class _StubConnection:
    """Stubs execute_write and execute_read with queued responses."""

    def __init__(self, write_lines, read_lines):
        self._write = list(write_lines)
        self._read = list(read_lines)
        self.submissions = 0

    async def execute_write(self, lua):
        if 'print("ACTION_SCOPE|' in lua:
            return scope_rows()
        self.submissions += 1
        return self._write.pop(0)

    async def execute_read(self, lua):
        if not self._read:
            raise ConnectionError("confirmation unavailable")
        return with_action_identity(lua, self._read.pop(0))


def _gs(write_lines, read_lines) -> GameState:
    return GameState(_StubConnection(write_lines, read_lines))


class TestSetCityProductionVerification:
    def test_ok_path_verified(self):
        """CanStartOperation=true, verify confirms → return original OK."""
        gs = _gs(
            write_lines=[["OK:PRODUCING|BUILDING_MONUMENT|6 turns"]],
            read_lines=[["CONFIRMED|6 turns"]],
        )
        result = asyncio.run(
            gs.set_city_production(65536, "BUILDING", "BUILDING_MONUMENT")
        )
        assert result == "PRODUCING|BUILDING_MONUMENT|6 turns"


@pytest.mark.parametrize("item_type,item_name,x,y", [
    ("TROOP", "UNIT_SCOUT", None, None),
    ("BUILDING", "BUILDING_MONUMENT", None, 3),
    ("BUILDING", "BUILDING_MONUMENT", 4, None),
])
def test_invalid_production_intent_stops_before_submission(item_type, item_name, x, y):
    state = _gs([["OK:PRODUCING|"+item_name]], [["CONFIRMED|6 turns"]])
    result = asyncio.run(state.set_city_production(65536, item_type, item_name, x, y))
    assert result.outcome["status"] == "not_submitted"
    assert state.conn.submissions == 0


def test_unlisted_items_use_native_refusal_and_category_specific_ownership():
    from civ_api import lua as lq
    from test_purchase_quotes import QuoteConn

    conn = QuoteConn()
    conn.lua.execute("""
city.GetBuildQueue=function() return {CanProduce=function() return false end} end
city.GetBuildings=function() return {HasBuilding=function() return true end} end
GameInfo.Buildings.BUILDING_MONUMENT.PrereqDistrict="DISTRICT_COMMERCIAL_HUB"
CityOperationTypes.PARAM_INSERT_MODE="mode"; CityOperationTypes.VALUE_EXCLUSIVE=1
CityOperationResults={FAILURE_REASONS="why"}
CityManager.CanStartOperation=function() return false,{why={"native refusal"}} end
CityManager.RequestOperation=function() error("unexpected submission") end
""")
    for kind, item in (("BUILDING", "BUILDING_MONUMENT"), ("UNIT", "UNIT_WARRIOR")):
        lines = asyncio.run(conn.execute_write(lq.build_produce_item(65537, kind, item)))
        result = "\n".join(lines)
        assert "native refusal" in result and "requires DISTRICT_" not in result
        assert ("already built" in result) == (kind == "BUILDING")
