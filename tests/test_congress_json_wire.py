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
