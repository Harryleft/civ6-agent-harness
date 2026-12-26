"""Offline optimality oracles and the real debug protocol over an isolated fake."""
import copy
from itertools import product
import json
from pathlib import Path
import random

import pytest

from civ_api import planning, parse_command, main, CommandError
from test_decision_domains import Egypt
from test_debug_cli import run_fake, MOVE

EXAMPLES = Path(__file__).parents[1] / "docs" / "planning"


def example(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


def brute_force(spec):
    # One shared opening, then either one or two possible observed signals.
    a, b, c = [g["options"] for g in spec["groups"]]
    labels = [w["signals"][0] for w in spec["worlds"]]
    best = None
    for opening, left, right, final_l, final_r in product(a, b, b, c, c):
        gains = []
        for i, signal in enumerate(labels):
            chosen = (opening, left, final_l) if signal == "L" else (opening, right, final_r)
            if any(sum(o["cost"][k] for o in chosen) > n for k, n in spec["budgets"].items()):
                break
            gains.append(sum(o["gain"][i] for o in chosen))
        else:
            w = [world["weight"] for world in spec["worlds"]]
            score = {"worst": min(gains), "expected": sum(x*y for x, y in zip(gains, w)),
                     "coverage": sum(y for x, y in zip(gains, w) if x >= 9)}[spec["metric"]]
            best = score if best is None else max(best, score)
    return best


@pytest.mark.parametrize("metric", ["worst", "expected", "coverage"])
def test_interrupted_and_exact_search_against_independent_oracle(metric):
    rng = random.Random(612)
    for trial in range(50):
        spec = dict(kind="portfolio", metric=metric, budgets={"a": trial % 7, "b": 5},
                    worlds=[dict(name=str(i), signals=[signal], weight=i+1)
                            for i, signal in enumerate(("L", "R", "L"))],
                    groups=[dict(name=str(i), stage=min(i, 1), options=[
                        dict(name=str(j), gain=[rng.randrange(8) for _ in range(3)],
                             cost=dict(a=rng.randrange(4), b=rng.randrange(3))) for j in range(3)])
                            for i in range(3)])
        if metric == "coverage":
            spec.update(target=9)
        best = brute_force(spec)
        for budget in (1, 8, 19, 1000):
            result = planning.optimize(spec, nodes=budget)
            assert result["nodes"] <= budget
            if best is not None:
                assert result["upper"] >= best
                if result["lower"] is not None:
                    assert result["lower"] <= best
                    # Reconstruct the policy using only observed signal prefixes.
                    for i, world in enumerate(spec["worlds"]):
                        policy = [step for step in result["policy"] if step["history"] in ([], world["signals"])]
                        actions = [g["options"][int(p["choice"])] for g, p in zip(spec["groups"], policy, strict=True)]
                        assert sum(o["gain"][i] for o in actions) == result["scenarios"][i]["gain"]
                        for key, cap in spec["budgets"].items():
                            assert sum(o["cost"][key] for o in actions) <= cap
            if result["status"] == "optimal" or budget == 1000:
                assert result["lower"] == result["upper"] == best
                assert result["status"] == ("infeasible" if best is None else "optimal")


def test_conditional_plan_and_information_value():
    spec = example("signals")
    result = planning.optimize(spec, compare=True)
    assert result["lower"] == 2 and result["blind"]["upper"] == 1
    assert result["information_value"] == {"lower": 1, "upper": 1, "denominator": 2}
    assert result["first_decisions"] == []
    spec["worlds"][1]["signals"] = spec["worlds"][0]["signals"]
    assert planning.optimize(spec)["upper"] == 1


def test_science_deadline_and_early_stop():
    model = example("science")
    result = planning.optimize(model)
    assert result["target"] == 21 and result["lower"] == 2
    model["horizon"] = 3
    assert planning.optimize(model)["upper"] == 0
    model["projects"][0]["options"][0]["ready"] = -1
    with pytest.raises(ValueError):
        planning.optimize(model)


def test_congress_interleaved_targets_and_budget():
    spec = example("council")
    result = planning.optimize(spec)
    assert result["lower"] == result["upper"] == 2
    assert all(w["spent"]["favor"] <= 219 for w in result["scenarios"])
    spec["reserve"] = 219
    assert planning.optimize(spec)["upper"] == 0


def test_egypt_exact_balance_and_shared_limits():
    frame = Egypt().read()
    # Exercise exact arithmetic with a fixed-price control. Real Cultists
    # increase in price after a purchase (HO48, HO51, HO68).
    for cid in (65536, 131073):
        item = next(i for i in frame["sections"][f"production_{cid}"]["data"] if i["item_name"] == "UNIT_CULTIST")
        item["purchase_cost_model"] = "NO_COST_PROGRESSION"
    prefs = dict(values={"UNIT_CULTIST": 10}, purchases=True, reserve={"faith": 1500})
    result = planning.optimize(frame, preferences=prefs)
    assert result["lower"] == result["upper"] == 10
    prefs["reserve"]["faith"] = 1496
    assert planning.optimize(frame, preferences=prefs)["lower"] == 20
    prefs["caps"] = {"UNIT_CULTIST": 1}
    assert planning.optimize(frame, preferences=prefs)["lower"] == 10


@pytest.mark.parametrize("corrupt", [
    lambda d: d["pending"].update(turn=True),
    lambda d: d["checks"].update(income=False),
    lambda d: d["sections"]["overview"]["data"].update(turn=214),
    lambda d: d["sections"]["victory"]["data"].update(turn=215.5),
    lambda d: d["sections"]["outcome"].update(data={"winner": 2}),
    lambda d: d["sections"]["cities"]["data"]["cities"][0].update(owner_id=1),
    lambda d: d["sections"]["cities"]["data"]["cities"][1].update(game_identity=["other", 123]),
    lambda d: d["sections"].update(production_123={"status": "ready", "data": []}),
    lambda d: d.update(presentation={"mode": "delta"}),
])
def test_invalid_frame_cannot_generate_advice(corrupt):
    frame = Egypt().read()
    corrupt(frame)
    with pytest.raises(ValueError):
        planning.optimize(frame)


def test_debug_structured_read_no_writes(tmp_path):
    line = """game plan --preferences '{"horizon":8}'"""
    assert parse_command(line).arguments == {"view": "structured", "include": ["research"]}
    status, _, events, engine, _ = run_fake(tmp_path, line+"\nquit\n", scenario="decision")
    assert status == "PASS" and engine["observed"] == ["get_decision_context"]
    assert engine["submissions"] == 0
    event, = [r for r in events if r["event"] == "tool_result"]
    assert event["plan"]["status"] == "no_candidates"
    assert event["plan"]["context"]["horizon"] == 8
    assert "plan" not in event["result"]
    assert planning.read_source(next(tmp_path.rglob("debug.jsonl")), event["sequence"])["status"] == "ready"


def test_game_plan_scores_current_choices_without_submitting(tmp_path):
    line = """game plan --focus tech --nodes 100 --preferences '{"replan":true,"values":{"TECH_MINING":7,"TECH_POTTERY":9}}'"""
    _, _, events, engine, _ = run_fake(tmp_path, line+"\nquit\n", scenario="decision", compact=True)
    advice, = [e["plan"] for e in events if "plan" in e]
    assert advice["proven_best"] == ["choose:TECH_POTTERY"]
    assert advice["lower"] == advice["upper"] == 9
    assert engine["submissions"] == 0


def test_game_plan_focus_reads_city_once_without_sending_solver_controls():
    intent = parse_command("game plan --city 1 2 --focus city:2 --option hold --nodes 7")
    assert intent.arguments == {"view":"structured", "include":["research", "trade", "spies"], "city_ids":[1, 2]}
    assert parse_command("game plan --focus city:2").arguments["city_ids"] == [2]


@pytest.mark.parametrize("args", ["--focus city:bad", "--focus invalid", "--nodes 0", "--option hold", "--execute"])
def test_game_plan_rejects_invalid_controls(args):
    with pytest.raises(CommandError):
        parse_command("game plan " + args)


def test_debug_pending_blocks_even_advisory(tmp_path):
    _, _, events, engine, _ = run_fake(tmp_path, MOVE+"game plan\npending\nquit --abandon\n")
    event, = [e for e in events if e.get("tool") == "get_decision_context" and e["event"] == "tool_result"]
    assert event["plan"]["status"] == "blocked"
    assert "get_decision_context" not in engine["observed"]


def test_offline_cli_contract(tmp_path, capsys):
    args = ["plan", str(EXAMPLES / "signals.json"), "--compare", "--output", str(tmp_path/"out")]
    assert main(args) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["mode"] == "offline" and receipt["data"]["information_value"]["lower"] == 1
    source = tmp_path/"bad.json"
    source.write_text('{"kind":"race","kind":"turn"}')
    assert main(["plan", str(source), "--output", str(tmp_path/"bad")]) == 2
    assert json.loads(capsys.readouterr().out)["errors"][0]["code"] == "INVALID_JSON"


def test_science_earliest_and_minimum_against_every_subset():
    frame = Egypt().read()
    data = frame["sections"]
    me = data["victory"]["data"]["players"][0]
    assert me["player_id"] == 0
    rng = random.Random(33)
    for _ in range(60):
        start, speed = rng.randrange(1, 30), rng.randrange(1, 6)
        me.update(science_vp=start, science_vp_needed=33.5, science_rate=speed)
        times = []
        for city in data["cities"]["data"]["cities"]:
            times.append(rng.randrange(1, 6))
            city["currently_building"] = "PROJECT_TERRESTRIAL_LASER"
            city["production_turns_left"] = times[-1]
        cap = rng.randrange(5)
        result = planning.optimize(frame, preferences={"station_cap": cap, "horizon": 5})
        clock = result["context"]["science"]
        feasible = []
        for subset in product([False, True], repeat=4):
            if sum(subset) > cap:
                continue
            d = start
            for t in range(1, 35):
                d += speed + sum(active and eta < t for active, eta in zip(subset, times))
                if d >= 33.5:
                    feasible.append((t, sum(subset)))
                    break
        assert (clock["lower"], clock["min_stations_for_earliest"]) == min(feasible)
        assert clock["upper"] == clock["lower"]
        assert clock["min_stations_for_horizon"] == min((c for t, c in feasible if t <= 5), default=None)


def test_replan_priorities_and_uncertain_outcomes():
    frame = Egypt().read()
    prefs = {"replan": True, "horizon": 6, "caps": {"UNIT_BUILDER": 1},
             "worlds": [{"name": "a"}, {"name": "b"}], "metric": "worst",
             "values": {"UNIT_BUILDER": [4, 0], "UNIT_SETTLER": [0, 5]}}
    plan = planning.optimize(frame, preferences=prefs)
    assert plan["upper"] == plan["lower"] == 4
    assert len(plan["first_decisions"]) == 2


def test_uncertain_queue_and_changed_quote():
    frame = Egypt().read()
    city = frame["sections"]["cities"]["data"]["cities"][0]
    city["currently_building"] = "QUEUE_CURRENT_ITEM_UNKNOWN"
    result = planning.optimize(frame, preferences={"values": {"UNIT_BUILDER": 9}, "replan": True})
    assert result["context"]["warnings"]
    assert all(step["group"] != "city:65536" for step in result["policy"])
    items = frame["sections"]["production_131073"]["data"]
    quote = next(q for i in items for q in i["purchases"] if q["can_purchase"])
    quote["balance"] -= 1
    with pytest.raises(ValueError, match="quote"):
        planning.optimize(frame, preferences={"purchases": True, "values": {"UNIT_CULTIST": 1}})


def test_tampered_envelope_and_unresolved_search():
    frame = Egypt().read()
    envelope = {"content": [{"type": "text", "text": json.dumps(frame)}],
                "structuredContent": {"outcome": {"kind": "query", "status": "ready", "data": copy.deepcopy(frame),
                                                   "code": None, "version": 1}}}
    assert planning.frame_from_result(envelope) == json.loads(json.dumps(frame))
    envelope["structuredContent"]["outcome"]["data"]["identity"]["turn"] += 1
    with pytest.raises(ValueError):
        planning.frame_from_result(envelope)
    result = planning.optimize(example("science"), nodes=1)
    assert result["status"] == "budget" and result["lower"] is None
    assert not result["policy"] and result["upper"] == 2


def test_shared_group_can_encode_exclusive_tiles_and_quotas():
    result = planning.optimize(example("allocation"))
    assert result["lower"] == result["upper"] == 17
    assert result["scenarios"][0]["spent"]["tile"] == 1
    assert result["scenarios"][0]["spent"]["gold"] <= 100


def test_tech_prerequisite_and_signals_do_not_rewrite_the_opening():
    model = example("signals")
    group = model["groups"][0]
    group["options"][1]["requires"] = {"research": "writing"}
    group["options"][2]["requires"] = {"research": "pottery"}
    opening = {"name": "research", "options": [
        {"name": "writing", "gain": 0}, {"name": "pottery", "gain": 0}]}
    model["groups"].append(opening)
    result = planning.optimize(model, compare=True)
    assert result["upper"] == 1 and result["unmet_prerequisites"] > 0
    assert result["information_value"]["upper"] == 0
    opening["stage"] = 1
    with pytest.raises(ValueError, match="earlier"):
        planning.optimize(model)
    model["groups"].reverse()
    assert planning.optimize(model)["upper"] == 2


def test_1000_cell_ballot_reproduces_independent_research_counts():
    model = example("council")
    grid = list(product(range(1, 11), repeat=3))
    model["worlds"] = [dict(name=str(cell), signals=["low" if cell[2] <= 6 else "high"]) for cell in grid]
    for i, issue in enumerate(model["issues"]):
        issue.update(stage=1, alternatives=issue["alternatives"][:1])
        if i < 3:
            issue["alternatives"][0]["threshold"] = [cell[i] for cell in grid]
    result = planning.optimize(model, compare=True)
    assert result["lower"] == result["upper"] == 790
    assert result["blind"]["lower"] == result["blind"]["upper"] == 648
    assert result["information_value"] == {"lower": 142, "upper": 142, "denominator": 1000}
    assert [row["name"] for row in result["scenarios"]] == [str(cell) for cell in grid]
    assert result["nodes"] <= 20000
    assert not result["first_decisions"]


@pytest.mark.parametrize("metric,expected", [("worst", 2), ("expected", 19)])
def test_unequal_history_weights_and_shared_cutoff(metric, expected):
    spec = example("signals")
    spec.pop("target")
    spec.update(metric=metric)
    spec["worlds"][0]["weight"] = 3
    spec["worlds"][1]["weight"] = 1
    spec["groups"][0]["options"][1]["gain"] = [5, 0]
    spec["groups"][0]["options"][2]["gain"] = [0, 4]
    if metric == "worst":
        spec["groups"][0]["options"][2]["gain"] = [0, 2]
    for budget in range(1, 10):
        result = planning.optimize(spec, nodes=budget)
        assert result["nodes"] <= budget and result["upper"] >= expected
        if result["lower"] is not None:
            assert result["lower"] <= expected
    assert result["lower"] == result["upper"] == expected


def test_unplaced_district_cannot_beat_real_production_with_a_placeholder_eta():
    frame = Egypt().read()
    row = frame["sections"]["production_65536"]["data"][0]
    row.update(category="DISTRICT", item_name="DISTRICT_SPACEPORT", can_produce=True,
               turns=1, cost=1, base_cost=1800, is_repair=False, repair_x=None, repair_y=None)
    prefs = {"replan": True, "values": {"DISTRICT_SPACEPORT": 30}}
    plan = planning.optimize(frame, preferences=prefs)
    assert plan["first_decisions"] == []
    assert "DISTRICT_SPACEPORT" in plan["context"]["district_sites_to_verify"]["65536"]
    assert dict(group="city:65536", action="DISTRICT_SPACEPORT",
                reason="verify_placement") in plan["context"]["omissions"]
    row.update(is_repair=True, repair_x=10, repair_y=5)
    assert planning.optimize(frame, preferences=prefs)["first_decisions"][0]["choice"].endswith(":repair@10,5")


def test_focus_reallocates_the_other_city_and_bounds_cost_of_choice():
    result = planning.optimize(example("allocation"), focus="city A")
    by_name = {row["choice"]: row for row in result["alternatives"]}
    assert by_name["repair"]["lower"] == 17
    assert by_name["repair"]["scenarios"][0]["spent"]["gold"] == 90
    assert by_name["purchase shared tile"]["policy"][-1]["choice"] == "save"
    assert by_name["purchase shared tile"]["loss"] == [7, 7]
    assert by_name["wait"]["loss"] == [8, 8]
    assert result["proven_best"] == ["repair"]
    narrow = planning.optimize(example("allocation"), focus="city A", options=["wait", "purchase shared tile"])
    assert narrow["upper"] == 10 and narrow["proven_best"] == ["purchase shared tile"]
    assert narrow["omitted"] == ["repair"]


def test_focus_honors_dependencies_and_does_not_peek():
    model = example("allocation")
    model["groups"][1]["options"][1]["requires"] = {"city A": "repair"}
    result = planning.optimize(model, focus="city A")
    assert result["alternatives"][0]["status"] == "infeasible"
    assert result["alternatives"][0]["loss"] is None
    with pytest.raises(ValueError):
        planning.optimize(example("signals"), focus="assign")
    for options in (["missing"], ["repair", "repair"], []):
        with pytest.raises(ValueError):
            planning.optimize(model, focus="city A", options=options)


def test_focus_budget_is_shared_and_intervals_cover_exhaustive_answers():
    for budget in range(3, 18):
        result = planning.optimize(example("allocation"), focus="city A", nodes=budget)
        assert result["nodes"] <= budget and result["upper"] >= 17
        for row, optimum in zip(result["alternatives"], [10, 17, 9], strict=True):
            assert row["upper"] >= optimum
            if row["lower"] is not None:
                assert row["lower"] <= optimum
                assert row["loss"][0] <= 17-optimum <= row["loss"][1]
            else:
                assert row["loss"] is None and row["choice"] not in result["proven_best"]
    with pytest.raises(ValueError):
        planning.optimize(example("allocation"), focus="city A", nodes=2)


def test_focus_cli_and_native_resource_units(tmp_path, capsys):
    assert main(["plan", str(EXAMPLES / "allocation.json"), "--focus", "city A",
                 "--option", "repair", "--option", "wait", "--output", str(tmp_path/"out")]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["proven_best"] == ["repair"] and data["submitted"] is False
    prefs = dict(values={"UNIT_CULTIST": 10}, purchases=True, reserve={"faith": 1500})
    result = planning.optimize(Egypt().read(), preferences=prefs, focus="city:65536")
    purchase = next(r for r in result["alternatives"] if r["choice"].startswith("buy:faith"))
    assert purchase["quoted_turns"] == 0 and purchase["spend_now"]["faith"] > 0
    assert purchase["spend_now"]["faith"] * result["context"]["units_per_resource"]["faith"] == (
        purchase["scenarios"][0]["spent"]["faith"])


def test_observations_reject_branch_changes_and_compare_projected_finish(tmp_path, capsys):
    old = Egypt().read()
    city = old["sections"]["cities"]["data"]["cities"][0]
    city.update(currently_building="BUILDING_LIBRARY", production_turns_left=4,
                loyalty=5.0625, loyalty_per_turn=-6.140625)
    new = copy.deepcopy(old)
    new["identity"]["turn"] += 1
    for key in ("overview", "victory"):
        new["sections"][key]["data"]["turn"] += 1
    new["sections"]["cities"]["data"]["cities"][0].update(queue_size=3, production=1, loyalty=7.671875, loyalty_per_turn=2.609375)

    def decision(seq, frame):
        return dict(event="tool_result", tool="get_decision_context", run_id="run", sequence=seq,
                    is_error=False, disposition={"status": "ready"},
                    result={"content": [{"type": "text", "text": json.dumps(frame)}]})

    log = tmp_path/"debug.jsonl"
    middle = dict(sequence=2, run_id="run", event="command")
    def write(*events):
        log.write_text("".join(json.dumps(e)+"\n" for e in events))

    first, last = decision(1, old), decision(3, new)
    write(first, middle, last)
    assert main(["plan", str(log), "--sequence", "3", "--previous-sequence", "1",
                 "--output", str(tmp_path/"out")]) == 0
    observations = json.loads(capsys.readouterr().out)["data"]["observations"]
    assert observations["cities"]["65536"]["queue_size"] == [None, 3]
    assert observations["cities"]["65536"]["projected_finish_shift_turns"] == 1
    delta = observations["cities"]["65536"]
    assert delta["loyalty_error_vs_frozen_rate"] == 7.671875
    assert [r["turns_to_zero_at_current_rate"] for r in delta["loyalty_window"]] == [1, None]
    write(first, dict(middle, event="dry_run", tool="reload_game_save"), last)
    assert planning.read_pair(log, 1, 3)[1] == observations
    for between in ([], [middle, middle], [dict(middle, tool="reload_game_save")], [dict(middle, run_id="other")]):
        write(first, *between, last)
        with pytest.raises(ValueError):
            planning.read_pair(log, 1, 3)
    write(decision(1, new), middle, decision(3, old))
    with pytest.raises(ValueError):
        planning.read_pair(log, 1, 3)


def test_debug_focus_does_not_reach_transport(tmp_path):
    line = """game plan --focus tech --nodes 7"""
    assert parse_command(line).arguments == {"view": "structured", "include": ["research"]}
    _, _, events, engine, _ = run_fake(tmp_path, line+"\nquit\n", scenario="decision")
    assert engine["observed"] == ["get_decision_context"] and engine["submissions"] == 0
    plan, = [e["plan"] for e in events if "plan" in e]
    assert plan["status"] == "no_candidates" and plan["preferences"] == {}


@pytest.mark.parametrize("metric", ["expected", "coverage", "worst"])
def test_conditional_choice_loss_against_oracle(metric):
    rng = random.Random(42)
    for _ in range(12):
        spec = dict(kind="portfolio", metric=metric, budgets={"gold": 5},
                    worlds=[dict(name=str(i), signals=[sig], weight=i+1)
                            for i, sig in enumerate(("L", "R", "L"))],
                    groups=[dict(name=str(i), stage=min(i, 1), options=[
                        dict(name=str(j), gain=[rng.randrange(8) for _ in range(3)],
                             cost=dict(gold=rng.randrange(4))) for j in range(3)])
                            for i in range(3)])
        if metric == "coverage":
            spec["target"] = 9
        best = brute_force(spec)
        values = []
        for choice in spec["groups"][0]["options"]:
            restricted = copy.deepcopy(spec)
            restricted["groups"][0]["options"] = [choice]
            values.append(brute_force(restricted))
        for limit in (18, 51, 1000):
            res = planning.optimize(spec, focus="0", nodes=limit)
            assert res["nodes"] <= limit
            for row, value in zip(res["alternatives"], values, strict=True):
                if row["loss"] is not None:
                    assert row["loss"][0] <= best-value <= row["loss"][1]
                if limit == 1000:
                    assert row["lower"] == row["upper"] == value
                    if value is not None:
                        assert row["loss"] == [best-value, best-value]


def test_turn_rechecks_missionary_identity_and_ignores_misleading_flip_countdown():
    frame = Egypt().read()
    sections = frame["sections"]
    city = sections["cities"]["data"]["cities"][0]
    city.update(loyalty=7.671875, loyalty_per_turn=2.609375, turns_to_loyalty_flip=36)
    unit = sections["units"]["data"][0]
    unit.update(unit_type="UNIT_MISSIONARY", religion="RELIGION_PROTESTANTISM")
    review = planning.optimize(frame, preferences={"intended_religion": "RELIGION_TAOISM"})["context"]
    assert review["recheck"]["loyalty"][str(city["city_id"])]["turns_to_zero_at_current_rate"] is None
    assert review["recheck"]["spread_units"][0]["alignment"] == "mismatch"
    assert any("mismatch" in w for w in review["warnings"])
    assert planning.optimize(frame)["context"]["recheck"]["spread_units"][0]["alignment"] == "unknown"
    unit["religion"] = "RELIGION_TAOISM"
    review = planning.optimize(frame, preferences={"intended_religion": "RELIGION_TAOISM"})["context"]
    assert review["recheck"]["spread_units"][0]["alignment"] == "match"


def test_rival_threshold_warns_only_for_known_enabled_religious_victory():
    frame = Egypt().read()
    v = frame["sections"]["victory"]["data"]
    rival = dict(v["players"][0], player_id=42, name="rival", religion_civilizations=3.0,
                 religion_civilizations_required=4.0, culture_visiting=9, culture_required=22)
    v.update(players=[v["players"][0], rival], enabled_known=True,
             enabled_victories=["VICTORY_RELIGIOUS", "VICTORY_CULTURE"])
    context = planning.optimize(frame)["context"]
    assert context["clocks"][1]["culture_gap"] == 13
    assert context["clocks"][1]["religion_gap"] == 1
    assert any("player 42" in w for w in context["warnings"])
    for count in (None, -1, True, 3.5):
        rival["religion_civilizations"] = count
        assert "religion_gap" not in planning.optimize(frame)["context"]["clocks"][1]
    rival["religion_civilizations"] = 3
    v["enabled_known"] = False
    assert "religion_gap" not in planning.optimize(frame)["context"]["clocks"][1]


@pytest.mark.parametrize("status", ["pending", "unavailable", "settled"])
def test_game_plan_does_not_score_during_journal_recovery(tmp_path, monkeypatch, status):
    from civ_api import DebugSession
    original = DebugSession.runtime

    async def runtime(session):
        state = await original(session)
        state["crash_recovery"] = {"status": status, "next_command": "pending"}
        return state

    monkeypatch.setattr(DebugSession, "runtime", runtime)
    _, _, events, engine, _ = run_fake(tmp_path, "game plan\nquit --abandon\n", scenario="decision")
    advice, = [e["plan"] for e in events if "plan" in e]
    assert advice["status"] == "blocked" and "policy" not in advice
    assert not engine["submissions"]


@pytest.mark.parametrize("idle,active,queued,available", [
    (0, 0, False, 2), (1, 0, False, 1), (0, 1, False, 1),
    (1, 1, False, 0), (1, 0, True, 0), (0, 0, True, 1),
])
def test_trader_plan_reserves_units_and_existing_orders(idle, active, queued, available):
    frame = Egypt().read()
    sections = frame["sections"]
    trade = sections["trade"]["data"]
    trade.update(active_count=active, occupied_slots=active)
    for i in range(idle + active):
        unit = dict(unit_type="UNIT_TRADER", unit_id=4321+i, can_upgrade=False, ready_to_move=False)
        sections["units"]["data"].append(unit)
        trade["traders"].append(dict(unit_id=unit["unit_id"], on_route=i < active))
    if queued:
        # A third city is outside the two requested production sections.
        sections["cities"]["data"]["cities"][2]["currently_building"] = "UNIT_TRADER"
    prefs = dict(replan=True, values={"UNIT_TRADER": 10, "UNIT_BUILDER": 1}, caps={"UNIT_TRADER": 9})
    result = planning.optimize(frame, preferences=prefs)
    assert sum(step["choice"] == "produce:UNIT:UNIT_TRADER" for step in result["first_decisions"]) == available
    assert result["upper"] == result["lower"] == 10*available + 2-available
    prefs["caps"]["UNIT_TRADER"] = 0
    assert planning.optimize(frame, preferences=prefs)["upper"] == 2


def test_existing_trader_order_does_not_spend_a_second_slot():
    frame = Egypt().read()
    frame["sections"]["cities"]["data"]["cities"][0].update(
        currently_building="UNIT_TRADER", production_turns_left=3)
    prefs = dict(replan=True, values={"UNIT_TRADER": 10})
    assert planning.optimize(frame, preferences=prefs)["lower"] == 20
    del frame["sections"]["trade"]
    result = planning.optimize(frame, preferences=prefs)
    assert "trade" in result["context"]["missing"]
    assert result["lower"] == 10


def test_buy_and_train_a_trader_compete_for_one_slot():
    frame = Egypt().read()
    sections = frame["sections"]
    sections["trade"]["data"]["capacity"] = 1
    item = next(i for i in sections["production_65536"]["data"] if i["item_name"] == "UNIT_TRADER")
    item["purchases"][0].update(can_purchase=True, visible=True, cost=90, reasons=[])
    item["gold_cost"] = 90
    prefs = dict(replan=True, purchases=True, values={"UNIT_TRADER": 10})
    result = planning.optimize(frame, preferences=prefs, focus="city:65536")
    assert result["lower"] == result["upper"] == 10
    assert {r["choice"] for r in result["alternatives"]} >= {"buy:gold:UNIT:UNIT_TRADER", "produce:UNIT:UNIT_TRADER"}


@pytest.mark.parametrize("capacity,transit,captive,queued,available", [
    (3, False, None, False, 2), (2, False, None, False, 1), (1, False, None, False, 0),
    (3, True, None, False, 1), (3, True, 0, False, 0), (3, True, 1, False, 1),
    (3, False, None, True, 1), (None, False, None, False, 0),
])
def test_spy_limit_counts_own_agents_and_unselected_queues(capacity, transit, captive, queued, available):
    frame = Egypt().read()
    sections = frame["sections"]
    sections["overview"]["data"]["spy_capacity"] = capacity
    roster = sections["spies"]["data"]
    cities = sections["cities"]["data"]["cities"]
    cities[0]["currently_building"] = "nothing"
    if queued:
        cities[2]["currently_building"] = "UNIT_SPY"
    if transit:
        roster.append(dict(unit_id=None, status="in_transit", local_player_id=0, return_turn=220))
    if captive is not None:
        roster.append(dict(owner=captive, holder=1-captive, local_player_id=0))
    prefs = dict(replan=True, horizon=20, values={"UNIT_SPY": 10, "UNIT_BUILDER": 1})
    result = planning.optimize(frame, preferences=prefs)
    assert result["lower"] == result["upper"] == 2 + 9*available
    if capacity is None:
        assert "spy_capacity" in result["context"]["missing"]
    del sections["spies"]
    assert planning.optimize(frame, preferences=prefs)["upper"] == 2


def test_keeping_a_spy_reserves_just_one_slot_and_caps_can_only_tighten():
    frame = Egypt().read()
    frame["sections"]["overview"]["data"]["spy_capacity"] = 3
    prefs = dict(replan=True, horizon=20, values={"UNIT_SPY": 10}, caps={"UNIT_SPY": 1})
    assert planning.optimize(frame, preferences=prefs)["upper"] == 10
    prefs["caps"]["UNIT_SPY"] = 7
    assert planning.optimize(frame, preferences=prefs)["upper"] == 20
    frame["sections"]["overview"]["data"]["spy_capacity"] = 2
    assert planning.optimize(frame, preferences=prefs)["upper"] == 10


@pytest.mark.parametrize("item", ["UNIT_TRADER", "UNIT_SPY"])
def test_unknown_queue_cannot_release_a_shared_slot(item):
    frame = Egypt().read()
    sections = frame["sections"]
    sections["cities"]["data"]["cities"][0]["currently_building"] = "nothing"
    sections["cities"]["data"]["cities"][2]["currently_building"] = "QUEUE_CURRENT_ITEM_UNKNOWN"
    sections["overview"]["data"]["spy_capacity"] = 3
    prefs = dict(replan=True, horizon=20, values={item: 10, "UNIT_BUILDER": 1})
    result = planning.optimize(frame, preferences=prefs)
    assert result["upper"] == 2 and "production_queues" in result["context"]["missing"]


def test_wonder_needs_a_site_and_only_the_city_with_the_site_can_resume_it():
    frame = Egypt().read()
    name = "BUILDING_TAJ_MAHAL"
    def wonder(city):
        return next(i for i in frame["sections"][f"production_{city}"]["data"] if i["item_name"] == name)
    prefs = dict(replan=True, horizon=40, values={name: 10, "UNIT_BUILDER": 1})
    for city in [65536, 131073]:
        wonder(city)["building_placement"] = "unplaced"
    plan = planning.optimize(frame, preferences=prefs)
    assert plan["upper"] == 2
    assert plan["context"]["wonder_sites_to_verify"] == {"65536": [name], "131073": [name]}
    wonder(65536)["building_placement"] = "placed"
    plan = planning.optimize(frame, preferences=prefs)
    assert plan["upper"] == 11
    assert plan["first_decisions"][0]["choice"] == "produce:BUILDING:" + name
    wonder(131073)["building_placement"] = "placed"
    with pytest.raises(ValueError, match="wonder"):
        planning.optimize(frame, preferences=prefs)


def test_unknown_building_placement_preserves_the_queue_but_cannot_start_a_new_wonder():
    frame = Egypt().read()
    name = "BUILDING_TAJ_MAHAL"
    frame["sections"]["cities"]["data"]["cities"][0].update(currently_building=name, production_turns_left=15)
    prefs = dict(replan=True, horizon=40, values={name: 10, "UNIT_BUILDER": 1})
    plan = planning.optimize(frame, preferences=prefs)
    assert plan["upper"] == 11
    assert plan["first_decisions"][0]["choice"] == "keep:" + name
    assert "building_placement" in plan["context"]["missing"]


@pytest.mark.parametrize("model", ["COST_PROGRESSION_PREVIOUS_COPIES", None])
def test_empire_cannot_spend_the_same_pre_purchase_quote_twice(model):
    frame = Egypt().read()
    for cid in (65536, 131073):
        item = next(i for i in frame["sections"][f"production_{cid}"]["data"] if i["item_name"] == "UNIT_CULTIST")
        item["purchase_cost_model"] = model
    prefs = dict(values={"UNIT_CULTIST": 10}, purchases=True)
    answer = planning.optimize(frame, preferences=prefs)
    assert answer["upper"] == answer["lower"] == 10
    assert any("UNIT_CULTIST" in w and "recheck" in w for w in answer["context"]["warnings"])


def test_conflicting_native_cost_models_cannot_remove_repricing_limit():
    frame = Egypt().read()
    for cid, model in ((65536, "COST_PROGRESSION_PREVIOUS_COPIES"), (131073, "NO_COST_PROGRESSION")):
        item = next(i for i in frame["sections"][f"production_{cid}"]["data"] if i["item_name"] == "UNIT_CULTIST")
        item["purchase_cost_model"] = model
    with pytest.raises(ValueError):
        planning.optimize(frame, preferences=dict(values={"UNIT_CULTIST": 10}, purchases=True))


def test_full_trader_queue_must_not_score_as_a_working_order():
    frame = Egypt().read()
    city = frame["sections"]["cities"]["data"]["cities"][0]
    city.update(currently_building="UNIT_TRADER", production_turns_left=5)
    item = next(i for i in frame["sections"]["production_65536"]["data"] if i["item_name"]=="UNIT_TRADER")
    item.update(can_produce=False, turns=None)
    plan = planning.optimize(frame, preferences=dict(replan=True, values={"UNIT_TRADER": 10,"UNIT_BUILDER":1}))
    assert "keep:UNIT_TRADER" not in [row["choice"] for row in plan["first_decisions"]]
    assert any("UNIT_TRADER" in warning for warning in plan["context"]["warnings"])


def test_one_satellite_per_empire_including_unselected_cities():
    frame = Egypt().read()
    sections = frame["sections"]
    name = "PROJECT_LAUNCH_EARTH_SATELLITE"
    project = next(p for p in sections["victory"]["data"]["space_projects"] if p["project_type"] == name)
    project.update(status="ready", has_tech=True, can_produce=True)
    for cid in (65536, 131073):
        row = next(i for i in sections[f"production_{cid}"]["data"] if i["category"] == "PROJECT")
        row.update(item_name=name, cost=450, base_cost=900, turns=6, can_produce=True)
    prefs = dict(replan=True, values={name: 10, "UNIT_BUILDER": 1}, caps={name: 5})
    plan = planning.optimize(frame, preferences=prefs)
    assert plan["lower"] == plan["upper"] == 11
    assert sorted(r["choice"] for r in plan["first_decisions"]) == ["produce:PROJECT:"+name, "produce:UNIT:UNIT_BUILDER"]
    cities = sections["cities"]["data"]["cities"]
    project.update(status="building", city_name=cities[2]["name"])
    cities[2].update(currently_building=name, production_turns_left=3)
    assert planning.optimize(frame, preferences=prefs)["upper"] == 2
    cities[2].update(currently_building="nothing", production_turns_left=0)
    project.update(status="building", city_name=cities[0]["name"])
    cities[0].update(currently_building=name, production_turns_left=6)
    plan = planning.optimize(frame, preferences=prefs)
    assert plan["first_decisions"][0]["choice"] == "keep:"+name
    assert plan["upper"] == 11
    cities[0].update(currently_building="nothing", production_turns_left=0)
    project.update(status="completed", completed_count=1.0, city_name="")
    assert planning.optimize(frame, preferences=prefs)["upper"] == 2


def test_repeatable_laser_projects_can_run_in_parallel():
    frame = Egypt().read()
    name = "PROJECT_TERRESTRIAL_LASER"
    for cid in (65536, 131073):
        row = next(i for i in frame["sections"][f"production_{cid}"]["data"] if i["category"] == "PROJECT")
        row.update(item_name=name, turns=6, can_produce=True)
    plan = planning.optimize(frame, preferences=dict(replan=True, values={name: 10}))
    assert plan["lower"] == plan["upper"] == 20


def test_replan_explains_how_to_keep_the_rest_of_a_queue():
    frame = Egypt().read()
    city = frame["sections"]["cities"]["data"]["cities"][0]
    city["queue_size"] = 3
    prefs = dict(replan=True, values={"UNIT_BUILDER": 1})
    plan = planning.optimize(frame, preferences=prefs, focus="city:65536")
    assert plan["proven_best"] == ["produce:UNIT:UNIT_BUILDER"]
    warnings = " ".join(plan["context"]["warnings"])
    assert "city queue 65536" in warnings and "city queue-replace 65536 1" in warnings and "--expect" in warnings
    assert "city queue-replace 131073" not in warnings


@pytest.mark.parametrize("name,limit,stock", [
    ("PROJECT_MANHATTAN_PROJECT", 1, None),
    ("PROJECT_ORBITAL_LASER", None, 30),
])
def test_native_project_limit_or_starting_stock_is_shared(name, limit, stock):
    frame = Egypt().read()
    sections = frame["sections"]
    for cid in (65536, 131073):
        item = next(i for i in sections[f"production_{cid}"]["data"] if i["category"] == "PROJECT")
        item.update(item_name=name, turns=6, can_produce=True, max_player_instances=limit)
        if stock is not None:
            item["strategic_cost"] = dict(resource="RESOURCE_ALUMINUM", amount=30, available=stock)
    prefs = dict(replan=True, values={name: 10, "UNIT_BUILDER": 1})
    plan = planning.optimize(frame, preferences=prefs, focus="city:65536")
    assert plan["lower"] == plan["upper"] == 11
    assert set(plan["proven_best"]) == {"produce:PROJECT:"+name, "produce:UNIT:UNIT_BUILDER"}
    prefs["caps"] = {name: 0}
    assert planning.optimize(frame, preferences=prefs)["upper"] == 2


def laser_frame(stock):
    frame = Egypt().read()
    sections = frame["sections"]
    sections["victory"]["data"]["players"][0].update(science_vp=1, science_vp_needed=31, science_rate=1)
    for cid in (65536, 131073):
        row = next(i for i in sections[f"production_{cid}"]["data"] if i["category"] == "PROJECT")
        row.update(item_name="PROJECT_ORBITAL_LASER", turns=6, can_produce=True, production_progress=0,
                   strategic_cost=dict(resource="RESOURCE_ALUMINUM", amount=30, available=stock))
        sections[f"production_{cid}"]["data"] = [row]
    return frame


@pytest.mark.parametrize("stock,arrival,stations", [(0, 30, 0), (30, 18, 1), (60, 14, 2)])
def test_science_window_uses_the_same_aluminum_as_production(stock, arrival, stations):
    prefs = dict(replan=True, horizon=14, values={"PROJECT_ORBITAL_LASER": 10})
    result = planning.optimize(laser_frame(stock), preferences=prefs)
    window = result["context"]["science"]
    assert window["lower"] == window["upper"] == arrival
    assert window["min_stations_for_earliest"] == len(window["for_earliest"]) == len(result["first_decisions"]) == stations
    assert window["min_stations_for_horizon"] == (2 if stock == 60 else None)


def test_science_window_can_save_aluminum_for_the_city_without_a_good_fallback():
    frame = laser_frame(30)
    for cid, turns in ((65536, 7), (131073, 19)):
        rows = frame["sections"][f"production_{cid}"]["data"]
        rows.append(dict(rows[0], item_name="PROJECT_TERRESTRIAL_LASER", turns=turns, strategic_cost=None))
    window = planning.optimize(frame, preferences=dict(horizon=15))["context"]["science"]
    assert window["lower"] == window["upper"] == 15 and window["min_stations_for_horizon"] == 2
    assert window["for_earliest"] == [
        dict(eta=6, city_id=131073, project="PROJECT_ORBITAL_LASER"),
        dict(eta=7, city_id=65536, project="PROJECT_TERRESTRIAL_LASER"),
    ]
    assert "power" in window["caution"]


@pytest.mark.parametrize("active", [False, True])
def test_science_window_does_not_charge_aluminum_again_for_work_underway(active):
    frame = laser_frame(0)
    sections = frame["sections"]
    if active:
        sections["cities"]["data"]["cities"][0].update(currently_building="PROJECT_ORBITAL_LASER", production_turns_left=6)
    else:
        sections["production_65536"]["data"][0]["production_progress"] = 4
    window = planning.optimize(frame)["context"]["science"]
    assert window["lower"] == window["upper"] == 18
    assert window["for_earliest"] == [dict(eta=6, city_id=65536, project="PROJECT_ORBITAL_LASER")]


def test_science_window_labels_unknown_aluminum_as_an_optimistic_assumption():
    frame = laser_frame(None)
    del frame["sections"]["production_65536"]["data"][0]["strategic_cost"]
    window = planning.optimize(frame)["context"]["science"]
    assert window["lower"] == window["upper"] == 14
    assert "aluminum" in window["caution"] and "optimistic" in window["caution"]
