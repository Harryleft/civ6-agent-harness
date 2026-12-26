"""Vikings scenario. The engine owns the ranged-defense requirement and bonus."""
import asyncio

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for
from test_combat_preview import PreviewConn, preview


@pytest.mark.parametrize("modifier", [13, 0, None])
def test_huscarl_defense_uses_only_the_native_total_modifier(modifier):
    conn = PreviewConn()
    conn.lua.globals().total = modifier
    conn.lua.execute("""
enemyInfo.UnitType = 'UNIT_HUSCARL'
unitInfo.RangedCombat = 37
allowed.range = true
local simulate = CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus = function(...)
    local result = simulate(...)
    result.defender.modifier = total
    return result
end
""")
    result, _ = preview(conn)
    assert not conn.operations
    if modifier is None:
        assert result["status"] == "unknown" and result["estimate"] is None
    else:
        assert result["mode"] == "RANGED"
        assert result["target"]["type"] == "UNIT_HUSCARL"
        assert result["target"]["strength"] == 55 + modifier


def test_huscarl_ranged_defense_does_not_offer_a_shot_while_melee_is_deferred():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType = 'UNIT_HUSCARL'
unitInfo.RangedCombat, unitInfo.Range = 0, 0
allowed.range = true
arrivalTurn = 2
""")
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.unit_type == "UNIT_HUSCARL" and not unit.targets
    assert "ATTACK_DEFERRED" in asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert not conn.operations and state.pending_action_summary is None

    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end; arrivalTurn=1")
    assert asyncio.run(state.get_units())[0].targets
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert "MELEE_ATTACK|" in result and "damage dealt:5" in result
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert conn.operations == [("move", {"x": 19, "y": 16, "modifiers": 7})]
