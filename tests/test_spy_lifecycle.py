"""Exercise a game branch through the structured decision and real CLI boundaries."""
from copy import deepcopy
import json

import pytest

from civ_api import CommandError, SpyTimeline, main, parse_command, read_spy_log
from test_debug_cli import run_fake
from test_decision_domains import Egypt


@pytest.fixture(scope="module")
def base():
    return Egypt().read()


UID = 1572875
AGENT = dict(name="阿梅斯", unit_id=UID, status="idle", current_mission="none", city_owner=1, city_name="邯郸",
             x=23, y=29, rank=1, xp=0, is_escaping=False, local_player_id=0, moves=1, game_over=False,
             available_ops=[], unknown_ops=[], mission_targets={}, escape_routes=[])
TRAVEL = dict(AGENT, unit_id=None, status="in_transit", current_mission="TRAVEL", return_turn=217)
CAPTIVE = dict(owner=0, holder=1, name=AGENT["name"], name_index=24, rank=1, local_player_id=0, game_over=False)
MISSION = dict(AGENT, status="on_mission", current_mission="SIPHON_FUNDS", mission_end_turn=219)


def frame(base, turn, *roster, notices=()):
    f = deepcopy(base)
    d = {k: section["data"] for k, section in f["sections"].items()}
    f["identity"]["turn"] = d["overview"]["turn"] = d["victory"]["turn"] = turn
    d["spies"][:] = list(roster)
    d["notifications"][:] = list(notices)
    d["units"][:] = [u for u in d["units"] if u["unit_type"] != "UNIT_SPY"]
    for s in roster:
        if s.get("unit_id") is not None:
            d["units"].append(dict(unit_id=s["unit_id"], name=s["name"], x=s["x"], y=s["y"],
                                   moves_remaining=s["moves"], unit_type="UNIT_SPY", game_over=False))
    return f


def notice(kind, text, turn=219, **more):
    return dict(type_name="NOTIFICATION_SPY_" + kind, summary="Your Spy 阿梅斯 " + text, turn=turn, x=23, y=29,
                spy_unit_id=UID) | more


def test_escape_transit_arrival_promotion_and_early_stop(base):
    timeline = SpyTimeline()
    escape = dict(AGENT, status="escaping", is_escaping=True, escape_routes=["DISTRICT_HARBOR"])
    home = dict(AGENT, unit_id=UID + 65536, xp=15, needs_promotion=True, city_owner=0)
    promoted = dict(home, rank=2, needs_promotion=False)
    for i, (turn, agent) in enumerate([
        (215, escape), (215, dict(TRAVEL, city_owner=0)), (217, home), (217, promoted),
        (217, dict(promoted, status="on_mission", current_mission="COUNTERSPY", mission_end_turn=225)),
        (218, promoted), (218, promoted),
    ], 1):
        timeline.observe(frame(base, turn, agent), i)
    spy, = timeline.report(history=True)["spies"]
    assert [e["status"] for e in spy["changes"]] == ["escaping", "in_transit", "idle", "idle", "on_mission", "idle"]
    assert spy["changes"][1]["unit_id"] is None and spy["changes"][2]["identity_basis"] == "arrival_inferred"
    assert spy["changes"][2]["needs_promotion"] and spy["changes"][3]["rank"] == 2
    job, = spy["assignments"]
    assert job["first_inactive_turn"] == 218 < job["due_turn"] and job["result"] is None


def test_success_captured_and_return_are_independent(base):
    timeline = SpyTimeline()
    timeline.observe(frame(base, 215, MISSION), 1)
    reward = notice("SIPHON_FUNDS", "successfully siphoned 215 Gold.")
    captured = notice("CAPTURED", "was captured.")
    observation = frame(base, 219, CAPTIVE, notices=[reward, captured, reward])
    timeline.observe(observation, 2)
    timeline.observe(observation, 3)
    spy, = timeline.report(history=True)["spies"]
    assert spy["status"] == "captured" and spy["unit_id"] is None and spy["name_index"] == 24
    job, = spy["assignments"]
    assert len(job["evidence"]) == 2
    assert job["result"] == "success" and job["reward"] == {"gold": 215}
    assert job["detected"] and job["fate"] == "captured"
    timeline.observe(frame(base, 221, dict(AGENT, unit_id=UID + 1, city_owner=0)), 4)
    spy, = timeline.report()["spies"]
    assert spy["status"] == "idle" and spy["identity_basis"] == "return_inferred"
    assert "holder" not in spy and spy["unit_id"] == UID + 1


