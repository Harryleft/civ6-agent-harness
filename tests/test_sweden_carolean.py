"""Carolean melee uses the current native modifier, including unused movement."""

import asyncio
import json

from test_attack_mode_lua import CandidateAttackConn, state_for


def test_carolean_rechecks_native_strength_after_movement_and_turn_change():
    conn = CandidateAttackConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_SWEDEN' end
unitInfo.UnitType='UNIT_SWEDEN_CAROLEAN'
unitInfo.RangedCombat=0;unitInfo.Range=0
enemyInfo.UnitType='UNIT_KNIGHT'
unit.GetName=function() return unitInfo.UnitType end
turn=Game.GetCurrentGameTurn()
Game.GetCurrentGameTurn=function() return turn end
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
    local result=simulate(...)
    result.attacker.strength=unit:GetCombat()
    result.attacker.modifier=nativeModifier
    if movementChanged then moves=moves-1 end
    return result
end
""")
    state = state_for(conn)
    actor, = asyncio.run(state.get_units())
    assert actor.unit_type == "UNIT_SWEDEN_CAROLEAN" and actor.targets
    request = (actor.unit_id, 19, 16)

    def read(setup):
        conn.lua.execute(setup)
        return json.loads(asyncio.run(state.get_combat_preview(*request)))

    # Synthetic totals include other effects. Never derive them from a unit table.
    full = read("moves=unit:GetMaxMoves();nativeModifier=17")
    assert full["mode"] == "MELEE"
    assert full["attacker"]["strength"] == actor.combat_strength + 17
    assert read("movementChanged=true")["status"] == "unknown"
    spent = read("movementChanged=false;nativeModifier=6")
    assert spent["attacker"]["strength"] == actor.combat_strength + 6
    assert read("nativeModifier=nil")["status"] == "unknown"
    assert read("moves=0")["reason"] == "NO_MOVES"
    refreshed = read("turn=turn+1;moves=unit:GetMaxMoves();nativeModifier=13")
    assert refreshed["scope"]["turn"] == full["scope"]["turn"] + 1
    assert refreshed["attacker"]["strength"] == actor.combat_strength + 13
    assert not conn.operations

    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(*request))
    conn.stop_ambiguous_read = False
    assert "damage dealt:5" in asyncio.run(state.attack_unit(*request))
    assert state.pending_action_summary is None
    assert read("")["reason"] == "NO_ATTACKS_REMAINING"
    assert conn.operations == [("move", {"x": 19, "y": 16, "modifiers": 7})]
