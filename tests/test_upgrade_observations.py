"""Cross-check independent changes, including a stale treasury rate and official score."""
from copy import deepcopy

import pytest
from civ_api import observation_changes as changes
from test_influence_changes import pair


def payment(frame):
    return dict(partner_id=3, amount=4, direction="pay", duration=30,
                remaining_turns=30, enacted_turn=frame["identity"]["turn"])


def test_installment_order_does_not_matter_but_duplicate_terms_do():
    a, b = pair()
    pay = payment(a)
    receive = dict(pay, partner_id=1, direction="receive")
    left, right = (f["sections"]["overview"]["data"] for f in (a, b))
    left["gold_installments"] = [pay, receive]
    right["gold_installments"] = [receive, pay]
    assert not changes(a, b)["overview"]
    right["gold_installments"].append(pay)
    assert changes(a, b)["overview"]["gold_installments"] == [[receive, pay], [receive, pay, pay]]
    right["gold_installments"] = None
    assert "gold_installments" not in changes(a, b)["overview"]


@pytest.mark.parametrize("bad", [dict(remaining_turns=29), dict(partner_id=0), dict(amount=True)])
def test_impossible_installment_history_is_rejected(bad):
    a, b = pair()
    a["sections"]["overview"]["data"]["gold_installments"] = []
    b["sections"]["overview"]["data"]["gold_installments"] = [dict(payment(b), **bad)]
    with pytest.raises(ValueError):
        changes(a, b)


def test_unit_generation_and_per_unit_state_are_not_inferred_from_counts():
    a, b = pair()
    roster = b["sections"]["units"]["data"]
    unit = roster[0]
    uid = unit["unit_id"]
    roster.reverse()
    assert changes(a, b)["units"] == {}
    unit.update(can_upgrade=True, upgrade_target="UNIT_MODERN_AT", upgrade_cost=100, ready_to_move=False)
    delta = changes(a, b)["units"]["changed"][str(uid)]
    assert delta["upgrade_cost"] == [0, 100]
    assert delta["ready_to_move"] == [True, False]
    unit.update(unit_id=uid + 65536, unit_type="UNIT_MODERN_AT")
    delta = changes(a, b)["units"]
    assert delta == {"added": {str(uid+65536): "UNIT_MODERN_AT"}, "removed": {str(uid): "UNIT_AT_CREW"}}


@pytest.mark.parametrize("bad", ["duplicate", "wrong_slot", "missing"])
def test_corrupt_roster_cannot_prove_appearance_or_disappearance(bad):
    a, b = pair()
    rows = b["sections"]["units"]["data"]
    if bad == "duplicate":
        rows[1] = deepcopy(rows[0])
    elif bad == "wrong_slot":
        rows[0]["unit_index"] += 1
    else:
        rows.pop()
    with pytest.raises(ValueError):
        changes(a, b)


def test_era_score_and_current_research_eta_are_independent_of_official_score_and_target():
    a, b = pair()
    for frame, turns in [(a, 3), (b, 2)]:
        frame["sections"]["research"] = dict(status="ready", data=dict(
            current_research_turns=turns, current_civic_turns=turns+16, current_civic_progress_pct=40))
    before, after = (f["sections"]["overview"]["data"] for f in (a, b))
    before["era_score"], after["era_score"] = 18, 19
    delta = changes(a, b)
    assert delta["overview"] == {"era_score": [18, 19]}
    assert delta["research"] == {"current_research_turns": [3, 2], "current_civic_turns": [19, 18]}
    del b["sections"]["research"]
    assert "research" not in changes(a, b)
