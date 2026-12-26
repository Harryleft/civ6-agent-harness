"""Lahore and Nihang observations through the public GameState Lua adapters."""
import asyncio

import pytest

from civ_api import GameState, narrate
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_purchase_quotes import QuoteConn
from test_unit_promotion_candidates import PromotionReadConn, observe
from test_unit_transforms import PromotionConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")

NIHANG = "UNIT_LAHORE_NIHANG"
FAITH = "PROMOTION_NIHANG_FAITH_FOR_VICTORIES"
SUZERAIN = "PROMOTION_NIHANG_SUZERAIN_COMBAT_BONUS"

# Indices are fixture-local. The five types come from GranColombia_Maya_UnitPromotions.xml.
PANEL = """
unit.GetType=unit.GetUnitType;unit.GetUnitType=nil
GameInfo.Units[7]={UnitType='UNIT_LAHORE_NIHANG',PromotionClass='PROMOTION_CLASS_NIHANG'}
for i,name in ipairs({'FLANKED_BONUS','FAITH_FOR_VICTORIES','MOVEMENT_BONUS',
                      'NO_WOUNDED_PENALTY','SUZERAIN_COMBAT_BONUS'}) do
 GameInfo.UnitPromotions[13+i].UnitPromotionType='PROMOTION_NIHANG_'..name
end
uiChoices={14,15,16,17,18};currentChoices={14,15}
GameInfo.UnitAbilities={
 [2]={UnitAbilityType='ABILITY_NIHANG_BARRACKS_STRENGTH'},
 [4]={UnitAbilityType='ABILITY_NIHANG_ARMORY_STRENGTH'},
 [6]={UnitAbilityType='ABILITY_NIHANG_ACADEMY_STRENGTH'},
 [7]={UnitAbilityType='ABILITY_OTHER'}}
unit.GetAbility=function()return {GetAbilities=function()return abilities end} end
"""


def test_nihang_panel_distinguishes_active_strength_abilities_from_promotion_choices():
    report, _ = observe(PromotionReadConn(PANEL + "abilities={4,7,2}"))
    text = narrate.narrate_unit_promotions(report)
    assert "ABILITY_NIHANG_BARRACKS_STRENGTH" in text
    assert "ABILITY_NIHANG_ARMORY_STRENGTH" in text
    assert "ABILITY_NIHANG_ACADEMY_STRENGTH" not in text and "ABILITY_OTHER" not in text
    assert report.status == "ready" and report.unit_type == NIHANG
    assert report.owned_promotions == []
    selectable = {p.promotion_type for p in report.promotions if p.can_select_now}
    assert selectable == {"PROMOTION_NIHANG_FLANKED_BONUS", FAITH}


def test_empty_ability_list_and_owned_suzerain_promotion_do_not_prove_a_combat_bonus():
    report, _ = observe(PromotionReadConn(PANEL + """
abilities={};has[15]=true;has[17]=true;has[18]=true
uiChoices={};currentChoices={};currentAllowed=false
"""))
    assert report.nihang_strength_abilities == []
    assert SUZERAIN in report.owned_promotions
    assert report.promotions == []
    assert "Nihang strength abilities: none" in narrate.narrate_unit_promotions(report)


@pytest.mark.parametrize("patch", ["unit.GetAbility=nil", "abilities={2,99}", "abilities=nil", "abilities={[2]=4}"])
def test_unreadable_abilities_leave_native_promotion_choice_intact(patch):
    report, _ = observe(PromotionReadConn(PANEL + patch))
    assert report.status == "partial" and "nihang_strength_abilities" in report.unknown_fields
    assert report.nihang_strength_abilities is None
    assert report.promotions[1].promotion_type == FAITH and report.promotions[1].can_select_now
    assert "Nihang strength abilities: unknown" in narrate.narrate_unit_promotions(report)


def test_lahore_purchase_rechecks_permission_then_requires_both_new_unit_and_faith():
    conn = QuoteConn()
    conn.lua.execute("""
local row=GameInfo.Units.UNIT_APOSTLE
row.UnitType='UNIT_LAHORE_NIHANG'
GameInfo.Units.UNIT_LAHORE_NIHANG=row;GameInfo.Units.UNIT_APOSTLE=nil
purchaseOnly=true;deferred=true
""")
    game = GameState(conn)
    item, = asyncio.run(game.list_city_production(65537, "UNIT", NIHANG))
    gold, faith = item.purchases
    assert item.can_produce is False and gold.can_purchase is False
    assert faith.currency == "YIELD_FAITH" and faith.can_purchase is True

    def buy():
        return asyncio.run(game.purchase_item(65537, "UNIT", NIHANG, "YIELD_FAITH"))

    # Simulate loss of the grant by withdrawing native purchase permission.
    conn.lua.execute("allowed=false")
    assert buy().outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0
    conn.lua.execute("allowed=true")
    assert buy().outcome["status"] == "unknown"
    conn.lua.execute("newUnit(262144,13,10,10)")
    assert buy().outcome["status"] == "unknown"
    conn.lua.globals().faith = faith.balance - faith.cost
    assert "unit:262144" in buy()
    assert conn.lua.eval("#submissions") == 1 and conn.lua.eval("submissions[1].yield") == 5


@pytest.mark.parametrize("after", ["", "turn=42", "units[196608]=nil", "u.id=262144"])
def test_nihang_promotion_reconciles_only_on_original_actor_and_turn(after):
    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_LAHORE_NIHANG'
local p=GameInfo.UnitPromotions[14]
p.UnitPromotionType='PROMOTION_NIHANG_FAITH_FOR_VICTORIES'
GameInfo.UnitPromotions[p.UnitPromotionType]=p
options={};deferred=true
""")
    game = GameState(conn)

    def promote():
        return asyncio.run(game.promote_unit(196608, FAITH))

    assert promote().outcome["status"] == "not_submitted"
    conn.lua.execute("options={14}")
    assert promote().outcome["status"] == "unknown"
    conn.lua.execute("applyPromotion();" + after)
    result = promote()
    assert result.outcome["status"] == ("unknown" if after else "confirmed")
    assert conn.lua.eval("#submissions") == 1 and conn.lua.eval("submissions[1].promotion") == 14


def test_nihang_melee_rechecks_attack_after_turn_refresh():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_LAHORE_NIHANG';unitInfo.RangedCombat=0;unitInfo.Range=0
unit.GetCombat=function()return 49 end
unit.GetMaxMoves=function()return 3 end
moves=0;unit.IsReadyToMove=function()return moves>0 end
""")
    game = state_for(conn)
    unit, = asyncio.run(game.get_units())
    assert unit.unit_type == NIHANG and not unit.ready_to_move and not unit.targets
    conn.lua.execute("Game.GetCurrentGameTurn=function()return 114 end;moves=3")
    fresh, = asyncio.run(game.get_units())
    assert fresh.unit_id == unit.unit_id and fresh.ready_to_move and fresh.targets
    assert fresh.combat_strength == 49 and fresh.max_moves == 3
    result = asyncio.run(game.attack_unit(fresh.unit_id, 19, 16))
    assert "MELEE_ATTACK|" in result and "damage dealt:5" in result
    assert conn.operations == [("move", {"x": 19, "y": 16, "modifiers": 7})]
