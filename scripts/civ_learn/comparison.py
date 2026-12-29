import argparse
import json
from pathlib import Path

from .holdout import CASES, POLICY, evaluate
from .production import CAMPUS
from .review import SAVE, SHA, SOURCE, batches, read, replay, require, review

CASES_V4 = {SAVE: ("china", 20260407, 180, SOURCE, SHA), **CASES}


def controls(p1, p2):
    first = replay(p1 / "debug.jsonl", p1 / "plans.jsonl")
    selected = {b["version"]: b for b in first if b["version"] in POLICY}
    require(set(selected) == set(POLICY), "Missing P1 control")
    for group in batches(read(p1 / "debug.jsonl")):
        require(group[0][3]["source_run_id"] == SOURCE, "Wrong P1 source")
    for version, b in selected.items():
        require(
            all(d["policy"] == POLICY[version] for d in b["decisions"]),
            "Unknown control",
        )
    result = {SAVE: list(selected.values())}
    for pair in evaluate(p2 / "debug.jsonl", p2 / "plans.jsonl"):
        result[pair["name"]] = pair["branches"]
    return result


def summarize(b):
    done = [d["choice"] for d in b["decisions"] if d["completion"]]
    state = b["observations"][max(b["observations"])]
    return dict(
        version=b["version"],
        load=b["load"],
        proof=b["proof"],
        result=b["result"],
        turn=b["turn"],
        war=b["war"],
        attacks=len(b["attacks"]),
        wall=state["wall"],
        hp=state["hp"],
        forces=len(state["forces"]),
        science=state["science"],
        campus=done.count(CAMPUS),
        military=len(done) - done.count(CAMPUS),
        orders=[(d["state"]["turn"], d["choice"]) for d in b["decisions"]],
    )


def match(group, plans, reference):
    args = group[0][3]
    name = args["save_name"]
    civ, seed, start, source, sha = CASES_V4[name]
    require(args["source_run_id"] == source, "Wrong source run")
    trial = review(
        group,
        plans,
        name=name,
        sha=sha,
        civilization=civ,
        seed=seed,
        start=start,
        stop=start + 20,
        allow_interruption=True,
    )
    require(trial["version"] in ("v4", "screen"), "Wrong challenger")
    require(
        all(
            d["actual_quote"] == d["state"]["quotes"][d["choice"]]
            for d in trial["decisions"]
        ),
        "ETA changed",
    )
    runs = reference[name] + [trial]
    require(len({b["start"] for b in runs}) == 1, "Different initial positions")
    results = []
    if all(b["result"] in ("won", "held", "lost") for b in runs):

        def rank(b):
            return {"won": 2, "held": 1, "lost": 0}[b["result"]], b["turn"] if b[
                "result"
            ] == "lost" else 0

        results = [b["version"] for b in runs if rank(b) == max(map(rank, runs))]
    return dict(
        name=name,
        start=trial["start"],
        best=results,
        branches=[summarize(b) for b in runs],
    )


def compare(p1, p2, v4):
    reference = controls(p1, p2)
    plans = {}
    for row in read(v4 / "plans.jsonl"):
        require(row["sequence"] not in plans, "Duplicate plan")
        plans[row["sequence"]] = row["plan"]
    groups = list(batches(read(v4 / "debug.jsonl")))
    results = [match(g, plans, reference) for g in groups]
    require(
        len(results) == len(reference)
        and {r["name"] for r in results} == set(reference),
        "Incomplete panel",
    )
    used = {
        g[i - 1][0]
        for g in groups
        for i, e in enumerate(g)
        if e[1] == "set_city_production"
    }
    require(used == set(plans), "Unmatched V4 plan")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("p1", "p2", "v4"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.p1, args.p2, args.v4), ensure_ascii=False, indent=2))
