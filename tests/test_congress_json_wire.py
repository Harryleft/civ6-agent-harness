import json

import pytest

from civ_api import lua as lq
from test_congress_proposals_lua import FAIR_KEY, ProposalConn


JSON_ROWS = [
    ["WC_COST_STATUS", "KNOWN"],
    ["WC_STATUS", True, 0, 25, 3, [2, 7, 15]],
    ["WC_RES", 13, "TEST", "Resolution", "YIELD", "Effect A", "Effect B", False, -1, "", ["0:YIELD_SCIENCE"], ""],
    ["WC_PROP", FAIR_KEY, "COMPETITION", "WC_EMERGENCY_WORLD_FAIR", 61, None, "NONE", -1,
     "Generic target -1", "World's Fair", "Competition description", "91", False, True, True, True, "", "",
     3, [2, 7, 15], "Competition", ""],
    ["WC_PROPOSAL_STATUS", "CHOICES"],
    ["WC_PROPOSAL_ERROR", ""],
]


def json_lines(rows, suffix=()):
    payload = json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))
    return [f"WC_STATUS|{payload}", *suffix]


def test_json_empty_and_malformed_proposals_keep_unknown_semantics():
    empty = json_lines([JSON_ROWS[0], JSON_ROWS[1], ["WC_PROPOSAL_STATUS", "EMPTY"], ["WC_PROPOSAL_ERROR", ""]])
    status = lq.parse_world_congress_response(empty)
    assert status.proposal_status == "EMPTY" and status.proposals == []
    malformed = lq.parse_world_congress_response(json_lines([JSON_ROWS[0], JSON_ROWS[1], ["WC_PROP", "truncated"]]))
    assert malformed.proposal_status == "UNKNOWN"
    assert malformed.proposal_error == "Malformed proposal row"
    with pytest.raises(ValueError, match="Expected one WC_STATUS JSON frame"):
        lq.parse_world_congress_response([*empty, *empty])


@pytest.mark.parametrize("field,value", [(12, None), (12, True), (13, 1), (14, "false"), (7, 3), (5, False)])
def test_proposals_cannot_offer_damaged_or_inconsistent_choices(field, value):
    rows = [list(r) for r in JSON_ROWS]
    rows[3][field] = value
    with pytest.raises(ValueError):
        lq.parse_world_congress_response(json_lines(rows))


@pytest.mark.parametrize("row,field,value", [
    (4, 1, "EMPTY"), (4, 1, "NOT_A_STAGE"), (5, 1, "Failed to read"), (5, 1, 1),
    (3, 4, True), (3, 10, 0), (3, 16, ["BOTH"]), (3, 21, False),
    (2, 10, ["0:Science", "0:Culture"]), (2, 10, ["invalid"]), (2, 10, ["-1:Science"]),
    (2, 7, True), (1, 1, False),
])
def test_congress_rejects_contradictions_even_at_constant_row_count(row, field, value):
    rows = [list(r) for r in JSON_ROWS]
    rows[row][field] = value
    with pytest.raises(ValueError):
        lq.parse_world_congress_response(json_lines(rows))


def test_eligibility_cannot_be_recovered_by_reordering_a_malformed_proposal():
    for rows in [JSON_ROWS, JSON_ROWS[::-1]]:
        status = lq.parse_world_congress_response(json_lines([["WC_PROP", "truncated"], *rows]))
        assert status.proposal_status == "UNKNOWN"
        assert status.proposal_error == "Malformed proposal row"
        assert status.proposals == []


def test_congress_does_not_offer_two_choices_for_one_native_pair():
    other = list(JSON_ROWS[3])
    other[1], other[3] = "OTHER_-1_NONE", "OTHER"
    with pytest.raises(ValueError):
        lq.parse_world_congress_response(json_lines([*JSON_ROWS, other]))


@pytest.mark.parametrize("record", [JSON_ROWS[4], JSON_ROWS[5], ["WC_PROPOSAL_STATUS"], ["WC_UNKNOWN"]])
def test_extra_or_truncated_proposal_headers_are_not_last_writer_wins(record):
    with pytest.raises(ValueError):
        lq.parse_world_congress_response(json_lines([*JSON_ROWS, record]))


@pytest.mark.parametrize("stage", ["NONE", "STAGE2", "RESOLUTION", "UNKNOWN"])
def test_only_phase_one_may_publish_new_resolution_choices(stage):
    phase = f"WC_PHASE|true|{stage}|237|NONE"
    with pytest.raises(ValueError):
        lq.parse_world_congress_response(json_lines(JSON_ROWS, [phase]))


@pytest.mark.parametrize("kind,targets", [
    ("PLAYER", ["64:Out of range"]), ("YIELD", ["0:  "]),
    ("YIELD", ["1:Science"]), ("BUILDING", ["0:Coal", "2:Oil"]),
])
def test_resolution_target_must_be_addressable_by_native_ballot(kind, targets):
    rows = [list(r) for r in JSON_ROWS]
    rows[2][4], rows[2][10] = kind, targets
    with pytest.raises(ValueError):
        lq.parse_world_congress_response(json_lines(rows))


def test_player_slots_are_not_dense_target_indices():
    rows = [list(r) for r in JSON_ROWS]
    rows[2][4], rows[2][10] = "PLAYER", ["0:Mali", "3:Spain"]
    assert lq.parse_world_congress_response(json_lines(rows)).resolutions


@pytest.mark.parametrize("phase", ["true|STAGE1", "false|RESOLUTION"])
def test_finished_receipt_requires_inactive_session_and_segment(phase):
    with pytest.raises(ValueError):
        lq.parse_congress_phase([f"WC_PHASE|{phase}|237|FINISHED"])
