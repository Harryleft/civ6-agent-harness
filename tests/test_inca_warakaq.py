"""The Warak'aq's extra shot is a separate ranged order, even on the same tile."""

import asyncio

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


@pytest.fixture
def warakaq():
    conn = CandidateAttackConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_INCA' end
unitInfo.UnitType='UNIT_INCA_WARAKAQ'
unitInfo.Range=1
unit.GetMaxMoves=function() return 3 end
moves,attacks,enemyHP,allowed.range=3,2,90,true
""")
    return conn, state_for(conn)


def test_recovering_first_shot_preserves_second_order_and_next_turn(warakaq):
    conn, state = warakaq
    actor = asyncio.run(state.get_units())[0]
    assert actor.unit_type == "UNIT_INCA_WARAKAQ" and actor.targets

    conn.stop_ambiguous_read = True
    assert asyncio.run(state.attack_unit(actor.unit_id, 19, 16)).outcome["status"] == "unknown"
    conn.stop_ambiguous_read = False
    first = asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert first.outcome["status"] == "confirmed" and "85/100" in first
    assert len(conn.operations) == 1

    assert asyncio.run(state.get_units())[0].targets
    second = asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert second.outcome["status"] == "confirmed" and "80/100" in second
    spent = asyncio.run(state.get_units())[0]
    assert spent.moves_remaining > 0 and not spent.targets
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert conn.operations == [("range", {"x": 19, "y": 16})] * 2

    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end; moves,attacks=3,2")
    assert asyncio.run(state.get_units())[0].targets
    assert "75/100" in asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert len(conn.operations) == 3


@pytest.mark.parametrize("change,expected", [
    ("moves=0", "NO_MOVES"),
    ("attacks=nil", "ATTACK_AVAILABILITY_UNKNOWN"),
    ("allowed.range=false", "RANGED_TARGET_UNAVAILABLE"),
])
def test_second_shot_requires_fresh_permission_movement_and_attack_count(warakaq, change, expected):
    conn, state = warakaq
    actor = asyncio.run(state.get_units())[0]
    assert asyncio.run(state.attack_unit(actor.unit_id, 19, 16)).outcome["status"] == "confirmed"
    conn.lua.execute(change)
    assert not asyncio.run(state.get_units())[0].targets
    result = asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert expected in result and result.outcome["status"] == "not_submitted"
    assert len(conn.operations) == 1 and conn.previews == ["Ranged"]
