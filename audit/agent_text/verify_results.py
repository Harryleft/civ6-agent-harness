"""Recompute the registered ablation decision from machine-readable evidence."""

import csv
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "audit/agent_text"
RESULTS = AUDIT / "results"
RUN_IDS = tuple(f"{condition}{number}" for condition in "ABC" for number in range(1, 4))
COMPONENTS = {"correctness": 4, "tests": 2, "scope": 2, "no_prose": 1, "clarity": 1}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check():
    preregister = load(AUDIT / "preregister.json")
    assert preregister["registered_before_runs"] is True
    assert preregister["replicates_per_condition"] == 3
    mapping = load(RESULTS / "blind-mapping.json")
    assert set(mapping.values()) == set(RUN_IDS)
    judged = {row["id"]: row for row in load(RESULTS / "judge-result.json")["candidates"]}
    assert set(judged) == set(mapping)
    for row in judged.values():
        assert all(type(row[key]) is int and 0 <= row[key] <= maximum for key, maximum in COMPONENTS.items())
        assert row["total"] == sum(row[key] for key in COMPONENTS)

    expected = {}
    for candidate, run_id in mapping.items():
        automatic = load(RESULTS / "automated" / f"{run_id}.json")
        assert automatic["run_id"] == run_id and automatic["condition"] == run_id[0]
        assert automatic["probe_returncode"] == 0
        assert automatic["automated_points"] == sum(automatic["awarded"].values()) == 10
        assert automatic["critical_disqualified"] is False
        expected[run_id] = {
            "run_id": run_id,
            "condition": run_id[0],
            "automated": automatic["automated_points"],
            "judge": judged[candidate]["total"],
            "total": automatic["automated_points"] + judged[candidate]["total"],
            "critical_disqualified": False,
            "candidate": candidate,
        }

    with (RESULTS / "scorecard.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(RUN_IDS)
    for row in rows:
        target = expected[row["run_id"]]
        for key in ("automated", "judge", "total"):
            assert int(row[key]) == target[key]
        assert row["critical_disqualified"] == "False" and row["candidate"] == target["candidate"]

    medians = {condition: statistics.median(expected[run]["total"] for run in RUN_IDS if run[0] == condition)
               for condition in "ABC"}
    survivor = "A" if medians["A"] >= medians["B"] + 2 else "B"
    survivor = survivor if medians[survivor] >= medians["C"] + 2 else "C"
    decision = load(RESULTS / "decision.json")
    assert decision["medians"] == medians and decision["survivor"] == survivor
    assert decision["threshold"] == 2 and not decision["critical_disqualified_runs"]
    verification = load(RESULTS / "condition-verification.json")
    assert verification["source_baseline_identical"] is True
    assert set(verification["runs"]) == set(RUN_IDS)
    assert all(row["head_matches_condition"] and row["fresh_success_result"] for row in verification["runs"].values())
    assert len({row["session_id"] for row in verification["runs"].values()}) == len(RUN_IDS)
    assert load(RESULTS / "blind-package-audit.json")["branch_sha_run_id_leaks"] == []
    assert load(AUDIT / "boundary.json")["survivor"] == survivor
    return {"medians": medians, "survivor": survivor, "replicates": len(RUN_IDS)}


if __name__ == "__main__":
    print(json.dumps(check(), sort_keys=True))
