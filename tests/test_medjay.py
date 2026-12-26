"""Nubia scenario combat bonuses come from the current native melee preview."""
import asyncio
import json

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


@pytest.mark.usefixtures("fast_action_confirmation")
def test_medjay_rechecks_conditional_strength_and_recovers_one_melee_attack():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_MEDJAY';unitInfo.RangedCombat=0;unitInfo.Range=0
unit.GetName=function() return 'Medjay' end
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
    local result=simulate(...)
    result.attacker.modifier=currentModifier
    return result
end
""")
    state = state_for(conn)
    actor, = asyncio.run(state.get_units())
    assert actor.unit_type == "UNIT_MEDJAY" and actor.targets
    target = (actor.unit_id, 19, 16)

    # Synthetic totals for changing Holy Site / general coverage, not rule constants.
    for modifier, strength in [(17, 67), (0, 50), (None, None)]:
        conn.lua.globals().currentModifier = modifier
        preview = json.loads(asyncio.run(state.get_combat_preview(*target)))
        if strength is None:
            assert preview["status"] == "unknown" and preview["estimate"] is None
        else:
            assert preview["mode"] == "MELEE"
            assert preview["attacker"]["strength"] == strength
    assert not conn.operations

    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(*target))
    conn.stop_ambiguous_read = False
    receipt = asyncio.run(state.confirm_pending_action(wait=False))
    assert "MELEE_ATTACK|" in receipt and "damage dealt:5" in receipt
    assert state.pending_action_summary is None
    assert not asyncio.run(state.get_units())[0].targets
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end;attacks=1;moves=2")
    assert asyncio.run(state.get_units())[0].targets
    assert conn.operations == [("move", {"x": 19, "y": 16, "modifiers": 7})]
