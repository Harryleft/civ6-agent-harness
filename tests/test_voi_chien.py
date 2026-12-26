"""Voi Chien may reposition after a confirmed shot, subject to native movement rules."""
import asyncio

from test_attack_mode_lua import CandidateAttackConn, state_for


def test_voi_chien_waits_for_shot_confirmation_then_moves_without_a_second_attack():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_VIETNAMESE_VOI_CHIEN'
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_VIETNAM' end
unit.GetName=function() return 'Voi Chien' end
allowed.range,genericAllowed=true,true
UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION=16384
Events.UnitOperationSegmentComplete={
    Add=function(handler) onStep=handler end, Remove=function() onStep=nil end
}
local attack=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,p)
    if op~=UnitOperationTypes.MOVE_TO then return attack(u,op,p) end
    record_operation(op,p)
    x,y,moves=p.x,p.y,moves-1
    onStep(u:GetOwner(),u:GetID())
end
""")
    state = state_for(conn)
    run = asyncio.run
    actor, = run(state.get_units())
    assert actor.unit_type == "UNIT_VIETNAMESE_VOI_CHIEN" and actor.targets
    uid = actor.unit_id

    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in run(state.attack_unit(uid, 19, 16))
    assert "OUTCOME_UNKNOWN" in run(state.move_unit(uid, 21, 16))
    conn.stop_ambiguous_read = False
    shot = run(state.attack_unit(uid, 19, 16))
    assert "RANGE_ATTACK|" in shot and "damage dealt:5" in shot
    after, = run(state.get_units())
    assert after.unit_id == uid and after.moves_remaining > 0 and not after.targets
    assert "NO_ATTACKS_REMAINING" in run(state.attack_unit(uid, 19, 16))

    conn.lua.execute("allowed.move=false")
    assert "CANNOT_MOVE_TARGET" in run(state.move_unit(uid, 21, 16))
    conn.lua.execute("allowed.move=true")
    assert "now_at:21,16" in run(state.move_unit(uid, 21, 16))
    assert "NO_MOVES" in run(state.move_unit(uid, 20, 16))
    assert [op for op, _ in conn.operations] == ["range", "move"]
    assert state.pending_action_summary is None

    conn.lua.execute("""
local nextTurn=Game.GetCurrentGameTurn()+1
Game.GetCurrentGameTurn=function() return nextTurn end
moves,attacks=unit:GetMaxMoves(),1
""")
    refreshed, = run(state.get_units())
    assert refreshed.unit_id == uid and refreshed.moves_remaining > 0 and refreshed.targets