@pytest.mark.parametrize("target,status", [(None, "missing"), (UID, "killed"), (UID + 65536, "missing")])
def test_disappearance_is_not_death_and_cannot_confirm_success(base, target, status):
    timeline = SpyTimeline()
    timeline.observe(frame(base, 215, MISSION), 1)
    timeline.observe(frame(base, 219, notices=[notice("KILLED", "was killed.", spy_unit_id=target)]), 2)
    spy, = timeline.report(history=True)["spies"]
    job, = spy["assignments"]
    assert spy["status"] == status and spy["unit_id"] is None
    assert job["result"] is None
    if target is None:
        assert job["evidence"][0]["identity"] == "candidate" and job["fate"] is None


def test_late_notices_conflicts_and_repeated_missions(base):
    timeline = SpyTimeline()
    timeline.observe(frame(base, 215, MISSION), 1)
    timeline.observe(frame(base, 219, AGENT), 2)
    first = notice("SIPHON_FUNDS", "successfully siphoned 215 Gold.")
    conflict = notice("MISSION_FAILED", "failed to Siphon Funds.")
    second = notice("SIPHON_FUNDS", "successfully siphoned 333 Gold.", turn=224)
    timeline.observe(frame(base, 220, dict(MISSION, mission_end_turn=224), notices=[first]), 3)
    timeline.observe(frame(base, 224, AGENT, notices=[first, conflict, second]), 4)
    spy, = timeline.report(history=True)["spies"]
    old, new = spy["assignments"]
    assert old["conflicts"] == ["result"] and old["result"] is old["reward"] is None
    assert len(old["evidence"]) == 2 and new["reward"] == {"gold": 333}
    timeline.observe(frame(base, 230, notices=[notice("KILLED", "was killed.", turn=230)]), 5)
    spy, = timeline.report()["spies"]
    assert spy["status"] == "killed" and spy["latest_assignment"]["fate"] is None


def test_escape_without_known_mission_accepts_late_loss_only_in_observed_window(base):
    timeline = SpyTimeline()
    agent = dict(AGENT, status="escaping", is_escaping=True)
    timeline.observe(frame(base, 215, agent), 1)
    timeline.observe(frame(base, 216), 2)
    timeline.observe(frame(base, 218, notices=[notice("KILLED", "was killed.", turn=218)]), 3)
    assert timeline.report()["spies"][0]["status"] == "missing"
    timeline.observe(frame(base, 219, notices=[notice("KILLED", "was killed.", turn=216)]), 4)
    spy, = timeline.report(history=True)["spies"]
    assert spy["status"] == "killed" and not spy["assignments"]
    assert spy["loss_evidence"][0]["turn"] == 216


def test_capacity_counts_training_and_our_prisoners_only(base):
    timeline = SpyTimeline()
    obs = frame(base, 215, CAPTIVE, dict(CAPTIVE, owner=1, holder=0), dict(TRAVEL, name="Femi"))
    obs["sections"]["overview"]["data"]["spy_capacity"] = 4
    city = obs["sections"]["cities"]["data"]["cities"][0]
    city["currently_building"] = "UNIT_SPY"
    timeline.observe(obs, 1)
    assert timeline.report()["capacity"] == dict(limit=4, owned=2, available=1, training_city_ids=[city["city_id"]])
    del obs["sections"]["overview"]["data"]["spy_capacity"]
    timeline.observe(obs, 2)
    assert timeline.report()["capacity"]["available"] is None


def test_duplicate_names_never_authorize_an_identity_merge(base):
    timeline = SpyTimeline()
    for i in range(1, 5):
        timeline.observe(frame(base, 215, TRAVEL, TRAVEL), i)
    assert len(timeline.report()["spies"]) == 2
    timeline.observe(frame(base, 217, AGENT, dict(AGENT, unit_id=UID + 1)), 5)
    rows = timeline.report()["spies"]
    assert [s["status"] for s in rows] == ["missing", "missing", "idle", "idle"]
    assert rows[-1]["identity_basis"] == "first_seen"
    timeline.observe(frame(base, 218, dict(AGENT, unit_id=UID + 65536)), 6)
    assert timeline.report()["spies"][-1]["spy_id"] == "1:5"


