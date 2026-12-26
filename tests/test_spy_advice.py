import pytest

from civ_api import advise_spies
from test_spy_station_scope import with_second_spy


def idle(uid, **targets):
    return dict(unit_id=uid, local_player_id=0, game_over=False, status="idle", is_escaping=False,
                city_owner=1, current_mission="none", available_ops=list(targets),
                mission_targets=targets, unknown_ops=[])


def estimate(value, success=100, loss=0, loss_pct=0):
    return dict(value=value, success_pct=success, loss=loss, loss_pct=loss_pct)


def test_spy_advice_without_estimates_never_invents_native_odds():
    frame = with_second_spy("COUNTERSPY", [14, 13]).read()
    advice = advise_spies(frame["sections"]["spies"]["data"])
    assert advice["status"] == "options_only" and advice["submitted"] is False
    assert advice["choices"] == [dict(unit_id=1179649, mission="COUNTERSPY",
                                      target=[14, 13], expected_value=None)]
    assert advice["missing_preferences"] == ["COUNTERSPY"]
    assert not advice["recommendations"] and advice["expected_value"] is None


def test_same_turn_promotion_defers_only_that_spys_counterspy_recommendation():
    targets = [[14, 9], [15, 10]]
    promoted = dict(idle(2097161, COUNTERSPY=targets, TRAVEL=[[23, 29]]), city_owner=0, moves=0)
    other = dict(idle(1769472, COUNTERSPY=targets), city_owner=0, moves=0)
    scores = {"COUNTERSPY": estimate(10), "TRAVEL": estimate(3)}
    plan = advise_spies([promoted, other], scores, promoted_this_turn=[2097161])
    assert [(o["unit_id"], o["mission"]) for o in plan["recommendations"]] == [
        (1769472, "COUNTERSPY"), (2097161, "TRAVEL")]
    assert [o["target"] for o in plan["choices"] if o.get("deferred")] == targets
    assert plan["expected_value"] == 13 and len(plan["alerts"]) == 1
    assert plan["alerts"][0]["kind"] == "counterspy_after_promotion"
    assert plan["alerts"][0]["unit_id"] == 2097161
    assert "next turn" in plan["alerts"][0]["message"]
    # Neither zero movement nor an older ID sharing the same slot proves promotion.
    for ids in ([], [2097161 - 65536]):
        assert advise_spies([promoted], scores, promoted_this_turn=ids)["expected_value"] == 10


def test_deferred_counterspy_is_still_visible_even_without_a_score():
    spy = dict(idle(2097161, COUNTERSPY=[[14, 9]]), city_owner=0)
    for scores in (None, {"COUNTERSPY": estimate(100)}):
        plan = advise_spies([spy], scores, promoted_this_turn={2097161})
        assert plan["recommendations"] == [] and plan["submitted"] is False
        assert plan["choices"][0]["deferred"] and len(plan["alerts"]) == 1


def test_joint_assignment_beats_local_best_and_is_order_independent():
    target = [[23, 29]]
    a = idle(11, LISTENING_POST=target, GAIN_SOURCES=target)
    b = idle(12, LISTENING_POST=target, TRAVEL=[[10, 8]])
    scores = {"LISTENING_POST": estimate(15, 80, 20, 10), "GAIN_SOURCES": estimate(9)}
    plan = advise_spies([a, b], scores)
    assert plan == advise_spies([b, a], scores)
    assert plan["status"] == "optimal" and plan["missing_preferences"] == ["TRAVEL"]
    assert plan["expected_value"] == 19 and plan["submitted"] is False
    assert plan["recommendations"] == [
        dict(unit_id=11, mission="GAIN_SOURCES", target=[23, 29], expected_value=9),
        dict(unit_id=12, mission="LISTENING_POST", target=[23, 29], expected_value=10),
    ]


def test_existing_assignment_blocks_only_the_same_exclusive_task_and_tile():
    a = idle(7, LISTENING_POST=[[3, 9], [3, 10]], NEUTRALIZE_GOVERNOR=[[3, 9]])
    b = dict(idle(8), status="on_mission", current_mission="LISTENING_POST", x=3, y=9)
    scores = {"LISTENING_POST": estimate(20), "NEUTRALIZE_GOVERNOR": estimate(10)}
    plan = advise_spies([a, b], scores)
    assert [(o["mission"], o["target"]) for o in plan["choices"]] == [
        ("LISTENING_POST", [3, 10]), ("NEUTRALIZE_GOVERNOR", [3, 9])]
    assert len(plan["recommendations"]) == 1 and plan["recommendations"][0]["target"] == [3, 10]


