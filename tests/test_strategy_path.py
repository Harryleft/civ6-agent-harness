from itertools import permutations, product

import pytest

from scripts.civ_strategy.path import schedule


def test_release_parallel_work_and_finish_milestone():
    tasks = [
        dict(id="finish", duration=0, after=["launch", "reserve"]),
        dict(id="reserve", duration=3, owner="capital"),
        dict(id="launch", duration=4, after=["research"], owner="port", release=5),
        dict(id="research", duration=2),
    ]
    result = schedule(tasks, {}, 11)
    assert result["status"] == "optimal" and result["lower"] == result["upper"] == 9
    assert result["slack"] == 2 and result["meets_deadline"] is True
    assert result["critical"] == ["launch", "finish"]
    steps = {s["id"]: s for s in result["steps"]}
    assert steps["research"]["latest_start"] == steps["research"]["float"] == 3
    assert steps["reserve"]["float"] == 6
    assert steps["launch"]["start"] == 5 and steps["launch"]["deadline_latest_start"] == 7


def test_owner_order_is_searched_and_budget_does_not_prove_a_missed_deadline():
    tasks = [
        dict(id="a", duration=4, owner="capital"),
        dict(id="b", duration=2, owner="capital"),
        dict(id="c", duration=6, after=["b"]),
    ]
    first = schedule(tasks, {}, 10, nodes=1)
    assert first["status"] == "budget" and first["nodes"] == 1
    assert (first["lower"], first["upper"], first["gap"]) == (8, 12, 4)
    assert first["meets_deadline"] is None
    assert schedule(tasks, {}, 7, nodes=1)["meets_deadline"] is False
    assert schedule(tasks, {}, 12, nodes=1)["meets_deadline"] is True
    best = schedule(tasks, {}, 8)
    assert best["status"] == "optimal" and best["duration"] == 8
    assert best["critical"] == ["b", "c"]
    a = next(s for s in best["steps"] if s["id"] == "a")
    assert a["after"] == ["b"] and a["start"] == 2 and a["float"] == 2


def test_owner_order_is_part_of_latest_start_even_if_no_intervals_overlap():
    tasks = [dict(id="late", duration=3, owner="city", release=2),
             dict(id="early", duration=2, owner="city")]
    result = schedule(tasks, {}, None)
    assert result["critical"] == ["early", "late"]
    assert result["slack"] is result["meets_deadline"] is None
    assert all(s["deadline_latest_start"] is None for s in result["steps"])


def test_start_costs_are_not_replenished_and_unknown_is_distinct_from_zero():
    tasks = [dict(id=name, duration=6, owner=name, cost={"aluminum": 30}) for name in ("a", "b")]
    assert schedule(tasks, {"aluminum": 60}, 6)["duration"] == 6
    for stock in (0, 30):
        result = schedule(tasks, {"aluminum": stock}, 100)
        assert result["status"] == "infeasible" and result["upper"] is None
        assert result["conflicts"] == [dict(kind="insufficient_stock", resource="aluminum",
                                            required=60, available=stock, tasks=["a", "b"])]
    for stock in ({}, {"aluminum": None}):
        result = schedule(tasks, stock, 100)
        assert result["status"] == "unknown" and result["steps"] == []


def test_cycle_and_unusable_inputs():
    tasks = [dict(id="a", duration=0, after=["b"]), dict(id="b", duration=0, after=["a"])]
    cycle = schedule(tasks, {}, 0)
    assert cycle["status"] == "infeasible" and cycle["stop_reason"] == "cycle"
    for bad in ([], tasks[:1], tasks * 2, [dict(id="a", duration=True)],
                [dict(id="a", duration=1, cost={"gold": 0})], [dict(id="a", duration=1, release=-1)]):
        with pytest.raises(ValueError):
            schedule(bad, {}, None)


def test_small_graph_bounds_against_independent_serial_orders():
    ids = "abcd"
    for owners in product(("x", "y", None), repeat=4):
        tasks = {k: dict(id=k, duration=i + 1, release=(3 - i) % 3, after=["a"] if k == "d" else [])
                 for i, k in enumerate(ids)}
        for k, owner in zip(ids, owners):
            if owner:
                tasks[k]["owner"] = owner
        finishes = []
        for order in permutations(ids):
            if order.index("d") < order.index("a"):
                continue
            end, free = {}, {}
            for k in order:
                task = tasks[k]
                owner = task.get("owner", k)
                start = max(task["release"], free.get(owner, 0), end["a"] if k == "d" else 0)
                end[k] = free[owner] = start + task["duration"]
            finishes.append(max(end.values()))
        for budget in (1, 2, 20000):
            result = schedule(list(tasks.values()), {}, None, nodes=budget)
            assert result["lower"] <= min(finishes) <= result["upper"]
            if budget == 20000:
                assert result["lower"] == result["upper"] == min(finishes)