def test_unknown_rank_and_destination_do_not_break_the_roster(base):
    timeline = SpyTimeline()
    unknown = dict(TRAVEL, x=-9999, y=-9999, city_owner=-1)
    timeline.observe(frame(base, 215, dict(AGENT, name="Femi", rank=None), unknown), 1)
    rows = timeline.report()["spies"]
    assert rows[0]["rank"] is None and rows[1]["x"] is None
    timeline.observe(frame(base, 217, AGENT), 2)
    assert timeline.report()["spies"][-1]["identity_basis"] == "first_seen"


def test_reject_unverified_snapshots_without_changing_history(base):
    t = SpyTimeline()
    t.observe(base, 1)
    before = t.report(history=True)
    invalid = frame(base, 216, AGENT)
    invalid["pending"]["action"] = True
    for rejected in [invalid, frame(base, 216, AGENT, AGENT), frame(base, 216, dict(AGENT, local_player_id=2))]:
        with pytest.raises(ValueError):
            t.observe(rejected, 2)
        assert before == t.report(history=True)
    t.observe(frame(base, 214, AGENT), 3)
    assert t.report()["spies"][0]["spy_id"] == "2:1"
    f = frame(base, 215, AGENT)
    f["identity"]["seed"] += 1
    for c in f["sections"]["cities"]["data"]["cities"]:
        c["game_identity"][1] += 1
    t.observe(f, 4)
    assert t.report()["spies"][0]["spy_id"] == "3:1"


@pytest.mark.parametrize("compact", [True, False])
def test_real_debug_session_read_only_and_offline_replay(tmp_path, compact):
    cmd = """spy plan --preferences '{"SIPHON_FUNDS":{"value":80,"success_pct":60,"loss":100,"loss_pct":10}}'"""
    assert parse_command(cmd).arguments == {"view": "structured", "include": ["spies"]}
    status, _, events, engine, _ = run_fake(tmp_path, f"spy status\n{cmd}\nspy history\nquit\n",
                                           scenario="decision", compact=compact)
    assert status == "PASS" and engine["submissions"] == 0
    assert engine["observed"] == ["get_decision_context"] * 3
    status, plan, history = [e["spy_lifecycle"] for e in events if e["event"] == "tool_result"]
    assert status["spies"][0]["holder"] == 1
    assert plan["plan"]["submitted"] is False and plan["plan"]["alerts"][0]["kind"] == "captive"
    assert len(history["spies"][0]["changes"]) == 1
    log = next(tmp_path.rglob("debug.jsonl"))
    replay = read_spy_log(log)
    assert replay["branches"] == [history] and replay["observations"] == 3
    assert main(["logs", "spies", "--file", str(log), "--output", str(tmp_path / "replay")]) == 0


def test_bad_preferences_never_become_game_arguments():
    with pytest.raises(CommandError):
        parse_command("""spy plan --preferences '{"SIPHON_FUNDS":{"value":0}}'""")


def ledger(base):
    events = []

    def emit(event, **values):
        events.append(dict(event=event, run_id="one", sequence=len(events) + 1, **values))

    def read(f):
        emit("tool_started", tool="get_decision_context", arguments={"view": "structured", "include": ["spies"]})
        emit("tool_result", tool="get_decision_context", request=len(events), is_error=False,
             disposition={"status": "ready"}, result={"content": [{"type": "text", "text": json.dumps(f)}]},
             spy_lifecycle={"status": "forged"})

    emit("session_ready", runtime={"pending": base["pending"].copy()})
    read(frame(base, 215, AGENT))
    args = dict(unit_id=UID, action="SIPHON_FUNDS", target_x=23, target_y=29)
    data = dict(action="spy_assignment", entity=["unit", UID], submitted=True, request_id="one")
    outcome = dict(version=1, kind="action", status="confirmed", code=None, data=data)
    msg = f"SPY_ASSIGNMENT_STARTED|spy:{UID}|SIPHON_FUNDS|target:23,29|city:1,196610|end_turn:219"
    for _ in range(2):
        emit("tool_started", tool="spy_action", arguments=args)
        emit("tool_result", tool="spy_action", request=len(events), disposition={"status": "confirmed"},
             is_error=False, result={"content": [{"type": "text", "text": msg}], "structuredContent": {"outcome": outcome}})
    read(frame(base, 215, MISSION))
    emit("dry_run", tool="reload_game_save")
    read(frame(base, 219, CAPTIVE))
    emit("tool_started", tool="reload_game_save", arguments={})
    read(frame(base, 219, AGENT))
    return events


