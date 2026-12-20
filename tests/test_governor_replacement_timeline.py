"""Check two-way governor replacements in Egypt T231 against native roster reads."""
import json
from pathlib import Path

from test_congress_allocation_timeline import sections
from test_trade_timeline import ledger, result


def rates(frame):
    return {c["city_id"]: c["loyalty_per_turn"] for c in frame["cities"]["cities"]}


def check(root):
    old, fixed, final = (ledger(root, key) for key in ("IH", "II", "IJ"))
    before = sections(old, 6)
    assert rates(before) == {65536: 24, 131073: 18, 196610: 24, 262147: 18}
    for log in old, fixed, final:
        last = 129 if log is old else 172
        assert sections(log, 6) == sections(log, last) == before
        assert result(log[9]) == result(log[last+3]) == result(old[9])
        assert not any(json.loads(log[last+5])["runtime"]["pending"].values())
        assert not json.loads(log[max(log)])["unresolved"]
        for i, row in log.items():
            event = json.loads(row)
            if i <= 107 and event["event"] == "command":
                assert event["input"] == json.loads(old[i])["input"]
        for n, name in ((35, "AMBASSADOR"), (84, "DEFENDER")):
            kind = f"GOVERNOR_THE_{name}"
            assert f"({kind}) — 亚历山大" in result(log[n-3])
            assert f"({kind}) — Unassigned" in result(log[n+3])
            assert (f"displaced:{kind},now:unassigned" in result(log[n])) == (log is not old)
        for n in (29, 41, 47, 90, 96):
            assert "displaced:" not in result(log[n])
        for n in (44, 81, 99):
            assert "亚历山大 (3 turns to establish) [owner:0, city:65536]" in result(log[n])
            assert "库马西 (5 turns to establish) [owner:4, city:65536]" in result(log[n])
        for n in (47, 50, 61):
            assert result(log[n]).startswith("GOVERNOR_UNCHANGED|")
            assert json.loads(log[n])["disposition"]["submitted"] is False
        assert "AFFLUENCE,spent:10" in result(log[58]) and "3 available, 10 spent" in result(log[81])
        for n in (64, 67, 70, 73):
            disposition = json.loads(log[n])["disposition"]
            assert disposition["status"] == "not_submitted"
            if log is old:
                assert disposition["next_command"].startswith("help governor ")
            else:
                assert disposition["next_command"] == json.loads(log[79])["input"]
        assert result(log[16]) == result(log[53]) == result(log[102])
        staged = sections(log, 105)
        assert staged["envoys"] == before["envoys"]
        assert rates(staged) == {**rates(before), 65536: 32}
        assert ["ENDTURN_BLOCKING_GOVERNOR_IDLE", "总督闲置"] in staged["blockers"]
        if log is old:
            continue
        assert "0 available, 13 spent" in result(log[119]) and "native can earn yes" not in result(log[122])
        assert "CANNOT_PROMOTE" in result(log[127]) and "CANNOT_APPOINT" in result(log[130])
        assert all(result(log[n]).startswith("ASSIGNED|") for n in (133, 136, 139))
        assert "0 available, 13 spent" in result(log[142])
        full = sections(log, 145)
        assert full["envoys"] == before["envoys"] and full["blockers"] == before["blockers"]
        assert rates(full) == {k: v + 8 for k, v in rates(before).items()}
        assert "NO_CURRENT_IDLE_REMINDER" in result(log[148])
    print("T231 governor replacement, city ownership, loyalty and title exhaustion verified. T231 restored.")


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
