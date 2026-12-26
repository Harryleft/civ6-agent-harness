"""Public Lua-backed checks for melee attack budgets and upgrade replacement."""
import asyncio
import json

import pytest

from civ_api import GameState
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_transforms import PromotionConn
from test_upgrade_replacement import ReplacementConn


def melee():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_MAN_AT_ARMS'
unitInfo.Combat=45;unitInfo.RangedCombat=0;unitInfo.Range=0
unit.GetName=function()return 'Man-at-Arms' end
""")
    return conn, state_for(conn)


@pytest.mark.parametrize("answer,code", [
    ("nil", "ATTACK_PATH_UNKNOWN"),
    ("1", "ATTACK_PATH_UNKNOWN"),
    ("false", "ATTACK_BLOCKED"),
])
def test_melee_preview_and_execution_agree_on_unknown_vs_denied(answer, code):
    conn, state = melee()
    conn.lua.execute(f"UnitManager.CanStartOperation=function()return {answer} end")
    unit, = asyncio.run(state.get_units())
    assert unit.unit_type == "UNIT_MAN_AT_ARMS" and not unit.targets
    preview = json.loads(asyncio.run(state.get_combat_preview(unit.unit_id, 19, 16)))
    expected = "current_turn_preflight_refused" if answer == "false" else "unknown"
    assert preview["eligibility"] == expected
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert result.startswith(f"Error: {code}|"), result
    assert result.outcome["status"] == "not_submitted"
    assert not conn.operations and not conn.previews and state.pending_action_summary is None


def test_melee_extra_attack_uses_current_counters_and_refreshes_next_turn():
    conn, state = melee()
    # Elite Guard allows another attack. The engine supplies both counters.
    conn.lua.execute("""
turn=113;Game.GetCurrentGameTurn=function()return turn end
unit.GetMaxMoves=function()return 3 end
attacks,moves,enemyHP=2,3,100
""")
    for remaining in (2, 1):
        unit, = asyncio.run(state.get_units())
        assert unit.targets and unit.moves_remaining == remaining + 1
        result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
        assert result.outcome["status"] == "confirmed"
        assert f"attacks_before:{remaining}" in result and "damage dealt:5" in result
    spent, = asyncio.run(state.get_units())
    assert spent.moves_remaining == 1 and not spent.targets
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(spent.unit_id, 19, 16))
    conn.lua.execute("turn=turn+1;attacks,moves=2,3")
    renewed, = asyncio.run(state.get_units())
    assert renewed.unit_id == spent.unit_id and renewed.targets and renewed.moves_remaining == 3
    assert len(conn.operations) == 2


@pytest.mark.usefixtures("fast_action_confirmation")
def test_promotion_needs_ownership_even_if_movement_is_spent():
    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_MAN_AT_ARMS'
local promo=GameInfo.UnitPromotions[14]
promo.UnitPromotionType='PROMOTION_BATTLECRY'
GameInfo.UnitPromotions.PROMOTION_BATTLECRY=promo
options={14};deferred=true
""")
    state = GameState(conn)
    def promote():
        return asyncio.run(state.promote_unit(196608, "PROMOTION_BATTLECRY"))
    assert "OUTCOME_UNKNOWN" in promote()
    conn.lua.execute("u.moves=0;u.damage=10;stored=1")
    assert "OUTCOME_UNKNOWN" in promote()
    conn.lua.execute("promotions[14]=true")
    assert promote().startswith("PROMOTED|unit:196608|PROMOTION_BATTLECRY,damage:10,moves:0")
    assert conn.lua.eval("#submissions==1 and heals==0 and clears==0")


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("source,target", [
    ("UNIT_SWORDSMAN", "UNIT_MAN_AT_ARMS"),
    ("UNIT_MAN_AT_ARMS", "UNIT_MUSKETMAN"),
])
def test_melee_upgrade_reconciles_lost_reply_and_retires_old_identity(source, target):
    conn = ReplacementConn()
    conn.lua.globals().GameInfo.Units[28].UnitType = source
    conn.lua.globals().GameInfo.Units[47].UnitType = target
    conn.lose_reply = True
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(655363))
    result = asyncio.run(state.upgrade_unit(655363))
    assert result.startswith("UPGRADED|unit:1245193|type:28->47,old_unit:655363,replacement:confirmed")
    assert "UNIT_ID_CHANGED" in asyncio.run(state.upgrade_unit(655363))
    assert conn.lua.eval("#submissions==1 and units[655363]==nil and units[1245193]~=nil")
