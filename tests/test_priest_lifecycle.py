"""Indonesia-Khmer scenario priests use remove_heresy, including bonus charges."""
import asyncio

import pytest

from civ_api import GameState
from test_remove_heresy import PurgeConn


@pytest.mark.parametrize("charges,remaining", [(4, 3), (1, 0)])
def test_priest_purge_confirms_pressure_and_charge_without_replay(
    fast_action_confirmation, charges, remaining
):
    conn = PurgeConn()
    state = GameState(conn)
    conn.lua.execute("GameInfo.Units[5].UnitType='UNIT_PRIEST'; deferred=true")
    conn.lua.globals().u.spreads = charges
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.remove_heresy(196608))
    conn.lua.execute("applyPurge(); religionRows={{Religion=12,Pressure=100}}")
    result = asyncio.run(state.remove_heresy(196608))
    assert result.startswith(f"HERESY_REMOVED|unit:196608|religion:12|charges_remaining:{remaining}|")
    assert "foreign_pressure:8:400->0,9:200->0" in result
    assert conn.lua.eval("#submissions") == 1
    assert state.pending_action_summary is None


@pytest.mark.parametrize("setup", [
    "GameInfo.Units[5].UnitType='UNIT_MONK'",
    "city.owner=1",
    "u.allowed=false",
    "u.spreads=0",
])
def test_priest_purge_requires_eligible_actor_and_owned_city(setup):
    conn = PurgeConn()
    conn.lua.execute("GameInfo.Units[5].UnitType='UNIT_PRIEST';" + setup)
    assert asyncio.run(GameState(conn).remove_heresy(196608)).startswith("Error: REMOVE_HERESY_REFUSED|")
    assert conn.lua.eval("#submissions") == 0
