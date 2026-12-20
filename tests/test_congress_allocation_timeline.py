"""Two real runs of the same oversubscribed ballot plus a final-version replay."""
import json
from pathlib import Path

from test_trade_timeline import ledger, result


def sections(log, n):
    data = json.loads(result(log[n]))
    assert data["status"] == "ready" and not any(data["pending"].values())
    assert len(data["sections"]) == 18
    return {k: v["data"] for k, v in data["sections"].items()}


def check(root):
    old, fixed, final = (ledger(root, key) for key in ("IE", "IF", "IG"))
    assert "OUTCOME_UNKNOWN" in result(final[58])
    pending = json.loads(final[60])["runtime"]["pending"]
    assert pending["congress"] and pending["turn"]
    assert "local request FINISHED" in result(final[63])
    assert json.loads(final[57])["arguments"] == json.loads(final[65])["arguments"]
    pending = json.loads(final[68])["runtime"]["pending"]
    assert not pending["congress"] and pending["turn"]
    inputs = json.loads(json.loads(old[57])["arguments"]["votes"])
    expected = {str(v.get("hash", v.get("proposal_key"))): (v["option"], count)
                for v, count in zip(inputs, (8, 2, 1, 1), strict=True)}
    assert len(expected) == 4 and all(v["votes"] == 8 for v in inputs)
    assert result(old[58]) == result(old[80])
    assert "requested votes=" not in result(old[63])
    for log in old, fixed, final:
        # IG has an additional confirm-only call before checking turn status.
        offset = 5 if log is final else 0
        confirmed = 66 if log is final else 58
        assert json.loads(log[57])["arguments"] == json.loads(log[79 + offset])["arguments"] == json.loads(old[57])["arguments"]
        assert "turn 222" in result(log[14])
        assert sections(log, 28) == sections(old, 28)
        assert sections(log, 6) == sections(log, 131 + offset) == sections(old, 6)
        assert not any(json.loads(log[133 + offset])["runtime"]["pending"].values())
        assert not json.loads(log[max(log)])["unresolved"]
        assert "Turn 222 -> 223" in result(log[69 + offset])
        assert sections(log, 28)["trade"]["capacity"] == 2
        assert "3 free route slot(s)" in result(log[94 + offset])
        after = sections(log, 74 + offset)
        assert after == sections(log, 97 + offset)
        meeting = after["congress"]
        assert meeting["favor"] == 7 and after["trade"]["capacity"] == 3
        assert len(meeting["vote_review"]) == 4
        for v in meeting["vote_review"]:
            assert v["status"] == "RECORDED"
            assert v["expected"] == v["observed"] == list(expected[v["key"]])
            if log is not old:
                assert v.pop("requested_votes") == 8
        assert after == sections(old, 74)
        debit, = [f for f in meeting["review_facts"] if f["kind"] == "debit"]
        assert debit["status"] == "UNKNOWN" and debit["data"]["observed_debit"] is None
        numeric, = [f for f in meeting["review_facts"] if f["kind"] == "numeric"]
        assert numeric["status"] == "MATCH" and numeric["data"]["metric"] == "outgoing_trade_capacity"
        assert [numeric["data"][k] for k in ("before", "after")] == ["2", "3"]
        if log is old:
            continue
        for n, cached in ((confirmed, False), (80 + offset, True)):
            event = json.loads(log[n])
            receipt = event["result"]["structuredContent"]["outcome"]["data"]
            assert receipt["cached"] is cached and receipt["submitted"] == (not cached and log is fixed)
            assert receipt["allocation"] == meeting["vote_allocation"]
            assert event["disposition"]["next_command"] == "congress show"
            assert [r["allocated"] for r in receipt["reductions"]] == [2, 1, 1]
        for n in (99, 103, 105, 107, 109):
            # These commands were never submitted to the game.
            assert json.loads(log[n - 1 + offset])["input"] == json.loads(old[n - 1])["input"]
            assert json.loads(old[n])["event"] == "dry_run" and json.loads(old[n])["static_arguments_valid"]
            assert json.loads(log[n + offset])["event"] == "command_blocked"
    print("T222 ballot budget and cached receipt verified. T231 restored. Debit remains unobserved.")


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
