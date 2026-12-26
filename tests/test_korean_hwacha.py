"""Hwacha field setup is enforced by the native ranged target check."""
import asyncio
import json

from test_attack_mode_lua import CandidateAttackConn, state_for


def test_hwacha_rechecks_target_after_repositioning_and_confirms_one_shot(fast_action_confirmation):
    conn = CandidateAttackConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_KOREA' end
unitInfo.UnitType='UNIT_KOREAN_HWACHA'
turn=113
Game.GetCurrentGameTurn=function() return turn end
-- After moving, the unit still has movement and the generic action is available.
moves=1;genericAllowed=true;allowed.range=false
""")
    state = state_for(conn)
    actor = asyncio.run(state.get_units())[0]
    assert actor.unit_type == "UNIT_KOREAN_HWACHA" and actor.moves_remaining > 0
    assert not actor.targets
    shot = (actor.unit_id, 19, 16)
    preview = json.loads(asyncio.run(state.get_combat_preview(*shot)))
    assert preview["reason"] == "RANGED_TARGET_UNAVAILABLE"
    assert "RANGED_TARGET_UNAVAILABLE" in asyncio.run(state.attack_unit(*shot))
    assert not conn.previews and not conn.operations and state.pending_action_summary is None

    conn.lua.execute("turn=turn+1;moves=unit:GetMaxMoves();allowed.range=true")
    assert asyncio.run(state.get_units())[0].targets
    preview = json.loads(asyncio.run(state.get_combat_preview(*shot)))
    assert preview["mode"] == "RANGED" and preview["status"] == "estimated"
    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(*shot))
    conn.stop_ambiguous_read = False
    result = asyncio.run(state.attack_unit(*shot))
    assert "RANGE_ATTACK|" in result and "damage dealt:5" in result
    assert conn.operations == [("range", {"x": 19, "y": 16})]
    assert state.pending_action_summary is None
    assert not asyncio.run(state.get_units())[0].targets
