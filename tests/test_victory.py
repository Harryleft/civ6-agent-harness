"""Public planner, with an independent policy oracle and terminal replay."""
from itertools import product
import json
from pathlib import Path

import pytest

from civ_api import main, planning

DEMO = Path(__file__).parents[1] / "docs/planning/victory.json"


def example():
    return json.loads(DEMO.read_text(encoding="utf-8"))


def replay(spec, result):
    """Follow one policy through every concrete state, without the planner's grouping."""
    witness = {row["id"]: row for row in result["policy"]}
    pending = [(key, 0) for key in spec["start"]]
    finishes = []
    seen = set()
    while pending:
        key, i = pending.pop()
        state, step = spec["states"][key], witness[i]
        seen.add(i)
        assert step["turn"] == state["turn"] and step["observation"] == state["observation"]
        assert step["guaranteed_by"] <= result["upper"]
        if "outcome" in state:
            assert step["outcome"] == state["outcome"] in spec["routes"]
            assert step["guaranteed_by"] == state["turn"]
            finishes.append(state["turn"])
            continue
        for nxt in state["actions"][step["choice"]]:
            s = spec["states"][nxt]
            child, = [j for j in step["replies"] if witness[j]["turn"] == s["turn"]
                      and witness[j]["observation"] == s["observation"]]
            assert witness[child]["guaranteed_by"] <= step["guaranteed_by"]
            pending.append((nxt, child))
    assert max(finishes) == result["upper"]
    assert seen == set(witness)


def test_surprise_replies_and_every_search_budget():
    spec = example()
    result = planning.optimize(spec)
    assert result["lower"] == result["upper"] == 166
    assert result["first_decisions"] == [{"turn": 140, "choice": "keep options"}]
    replay(spec, result)
    assert {p["outcome"] for p in result["policy"] if "outcome" in p} == {
        "science", "culture", "domination", "religion"}
    lo, hi = 140, 251
    for budget in range(1, result["nodes"]+1):
        part = planning.optimize(spec, nodes=budget)
        assert part["nodes"] <= budget
        assert lo <= part["lower"] <= 166 <= (part["upper"] or 251) <= hi
        lo, hi = part["lower"], part["upper"] or 251
        if part["upper"]:
            replay(spec, part)
        else:
            assert not part["first_decisions"] and not part["policy"]
    # Without any adverse reply to our commitment, the faster vote is justified.
    spec["states"]["open"]["actions"]["commit"] = ["passed"]
    assert planning.optimize(spec)["upper"] == 145


@pytest.mark.parametrize("signal,turn,choice", [
    ("peace", 150, "launch"), ("flood", 155, "tourism"),
    ("surprise war", 166, "counter"), ("barbarian raid", 158, "convert"),
])
def test_replan_only_after_observing_a_reply(signal, turn, choice):
    spec = example()
    spec["history"] = [dict(turn=144, observation=signal, choice="keep options")]
    result = planning.optimize(spec)
    assert result["lower"] == result["upper"] == turn
    assert result["first_decisions"] == [dict(turn=144, choice=choice)]


def test_exhaustive_hidden_information_oracle():
    # All 81 pairs of two-action payoff tables. Enumerate whole contingent
    # plans by hand: 4 policies with a visible signal, just 2 without it.
    for visible, table in product((True, False), product(range(3), repeat=4)):
        endings = ["fast", "slow", "loss"]
        states = {
            "start": dict(turn=1, observation="start", actions={"watch": ["u", "v"]}),
            "fast": dict(turn=3, observation="fast", outcome="science"),
            "slow": dict(turn=4, observation="slow", outcome="diplomacy"),
            "loss": dict(turn=4, observation="loss", outcome="loss"),
        }
        for i, key in enumerate(("u", "v")):
            states[key] = dict(turn=2, observation=key if visible else "same",
                               actions={a: [endings[table[2*i+j]]] for j, a in enumerate("ab")})
        spec = dict(kind="victory", start=["start"], limit=4,
                    routes=["science", "diplomacy"], states=states)
        best = min(max(table[i], table[2+j]) for i, j in product(range(2), repeat=2)
                   if visible or i == j)
        result = planning.optimize(spec)
        if best == 2:
            assert result["status"] == "no_guarantee" and not result["policy"]
        else:
            assert result["lower"] == result["upper"] == best + 3
            replay(spec, result)
        for b in range(1, result["nodes"]):
            part = planning.optimize(spec, nodes=b)
            assert (part["lower"] or 5) <= best+3 <= (part["upper"] or 5)


def test_routes_have_no_intrinsic_priority():
    spec = example()
    root = spec["states"]["open"]
    # Even score can be the only guaranteed win. Change which action wins,
    # keep a misleading name, and vary both action order and route order.
    for route in spec["routes"][:]:
        spec["routes"].reverse()
        spec["states"]["safe"] = dict(turn=250, observation="success", outcome=route)
        for names in [("vote", "launch"), ("launch", "vote")]:
            root["actions"] = {names[0]: ["passed", "blocked"], names[1]: ["safe"]}
            result = planning.optimize(spec)
            assert result["first_decisions"][0]["choice"] == names[1]
            assert result["policy"][-1]["outcome"] == route
            replay(spec, result)


