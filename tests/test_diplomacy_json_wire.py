import json

import pytest

from civ_api import (
    parse_diplomacy_response,
    parse_diplomacy_sessions,
)


def envelope(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))]


def test_json_identity_conflicts_and_malformed_session_rows_keep_error_reasons():
    rows = envelope("DIPLOMACY_JSON", [
        ["CIV", 1, "Egypt", "Cleopatra", True, False, "NEUTRAL", 0, 1, False, False, False, False],
        ["IDENTITY", 1, "CIVILIZATION_EGYPT", "LEADER_CLEOPATRA"],
        ["IDENTITY", 1, "CIVILIZATION_EGYPT", "LEADER_CLEOPATRA_ALT"],
    ])
    rival, = parse_diplomacy_response(rows)
    assert rival.civilization_type is None and rival.leader_type is None
    incomplete = envelope("DIPLOMACY_SESSION_JSON", [["CONTEXT", "NONE", "NO_OPEN_SESSION"]])
    assert parse_diplomacy_sessions(incomplete).reason == "INCOMPLETE_RESPONSE"
    malformed = envelope("DIPLOMACY_SESSION_JSON", [
        ["CONTEXT", "INCOMING", "CURRENT_INCOMING_VIEW"], ["ITEM", 1], ["CONTEXT_COMPLETE"],
    ])
    assert parse_diplomacy_sessions(malformed).reason == "MALFORMED_RESPONSE"


@pytest.mark.parametrize("payload", [
    '{"schema_version":1,"rows":[],"rows":[]}',
    '{"schema_version":1,"rows":[NaN]}',
    '{"schema_version":1,"rows":{}}',
])
def test_malformed_session_json_is_incomplete_not_an_absent_session(payload):
    context = parse_diplomacy_sessions(["DIPLOMACY_SESSION_JSON|" + payload])
    assert context.status == "UNKNOWN" and context.reason == "INCOMPLETE_RESPONSE"
    assert context.sessions == context.deals == []


def incoming(*items):
    return [
        ["CONTEXT", "INCOMING", "CURRENT_INCOMING_VIEW"],
        ["SESSION", 71, 1, "Egypt", "Cleopatra", "", "", "", False],
        ["DEAL", 1, "Egypt", "Cleopatra"],
        ["ITEM", 1, "THEM", "GOLD", "Gold", 9, 0],
        *items, ["CONTEXT_COMPLETE"],
    ]


@pytest.mark.parametrize("row, column, value", [
    (1, 1, True), (1, 2, 1.5), (1, 8, 0), (2, 2, "Other"),
    (3, 2, "OTHER"), (3, 5, 9.5), (3, 6, -1), (3, 4, None),
])
def test_incoming_malformed_field_cannot_become_an_actionable_offer(row, column, value):
    rows = incoming()
    rows[row][column] = value
    ctx = parse_diplomacy_sessions(envelope("DIPLOMACY_SESSION_JSON", rows))
    assert ctx.status == "UNKNOWN" and not ctx.deals and not ctx.sessions


@pytest.mark.parametrize("index", [1, 2, 4, None])
def test_extra_rows_cannot_overwrite_or_hide_part_of_the_current_offer(index):
    rows = incoming()
    rows.insert(2 if index == 1 else 3, rows[index] if index else ["UNSEEN", 1])
    ctx = parse_diplomacy_sessions(envelope("DIPLOMACY_SESSION_JSON", rows))
    assert ctx.status == "UNKNOWN" and not ctx.sessions and not ctx.deals


def test_mutual_agreements_require_one_exact_counterpart_and_preserve_gold_flows():
    from civ_api import narrate

    ours = ["ITEM", 1, "US", "AGREEMENT", "Borders", 0, 9]
    theirs = ["ITEM", 1, "THEM", "AGREEMENT", "Borders", 0, 9]
    rows = incoming(["ITEM", 1, "US", "GOLD", "Gold", 2, 0],
                    ours, theirs, theirs, [*ours[:-1], 30])
    ctx = parse_diplomacy_sessions(envelope("DIPLOMACY_SESSION_JSON", rows))
    text = narrate.narrate_pending_deals(ctx)
    assert "+ Gold x9" in text and "- Gold x2" in text
    assert text.count("= Borders for 9 turns") == 1
    assert "+ Borders for 9 turns" in text and "- Borders for 30 turns" in text
