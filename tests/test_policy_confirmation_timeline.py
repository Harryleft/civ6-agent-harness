"""Read local policy traces only. Native faults are covered separately in test_policy_lua_execution."""
import json
from pathlib import Path
import re

from test_congress_allocation_timeline import sections
from test_trade_timeline import ledger, result


def slots(log, n):
    rows = re.findall(r"^  Slot (\d+) \(([^)]+)\): .*? \((POLICY_[A-Z0-9_]+)\)$", result(log[n]), re.M)
    assert len(rows) == 8 and {int(row[0]) for row in rows} == set(range(8))
    return {int(slot): (kind, policy) for slot, kind, policy in rows}


def check(root):
    previous, current = (ledger(root, name) for name in ("IW", "IX"))
    def commands(log):
        return {n: row["input"] for n, raw in log.items() if n < 112 and (row := json.loads(raw))["event"] == "command"}

    assert len(commands(previous)) == 39 and commands(previous) == commands(current)
    assert json.loads(previous[1])["run_id"] != json.loads(current[1])["run_id"]
    for log in (previous, current):
        assert json.loads(log[1])["offline"] is False
        for n in (6, 64, 79, 103):
            assert sections(log, n) == sections(previous, n)
        assert sections(log, 6) == sections(log, 103)
        assert sections(log, 64) == sections(log, 79)
        assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(log[89])
        assert "No pending trade deals" in result(log[109])
        assert not json.loads(log[max(log)])["unresolved"]
        assert json.loads(log[max(log)])["event"] == "session_closing"
        for n, raw in log.items():
            entry = json.loads(raw)
            if entry["event"] == "pending":
                assert not any(entry["runtime"]["pending"].values())
        before = slots(log, 12)
        expected = before.copy()
        command = json.loads(log[42])["input"]
        assert command == json.loads(log[65])["input"]
        for item in command.split()[2:]:
            key, card = item.split("=")
            expected[int(key)] = (before[int(key)][0], card)
        assert {k for k in before if before[k] != expected[k]} == {0, 1, 2, 7}
        assert slots(log, 49) == slots(log, 73) == expected
        for n, code in ((21, "DUPLICATE_POLICY"), (24, "SLOT_MISMATCH"), (27, "POLICIES_UNCHANGED"),
                        (44, "POLICIES_SET"), (67, "POLICIES_UNCHANGED"), (70, "POLICIES_ALREADY_CHANGED")):
            row = json.loads(log[n])
            assert row["tool"] == "set_policies" and code in result(log[n])
            assert row["disposition"]["submitted"] is (n == 44)
            assert row["disposition"]["status"] == ("confirmed" if n in (27, 44, 67) else "not_submitted")
        assert "Policy change cost: 75 GOLD" in result(log[12])
        assert sections(log, 6)["overview"]["gold"] == 238.50390625
        assert "Gold: 238.50390625 " in result(log[32])
        assert sections(log, 64)["overview"]["gold"] == 163.50390625
        assert "Gold: 163.50390625 " in result(log[76])
        assert "UNIT_SUBMARINE (205g)" in result(log[35]) and "UNIT_SUBMARINE (100g)" in result(log[55])
        assert "(16,16): gold 145;" in result(log[41]) and "(16,16): gold 116;" in result(log[58])
    assert slots(current, 114) == slots(current, 12)
    assert result(current[114]) == result(current[12])


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