def test_unknown_response_is_neither_a_victory_nor_a_refutation():
    spec = example()
    spec["states"]["blocked"]["outcome"] = "unknown"
    result = planning.optimize(spec)
    assert (result["status"], result["lower"], result["upper"]) == ("unknown", 160, 166)
    replay(spec, result)
    spec["states"]["open"]["actions"] = {"commit": ["passed", "blocked"]}
    result = planning.optimize(spec)
    assert result["upper"] is None and result["status"] == "unknown"
    assert not result["first_decisions"]


@pytest.mark.parametrize("change", [
    lambda m: m["states"]["open"]["actions"].update(commit=[]),
    lambda m: m["states"]["open"]["actions"].update(commit=["missing"]),
    lambda m: m["states"]["war"]["actions"].update(counter=["open"]),
    lambda m: m["states"]["time"].update(turn=249),
    lambda m: m["routes"].remove("culture"),
    lambda m: m.update(history=[dict(turn=144, observation="unseen", choice="keep options")]),
    lambda m: m.update(history=[dict(turn=145, observation="peace", choice="keep options")]),
    lambda m: m["states"]["open"].update(outcome="science"),
    lambda m: m.update(start=["war", "peace"]),
])
def test_incomplete_or_incoherent_graph_is_rejected(change):
    spec = example()
    change(spec)
    with pytest.raises(ValueError):
        planning.optimize(spec)


def test_victory_cli_is_offline_and_budget_is_not_a_proof(tmp_path, capsys):
    assert main(["plan", str(DEMO), "--nodes", "1", "--output", str(tmp_path/"run")]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["mode"] == "offline" and receipt["game_verification"] == "not_run"
    data = receipt["data"]
    assert data["status"] == "budget" and data["upper"] is None and not data["submitted"]


def test_only_the_opponent_response_changes_the_preferred_route():
    spec = example()
    states = spec["states"]
    actions = {"research": ["science"], "tourism": ["visitors"], "vote": ["diplomatic"]}
    states["open"]["actions"] = actions

    def preferred():
        result = planning.optimize(spec)
        replay(spec, result)
        return result["first_decisions"][0]["choice"], result["upper"]

    assert preferred() == ("research", 150)
    actions["research"].append("late")  # Opponent interrupts the project.
    assert preferred() == ("tourism", 155)
    actions["tourism"].append("blocked")
    assert preferred() == ("vote", 162)
    actions["vote"].append("blocked")
    assert preferred() == ("research", 180)


def test_replanning_cannot_select_a_hidden_state():
    spec = example()
    states = spec["states"]
    states["open"]["actions"] = {"wait": ["peace", "war"]}
    states["war"]["observation"] = states["peace"]["observation"] = "silent"
    spec["history"] = [dict(turn=144, observation="silent", choice="wait")]
    # The only safe response to war is not available in peace.
    assert planning.optimize(spec)["status"] == "no_guarantee"
    spec["history"][0]["observation"] = "war"
    with pytest.raises(ValueError, match="outside model"):
        planning.optimize(spec)


def test_previous_branch_cannot_supply_a_future_observation():
    # Same map, same opening. A flood seen on an abandoned branch must not
    # leak into a fresh decision, even in the very same Python process.
    branch = example()
    branch["history"] = [dict(turn=144, observation="flood", choice="keep options")]
    assert planning.optimize(branch)["upper"] == 155
    fresh = example()
    result = planning.optimize(fresh)
    assert result["context"]["turn"] == 140
    assert result["first_decisions"] == [dict(turn=140, choice="keep options")]
    assert result["lower"] == result["upper"] == 166
    replay(fresh, result)


@pytest.mark.parametrize("damage", [
    lambda d: d["refutation"][0]["responses"].pop("commit"),
    lambda d: d["refutation"][0]["responses"].update(commit=d["refutation"][0]["responses"]["wait"]),
    lambda d: d["policy"][0]["replies"].pop(),
    lambda d: d["policy"][-1].update(turn=145),
    lambda d: d["first_decisions"][0].update(choice="commit"),
    lambda d: d.update(lower=167, upper=167),
])
def test_reject_corrupted_two_sided_proof(damage):
    spec = example()
    receipt = planning.optimize(spec)
    planning.verify_victory_bounds(spec, receipt)
    damage(receipt)
    with pytest.raises(ValueError):
        planning.verify_victory_bounds(spec, receipt)


def test_observed_defeat_and_untried_defense_cannot_certify_a_win():
    spec = dict(kind="victory", limit=330, routes=["diplomacy", "religion"], start=["risk"],
                states={"risk": dict(turn=88, observation="three of four",
                                     actions={"continue": ["loss"], "replan": ["open"]}),
                        "loss": dict(turn=95, observation="defeat", outcome="loss"),
                        "open": dict(turn=89, observation="unmeasured", outcome="unknown")})
    d = planning.optimize(spec)
    assert d["native_optimality"] == d["status"] == "unknown"
    assert d["upper"] is None and d["first_decisions"] == []
    del spec["states"]["risk"]["actions"]["replan"]
    d = planning.optimize(spec)
    assert d["status"] == "no_guarantee" and d["native_optimality"] == "unknown"
    d["refutation"][0]["responses"].clear()
    with pytest.raises(ValueError):
        planning.verify_victory_bounds(spec, d)
