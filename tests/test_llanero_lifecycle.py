"""Llanero observations in Lua 5.1. The fake supplies net effects, not DLC rules."""
import asyncio
import json

import pytest

from civ_api import GameState
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_transforms import PromotionConn


GRAN_COLOMBIA = """
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_GRAN_COLOMBIA' end
"""


def test_llanero_preview_refreshes_native_strength_and_health_without_submitting():
    conn = CandidateAttackConn()
    conn.lua.execute(GRAN_COLOMBIA + """
unitInfo.UnitType='UNIT_COLOMBIAN_LLANERO'
unitInfo.RangedCombat=0;unitInfo.Range=0
damage,netModifier=27,7
unit.GetDamage=function() return damage end
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
    local result=simulate(...)
    result.attacker.strength=50
    result.attacker.modifier=netModifier
    return result
end
""")
    game = state_for(conn)

    def preview():
        return json.loads(asyncio.run(game.get_combat_preview(1245192, 19, 16)))

    before = preview()
    assert before["mode"] == "MELEE"
    assert before["attacker"]["type"] == "UNIT_COLOMBIAN_LLANERO"
    assert before["attacker"]["hp"] == 73 and before["attacker"]["strength"] == 57

    # After healing and a formation change only the new native totals are known.
    conn.lua.execute("damage=0;netModifier=-3")
    after = preview()
    assert after["attacker"]["hp"] == 100 and after["attacker"]["strength"] == 47
    conn.lua.execute("netModifier=nil")
    assert preview()["status"] == "unknown"
    assert not conn.operations


@pytest.mark.usefixtures("fast_action_confirmation")
def test_llanero_delayed_promotion_preserves_remaining_moves_and_submits_once():
    conn = PromotionConn()
    conn.lua.execute(GRAN_COLOMBIA + """
GameInfo.Units[1].UnitType='UNIT_COLOMBIAN_LLANERO'
local row=GameInfo.UnitPromotions[14]
row.UnitPromotionType='PROMOTION_CAPARISON'
GameInfo.UnitPromotions.PROMOTION_CAPARISON=row
u.moves=3;deferred=true
""")
    game = GameState(conn)
    args = (196608, "PROMOTION_CAPARISON")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.promote_unit(*args))
    conn.lua.execute("promotions[14]=true;stored=1;u.damage=0")
    result = asyncio.run(game.promote_unit(*args))
    assert result.startswith("PROMOTED|unit:196608|PROMOTION_CAPARISON,damage:0,moves:3,")
    assert conn.lua.eval("#submissions") == 1
    assert game.pending_action_summary is None
