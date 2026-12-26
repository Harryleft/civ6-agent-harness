"""Cossack attack, interrupted confirmation and same-turn withdrawal in Lua 5.1."""
import asyncio

from test_attack_mode_lua import CandidateAttackConn, state_for


def test_cossack_can_withdraw_after_confirmed_last_attack(fast_action_confirmation):
    conn = CandidateAttackConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_RUSSIA' end
unitInfo.UnitType='UNIT_RUSSIAN_COSSACK'
unitInfo.RangedCombat=0;unitInfo.Range=0
unit.GetName=function() return 'Cossack' end
unit.IsReadyToMove=function() return moves>0 end
genericAllowed=true
UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION=16384
Events.UnitOperationSegmentComplete={
    Add=function(f) handler=f end,Remove=function() handler=nil end
}
local attack=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,p)
    if p.modifiers==UnitOperationMoveModifiers.ATTACK then return attack(u,op,p) end
    record_operation(op,p)
    x,y,moves=p.x,p.y,moves-1
    handler(0,u:GetID())
end
""")
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.unit_type == "UNIT_RUSSIAN_COSSACK" and unit.targets
    uid = unit.unit_id
    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(uid, 19, 16))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.move_unit(uid, 21, 16))
    conn.stop_ambiguous_read = False
    assert "damage dealt:5" in asyncio.run(state.attack_unit(uid, 19, 16))
    assert len(conn.operations) == 1

    after, = asyncio.run(state.get_units())
    assert after.ready_to_move and after.moves_remaining > 0 and not after.targets
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(uid, 19, 16))
    assert "now_at:21,16" in asyncio.run(state.move_unit(uid, 21, 16))
    assert "NO_MOVES" in asyncio.run(state.move_unit(uid, 22, 16))
    assert len(conn.operations) == 2
