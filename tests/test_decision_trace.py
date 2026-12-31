import json

import pytest

from scripts.civ_strategy import record
from scripts.civ_strategy.trace import trace
from test_strategy_audit import _session


def _sample(tmp_path, **options):
    transcript, ledger, _, turn, _ = _session(tmp_path, **options)
    return transcript, list(record.verify(transcript, ledger)), turn, list(map(json.loads, transcript.read_text().splitlines()))


def _save(path, events):
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")


def _turn(events, tool, status, data, message=""):
    seq = len(events) + 1
    outcome = dict(kind="action" if tool == "end_turn" else "query", version=1, status=status, data=data, code=None)
    result = dict(content=[dict(type="text", text=message)], structuredContent=dict(outcome=outcome, result=message))
    events.append(dict(event="tool_started", tool=tool, sequence=seq, run_id="test", arguments={}))
    events.append(dict(event="tool_result", tool=tool, sequence=seq+1, run_id="test", request=seq,
                       result=result, disposition=dict(status=status), is_error=False))


def test_trace_uses_only_the_requested_prefix_and_never_crosses_reload(tmp_path):
    path, rows, turn, events = _sample(tmp_path)
    assert not trace(path, rows, 4)["orders"]
    assert trace(path, rows, 5)["pending"] == [dict(request=5, tool="set_city_production", next_command="pending")]
    assert trace(path, rows, 6)["orders"][0]["readback"] is None
    report = trace(path, rows, 8)
    assert report["terminal"] is None and report["orders"][0]["readback_match"]
    assert trace(path, rows, 10)["terminal"]["is_defeat"] is True
    with pytest.raises(ValueError, match="branch"):
        trace(path, rows, 11)
    _save(path, events[:8])
    with pytest.raises(ValueError, match="Incomplete"):
        trace(path, rows, 10)
    with path.open("a", encoding="utf-8") as stream:
        stream.write("truncated next event")
    assert trace(path, rows, 8) == report


def test_trace_partial_turn_stays_bound_to_original_request_until_confirmation(tmp_path):
    path, rows, turn, events = _sample(tmp_path)
    events = events[:8]
    _turn(events, "end_turn", "unknown", dict(from_turn=turn, pending=True, next_command="turn status"))
    _turn(events, "get_turn_status", "unknown", dict(pending=True, next_command="popup dismiss"))
    _turn(events, "get_turn_status", "observed", dict(pending=True, phase="LOCAL_READY", next_command="turn end"))
    _turn(events, "end_turn", "confirmed", dict(from_turn=turn, to_turn=turn+1))
    _save(path, events)
    for seq, command in ((10, "turn status"), (12, "popup dismiss"), (14, "turn end")):
        report = trace(path, rows, seq)
        assert report["turn"] == turn
        assert report["pending"] == [dict(request=9, tool="end_turn", next_command=command)]
    report = trace(path, rows, 16)
    assert not report["pending"] and report["turn"] == turn+1
    assert report["orders"][0]["completed_turn"] is None


def test_trace_completion_needs_a_confirmed_order_and_unambiguous_event(tmp_path):
    path, rows, turn, events = _sample(tmp_path)
    events = events[:8]
    city = record.ready(events[7])["sections"]["cities"]["data"]["cities"][0]
    line = f"  >> {city['name']} finished building {city['currently_building']}. Now: nothing."
    _turn(events, "end_turn", "confirmed", dict(from_turn=turn, to_turn=turn+1),
          f"Turn {turn} -> {turn+1}\n\n== Events ==\n{line}")
    _save(path, events)
    order, = trace(path, rows, 10)["orders"]
    assert (order["completed_sequence"], order["completed_turn"]) == (10, turn+1)
    for message in (f"== Notifications ==\n{line}", f"\n== Events ==\n{line}\n{line}",
                    "\n== Events ==\n" + line.replace(city["name"], "Other")):
        events = events[:8]
        _turn(events, "end_turn", "confirmed", dict(from_turn=turn, to_turn=turn+1), message)
        _save(path, events)
        assert trace(path, rows, 10)["orders"][0]["completed_sequence"] is None


def test_trace_unknown_order_cannot_be_confirmed_by_queue_alone(tmp_path):
    path, rows, _, events = _sample(tmp_path, native="unknown")
    report = trace(path, rows, 8)
    assert report["orders"][0]["readback_match"] and report["orders"][0]["native"] == "unknown"
    assert report["pending"][0]["request"] == 5
    events[5]["request"] = 3
    _save(path, events)
    with pytest.raises(ValueError, match="Broken request"):
        trace(path, rows, 8)


def test_trace_accepts_compact_receipt_but_rejects_conflicting_text(tmp_path):
    path, rows, _, events = _sample(tmp_path)
    result = events[5]["result"]
    message = result["structuredContent"].pop("result")
    _save(path, events)
    assert trace(path, rows, 8)["orders"][0]["native"] == "confirmed"
    result["structuredContent"]["result"] = message + "|conflict"
    _save(path, events)
    with pytest.raises(ValueError, match="production receipt"):
        trace(path, rows, 8)


