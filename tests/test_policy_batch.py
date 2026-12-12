"""Emit a read-only diagnostic or verify a recorded series. No game transport here."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import shlex
from statistics import median
from time import perf_counter_ns

import pytest

from civ_api import lua as lq
from test_policy_lua_execution import PolicyConn


def decision_query():
    """Reuse the production predicates, replacing only the target and result formatting."""
    query = lq.build_policies_query()
    loop = "for policy in GameInfo.Policies() do"
    assert query.count(loop) == 1
    query = query.replace(loop, "local results={}; " + loop + " wanted=policy.PolicyType;")
    start = query.index("shown=shown+1;")
    stop = query.index("\n", start)
    tail = query.index('emit("POLICY_COVERAGE"', stop)
    return (query[:start] + 'results[#results+1]=wanted.."|"..tostring(canUse).."|"..why'
            + query[stop:tail] + 'print(table.concat(results,"\\n"))')


def decisions(lines):
    result = {}
    for line in lines:
        key, flag, reason = line.split("|")
        assert key.startswith("POLICY_") and key not in result and reason
        result[key] = ({"true": "yes", "false": "no", "nil": "unknown"}[flag], reason)
    assert result
    return result


@pytest.mark.parametrize("setup", [
    "", "goldBalance=69;unlockCost=70", "locked[7]=true;obsolete[1]=true",
    "culture.IsPolicyUnlocked=function() error('unavailable') end",
    "culture.CanSlotPolicy=function() return nil end",
])
def test_batch_agrees_with_every_individual_policy(setup):
    conn = PolicyConn()
    conn.lua.execute(setup)
    conn.lua.execute(decision_query())
    batch = decisions(conn.rows[0].splitlines())
    assert len(batch) == 7
    for key, decision in batch.items():
        conn.rows.clear()
        conn.lua.execute(lq.build_policies_query(key))
        card, = lq.parse_policies_response(conn.rows).available_policies
        assert card.policy_type == key
        assert decision == ({True: "yes", False: "no", None: "unknown"}[card.can_use_now], card.reason)
    assert not conn.submissions and not conn.unlocks


def command():
    code = decision_query().replace("\n", " ")
    return "developer lua " + shlex.quote(code) + " --context ingame --execute"


def verify(path, first, count, batches):
    events = {e["sequence"]: e for e in map(json.loads, path.read_text().splitlines())}
    timestamp = lambda i: datetime.fromisoformat(events[i]["timestamp"])
    def content(i):
        e = events[i]
        assert e["event"] == "tool_result" and not e["is_error"]
        return e["result"]["content"][0]["text"]

    baseline = {}
    for i in range(first, first + 3 * count, 3):
        assert events[i]["tool"] == "get_policies" and events[i]["request"] == i-1
        key = events[i-1]["arguments"]["policy_type"]
        report = content(i)
        assert key not in baseline and f"({key}):" in report
        value, = re.findall(r"\[can add now (yes|no|unknown); ([A-Z_]+)\]", report)
        baseline[key] = value
    single_ms = (timestamp(i) - timestamp(first-2)).total_seconds() * 1000
    durations = []
    for i in batches:
        assert events[i-3]["input"] == command()
        report = content(i)
        start = perf_counter_ns()
        assert decisions(report.splitlines()) == baseline
        verify_ms = (perf_counter_ns() - start) / 1e6
        durations.append((timestamp(i) - timestamp(i-3)).total_seconds() * 1000 + verify_ms)
    print(f"{len(baseline)} policies x {len(durations)} identical batches")
    print(f"Single queries {single_ms:.3f} ms, batch min/median/max "
          f"{min(durations):.3f}/{median(durations):.3f}/{max(durations):.3f} ms, "
          f"median speedup {single_ms / median(durations):.1f}x")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, help="debug.jsonl from a fixed game state")
    parser.add_argument("--first", type=int, default=180, help="first single-card result sequence")
    parser.add_argument("--count", type=int, default=140)
    parser.add_argument("--batches", type=int, nargs="+", default=range(617, 658, 4))
    args = parser.parse_args()
    if args.verify:
        verify(args.verify, args.first, args.count, args.batches)
    else:
        print(command())
