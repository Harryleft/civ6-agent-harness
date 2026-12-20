"""Endpoint comparisons use item, site and player identities, never native row order."""
from copy import deepcopy

import pytest

from civ_api import observation_changes as changes
from test_decision_domains import Egypt


def pair():
    a = Egypt().read()
    b = deepcopy(a)
    return a, b, b["sections"]["cities"]["data"]["cities"][0], b["sections"]["production_65536"]["data"]


def test_buying_land_can_change_eligibility_without_changing_the_queue():
    a, b, city, items = pair()
    for frame, allowed in [(a, False), (b, True)]:
        row = next(i for i in frame["sections"]["production_65536"]["data"] if i["item_name"] == "DISTRICT_HARBOR")
        row.update(can_produce=allowed, turns=1 if allowed else None)
    delta = changes(a, b)["cities"]["65536"]["orders"]["changed"]["DISTRICT_HARBOR"]
    assert delta == {"can_produce": [False, True], "turns": [None, 1]}
    del b["sections"]["production_65536"]
    assert not changes(a, b)["cities"]


def test_no_site_is_a_completion_until_observed_complete():
    a, b, city, items = pair()
    city["districts"].append("DISTRICT_HARBOR@16,11")
    started = changes(a, b)["cities"]["65536"]
    assert started == {"districts": {"added": ["DISTRICT_HARBOR@16,11"], "removed": []}}
    c = deepcopy(b)
    city["completed_districts"].append("DISTRICT_HARBOR@16,11")
    city["buildings"].append("SHIPYARD")
    items.pop()
    finished = changes(c, b)["cities"]["65536"]
    assert finished["completed_districts"]["added"] == ["DISTRICT_HARBOR@16,11"]
    assert finished["buildings"]["added"] == ["SHIPYARD"]
    assert len(finished["orders"]["removed"]) == 1
    city["completed_districts"] = None
    assert "completed_districts" not in changes(c, b)["cities"]["65536"]


def test_repair_instances_are_keyed_by_coordinates_and_quotes_by_currency():
    a, b, city, items = pair()
    for frame in (a, b):
        rows = frame["sections"]["production_65536"]["data"]
        row = next(i for i in rows if i["item_name"] == "DISTRICT_HARBOR")
        rows.extend(dict(row, is_repair=True, repair_x=x, repair_y=3, cost=20) for x in (2, 4))
    items[-1]["cost"] = 30
    buy = next(i for i in items if i["item_name"] == "UNIT_CULTIST")
    faith = next(q for q in buy["purchases"] if q["currency"] == "YIELD_FAITH")
    faith["cost"] += 10
    buy["purchases"].reverse()
    items.reverse()
    delta = changes(a, b)["cities"]["65536"]["orders"]["changed"]
    assert set(delta) == {"DISTRICT_HARBOR:repair@4,3", "UNIT_CULTIST"}
    assert delta["DISTRICT_HARBOR:repair@4,3"]["cost"] == [20, 30]
    assert delta["UNIT_CULTIST"]["purchases"]["YIELD_FAITH"]["cost"][1] == faith["cost"]


def test_power_and_growth_have_separate_signals_from_defense_and_repairs():
    a, b, city, items = pair()
    city["food_stored"] += 3
    city["wall_hp"] -= 2
    city["power"] = dict(free=0, required=2, temporary=0, fully_powered=False, by_project=False)
    city["occupied_repairs"] = city["pillaged_improvements"] = ["MINE@11,8"]
    city.update(attack_targets_known=False, attack_targets=[])
    a["sections"]["cities"]["data"]["cities"][0].update(
        attack_targets_known=True, attack_targets=["UNIT_INFANTRY@11,8(21hp)"], occupied_repairs=[], pillaged_improvements=[])
    delta = changes(a, b)["cities"]["65536"]
    assert {"wall_hp", "power", "food_stored", "occupied_repairs", "pillaged_improvements"} <= delta.keys()
    assert delta["attack_targets_known"] == [True, False] and "attack_targets" not in delta


def test_capacity_is_not_an_active_route_and_countdown_is_not_a_vote():
    a, b, city, items = pair()
    b["sections"]["trade"]["data"]["capacity"] += 1
    congress = b["sections"]["congress"]["data"]
    congress["turns_until_next"] -= 1
    congress["resolutions"].reverse()
    delta = changes(a,b)
    assert delta["trade"] == {"capacity":[2,3]}
    assert delta["congress"] == {"turns_until_next":[7,6]}
    del b["sections"]["trade"], b["sections"]["congress"]
    assert "trade" not in changes(a,b) and "congress" not in changes(a,b)


@pytest.mark.parametrize("damage", ["city", "duplicate", "category", "currency", "slot", "active", "victory"])
def test_ambiguous_identity_cannot_produce_a_report(damage):
    a, b, city, items = pair()
    sections = b["sections"]
    trade = sections["trade"]["data"]
    if damage == "city":
        sections["production_999"] = sections["production_65536"]
    elif damage == "duplicate":
        items.append(items[0])
    elif damage == "category":
        items[0]["category"] = "PROJECT"
    elif damage == "currency":
        q = next(i["purchases"] for i in items if i["purchases"])
        q.append(q[0])
    elif damage == "slot":
        trade["traders"] = [dict(unit_id=i, on_route=False) for i in [65537, 131073]]
    elif damage == "active":
        trade["active_count"] = 1
    else:
        players = sections["victory"]["data"]["players"]
        players.append(dict(players[0], score=0))
    with pytest.raises(ValueError):
        changes(a, b)
