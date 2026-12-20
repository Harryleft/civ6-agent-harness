"""Two individually legal naval orders can compete for the last coal."""
import asyncio
from itertools import product

import pytest
from civ_api import GameState, planning, narrate
from test_decision_domains import Egypt
from test_purchase_quotes import QuoteConn
from test_unit_upgrade_hint import UpgradeHintConn


def fleet(stock, progress=0, buy=False):
    frame = Egypt().read()
    sections = frame["sections"]
    for i, city in enumerate((65536, 131073)):
        item = sections[f"production_{city}"]["data"][0].copy()
        item.update(category="UNIT", item_name="UNIT_IRONCLAD", is_repair=False, can_produce=True,
                    turns=5, production_progress=progress, purchase_cost_model="NO_COST_PROGRESSION",
                    strategic_cost=dict(resource="RESOURCE_COAL", amount=1, available=stock),
                    purchases=[dict(currency="YIELD_GOLD", cost=20, can_purchase=True,
                                    balance=sections["overview"]["data"]["gold"], visible=True, reasons=[])] if buy else [])
        sections[f"production_{city}"]["data"] = [item]
    return frame


def optimize(frame, *, buy=False, **values):
    return planning.optimize(frame, preferences=dict(replan=True, horizon=10, purchases=buy,
                                                    values=values or {"UNIT_IRONCLAD": 10}))


@pytest.mark.parametrize("stock", [0, 1, 2])
@pytest.mark.parametrize("buy", [True, False])
def test_common_budget_with_gold_and_production(stock, buy):
    result = optimize(fleet(stock, buy=buy), buy=buy)
    assert result["lower"] == result["upper"] == 10 * stock


def test_shared_stock_across_different_classes_and_different_costs():
    frame = fleet(2)
    ship = frame["sections"]["production_131073"]["data"][0]
    ship["item_name"] = "UNIT_BATTLESHIP"
    ship["strategic_cost"]["amount"] = 2
    for n in range(1, 5):
        for cid in (65536, 131073):
            frame["sections"][f"production_{cid}"]["data"][0]["strategic_cost"]["available"] = n
        plan = optimize(frame, UNIT_IRONCLAD=10, UNIT_BATTLESHIP=14)
        best = max(10*x + 14*y for x, y in product(range(2), repeat=2) if x + 2*y <= n)
        assert plan["upper"] == plan["lower"] == best


def test_invested_order_can_resume_without_new_stock_but_purchase_cannot():
    frame = fleet(0, progress=18, buy=True)
    plan = optimize(frame, buy=True)
    assert plan["lower"] == 20
    for action in plan["first_decisions"]:
        assert action["choice"].startswith("produce:")
    assert plan["budgets"]["RESOURCE_COAL"] == 0


@pytest.mark.parametrize("bad", [True, -1, 1.5, 2])
def test_stock_must_be_one_consistent_observation(bad):
    frame = fleet(1)
    frame["sections"]["production_131073"]["data"][0]["strategic_cost"]["available"] = bad
    with pytest.raises(ValueError):
        optimize(frame)


def test_upgrade_and_production_share_the_same_stock():
    frame = fleet(1)
    unit = frame["sections"]["units"]["data"][0]
    unit.update(can_upgrade=True, upgrade_cost=20, upgrade_target="UNIT_BATTLESHIP",
                upgrade_resource=dict(resource="RESOURCE_COAL", amount=1, available=1))
    plan = optimize(frame, buy=True, UNIT_BATTLESHIP=14, UNIT_IRONCLAD=10)
    assert plan["lower"] == plan["upper"] == 14
    assert plan["first_decisions"][0]["choice"] == "upgrade:UNIT_BATTLESHIP"


@pytest.mark.parametrize("patch", [
    "allowed=0", "allowed='false'", "unit.GetUpgradeCost=function()return nil end",
    "unit.GetUpgradeCost=function()error('unavailable')end", "unit.GetUpgradeCost=function()return -1 end",
    "GameInfo.Units[94].Index=12", "GameInfo.Units[94].UnitType='BUILDING_MONUMENT'",
    "GameInfo.Units_XP2={};unit.GetUpgradeResourceCost=function()return 7,3 end;"
    "GameInfo.Resources={[7]={Index=7,ResourceType='RESOURCE_IRON'}};"
    "Players[0].GetResources=function()return {GetResourceAmount=function()return 2 end}end",
])
def test_invalid_native_upgrade_cannot_be_recommended(patch):
    conn = UpgradeHintConn(patch)
    unit, = asyncio.run(GameState(conn).get_units())
    assert not unit.can_upgrade and not unit.upgrade_target


def test_upgrade_quote_preserves_stock_and_zero_gold():
    conn = UpgradeHintConn("""
unit.GetUpgradeCost=function()return 0 end
GameInfo.Units_XP2={};unit.GetUpgradeResourceCost=function()return 7,3 end
GameInfo.Resources={[7]={Index=7,ResourceType='RESOURCE_IRON'}}
Players[0].GetResources=function()return {GetResourceAmount=function()return 4 end}end
""")
    unit, = asyncio.run(GameState(conn).get_units())
    assert unit.can_upgrade and unit.upgrade_cost == 0
    assert unit.upgrade_resource == dict(resource="RESOURCE_IRON", amount=3, available=4)


def test_city_resource_cost_and_ongoing_consumption_are_different():
    conn = QuoteConn()
    conn.lua.execute("""
GameInfo.Units.UNIT_WARRIOR.StrategicResource='RESOURCE_IRON'
GameInfo.Resources={RESOURCE_IRON={Index=7,ResourceType='RESOURCE_IRON'}}
GameInfo.Units_XP2=rows({{UnitType='UNIT_WARRIOR',ResourceMaintenanceType='RESOURCE_OIL',ResourceMaintenanceAmount=1}})
local b=city:GetBuildQueue()
b.GetUnitResourceCost=function(_,index,formation)assert(index==11 and formation==0);return 10 end
city.GetBuildQueue=function()return b end
Players[0].GetResources=function()return {GetResourceAmount=function(_,idx)assert(idx==7);return 12 end}end
""")
    item, = asyncio.run(GameState(conn).list_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert item.strategic_cost == dict(resource="RESOURCE_IRON", amount=10, available=12)
    assert item.resource_upkeep == dict(resource="RESOURCE_OIL", amount=1)
    text = narrate.narrate_city_production([item])
    assert "10 RESOURCE_IRON" in text and "1 RESOURCE_OIL/turn" in text


def test_unknown_stock_is_not_an_unlimited_budget():
    frame = fleet(None)
    plan = optimize(frame)
    assert plan["status"] == "no_candidates"
    assert "RESOURCE_COAL" in plan["context"]["missing"]


def test_new_purchase_must_pay_while_resuming_a_ship_is_free():
    frame = fleet(1, progress=8, buy=True)
    plan = planning.optimize(frame, preferences=dict(replan=True, horizon=10, purchases=True,
                                                     values={"UNIT_IRONCLAD": 10}), focus="city:65536")
    actions = {row["choice"]: row for row in plan["alternatives"]}
    assert actions["buy:gold:UNIT:UNIT_IRONCLAD"]["spend_now"] == {"gold": 20, "RESOURCE_COAL": 1}
    assert actions["produce:UNIT:UNIT_IRONCLAD"]["spend_now"] == {}
