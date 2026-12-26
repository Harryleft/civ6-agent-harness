"""Differential replay of a single immutable native snapshot. Never execute commands."""
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import pytest

from civ_api import lua as lq, narrate


DATA = Path(__file__).with_name("data") / "policy_t205.json"


def replay(sample):
    gov = lq.parse_policies_response([sample["frame"]])
    candidates = {p.policy_type: p for p in gov.available_policies}
    assert candidates.keys() == sample["targets"].keys()
    # Projection is valid only for visible unlocked cards in this one snapshot.
    # Targeting a locked card can also change the other coverage counters.
    gov.coverage["shown"] = 1
    for key, oracle in sample["targets"].items():
        gov.available_policies = [candidates[key]]
        report = narrate.narrate_policies(gov)
        # The frozen T205 responses include the old static example. Match
        # every other byte while explicitly checking the new guidance.
        current = "Use set_policies with SLOT=POLICY_ID pairs from the current list. Fill every empty slot in one plan."
        legacy = "Use set_policies with slot assignments, e.g. '0=POLICY_AGOGE,1=POLICY_URBAN_PLANNING'"
        assert current in report and legacy not in report
        assert sha256(report.replace(current, legacy).encode()).hexdigest() == oracle["sha256"], (key, oracle["sequence"])


def test_all_policy_projections_match_native_individual_queries():
    replay(json.loads(DATA.read_text(encoding="utf-8")))


def test_each_lost_or_duplicated_native_row_is_detected():
    payload = json.loads(json.loads(DATA.read_text(encoding="utf-8"))["frame"].split("|", 1)[1])
    rows = payload["rows"]
    for i, row in enumerate(rows):
        for variant in (rows[:i] + rows[i+1:], rows + [row]):
            with pytest.raises(ValueError):
                lq.parse_policies_response(["POLICY_JSON|" + json.dumps(dict(payload, rows=variant))])


if __name__ == "__main__":
    samples = []
    for _ in range(101):
        start = perf_counter_ns()
        data = json.loads(DATA.read_text(encoding="utf-8"))
        replay(data)
        samples.append((perf_counter_ns() - start) / 1000)
    batch = median(samples)
    live = sum(r["us"] for r in data["targets"].values())
    print(f"{len(data['targets'])} exact matches, live sum {live} us, median replay {batch:.1f} us")
    print(f"With existing capture {live/batch:.1f}x, including native capture {live/(batch+data['snapshot_us']):.1f}x")
