"""Vikings normally places Farfanes under AI control. Exercise both perspectives offline."""
import asyncio
import json

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


def test_visible_farfanes_defense_uses_current_native_modifier():
    conn = CandidateAttackConn()
    conn.lua.execute("""
enemyInfo.UnitType='UNIT_MOORISH_FARFANES'
enemy.GetCombat=function() return enemyInfo.Combat end
enemy.GetRangedCombat=function() return 0 end
Players[2].IsMajor=function() return true end
PlayerConfigurations[2]={GetCivilizationShortDescription=function() return 'Al-Andalus' end}
unitInfo.RangedCombat=0
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
 local result=simulate(...)
 result.defender.modifier=modifier
 return result
end
""")
    state = state_for(conn)
    threat, = asyncio.run(state.get_threat_scan())
    assert (threat.unit_type, threat.owner_id) == ("UNIT_MOORISH_FARFANES", 2)
    for modifier in (3, 0):
        conn.lua.globals().modifier = modifier
        preview = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
        assert preview["target"]["id"] == threat.unit_id
        assert preview["target"]["strength"] == threat.combat_strength + modifier
    conn.lua.execute("PlayersVisibility[0].IsUnitVisible=function() return false end")
    assert not asyncio.run(state.get_threat_scan())
    assert not conn.operations


@pytest.mark.usefixtures("fast_action_confirmation")
def test_farfanes_can_withdraw_after_confirming_interrupted_melee_once():
    conn = CandidateAttackConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_AL_ANDALUS' end
unitInfo.UnitType='UNIT_MOORISH_FARFANES'
unitInfo.FormationClass='FORMATION_CLASS_LAND_COMBAT'
unitInfo.RangedCombat=0; unitInfo.Range=0
unit.IsReadyToMove=function() return moves>0 end
unit.GetMovementMovesRemaining=function() return moves end
UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION=16384
Events.UnitOperationSegmentComplete={Add=function(f) segment=f end,Remove=function() segment=nil end}
genericAllowed=true
local attack=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,params)
 if params.modifiers==UnitOperationMoveModifiers.ATTACK then return attack(u,op,params) end
 record_operation(op,params); x,y,moves=params.x,params.y,moves-1
 segment(0,u:GetID())
end
""")
    state = state_for(conn)
    actor, = asyncio.run(state.get_units())
    assert actor.unit_type == "UNIT_MOORISH_FARFANES" and actor.targets
    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    conn.stop_ambiguous_read = False
    assert "damage dealt:5" in asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    survivor, = asyncio.run(state.get_units())
    assert survivor.ready_to_move and survivor.moves_remaining > 0 and not survivor.targets
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert "now_at:21,16" in asyncio.run(state.move_unit(actor.unit_id, 21, 16))
    assert "NO_MOVES" in asyncio.run(state.move_unit(actor.unit_id, 20, 16))
    assert len(conn.operations) == 2
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end; moves=2; attacks=1")
    assert "now_at:20,16" in asyncio.run(state.move_unit(actor.unit_id, 20, 16))
    assert asyncio.run(state.get_units())[0].targets