def test_trace_does_not_credit_an_unconfirmed_queue_change_or_cross_reopened_turn(tmp_path):
    path, rows, turn, events = _sample(tmp_path)
    events = events[:8]
    _turn(events, "end_turn", "confirmed", dict(from_turn=turn, to_turn=turn, reopened=True))
    _turn(events, "end_turn", "confirmed", dict(from_turn=turn, to_turn=turn+1),
          "Turn report\n== Events ==\n  >> City production queue changed; completion unconfirmed.")
    _save(path, events)
    assert trace(path, rows, 10)["turn"] == turn
    report = trace(path, rows, 12)
    assert report["turn"] == turn+1 and report["orders"][0]["completed_sequence"] is None


def test_trace_refusal_without_a_baseline_does_not_start_a_turn(tmp_path):
    path, rows, turn, events = _sample(tmp_path)
    events = events[:8]
    _turn(events, "end_turn", "not_submitted", dict(pending=False, submitted=False, from_turn=None))
    _save(path, events)
    report = trace(path, rows, 10)
    assert report["turn"] == turn and not report["pending"] and report["transition"] is None


def test_trace_keeps_turn_observations_separate_from_confirmation(tmp_path):
    path, rows, turn, events = _sample(tmp_path)
    events = events[:8]
    _turn(events, "end_turn", "unknown", dict(from_turn=turn, pending=True, submitted=True))
    text = f"UNKNOWN | observed_turn={turn+1} | pending=true"
    _turn(events, "get_turn_status", "unknown", dict(pending=True), text)
    _turn(events, "get_turn_status", "observed", dict(pending=True, observed_turn=turn), text)
    _turn(events, "get_turn_status", "unknown", dict(pending=True), text.replace(" | pending", ".5 | pending"))
    _save(path, events)
    assert trace(path, rows, 12)["turn"] == turn
    assert trace(path, rows, 12)["pending"][0]["observed_turn"] == turn+1
    assert trace(path, rows, 14)["pending"][0]["observed_turn"] == turn
    assert "observed_turn" not in trace(path, rows, 16)["pending"][0]


def test_trace_terminal_query_can_only_settle_original_turn_without_advancing(tmp_path):
    path, rows, turn, events = _sample(tmp_path)
    events = events[:8]
    _turn(events, "end_turn", "unknown", dict(from_turn=turn, pending=True, submitted=True))
    observed = dict(terminal=True, pending=True, is_defeat=True, phase="GAME_OVER",
                    observed_turn=turn, next_command="turn end")
    _turn(events, "get_turn_status", "observed", observed, "original")
    final = dict(terminal=True, is_defeat=True)
    _turn(events, "end_turn", "confirmed", final, "settled")
    _save(path, events)
    assert trace(path, rows, 12)["pending"][0]["request"] == 9
    report = trace(path, rows, 14)
    assert report["turn"] == turn and not report["pending"] and report["transition"] is None
    assert report["terminal"]["sequence"] == 12 and report["terminal"]["message"] == "original"
    for conflict in (dict(is_defeat=False), dict(from_turn=turn, to_turn=turn+1), dict(terminal=False)):
        trial = events[:12]
        _turn(trial, "end_turn", "confirmed", final | conflict)
        _save(path, trial)
        with pytest.raises(ValueError):
            trace(path, rows, 14)
    trial = events[:8]
    _turn(trial, "get_turn_status", "observed", observed)
    _turn(trial, "end_turn", "confirmed", final)
    _save(path, trial)
    with pytest.raises(ValueError):
        trace(path, rows, 12)


def test_trace_recovers_production_only_with_the_exact_action_confirmation(tmp_path):
    path, rows, _, events = _sample(tmp_path, native="unknown")
    action = dict(request_id="a" * 32, submitted=True, action="production", entity=["city", 65536])
    events[5]["result"]["structuredContent"]["outcome"]["data"] = action
    message = "PRODUCING|" + events[4]["arguments"]["item_name"]
    confirmation = dict(kind="action", version=1, status="confirmed", code=None, data=action, message=message)
    for change in (dict(data=action | dict(request_id="b" * 32)), dict(message=message + "_OTHER"),
                   dict(data=action | dict(entity=["city", 65537])), dict(code="ERROR"), {}):
        trial = events[:6]
        _turn(trial, "get_cities", "observed", dict(action_confirmation=confirmation | change))
        trial.extend([dict(events[6], sequence=9), dict(events[7], sequence=10, request=9)])
        _save(path, trial)
        report = trace(path, rows, 10)
        order, = report["orders"]
        assert order["sequence"] == 6 and order["readback"] == 10 and order["readback_match"]
        if change:
            assert report["pending"][0]["request"] == 5 and order["native"] == "unknown"
            assert not order.get("confirmation_sequence")
        else:
            assert not report["pending"] and order["native"] == "confirmed"
            assert order["confirmation_sequence"] == 8
