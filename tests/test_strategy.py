import json

import pytest

from scripts.civ_strategy.forecast import forecast
from scripts.civ_strategy.record import record, verify
from scripts.civ_strategy.replay import evaluate, replay
from scripts.civ_strategy.strategy import LAUNCH, assess
from test_planning import laser_frame


GOAL = dict(route="science", fallback="survival", milestone="launch", item=LAUNCH,
            reason="close science race", reconsider="war or slip")


def player(name, vp, speed):
    return dict(name=name, science_vp=vp, science_vp_needed=50, science_rate=speed)


def observation(turn, intel=()):
    return dict(turn=turn, ours="A", victory=None, cities=[], production={}, wars=None,
                intel=list(intel), intel_source=1 if intel else None, source={})


def test_rival_clocks_distinguish_native_speed_from_recent_progress():
    first, tracks = forecast(9, [player("A", 49, 1), player("B", 40, 1),
                                 player("C", 30, 4), player("D", 49, None)], "A", {})
    assert (first["rival"], first["deadline"], first["unclocked"]) == ("C", 5, ["D"])
    rivals = [player("B", 42, 2), player("C", 34, None)]
    second, _ = forecast(10, rivals, "A", tracks)
    b, c = second["clocks"]
    assert (b["fixed"], b["eta"], b["trend"]) == (4, 3, 1)
    assert (c["speed"], c["eta"], c["native"]) == (4, 4, False)
    for turn in (8, 9, 15):
        unknown, _ = forecast(turn, [rivals[1]], "A", tracks)
        assert unknown["deadline"] is None and unknown["unclocked"] == ["C"]


def test_forecasts_use_only_prefix_and_keep_late_intel_out_of_first_order():
    early = observation(20, [player("B", 44, 2)])
    later = observation(21, [player("B", 48, None)])
    prefix = list(replay([early]))
    assert list(replay([early, later]))[:1] == prefix
    assert prefix[0]["s2_all"] == 3 and prefix[0]["s3"]["deadline"] is None
    defeat = dict(turn=21, victory_type="VICTORY_TECHNOLOGY", is_defeat=True)
    report = evaluate({"01": [early, later], "02": [later]},
                      {"01": defeat, "02": dict(defeat, victory_type="Elimination")})
    assert report["traces"]["01"][1]["s2_all"] == 1
    assert report["traces"]["02"][0]["s2_all"] is None
    fixed = report["metrics"]["all"]["s0_fixed"]
    assert (fixed["n"], fixed["absolute"]) == (1, 1)
    assert report["metrics"]["all"]["s2_all"]["n"] == 2


def test_intent_persists_until_explicit_revision_and_rejects_stale_state():
    original = assess("S1", observation(50), intent=GOAL)
    due = assess("S1", dict(observation(60), wars=["B"]), original)
    assert {"review_due", "war"} <= set(due["events"])
    continued = assess("S1", observation(61), due)
    assert continued["intent"] == GOAL and "revise" not in continued["events"]
    change = assess("S1", observation(62), continued, dict(GOAL, route="survival", item="UNIT_SPEARMAN"))
    assert "revise" in change["events"]
    for version, obs in [("S1", observation(59)), ("S2", observation(61)),
                         ("S1", dict(observation(61), ours="B")), ("S4", observation(61))]:
        with pytest.raises(ValueError):
            assess(version, obs, due)


def test_unlock_is_not_launch_and_slack_accounts_for_queue_and_buffer():
    project = dict(project_type=LAUNCH, status="locked", has_tech=False, tech_prereq="TECH_SMART_MATERIALS")
    obs = dict(observation(30), victory=dict(players=[player("A", 0, 0), player("B", 38, 2)],
                                            space_projects=[project]),
               research=dict(available_techs=[dict(tech_type=project["tech_prereq"], turns=2)]))
    blocked = assess("S3", obs, intent=dict(GOAL, buffer=1))
    assert blocked["path"]["paths"]["unlock"]["duration"] == 2
    assert blocked["path"]["slack"] is None and blocked["status"] == "blocked"
    project.update(status="ready", has_tech=True)
    city = dict(city_id=7, currently_building="UNIT_BUILDER", production_turns_left=2)
    obs.update(turn=32, cities=[city], production={7: [dict(name=LAUNCH, turns=5)]})
    ready = assess("S3", obs, blocked)
    assert ready["path"]["slack"] == 0 and "no_margin" in ready["events"]
    assert ready["path"]["paths"]["finish_first:7"]["slack"] == -2
    assert ready["race"]["launch_scenario"]["arrival_at_one"] == 55
    city.update(currently_building=LAUNCH, production_turns_left=6)
    queued = assess("S3", dict(obs, turn=33, production={}), ready)
    assert queued["path"]["slack"] == -1 and {"slip", "executing", "late"} <= set(queued["events"])


def test_ledger_rechecks_ready_event_and_separates_identical_save_reload(tmp_path):
    log, ledger = tmp_path / "debug.jsonl", tmp_path / "ledger.jsonl"
    event = dict(event="tool_result", tool="get_decision_context", run_id="r", sequence=1,
                 disposition=dict(status="ready"), is_error=False,
                 result=dict(content=[dict(type="text", text=json.dumps(laser_frame(30)))]))

    def write(*events):
        log.write_text("\n".join(map(json.dumps, events)), encoding="utf-8")

    write(event)
    row = record(log, ledger, "S3", {}, GOAL)
    assert row["advisory"] and not row["submitted"] and row["science"]["upper"] == 18
    assert list(verify(log, ledger)) == [row]
    with pytest.raises(ValueError):
        record(log, ledger, "S3", {})
    load = dict(event="tool_result", tool="load_game_save", run_id="r", sequence=2)
    write(event, dict(load, event="dry_run"), dict(event, sequence=3))
    with pytest.raises(ValueError):
        record(log, ledger, "S2", {}, GOAL)
    second = record(log, ledger, "S3", {})
    assert second["state"]["intent"] == GOAL
    assert list(verify(log, ledger)) == [row, second]
    write(event, load, dict(event, sequence=3), dict(event, sequence=4))
    with pytest.raises(ValueError):
        record(log, ledger, "S3", {}, GOAL)
    with pytest.raises(ValueError):
        list(verify(log, ledger))
    write(dict(event, is_error=True, disposition=dict(status="blocked")))
    with pytest.raises(ValueError):
        next(verify(log, ledger))
    write(event)
    with pytest.raises(ValueError):
        list(verify(log, ledger))
