import argparse
import json
from collections import defaultdict
from pathlib import Path

from civ_mcp.planning import frame_from_result, optimize

from .production import CAMPUS, POLICIES, fingerprint, situation
from .review import batches, read, require, review


POLICY = {
    "v0": "d5fe2796312e65d1e2bff9fed9faf38bb2d3605087d7fa71546b38f7a07d516f",
    "v3": "5d37c92506ea14249ed216e02ea353d468d3bd6575dc6269bd32926eb68bc629",
}
WINDOWS = (10, 15, 20, 30)
CASES = {
    "s1_01a_01a2b2e3_135": (
        "china",
        209738326,
        135,
        "5782b2c172d345aba040acd3e947e149",
        "9649c8d4fab8d7a7cce400f7b0f18d55e61b662b25826ffd1293cf467a5e8016",
    ),
    "CW09Q1227T175": (
        "china",
        20260409,
        175,
        "fceb78afd97848e0bd534690b7927eb0",
        "a85dbe7421450eafc0e78a9ad26e3ef1c992a356fe2eb86a6b39f8d54a8c339d",
    ),
    "IceVIII1227AM1055T159": (
        "egypt",
        20260408,
        159,
        "9d37482e120740929cd7b005e0300bbb",
        "12c67f27db54c93869d6abfcfb9206f47f48b1cab2eb0fbf211e4982949936cf",
    ),
    "s1_01a_01a2b2e3_160": (
        "china",
        209738326,
        160,
        "5782b2c172d345aba040acd3e947e149",
        "dccfa33e262a3b826a41c5772bf010860fa9886d21b583956cda40077222a324",
    ),
    "P02Qw6XTI_T111": (
        "china",
        20260223,
        111,
        "a1b9108caf9c42f8b649a898d86bdeee",
        "3343c99016d4cadd0ef4528ca0fd91ba2fa217a49a6dd3a2a2a9bd7c99a26f82",
    ),
    "Z03Rome12270409T80": (
        "rome",
        20260403,
        80,
        "d4c9dc3abed54223bbf32564fa59cbd9",
        "0bd22ceaae81f46a2be96f052b3afbe2228ef22de40d093a13f4f6b867ddba1e",
    ),
    "IceVIII1227AM1055T180": (
        "egypt",
        20260408,
        180,
        "9d37482e120740929cd7b005e0300bbb",
        "bf521d6aed97e25c67fab5652e5af206d93343a70b8ee72721943ff289a4d439",
    ),
}


def windows(frame, values):
    result = {}
    for h in WINDOWS:
        p = optimize(frame, preferences={"values": values, "horizon": h})
        require(
            p["status"] == "optimal", "Window comparison requires a certified decision"
        )
        actions = [
            a["choice"] for a in p["first_decisions"] if a["group"].startswith("city:")
        ]
        require(len(actions) <= 1, "Expected a single city")
        result[h] = dict(
            choice=actions[0].split(":")[-1] if actions else None,
            effective=p["context"]["horizon"],
            nodes=p["nodes"],
        )
    return result


def sensitivity(frame):
    state = situation(frame)
    results = {}
    for version, expected in POLICY.items():
        require(fingerprint(version) == expected, "Changed strategy")
        order = POLICIES[version](state)
        values = {item: len(order) - i for i, item in enumerate(order)}
        results[version] = windows(frame, values)
    return results


def analyze(group, plans):
    args = group[0][3]
    name = args["save_name"]
    civ, seed, turn, source, sha = CASES[name]
    require(args.get("source_run_id") == source, "Wrong source run")
    branch = review(
        group,
        plans,
        name=name,
        sha=sha,
        civilization=civ,
        seed=seed,
        start=turn,
        stop=turn + 20,
        allow_interruption=True,
    )
    v = branch["version"]
    if v != "screen":
        require(fingerprint(v) == POLICY[v], "Changed strategy")
    frames = {
        seq: raw
        for seq, tool, status, _, raw in group
        if tool == "get_decision_context" and status == "ready"
    }
    if v == "screen":
        f = frame_from_result(frames[branch["proof"]])
        for version, expected in POLICY.items():
            require(fingerprint(version) == expected, "Changed strategy")
            order = POLICIES[version](situation(f))
            values = {item: len(order) - i for i, item in enumerate(order)}
            for h in WINDOWS:
                plan = optimize(f, preferences={"values": values, "horizon": h})
                require(plan["status"] == "no_candidates" and not plan["first_decisions"], "Unexpected option")
    completed = []
    for d in branch["decisions"]:
        source = frame_from_result(frames[d["sequence"]])
        d["windows"] = sensitivity(source)
        require(d["choice"] == d["windows"][v][10]["choice"], "Window mismatch")
        require(
            d["actual_quote"] == d["state"]["quotes"][d["choice"]],
            "Readback quote changed",
        )
        if d["completion"]:
            completed.append(d["choice"])
    branch.update(
        name=name,
        seed=seed,
        begin=turn,
        campus=completed.count(CAMPUS),
        military=len(completed) - completed.count(CAMPUS),
    )
    return branch


def compare(pair):
    if len(pair) == 1 and pair[0]["result"] == "no_candidates":
        return dict(name=pair[0]["name"], winner="unranked", decisions_differ=None, branches=pair)
    require(
        len(pair) == 2 and {b["version"] for b in pair} == set(POLICY), "Unpaired run"
    )
    require(len({(b["name"], b["start"]) for b in pair}) == 1, "Unmatched checkpoint")
    a, b = sorted(pair, key=lambda run: run["version"])

    def rank(run):
        return {"won": 2, "held": 1, "lost": 0}[run["result"]], run["turn"] if run[
            "result"
        ] == "lost" else 0

    if any(run["result"] == "interrupted" for run in pair):
        winner = "unranked"
    else:
        winner = "tie" if rank(a) == rank(b) else max(pair, key=rank)["version"]
    return dict(
        name=a["name"],
        winner=winner,
        decisions_differ=any(
            x["choice"] != y["choice"] or x["state"]["turn"] != y["state"]["turn"]
            for x, y in zip(a["decisions"], b["decisions"])
        )
        or len(a["decisions"]) != len(b["decisions"]),
        branches=[a, b],
    )


def evaluate(transcript, ledger):
    plans = {}
    for row in read(ledger):
        require(row["sequence"] not in plans, "Duplicate plan")
        plans[row["sequence"]] = row["plan"]
    pairs = defaultdict(list)
    used = set()
    for group in batches(read(transcript)):
        branch = analyze(group, plans)
        pairs[branch["name"]].append(branch)
        used.update(d["sequence"] for d in branch["decisions"])
    require(used and used == set(plans), "Missing or unmatched plans")
    return [compare(pair) for pair in pairs.values()]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("transcript", type=Path)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(evaluate(args.transcript, args.ledger), indent=2, ensure_ascii=False)
    )
