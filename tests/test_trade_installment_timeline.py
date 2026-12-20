"""T231 with no trade, then the identical live coal purchase before and after repair."""
import json
from pathlib import Path

from test_congress_allocation_timeline import sections
from test_trade_timeline import ledger, result


def check(root):
    control, old, fixed = (ledger(root, key) for key in ("IN", "IO", "IP"))
    for log, restored in ((control, 84), (old, 126), (fixed, 126)):
        assert sections(log, 6) == sections(log, restored)
        assert "No pending trade deals" in result(log[restored + 6])
        assert not any(json.loads(log[restored + 8])["runtime"]["pending"].values())
        assert not json.loads(log[max(log)])["unresolved"]
        assert sections(log, 6)["overview"]["gold"] == 238.50390625
        assert "COAL: 0/25" in result(log[18])
        for n in (26, 29, 32, 35, 43):
            pos = n if log is control else n + 39
            assert json.loads(log[pos - 2])["input"] == json.loads(control[n - 2])["input"]
            assert json.loads(log[pos])["disposition"]["status"] == "confirmed"
    assert sections(control, 6) == sections(old, 6)
    assert sections(control, 60)["overview"]["gold"] == 243.375
    for n in (6, 60, 79, 99):
        before, after = sections(old, n), sections(fixed, n)
        payments = after["overview"].pop("gold_installments")
        assert before == after
        assert payments == json.loads(result(fixed[{6: 21, 60: 51, 79: 51, 99: 90}[n]]))["data"]["gold_installments"]
    assert json.loads(result(fixed[21]))["data"]["gold_installments"] == []
    for log in (old, fixed):
        assert "DEALS nil nil" in result(log[24])
        assert json.loads(log[25])["input"] == json.loads(old[25])["input"] == json.loads(log[38])["input"]
        assert "ACCEPTED" in result(log[27]) and "cleanup confirmed" in result(log[40])
        assert "COAL: 5/25" in result(log[57]) and "COAL: 5/25" in result(log[96])
        for n, turns, balance, rate, cost, native in ((51, 30, 225.50390625, 4.87109375, 53, 45),
                                                      (90, 29, 226.375, .87109375, 57, 104)):
            assert f"Gold\t{balance}\t57.87109375\t{cost}" in result(log[native])
            assert "1,1,0,0,99290615,-1,4,231,30" in result(log[native])
            data = json.loads(result(log[n]))["data"]
            assert data["gold"] == dict(balance=balance, per_turn=rate)
            if log is fixed:
                assert data["gold_installments"] == [dict(partner_id=3, direction="pay", amount=4, duration=30,
                                                          enacted_turn=231, remaining_turns=turns)]
            else:
                assert "gold_installments" not in data
            for m in (n - 3, n + 3):
                message = f"Pay player 3: 4 gold/turn (from T231, {turns} turns left)"
                assert (message in result(log[m])) == (log is fixed)
        assert "29回合内给佩德罗二世" in result(log[104])
        assert sections(control, 60)["overview"]["gold"] - sections(log, 99)["overview"]["gold"] == 13 + 4


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
