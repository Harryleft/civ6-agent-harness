import json

import pytest

from scripts.civ_learn.production import BOW, CAMPUS
from scripts.civ_strategy import defense, record
from scripts.civ_strategy.audit import audit
from test_civ_learn import production_frame


SHA = "a" * 64


def _session(tmp_path, *, native="confirmed", item=CAMPUS, observed=CAMPUS):
    stream = []
    transcript, ledger = tmp_path / "debug.jsonl", tmp_path / "defense-2.jsonl"
    frame = production_frame()
    turn = frame["identity"]["turn"]

    def call(tool, status, data, **arguments):
        request = len(stream) + 1
        stream.append(dict(event="tool_started", tool=tool, sequence=request, run_id="test", arguments=arguments))
        if status == "ready":
            result = dict(content=[dict(type="text", text=json.dumps(data))])
        else:
            outcome = dict(kind="action", version=1, status=status, code=None, data=data)
            message = tool
            if tool == "set_city_production" and status == "confirmed":
                data.update(action="production", entity=["city", arguments["city_id"]], submitted=True)
                message = "PRODUCING|" + arguments["item_name"]
            result = dict(content=[dict(type="text", text=message)],
                          structuredContent=dict(outcome=outcome, result=message))
        stream.append(dict(event="tool_result", tool=tool, sequence=request + 1, run_id="test",
                           request=request, result=result, disposition=dict(status=status), is_error=False))

    def load():
        call("load_game_save", "confirmed", dict(turn=turn, checkpoint_verified=True, save_name="test"),
             expected_sha256=SHA, save_name="test")

    load()
    call("get_decision_context", "ready", frame)
    intent, prefs = defense.policy(frame, "S0", None)
    record.append(ledger, stream[-1], 2, "S0", prefs, intent)
    call("set_city_production", native, {}, city_id=65536, item_type=item.split("_")[0], item_name=item)
    frame["sections"]["cities"]["data"]["cities"][0].update(currently_building=observed, production_turns_left=4)
    if observed:
        call("get_decision_context", "ready", frame)
        call("end_turn", "confirmed", dict(terminal=True, is_defeat=True, victory_type="Elimination"))
    else:
        call("end_turn", "confirmed", dict(from_turn=turn, to_turn=turn + 1))
        frame["identity"]["turn"] += 1
        for section in ("overview", "victory"):
            frame["sections"][section]["data"]["turn"] += 1
        frame["sections"]["cities"]["data"]["cities"][0]["currently_building"] = item
        call("get_decision_context", "ready", frame)
    load()
    call("set_city_production", "confirmed", {}, city_id=65536, item_type="UNIT", item_name=BOW)
    transcript.write_text("".join(json.dumps(e) + "\n" for e in stream))
    return transcript, ledger, "S0", turn, SHA


def test_verified_order_uses_nonledger_readback_and_stops_at_replacement(tmp_path):
    args = _session(tmp_path)
    report = audit(*args)
    assert report["decisions"] == [4] and report["terminal"]["sequence"] == 10
    assert report["terminal"]["is_defeat"] and not report["censored"]
    order, = report["orders"]
    assert order["match"] and order["native"] == "confirmed" and order["readback_match"]
    assert [order[k] for k in ("advice", "sequence", "readback")] == [4, 6, 8]
    with pytest.raises(ValueError, match="checkpoint"):
        audit(*args[:-1], "b" * 64)
    with pytest.raises(ValueError, match="version"):
        audit(*args[:2], "S2", *args[3:])
    ledger = args[1]
    row = json.loads(ledger.read_text())
    row["solver"]["first_decisions"][0]["choice"] = "produce:UNIT:" + BOW
    ledger.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="Decision mismatch"):
        audit(*args)


def test_submission_and_observed_queue_are_separate_from_planner_match(tmp_path):
    report = audit(*_session(tmp_path, native="unknown", item=BOW))
    order, = report["orders"]
    assert order["native"] == "unknown" and order["match"] is False and order["readback_match"] is False


def test_confirmation_from_a_different_city_is_not_order_evidence(tmp_path):
    args = _session(tmp_path)
    transcript = args[0]
    events = list(map(json.loads, transcript.read_text().splitlines()))
    events[5]["result"]["structuredContent"]["outcome"]["data"]["entity"][1] += 1
    transcript.write_text("\n".join(map(json.dumps, events)))
    with pytest.raises(ValueError, match="production receipt"):
        audit(*args)


def test_next_turn_readback_cannot_repair_missing_evidence(tmp_path):
    report = audit(*_session(tmp_path, observed=None))
    assert report["censored"] and report["terminal"] is None and report["end"] == report["start"] + 1
    order, = report["orders"]
    assert order["readback"] is order["readback_match"] is None


def test_active_advisor_rejects_reload_before_writing_another_order(tmp_path):
    from scripts.civ_strategy.branch import Branch

    transcript, ledger, version, start, sha = _session(tmp_path)
    events = list(map(json.loads, transcript.read_text().splitlines()))
    transcript.write_text("".join(json.dumps(e) + "\n" for e in events[:4]))
    advisor = Branch(transcript, tmp_path, version, "defense", start, sha)
    initial = ledger.read_bytes()
    with transcript.open("a") as stream:
        for e in events[:4]:
            e["sequence"] += 4
            if "request" in e:
                e["request"] += 4
            print(json.dumps(e), file=stream)
    with pytest.raises(ValueError, match="branch"):
        advisor.consult(events[3])
    assert ledger.read_bytes() == initial


def test_advisor_reads_new_observations_and_rejects_stale_ones(tmp_path):
    from scripts.civ_strategy.branch import Branch

    transcript, ledger, version, start, sha = _session(tmp_path)
    events = list(map(json.loads, transcript.read_text().splitlines()))
    transcript.write_text("".join(json.dumps(e) + "\n" for e in events[:4]))
    advisor = Branch(transcript, tmp_path, version, "defense", start, sha)
    with transcript.open("a") as stream:
        for e in events[4:8]:
            print(json.dumps(e), file=stream)
    with pytest.raises(ValueError, match="branch"):
        advisor.consult(events[3])
    assert advisor.consult(events[7])["sequence"] == 8
    assert [r["sequence"] for r in record.verify(transcript, ledger, defense.policy)] == [4, 8]

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    advisor = Branch(transcript, fresh, version, "defense", start, sha)
    with pytest.raises(ValueError, match="branch"):
        advisor.consult(events[3])
    assert not list(fresh.iterdir())
    assert advisor.consult(events[7])["sequence"] == 8
