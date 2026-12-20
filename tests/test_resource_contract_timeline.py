"""T231–232. Compare the same live commands, with native observations as controls."""
import json
from pathlib import Path

from test_congress_allocation_timeline import sections
from test_trade_timeline import ledger, result


def receipt(log, n):
    return json.loads(log[n])["result"]["structuredContent"]["outcome"]["data"]


def check(root):
    old, fixed = (ledger(root, key) for key in ("IQ", "IR"))
    commands = lambda log: {n: r["input"] for n, raw in log.items() if (r := json.loads(raw))["event"] == "command"}
    assert commands(old) == commands(fixed)
    for n in (6, 152, 225, 251, 286):
        assert sections(old, n) == sections(fixed, n)
    for log in (old, fixed):
        assert sections(log, 6) == sections(log, 286)
        assert "No pending trade deals" in result(log[292])
        assert not any(json.loads(log[294])["runtime"]["pending"].values())
        assert not json.loads(log[max(log)])["unresolved"]
        for n in (45, 52, 55, 60, 63, 66, 69, 72, 113, 179):
            r = receipt(log, n)
            assert r["trade_status"] == "preview" and r["cleanup_confirmed"] and r["draft_empty_confirmed"]
            assert r["evaluation"] == ("REJECTED" if n == 66 else "EQUALIZE_FAILED")
            assert ("AI response: REJECTED" in result(log[n])) == (log is old or n == 66)
            assert ("Acceptance unknown" in result(log[n])) == (log is fixed and n != 66)
        for test, send, cleanup in ((69, 77, 90), (113, 116, 129), (179, 184, 195)):
            assert commands(log)[test-2].replace("--mode test", "--mode send") == commands(log)[send-2]
            r, c = receipt(log, send), receipt(log, cleanup)
            assert r["submitted"] and r["accepted"] == (send != 184)
            assert c["cleanup_confirmed"]
            if send == 184:
                assert r["trade_status"] == "rejected" and c["trade_status"] == "declined"
            else:
                assert not c["submitted"] and r["request_id"] == c["request_id"]
        assert "TEA,29,1679835178,0,0,0,0,0" in result(log[36])
        assert "TEA,29,1679835178,1,0,0,0,4" in result(log[95])
        assert "JADE,20,399581372,2,1,0,0,4" in result(log[134])
        assert "JADE: 2 (1 surplus)" in result(log[140]) and "JADE: 1" in result(log[239])
        assert "RESOURCE_NOT_ELIGIBLE" in result(log[157]) and not json.loads(log[157])["disposition"]["submitted"]
        for n, native, partner, remaining in ((110, 98, 104, 30), (149, 137, 143, 30), (248, 236, 242, 29)):
            data = json.loads(result(log[n]))["data"]
            assert data["gold"]["balance"] == (38.50390625 if n != 248 else 47.0703125)
            assert "1,1,1,1,-1069574269,29,1,231,30" in result(log[native])
            terms = [("import", "RESOURCE_TEA", "Import from")]
            if n != 110:
                assert "2,1,0,0,-1069574269,20,1,231,30" in result(log[native])
                terms.append(("export", "RESOURCE_JADE", "Export to"))
                assert data["gold_installments"] == [dict(partner_id=1, direction="receive", amount=1,
                                                          duration=30, enacted_turn=231, remaining_turns=remaining)]
            if log is old:
                assert "resource_contracts" not in data
                assert "Import from player" not in result(log[partner])
                continue
            assert data["resource_contracts"] == [dict(partner_id=1, direction=direction, resource=key, amount=1,
                                                      duration=30, enacted_turn=231, remaining_turns=remaining)
                                                  for direction, key, _ in terms]
            for _, key, label in terms:
                message = f"{label} player 1: {key} x1 (from T231, {remaining} turns left)"
                assert message in result(log[partner]) and message not in result(log[partner+3])
        assert "PRODUCING|UNIT_TANK" in result(log[200]) and "Building: UNIT_TANK" in result(log[256])
        assert "Turn 231 -> 232" in result(log[228])
        for source, report, reserve in ((134, 140, 0), (203, 206, 1), (233, 239, 0)):
            assert f"OIL,45,-1504231670,25,0,6,{reserve},0" in result(log[source])
            line, = (s for s in result(log[report]).splitlines() if "OIL: " in s)
            assert "25/25 (+6/turn)" in line and (f"reserved for production {reserve}" in line) == (log is fixed)


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
