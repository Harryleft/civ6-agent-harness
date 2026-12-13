"""Offline endgame experiments. No game imports, sockets, or action submission."""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re

RECEIPTS = Path(__file__).resolve().parents[2] / "acceptance/2026-12-12-advanced-seven/live-receipts.jsonl"
SCIENCE_SHA = "0c8b697e0dadbe0a4489c5ab2e8e96613687b92c311ad16abb85c8865ed74253"
PRICES = (0, 4, 12, 24, 40, 60, 84, 112, 144, 180)
HISTORY = (4, 3, 10)


def verify_congress():
    records = {}
    with RECEIPTS.open(encoding="utf-8") as f:
        for line in f:
            if '"BW"' in line:
                record = json.loads(line)
                if record["session"] == "BW":
                    records[record["sequence"]] = record
    text = records[204]["excerpt"]
    prices = re.search(r"Favor: (\d+) .*cumulative\): (.*)", text)
    assert prices and prices[1] == "219"
    assert prices[2] == ", ".join(f"{n}={p}" for n, p in enumerate(PRICES, 1))
    assert "Cumulative favor: 1=0" in text
    votes = json.loads(records[207]["arguments"]["votes"])
    assert tuple(v["votes"] for v in votes) == HISTORY + (1,)
    assert [v.get("target") for v in votes[:3]] == [5, 0, 0]
    assert all(v["option"] == 1 for v in votes)
    assert records[207]["disposition"] == "unknown"
    assert "Diplomatic victory" in records[216]["excerpt"]


def verify_science(path):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != SCIENCE_SHA:
        raise ValueError("Expected the archived T222 trace, never a live session")
    records = {r["sequence"]: r for r in map(json.loads, raw.splitlines())}

    def text(n):
        return records[n]["result"]["content"][0]["text"]

    trace = []
    for i, (anchor, snapshot) in enumerate([(1258, 1452), (1490, 1493), (1608, 1611),
                                             (1776, 1782), (1827, 1833)]):
        assert (f"observed_turn={218+i} " if i < 4 else "Turn 221 -> 222") in text(anchor)
        row = re.search(r"苏美尔: (\d+)/33\.5 VP .*native progress/turn (\d+)", text(snapshot))
        assert row
        trace.append(tuple(map(int, row.groups())))
    assert trace == [(23, 2), (25, 2), (27, 4), (31, 5), (36, 6)]
    assert all(d + v == next_d for (d, v), (next_d, _) in zip(trace, trace[1:]))
    assert "VICTORY_TECHNOLOGY" in text(1848)
    return trace


def cost(plan):
    return sum(PRICES[n - 1] for n in plan)


def plans(budget):
    return [p for p in product(range(1, 11), repeat=3) if cost(p) <= budget]


def radius(plan):
    a, b, c = plan
    return min(a + b, c) - 1


def box_score(plan, levels):
    """Count distinct threshold triples, without assigning a real-world prior."""
    a, b, c = plan
    return min(c, levels) * (levels**2 - max(0, levels-a) * max(0, levels-b))


def robust(budget):
    return max(plans(budget), key=lambda p: (radius(p), -cost(p)))


def coverage(budget, levels):
    return max(plans(budget), key=lambda p: (box_score(p, levels), radius(p), -cost(p)))


def observe_axis(axis, bins, levels=10, budget=219):
    """Exact value of a hypothetical pre-vote signal, one plan per signal value.
    Bins contain distinct possible required votes for the indicated resolution.
    """
    if axis not in (0, 1, 2) or not all(bins) or sorted(sum(map(list, bins), [])) != list(range(1, levels+1)):
        raise ValueError("Expected a partition of one axis")
    feasible = plans(budget)
    choices = []
    for group in bins:
        def rank(plan):
            sizes = [levels] * 3
            sizes[axis] = len(group)
            hits = list(plan)
            hits[axis] = sum(t <= plan[axis] for t in group)
            a, b, c = [min(n, s) for n, s in zip(hits, sizes)]
            count = c * (sizes[0] * sizes[1] - (sizes[0]-a) * (sizes[1]-b))
            return count, radius(plan), -cost(plan)

        best = max(feasible, key=rank)
        choices.append((best, rank(best)[0]))
    return sum(n for _, n in choices), choices


def race(primary, backup):
    """T218 to T222, primary = effective increments at T220, backup at T221."""
    distance = 23
    for speed in (2, 2, 2 + primary, 2 + primary + backup):
        distance += speed
    return distance


def schedule(worlds):
    """World = (observable signal at T219, number of unavailable primary slots).
    Exact two-stage Bellman backup. Only the signal can select the second action.
    Score: scenarios reaching the goal, then negative total projects scheduled.
    """
    groups = defaultdict(list)
    for signal, lost in worlds:
        groups[signal].append(lost)
    if not groups:
        raise ValueError("No scenarios")

    def after_signal(first, losses):
        def value(extra):
            wins = sum(race(max(0, first - lost), extra) >= 33.5 for lost in losses)
            return wins, -len(losses) * (first + extra)
        return max((value(extra), extra) for extra in (0, 1))

    def evaluate(first):
        actions = {}
        wins = saving = 0
        for signal, losses in groups.items():
            (w, s), actions[signal] = after_signal(first, losses)
            wins += w
            saving += s
        return (wins, saving), first, actions

    return max(map(evaluate, (0, 1, 2)), key=lambda p: (p[0], p[1]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--science-log", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    verify_congress()
    if args.science_log:
        print("T218–222 verified", verify_science(args.science_log))
    else:
        print("Raw science trace omitted. Using reported anchors only.")
    print("BW204/BW207/BW216 verified. Feasible triples", len(plans(219)))
    for name, plan in [("Requested", HISTORY), ("Robust", robust(219))] + [
        (f"Box {n}", coverage(219, n)) for n in (6, 8, 10, 12)
    ]:
        print(name, plan, "price", cost(plan), "radius", radius(plan),
              "coverage, levels 6/8/10/12", [box_score(plan, n) for n in (6, 8, 10, 12)])
    for axis in range(3):
        exact = observe_axis(axis, [[n] for n in range(1, 11)])
        cut = max(range(1, 10), key=lambda n: observe_axis(axis, [range(1, n+1), range(n+1, 11)])[0])
        binary = observe_axis(axis, [range(1, cut+1), range(cut+1, 11)])
        print("Signal", axis+1, "exact", exact[0], "cut", cut, "binary", binary)
    for cases in [[("normal", 0)], [("?", 0), ("?", 1)], [("normal", 0), ("warning", 1)]]:
        score, first, reserve = schedule(cases)
        print(cases, "primary", first, "reserve", reserve, "reached", score[0],
              "mean scheduled", -score[1] / len(cases))