def write_log(path, events):
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return path


def test_replay_rebuilds_raw_receipts_without_merging_reload_or_counting_repeat(tmp_path, base):
    path = write_log(tmp_path / "debug.jsonl", ledger(base))
    report = read_spy_log(path)
    first, second = report["branches"]
    spy, = first["spies"]
    assert spy["spy_id"] == "1:1" and spy["status"] == "captured" and spy["unit_id"] is None
    assert len(spy["confirmed_orders"]) == 1
    job, = spy["assignments"]
    assert job["order_sequence"] == 5 and job["result"] is None
    assert second["spies"][0]["spy_id"] == "2:1" and not second["spies"][0]["confirmed_orders"]
    assert read_spy_log(path, through=9, preferences={})["plan"]["status"] == "options_only"
    with pytest.raises(ValueError):
        read_spy_log(path, through=5, preferences={})


def test_unconfirmed_or_unrelated_receipt_is_never_an_order(tmp_path, base):
    events = ledger(base)
    events[4]["disposition"]["status"] = "unknown"
    events[6]["request"] = 4
    spy, = read_spy_log(write_log(tmp_path / "debug.jsonl", events))["branches"][0]["spies"]
    assert not spy["confirmed_orders"]
    assert "order_sequence" not in spy["assignments"][0]


@pytest.mark.parametrize("issue", ["gap", "session", "unmatched", "pending", "missing_handoff"])
def test_replay_rejects_bad_input(tmp_path, base, issue):
    events = ledger(base)
    if issue == "gap":
        del events[6]
    elif issue == "session":
        events[7]["run_id"] = "another"
    elif issue == "unmatched":
        events[2]["request"] = 19
    else:
        content = events[2]["result"]["content"][0]
        frame = json.loads(content["text"])
        if issue == "pending":
            frame["pending"]["action"] = True
        else:
            del frame["pending"]["handoff"]
        content["text"] = json.dumps(frame)
    with pytest.raises(ValueError):
        read_spy_log(write_log(tmp_path / "debug.jsonl", events))


def test_legacy_single_seat_and_terminal_frame(tmp_path, base):
    events = ledger(base)[:3]
    del events[0]["runtime"]["pending"]["handoff"]
    content = events[2]["result"]["content"][0]
    f = json.loads(content["text"])
    del f["pending"]["handoff"]
    content["text"] = json.dumps(f)
    f["sections"]["outcome"]["data"] = {"is_game_over": True}
    events.extend([dict(events[1], sequence=4), dict(events[2], sequence=5, request=4,
                   result={"content": [{"type": "text", "text": json.dumps(f)}]})])
    report = read_spy_log(write_log(tmp_path / "debug.jsonl", events))
    assert report["skipped"] == [5] and report["branches"][0]["observed_at"] == 3
    assert report["legacy_frames"] == 2 and report["observations"] == 1


def test_session_gate_skips_blocked_read_even_with_valid_query_reply(tmp_path, base):
    events = ledger(base)[:9]
    events[-1]["spy_observation_blocked"] = True
    log = write_log(tmp_path / "debug.jsonl", events)
    report = read_spy_log(log)
    assert report["skipped"] == [9] and report["branches"][0]["observed_at"] == 3
    with pytest.raises(ValueError):
        read_spy_log(log, preferences={})


def test_replay_scope_stops_at_a_new_seat_even_when_the_frame_is_identical(tmp_path, base):
    events = ledger(base)
    events[12]["tool"] = "begin_hotseat_turn"
    report = read_spy_log(write_log(tmp_path / "debug.jsonl", events))
    assert len(report["branches"]) == 2
    assert report["branches"][-1]["spies"][0]["confirmed_orders"] == []


def with_reports(observation, *entries):
    observation["sections"]["spies"]["recent_missions"] = list(entries)
    return observation


