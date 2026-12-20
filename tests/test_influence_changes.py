"""Differences of ready decisions describe visible endpoints, never the fate of a missing spy."""
from copy import deepcopy

import pytest

from civ_api import observation_changes as changes
from test_decision_domains import Egypt


def pair():
    a = Egypt().read()
    return a, deepcopy(a)


def test_effective_influence_and_inventory_can_change_independently():
    a, b = pair()
    old, new = [x["sections"]["envoys"]["data"] for x in (a, b)]
    old["city_states"][0]["known_rival_envoys"] = {"1":19, "2":0}
    cs = new["city_states"][0]
    cs["known_rival_envoys"] = {"1":16, "3":2}
    assert changes(a,b)["envoys"] == {"city_states":{"4":{"known_rival_envoys":{"1":[19,16]}}}}
    new["tokens_available"] -= 1
    cs["effective_envoys"] += 2
    delta = changes(a, b)["envoys"]
    assert delta["tokens_available"] == [17,16]
    assert delta["city_states"]["4"]["effective_envoys"] == [9,11]
    cs["known_rival_envoys"] = None
    assert "known_rival_envoys" not in changes(a,b)["envoys"]["city_states"]["4"]


def test_spy_promotion_then_loss_of_on_map_id_with_same_name():
    a, b = pair()
    spy, = b["sections"]["spies"]["data"]
    spy.update(rank=2, moves=0, needs_promotion=False)
    assert changes(a,b)["spies"]["on_map"]["1572875"]["rank"] == [1,2]
    spy.update(unit_id=None, status="in_transit")
    assert changes(a,b)["spies"] == {"missing_on_map_ids":[1572875], "new_on_map_ids":[]}
    spy.update(unit_id=1638411, status="idle")
    assert changes(a,b)["spies"] == {"missing_on_map_ids":[1572875], "new_on_map_ids":[1638411]}


@pytest.mark.parametrize("damage", ["owner", "duplicate", "invalid_count", "local_rival", "duplicate_city_state"])
def test_mixed_or_ambiguous_observations_cannot_prove_a_change(damage):
    a,b = pair()
    spies = b["sections"]["spies"]["data"]
    states = b["sections"]["envoys"]["data"]["city_states"]
    if damage == "owner":
        spies[0]["local_player_id"] = 1
    elif damage == "duplicate":
        spies.append(dict(spies[0]))
    elif damage == "invalid_count":
        states[0]["effective_envoys"] = True
    elif damage == "local_rival":
        states[0]["known_rival_envoys"] = {"0":9}
    else:
        states.append(dict(states[0]))
    with pytest.raises(ValueError):
        changes(a,b)


def test_unrequested_sections_are_not_a_roster_of_zero():
    frame = Egypt().read()
    del frame["sections"]["envoys"], frame["sections"]["spies"]
    result = changes(Egypt().read(), frame)
    assert "envoys" not in result and "spies" not in result


def test_pact_war_compares_by_player_not_row_order_and_never_promotes_unseen_contacts():
    a, b = pair()
    contacts = b["sections"]["diplomacy"]["data"]
    contacts.reverse()
    for row in contacts:
        if row["player_id"] in (2, 3):
            row.update(diplomatic_state="WAR", is_at_war=True, grievances=-100, available_actions=[])
        else:
            row["available_actions"].reverse()
    delta = changes(a, b)["diplomacy"]["players"]
    assert set(delta) == {"2", "3"} and delta["2"]["is_at_war"] == [False, True]
    assert delta["3"]["grievances"][1] == -100
    contacts[0]["has_met"] = False
    assert "3" not in changes(a,b)["diplomacy"]["players"]
