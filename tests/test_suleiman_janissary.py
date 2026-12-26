"""Janissary creation costs and native free promotion in offline Lua 5.1."""
import asyncio
from dataclasses import asdict

import pytest

from civ_api import GameState, narrate, observation_changes
from test_purchase_quotes import QuoteConn, options
from test_unit_transforms import PromotionConn


UNIT = "UNIT_SULEIMAN_JANISSARY"


def city_quote(patch=""):
    conn = QuoteConn()
    conn.lua.execute("""
local item=GameInfo.Units.UNIT_WARRIOR
item.UnitType='UNIT_SULEIMAN_JANISSARY'
item.PrereqPopulation=3
item.StrategicResource='RESOURCE_NITER'
item.CostProgressionModel='NO_COST_PROGRESSION'
GameInfo.Units[item.UnitType]=item
GameInfo.Units.UNIT_WARRIOR=nil
city.GetPopulation=function() return 5 end
city.GetOriginalOwner=function() return 0 end
local id='JANISSARY_LOSE_POPULATION_IN_FOUNDED_CITIES'
GameInfo.Modifiers={[id]={ModifierType='MODIFIER_PLAYER_CITIES_CHANGE_POPULATION_CREATE_UNIT',
 SubjectRequirementSetId='JANISSARY_CITY_FOUNDED'}}
GameInfo.ModifierArguments=rows({{ModifierId=id,Name='UnitType',Value=item.UnitType},
 {ModifierId=id,Name='Amount',Value='-2'}})
""" + patch)
    return conn


@pytest.mark.parametrize("patch,change", [
    ("", -2),
    ("city.GetOriginalOwner=function()return 4 end", 0),
    ("city.GetOriginalOwner=nil", None),
    ("city.GetOriginalOwner=function()return -1 end", None),
    ("GameInfo.ModifierArguments[1].Value='UNIT_OTHER'", None),
    ("GameInfo.ModifierArguments=nil", None),
])
def test_training_quote_separates_population_minimum_from_creation_effect(patch, change):
    conn = city_quote(patch)
    item, = options(conn, item_type="UNIT", item_name=UNIT)
    text = narrate.narrate_city_production([item])
    assert "population 5 (minimum 3)" in text
    assert "expected population change on creation" in text
    assert item.population_rule["change_on_creation"] == change
    assert item.can_produce and item.purchases[0].can_purchase
    assert item.strategic_cost["resource"] == "RESOURCE_NITER"
    assert item.purchase_cost_model == "NO_COST_PROGRESSION"
    assert conn.lua.eval("#submissions") == 0


def test_native_refusal_preserved_in_non_founded_city_even_with_no_creation_loss():
    conn = city_quote("""
city.GetOriginalOwner=function() return 3 end
city.GetPopulation=function() return 1 end
CityManager.CanStartOperation=function() return false end
allowed=false
""")
    item, = [o for o in options(conn) if o.item_name == UNIT]
    assert item.can_produce is False and item.purchases[0].can_purchase is False
    assert "population 1 (minimum 3), expected population change on creation 0" in narrate.narrate_city_production([item])


def test_free_melee_promotion_uses_native_choice_once_without_xp_edits():
    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_SULEIMAN_JANISSARY'
local battle=GameInfo.UnitPromotions[14]
battle.UnitPromotionType='PROMOTION_BATTLECRY'
GameInfo.UnitPromotions.PROMOTION_BATTLECRY=battle
GameInfo.UnitPromotions[15].UnitPromotionType='PROMOTION_TORTOISE'
xp,stored=0,1
exp.GetExperiencePoints=function() return xp end
exp.GetExperienceForNextLevel=function() return 15 end
function applyPromotion() promotions[14]=true;stored=stored-1;u.moves=0 end
""")
    state = GameState(conn)
    assert asyncio.run(state.promote_unit(196608, "PROMOTION_BATTLECRY")).startswith("PROMOTED|")
    assert asyncio.run(state.promote_unit(196608, "PROMOTION_BATTLECRY")).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions==1 and stored==0 and clears==0 and heals==0 and xp==0")


def test_order_comparison_shows_population_change_even_when_eligibility_stays_true():
    from test_decision_context import read

    before, after = (read(view="structured")[0] for _ in range(2))
    for frame, population in [(before, 5), (after, 4)]:
        conn = city_quote(f"city.GetPopulation=function()return {population} end")
        item, = options(conn, item_type="UNIT", item_name=UNIT)
        world, sections = frame["identity"], frame["sections"]
        sections["overview"]["data"]["num_cities"] = 1
        sections["cities"]["data"]["cities"].append(dict(
            city_id=65537, owner_id=world["player_id"], game_identity=[world["civilization"], world["seed"]],
            currently_building="nothing", population=population))
        sections["production_65537"] = dict(status="ready", data=[asdict(item)])
    change = observation_changes(before, after)["cities"]["65537"]["orders"]["changed"][UNIT]
    assert [rule["current"] for rule in change["population_rule"]] == [5, 4]