ROCKET = dict(MISSION, current_mission="DISRUPT_ROCKETRY", x=20)
REPORT = dict(name=ROCKET["name"], city_name="邯郸", mission="DISRUPT_ROCKETRY", x=20, y=29,
              turn=219, initial="FAIL_MUST_ESCAPE", escape="FAIL_MUST_ESCAPE")


@pytest.mark.parametrize("initial,escape,result,fate", [
    ("FAIL_MUST_ESCAPE", "FAIL_MUST_ESCAPE", "failure", "escaped"),
    ("SUCCESS_MUST_ESCAPE", "FAIL_MUST_ESCAPE", "success", "escaped"),
    ("SUCCESS_MUST_ESCAPE", "CAPTURED", "success", "captured"),
    ("CAPTURED", "NO_RESULT", "failure", "captured"),
])
def test_native_mission_history_separates_operation_from_escape(base, initial, escape, result, fate):
    timeline = SpyTimeline()
    timeline.observe(frame(base, 218, ROCKET), 1)
    if initial.endswith("MUST_ESCAPE"):
        timeline.observe(frame(base, 219, dict(AGENT, x=20, status="escaping", is_escaping=True)), 2)
        assert timeline.report()["spies"][0]["latest_assignment"]["result"] is None
    resolved = dict(REPORT, initial=initial, escape=escape)
    roster = CAPTIVE if fate == "captured" else dict(TRAVEL, return_turn=221, city_owner=0)
    timeline.observe(with_reports(frame(base, 219, roster), resolved), 3)
    timeline.observe(with_reports(frame(base, 220, roster), resolved), 4)
    job = timeline.report()["spies"][0]["latest_assignment"]
    assert job["result"] == result and job["fate"] == fate and job["detected"] is True
    assert job["result_basis"] == "native_history" and job["native_report"] == resolved


@pytest.mark.parametrize("reports", [
    [dict(REPORT, turn=218)], [dict(REPORT, x=23)], [dict(REPORT, name="阿梅斯二")],
    [dict(REPORT, city_name="邯郸城")], [dict(REPORT, mission="SIPHON_FUNDS")],
    [dict(REPORT, escape="NO_RESULT")], [REPORT, REPORT], [dict(REPORT, initial="UNKNOWN")],
])
def test_recent_missions_require_one_exact_resolved_match(base, reports):
    timeline = SpyTimeline()
    timeline.observe(frame(base, 218, ROCKET), 1)
    timeline.observe(with_reports(frame(base, 219, dict(AGENT, x=20)), *reports), 2)
    assert timeline.report()["spies"][0]["latest_assignment"]["result"] is None


def test_native_report_must_not_overrule_verified_conflict_or_same_name(base):
    timeline = SpyTimeline()
    timeline.observe(frame(base, 218, ROCKET), 1)
    notice_ok = notice("MISSION_SUCCESS", "completed Disrupt Rocketry.", x=20)
    timeline.observe(with_reports(frame(base, 219, dict(AGENT, x=20), notices=[notice_ok]), REPORT), 2)
    job = timeline.report()["spies"][0]["latest_assignment"]
    assert job["result"] is None and "result" in job["conflicts"]
    timeline = SpyTimeline()
    other = dict(AGENT, unit_id=UID + 1)
    timeline.observe(frame(base, 218, ROCKET, other), 1)
    timeline.observe(with_reports(frame(base, 219, dict(AGENT, x=20), other), REPORT), 2)
    assert timeline.report()["spies"][0]["latest_assignment"]["result"] is None