def test_avoid_negative_or_zero_expected_payoff_and_preserve_unknowns():
    spy = idle(1, GAIN_SOURCES=[[4, 5]], STEAL_TECH_BOOST=[[6, 7]])
    spy.update(unknown_ops=["LISTENING_POST"], needs_promotion=True)
    plan = advise_spies([spy], {
        "GAIN_SOURCES": estimate(5, 60, 3, 100), "STEAL_TECH_BOOST": estimate(5, 33, 10, 25),
        "LISTENING_POST": estimate(1000),
    })
    assert [o["expected_value"] for o in plan["choices"]] == [0, -0.85]
    assert plan["expected_value"] == 0 and plan["recommendations"] == []
    assert {a["kind"] for a in plan["alerts"]} == {"eligibility_unknown", "promotion_available"}


@pytest.mark.parametrize("values", [
    {"BOGUS": estimate(2)}, {"TRAVEL": estimate(5, 101)}, {"TRAVEL": estimate(False)},
    {"TRAVEL": estimate(5, loss=-1)}, {"TRAVEL": estimate(5, loss_pct=0.5)},
    {"TRAVEL": estimate(5, 90.0)}, {"TRAVEL": estimate(2**53)},
    {"TRAVEL": estimate(2, loss=float("inf"))}, {"TRAVEL": estimate(2, float("nan"))},
    {"TRAVEL": {"value": 10, "success_pct": 50}}, {"TRAVEL": dict(estimate(1), auto_send=True)}, [],
])
def test_invalid_estimate_is_rejected_even_without_spies(values):
    with pytest.raises(ValueError):
        advise_spies([], values)


def test_almost_equal_large_gains_and_losses_are_ranked_in_exact_units():
    value = 2**53 - 1
    spy = idle(0, TRAVEL=[[0, 1]], GAIN_SOURCES=[[1, 0]])
    plan = advise_spies([spy], {"TRAVEL": estimate(value, 99, value - 1, 99),
                               "GAIN_SOURCES": estimate(1, 98)})
    assert plan["lower"] == plan["upper"] == 99
    assert plan["expected_value"] == 0.99 and plan["recommendations"][0]["mission"] == "TRAVEL"


@pytest.mark.parametrize("spies", [
    [{}], [idle(3), idle(65539)], [idle(2), dict(idle(3), local_player_id=2)],
    [idle(1, TRAVEL=[[None, 1]])], [idle(1, TRAVEL=[[1]])], [idle(1, COUNTERSPY=[[0, 0]])],
    [dict(idle(1, TRAVEL=[[0, 0]]), unknown_ops=["TRAVEL"])],
    [dict(idle(1, TRAVEL=[[0, 0]]), mission_targets=None)],
])
def test_malformed_roster_never_supplies_an_order(spies):
    with pytest.raises(ValueError):
        advise_spies(spies, {"TRAVEL": estimate(1)})


def test_captives_and_travellers_are_not_candidates_and_escape_blocks_advice():
    agents = [dict(local_player_id=0, status="in_transit", unit_id=None, game_over=False),
              dict(local_player_id=0, owner=0, holder=1, name="哈马迪", name_index=24, game_over=False),
              idle(4, GAIN_SOURCES=[[1, 1]])]
    prefs = {"GAIN_SOURCES": estimate(7)}
    plan = advise_spies(agents, prefs)
    assert [o["unit_id"] for o in plan["recommendations"]] == [4]
    assert plan["alerts"][0]["kind"] == "captive"
    routes = ["DISTRICT_CITY_CENTER"]
    agents.append(dict(idle(5), status="escaping", is_escaping=True, escape_routes=routes))
    plan = advise_spies(agents, prefs)
    assert plan["status"] == "blocked" and not plan["recommendations"]
    assert dict(kind="escape_required", unit_id=5, routes=routes) in plan["alerts"]
    agents[-1] = dict(idle(5), status="unknown")
    assert advise_spies(agents, prefs)["status"] == "blocked"
    agents[-1] = dict(idle(5), game_over=True)
    closed = advise_spies(agents, prefs)
    assert closed["reason"] == "game_over" and closed["choices"] == []
