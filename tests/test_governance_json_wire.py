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
        ["STATUS", 1, 1, False], ["GOV_COVERAGE", 0, 0],
        ["APPOINTED", "GOVERNOR_TEST", "Name", "Title", -1, "Unassigned", False, 0],
        ["GOV_PROMO", "GOVERNOR_TEST", "PROMOTION_TEST", "Base", "Description", 0, 0],
        ["GOV_PROMO", "GOVERNOR_OTHER", "PROMOTION_OTHER", "Base", "Description", 0, 0],
        ["AVAILABLE", "GOVERNOR_OTHER", "Name", "Title", "", None],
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

    rows = [["STATUS", 2, 2, False], ["GOV_COVERAGE", 0, 0],
            ["APPOINTED", "GOVERNOR_VOIDSINGERS", "Voidsingers", "Society", -1, "Unassigned", False, 0, 0, True],
            ["APPOINTED", "GOVERNOR_THE_EDUCATOR", "Pingala", "Educator", -1, "Unassigned", False, 0, 0, False]]
    report = narrate.narrate_governors(lq.parse_governors_response(frame("GOVERNOR_JSON", rows)))
    assert "GOVERNOR_VOIDSINGERS) — City assignment unavailable" in report
    assert "GOVERNOR_THE_EDUCATOR) — Unassigned" in report


def governor_snapshot():
    from test_domain_batch import SAMPLE
    return json.loads(SAMPLE.with_name("DC313.txt").read_text(encoding="utf-8").split("|", 1)[1])["rows"]


def test_governor_snapshot_permutations_preserve_ownership_and_progress():
    rows = governor_snapshot()
    reordered = sorted(rows, key=lambda r: r[0] in ("APPOINTED", "AVAILABLE"))
    full = lq.parse_governors_response(frame("GOVERNOR_JSON", rows))
    assert full == lq.parse_governors_response(frame("GOVERNOR_JSON", reordered))
    assert len(full.appointed) == 5 and len(full.available_to_appoint) == 7
    assert full.appointed[3].neutralized_turns == 2 and full.appointed[0].assigned_city_owner == 4


@pytest.mark.parametrize("category,index,bad", [
    ("STATUS", 1, False), ("STATUS", 2, 16), ("STATUS", 3, 1),
    ("GOV_COVERAGE", 1, -1), ("GOV_COVERAGE", 2, True),
    ("APPOINTED", 4, 1.5), ("APPOINTED", 6, 1), ("APPOINTED", 7, 5),
    ("APPOINTED", 8, -2), ("APPOINTED", 9, "false"), ("APPOINTED", 10, 64),
    ("GOV_OWNED", 1, "GOVERNOR_THE_DEFENDER"), ("GOV_PROMO", 1, "UNKNOWN"),
    ("GOV_PROMO", 5, -1), ("GOV_PROMO", 7, "false"), ("AVAILABLE", 5, 1),
    ("AVAILABLE", 1, "GOVERNOR_THE_AMBASSADOR"),
])
def test_governor_substitutions_cannot_manufacture_authority(category, index, bad):
    rows = governor_snapshot()
    next(r for r in rows if r[0] == category)[index] = bad
    with pytest.raises(ValueError):
        lq.parse_governors_response(frame("GOVERNOR_JSON", rows))


def test_governor_snapshot_rejects_duplicate_or_conflicting_promotions():
    rows = governor_snapshot()
    own = next(r for r in rows if r[0] == "GOV_OWNED")
    for duplicate in [*rows, ["GOV_PROMO", *own[1:], True]]:
        with pytest.raises(ValueError):
            lq.parse_governors_response(frame("GOVERNOR_JSON", [*rows, duplicate]))


def test_governor_count_binds_the_full_native_payload():
    import asyncio
    from civ_api import GameState
    from test_governor_confirmation import GovernorConn
    conn = GovernorConn()
    conn.lua.execute("addGovernor(101)")
    asyncio.run(GameState(conn).get_governors(include_ineligible=True))
    payload = json.loads(next(x for x in conn.rows if x.startswith("GOVERNOR_JSON|")).split("|", 1)[1])
    for i in range(len(payload["rows"])):
        partial = payload["rows"][:i] + payload["rows"][i+1:]
        with pytest.raises(ValueError):
            lq.parse_governors_response(["GOVERNOR_JSON|" + json.dumps(dict(payload, rows=partial))])


@pytest.mark.parametrize("change", [
    "two_residents", "forbidden_city", "missing_owner", "no_titles",
    "unappointed_promotion", "second_base",
])
def test_governor_cross_row_conflicts_preserve_row_count(change):
    rows = governor_snapshot()
    assigned = [r for r in rows if r[0] == "APPOINTED"]
    candidate = next(r for r in rows if r[0] == "AVAILABLE")
    promo = next(r for r in rows if r[0] == "GOV_PROMO" and r[1] == candidate[1] and r[5] > 0)
    if change == "two_residents":
        assigned[1][4:6] = assigned[2][4:6]
    elif change == "forbidden_city":
        assigned[0][9] = True
    elif change == "missing_owner":
        assigned[0][10] = None
    elif change == "no_titles":
        candidate[5] = True
    elif change == "unappointed_promotion":
        promo.append(True)
    else:
        promo[5] = 0
    for order in (rows, rows[::-1]):
        with pytest.raises(ValueError):
            lq.parse_governors_response(frame("GOVERNOR_JSON", order))


@pytest.mark.parametrize("damage", [
    "unaffordable", "already_changed", "obsolete", "denied", "missing_unlock",
    "active_twice", "unspecified_slot", "conflicting_reason",
])
def test_policy_wire_checks_cross_row_permissions(damage):
    rows = policy_rows()
    rows[2] = ["POLICY_PAYMENT", 75, "GOLD", 80]
    rows[3] = ["POLICY_PLAN", True, "PAID_UNLOCK_REQUIRED", False]
    rows[4] = ["POLICY_COVERAGE", 1, 1, 0, 0, 0]
    rows[5][-3:] = [False, True, "GENERAL_CHECKS_PASSED"]
    assert lq.parse_policies_response(frame("POLICY_JSON", rows)).can_change_now
    if damage == "unaffordable":
        rows[2][-1] = 74
    elif damage == "already_changed":
        rows[2][1] = 0
        rows[3][2:] = ["GENERAL_CHECKS_PASSED", True]
    elif damage == "obsolete":
        rows[5][-3] = True
    elif damage == "denied":
        rows[3][1:3] = [False, "INACTIVE_TURN"]
    elif damage == "missing_unlock":
        rows[4][1] = 0
    elif damage == "active_twice":
        rows[0][-1] = 2
        rows[1][-2:] = ["POLICY_OTHER", "Other"]
        rows.append(["SLOT", 1, *rows[1][2:]])
    elif damage == "unspecified_slot":
        rows[1][2] = ""
    else:
        rows[5][-1] = "POLICY_LOCKED"
    with pytest.raises(ValueError):
        lq.parse_policies_response(frame("POLICY_JSON", rows))
