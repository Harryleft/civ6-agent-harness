"""Offline optimality oracles and the real debug protocol over an isolated fake."""
import copy
from itertools import product
import json
from pathlib import Path
import random

import pytest

from civ_api import planning, parse_command, main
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
    line = """game decision --view plan --preferences '{"horizon":8}'"""
    assert parse_command(line).arguments == {"view": "structured"}
    status, _, events, engine, _ = run_fake(tmp_path, line+"\nquit\n", scenario="decision")
    assert status == "PASS" and engine["observed"] == ["get_decision_context"]
    assert engine["submissions"] == 0
    event, = [r for r in events if r["event"] == "tool_result"]
    assert event["plan"]["status"] == "no_candidates"
    assert event["plan"]["context"]["horizon"] == 8
    assert "plan" not in event["result"]
    assert planning.read_source(next(tmp_path.rglob("debug.jsonl")), event["sequence"])["status"] == "ready"


def test_debug_pending_blocks_even_advisory(tmp_path):
    _, _, events, engine, _ = run_fake(tmp_path, MOVE+"game decision --view plan\npending\nquit --abandon\n")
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
    row.update(is_repair=True, repair_x=10, repair_y=5)
    assert planning.optimize(frame, preferences=prefs)["first_decisions"][0]["choice"].endswith(":repair@10,5")
