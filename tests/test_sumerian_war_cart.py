"""The engine owns clear-terrain movement and anti-cavalry matchups."""
import asyncio
import json

from test_attack_mode_lua import CandidateAttackConn, state_for


def test_war_cart_rechecks_turn_budget_and_uses_native_spearman_matchup():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_SUMERIAN_WAR_CART'
unitInfo.PromotionClass='PROMOTION_CLASS_HEAVY_CAVALRY'
unitInfo.RangedCombat,unitInfo.Range=0,0
unit.GetName=function() return 'War-Cart' end
enemyInfo.UnitType='UNIT_SPEARMAN'
enemyInfo.Combat=21
arrivalTurn=2
""")
    state = state_for(conn)
    cart, = asyncio.run(state.get_units())
    assert not cart.targets
    assert 'ATTACK_DEFERRED' in asyncio.run(state.attack_unit(cart.unit_id, 19, 16))
    assert not conn.operations

    conn.lua.execute("""
local turn=Game.GetCurrentGameTurn()
Game.GetCurrentGameTurn=function() return turn+1 end
moves=unit:GetMaxMoves()+1
arrivalTurn=1
""")
    ready, = asyncio.run(state.get_units())
    assert ready.unit_id == cart.unit_id and ready.unit_type == 'UNIT_SUMERIAN_WAR_CART'
    assert ready.moves_remaining == conn.lua.globals().moves > ready.max_moves
    assert ready.targets[0].startswith('UNIT_SPEARMAN@19,16')
    preview = json.loads(asyncio.run(state.get_combat_preview(cart.unit_id, 19, 16)))
    assert preview['mode'] == 'MELEE'
    assert preview['target']['strength'] == 55  # CandidateAttackConn simulation result
    assert not conn.operations
    result = asyncio.run(state.attack_unit(cart.unit_id, 19, 16))
    assert result.outcome['status'] == 'confirmed' and 'damage dealt:5' in result
    assert 'NO_ATTACKS_REMAINING' in asyncio.run(state.attack_unit(cart.unit_id, 19, 16))
    assert conn.operations == [('move', {'x': 19, 'y': 16, 'modifiers': 7})]
