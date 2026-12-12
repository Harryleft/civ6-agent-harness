import json

import pytest
from civ_api import lua as lq


def frame(prefix, rows):
    payload = json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))
    return [f"{prefix}|{payload}", lq.SENTINEL]


def policy_rows():
    return [
        ["GOV", "GOVERNMENT_TEST", "Test", 1],
        ["SLOT", 0, "SLOT_WILDCARD", "NONE", "Empty"],
        ["POLICY_PAYMENT", None, None, None],
        ["POLICY_PLAN", None, "OBSERVATION_UNAVAILABLE", None],
        ["POLICY_COVERAGE", 0, 1, 0, 0, 1],
        ["AVAIL", "POLICY_TEST", "Name", "Description", "SLOT_WILDCARD", None, None, "OBSERVATION_UNAVAILABLE"],
    ]


@pytest.mark.parametrize("index", range(6))
def test_policy_observation_cannot_drop_or_duplicate_a_row(index):
    rows = policy_rows()
    for corrupted in (rows[:index] + rows[index+1:], rows + [rows[index]]):
        with pytest.raises(ValueError):
            lq.parse_policies_response(frame("POLICY_JSON", corrupted))


@pytest.mark.parametrize("row,field,value", [(1, 1, False), (1, 1, 1), (2, 1, False),
                                            (4, 1, -1), (4, 2, True), (5, 6, "true")])
def test_policy_observation_rejects_invalid_cells(row, field, value):
    rows = policy_rows()
    rows[row][field] = value
    with pytest.raises(ValueError):
        lq.parse_policies_response(frame("POLICY_JSON", rows))


def test_policy_identity_cannot_repeat_even_with_consistent_totals():
    rows = policy_rows()
    rows[4][2] = 2
    with pytest.raises(ValueError):
        lq.parse_policies_response(frame("POLICY_JSON", rows + [rows[-1]]))


def test_typed_rows_keep_exact_optional_defaults():
    policy = lq.parse_policies_response(frame("POLICY_JSON", policy_rows()[::-1]))
    candidate = policy.available_policies[0]
    assert candidate.obsolete is None and candidate.can_use_now is None
    assert candidate.reason == "OBSERVATION_UNAVAILABLE"

    governors = lq.parse_governors_response(frame("GOVERNOR_JSON", [
        ["APPOINTED", "GOVERNOR_TEST", "Name", "Title", -1, "Unassigned", False, 0],
        ["GOV_PROMO", "GOVERNOR_TEST", "PROMOTION_TEST", "Base", "Description", 0, 0],
        ["AVAILABLE", "GOVERNOR_TEST", "Name", "Title", "", None],
    ]))
    assert governors.appointed[0].turns_to_establish == 0
    promotion = governors.available_to_appoint[0]
    assert promotion.description == "" and promotion.can_appoint is None
    assert promotion.base_ability == "Base" and promotion.base_ability_desc == "Description"
    appointed_promotion = governors.appointed[0].available_promotions[0]
    assert (appointed_promotion.level, appointed_promotion.column) == (0, 0)
    assert appointed_promotion.can_earn is None


def test_secret_society_cannot_be_stationed_in_a_city():
    from civ_api import narrate

    rows = [["APPOINTED", "GOVERNOR_VOIDSINGERS", "Voidsingers", "Society", -1, "Unassigned", False, 0, 0, True],
            ["APPOINTED", "GOVERNOR_THE_EDUCATOR", "Pingala", "Educator", -1, "Unassigned", False, 0, 0, False]]
    report = narrate.narrate_governors(lq.parse_governors_response(frame("GOVERNOR_JSON", rows)))
    assert "GOVERNOR_VOIDSINGERS) — City assignment unavailable" in report
    assert "GOVERNOR_THE_EDUCATOR) — Unassigned" in report