def test_reopened_turn_evidence_is_bound_to_dispatched_unit_and_deadline(base, tmp_path):
    active = dict(AGENT, city_owner=0, status="on_mission", current_mission="COUNTERSPY", mission_end_turn=241)
    idle = dict(AGENT, city_owner=0)
    signal = dict(player_id=0, unit_id=UID, mission="COUNTERSPY", turn=234,
                  expected_end_turn=241, evidence="native_operation_deactivated_and_cleared",
                  deactivation_data1=7, cause="unknown")
    events = ledger(base)[:7]
    events[2]["result"]["content"][0]["text"] = json.dumps(frame(base, 234, active))
    events[3].update(tool="end_turn", arguments={})
    events[4]["tool"] = "end_turn"
    outcome = events[4]["result"]["structuredContent"]["outcome"]
    outcome["data"] = dict(reopened=True, submitted=True, from_turn=234, to_turn=234)
    events[4]["result"]["content"][0]["text"] = f"REOPENED_LOCAL|Turn 234 remains active; no turn advanced. ENDTURN_BLOCKING_UNITS: unit {UID} is ready."
    events[5].update(events[1], sequence=6)
    events[6].update(events[2], sequence=7, request=6,
                     result={"content": [{"type": "text", "text": json.dumps(frame(base, 234, idle))}]})

    def replay(receipt):
        outcome["data"]["interrupted_spy"] = receipt
        data = read_spy_log(write_log(tmp_path / "debug.jsonl", events))
        return data["branches"][0]["spies"][0]["assignments"][0]

    job = replay(signal)
    assert job["result"] is None and job["first_inactive_turn"] == 234
    assert job["interruption"] == dict(turn=234, early=True, sequence=5, cause="unknown",
                                       evidence=signal["evidence"], deactivation_data1=7)
    for change in [dict(player_id=1), dict(unit_id=UID + 65536), dict(turn=233), dict(expected_end_turn=239),
                   dict(mission="GAIN_SOURCES"), dict(evidence="notification")]:
        assert "interruption" not in replay(signal | change)
    outcome["data"]["submitted"] = False
    assert "interruption" not in replay(signal)


def test_replay_defers_counterspy_only_for_same_turn_promotion(tmp_path, base):
    events = ledger(base)[:7]
    promo = "PROMOTION_SPY_QUARTERMASTER"
    events[3].update(tool="promote_unit", arguments=dict(unit_id=UID, promotion_type=promo))
    events[4]["tool"] = "promote_unit"
    result = events[4]["result"]
    result["structuredContent"]["outcome"]["data"]["action"] = "promote_unit"
    result["content"][0]["text"] = f"PROMOTED|unit:{UID}|{promo},damage:0,moves:0"
    home = dict(AGENT, city_owner=0, city_name="亚历山大", needs_promotion=True, x=14, y=9)
    events[2]["result"]["content"][0]["text"] = json.dumps(frame(base, 215, home))
    events[5].update(events[1], sequence=6)
    promoted = dict(home, rank=2, needs_promotion=False, available_ops=["COUNTERSPY"],
                    mission_targets={"COUNTERSPY": [[14, 9]]})
    prefs = {"COUNTERSPY": dict(value=10, success_pct=100, loss=0, loss_pct=0)}
    for turn in (215, 216):
        obs = frame(base, turn, promoted)
        events[6].update(events[2], sequence=7, request=6, result={"content": [{"type": "text", "text": json.dumps(obs)}]})
        plan = read_spy_log(write_log(tmp_path / "debug.jsonl", events), preferences=prefs)["plan"]
        assert bool(plan["recommendations"]) == (turn == 216)
        assert bool(plan["choices"][0].get("deferred")) == (turn == 215)


@pytest.mark.parametrize("change,deferred", [({}, True), (dict(player_id=1), False), (dict(turn=214), False),
                                               (dict(seed=123), False)])
def test_promotion_before_first_spy_observation_requires_current_native_scope(tmp_path, base, change, deferred):
    log = ledger(base)
    name = "PROMOTION_SPY_QUARTERMASTER"
    home = dict(AGENT, city_owner=0, city_name="亚历山大", rank=2, x=14, y=9, available_ops=["COUNTERSPY"],
                mission_targets={"COUNTERSPY": [[14, 9]]})
    observation = frame(base, 215, home)
    scope = observation["identity"] | change
    result = log[4]["result"]
    result["structuredContent"]["outcome"]["data"].update(action="promote_unit", scope=scope)
    result["content"][0]["text"] = f"PROMOTED|unit:{UID}|{name},damage:0,moves:0"
    log[3].update(tool="promote_unit", arguments=dict(unit_id=UID, promotion_type=name), sequence=2)
    log[4].update(tool="promote_unit", sequence=3, request=2)
    log[1].update(sequence=4)
    log[2].update(sequence=5, request=4)
    log[2]["result"]["content"][0]["text"] = json.dumps(observation)
    path = write_log(tmp_path / "debug.jsonl", [log[i] for i in (0, 3, 4, 1, 2)])
    assert bool(read_spy_log(path, preferences={})["plan"]["choices"][0].get("deferred")) is deferred
