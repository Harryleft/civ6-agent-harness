"""Run directly on the local debug journals for Egypt's T231 policy window."""
import json
from pathlib import Path

from test_trade_timeline import ledger, result


def verify(root):
    old, new = (ledger(root, suffix) for suffix in ("HY", "HZ"))

    def decision(log, n):
        report = json.loads(result(log[n]))
        assert report["status"] == "ready" and not any(report["pending"].values())
        assert report["identity"]["turn"] == 231
        return {k: v["data"] for k, v in report["sections"].items()}

    def paired(n):
        m = n if n <= 12 else n + 3
        for key in ("tool", "arguments"):
            assert json.loads(old[n-1])[key] == json.loads(new[m-1])[key], (key, n)
        return result(old[n]), result(new[m])

    for log in (old, new):
        tail = json.loads(log[max(log)])
        assert tail["event"] == "session_closing" and not tail["unresolved"]
        assert not json.loads(log[max(log)-2])["runtime"]["has_pending"]
        assert decision(log, max(log)-4) == decision(old, 6)
    for n in (6, 75, 89, 131, 181):
        current = decision(new, n if n == 6 else n+3)
        assert current == decision(old, n) and len(current) == 18
        assert current["research"]["completed_civic_count"] == 45
        assert current["research"]["current_civic_progress_pct"] == 28
    for n in (45, 48, 51, 65, 70, 78, 81, 92, 95, 98, 101, 120, 134, 153, 161, 164, 167, 170, 178):
        left, right = paired(n)
        assert left == right, n
    assert "0=POLICY_AGOGE" in paired(9)[0] and "0=POLICY_AGOGE" not in paired(9)[1]
    assert all("POLICY_OBSOLETE" in t for n in (18, 21) for t in paired(n))
    for n in (86, 117, 175):
        left, right = paired(n)
        assert "POLICIES_ALREADY_CHANGED" in right
        assert "Use set_policies" in left and "Use set_policies" not in right
        assert "cost: free" not in right
    for n, reason in [(27, "POLICY_NOT_FOUND"), (30, "POLICY_OBSOLETE"), (40, "SLOT_MISMATCH"),
                      (112, "POLICIES_ALREADY_CHANGED"), (143, "POLICY_PLAN_INCOMPLETE")]:
        a, b = paired(n)
        assert a.splitlines()[0] == b
        assert json.loads(old[n])["disposition"]["next_command"] != "policy show"
        response = json.loads(new[n+3])
        assert response["disposition"]["submitted"] is False
        assert response["disposition"]["next_command"] == "policy show"
        outcome = response["result"]["structuredContent"]["outcome"]
        assert (outcome["code"] if n == 27 else outcome["data"]["reason"]) == reason
    for n in (35, 104, 148):
        left, right = paired(n)
        assert "already active" in left and "effects unverified" in right
        data = json.loads(new[n+3])["result"]["structuredContent"]["outcome"]["data"]
        assert data["noop"] and not data["submitted"]
    states = [decision(new, n) for n in (78, 92, 134, 184)]
    assert [s["overview"]["gold"] for s in states] == [238.50390625] + [163.50390625]*3
    for city, expected in [(65536, [3, 2, 3, 2]), (131073, [20, 14, 20, 20])]:
        assert [next(c["production_turns_left"] for c in s["cities"]["cities"]
                     if c["city_id"] == city) for s in states] == expected
    assert [any(b[0] == "ENDTURN_BLOCKING_FILL_CIVIC_SLOT" for b in s["blockers"]) for s in states] == [False, False, True, False]
    for n, price in [(45, 145), (92, 116), (134, 145), (161, 145), (178, 116)]:
        assert f"(11,11): gold {price};" in paired(n)[1]
    assert paired(125)[1].count(": EMPTY") == 2
    assert "effects unverified" in paired(158)[1] and "effects unverified" not in paired(158)[0]
    for n in (86, 125, 158, 175):
        assert "征收 (POLICY_EXPROPRIATION)" in paired(n)[1]
    for n, flag in [(12, False), (109, True), (128, True)]:
        before, after = (json.loads(t)["data"] for t in paired(n))
        assert "Verify actual completions" in after.pop("eligibility_scope")
        before.pop("eligibility_scope")
        assert before == after and after["change_conditions"]["civic_completed_this_turn"] is flag
    print("Egypt T231. Five paired decisions, one debit, two policy applications, original save restored.")


if __name__ == "__main__":
    verify(Path(".scratch/civ6"))
