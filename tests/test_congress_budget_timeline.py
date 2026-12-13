"""Local ledger replay. Use the native vote review, never the requested count as evidence."""
import json
from pathlib import Path

from test_power_timeline import city, frame
from test_trade_timeline import ledger, result


def vote_branch(events, pre, start, request, end, active, balance):
    assert result(events[start]) == active
    plan = json.loads(json.loads(events[request - 1])["arguments"]["votes"])
    entry = frame(events, end)
    review = entry["congress"]
    assert entry["overview"]["turn"] == 243 and review["favor"] == balance
    assert review["turns_until_next"] == 19
    assert city(entry, 131073)["currently_building"] == "nothing"
    assert sum(spy["status"] == "idle" for spy in entry["spies"]) == 2
    assert entry["envoys"]["tokens_available"] == 11
    assert result(events[end + 3]).split() == ["243", str(balance), "6", "2", "3", "GOLD", "1", "30", "242"]
    before = frame(events, pre)
    costs = before["congress"]["favor_costs"]
    assert costs[0] == 0
    budget = before["congress"]["favor"]
    rows = review["vote_review"]
    assert len(rows) == len(plan) == 3
    facts = review["review_facts"]
    targets = {f["key"]: f for f in facts if f["kind"] == "target"}
    rules = {f["key"]: f["data"] for f in facts if f["kind"] == "rule" and f["status"] == "ACTIVE"}
    assert len(rules) == len(targets) == 3
    net = 0
    for pref, row in zip(plan, rows, strict=True):
        key = str(pref["hash"])
        assert row["key"] == key and row["status"] == "RECORDED"
        assert targets[key]["status"] == "MATCH"
        option, count = row["observed"]
        assert option == pref["option"] and 1 <= count <= pref["votes"]
        cost = costs[count - 1]
        if count < min(len(costs), pref["votes"]):
            assert costs[count] > budget
        budget -= cost
        assert budget >= 0
        # Hypothesis for these runs, not a general rule or a same-frame debit receipt.
        if rules[key]["option"] == option:
            net += cost if targets[key]["data"]["observed"] == rules[key]["target"] else cost // 2
    debit, = [f for f in facts if f["kind"] == "debit"]
    assert debit["status"] == "UNKNOWN"
    assert debit["data"] == dict(before=169, after=None, planned=169-budget, observed_debit=None)
    assert f"favor={169-budget}/169" in result(events[request])
    assert net == 173 - balance
    return before, entry, plan


def capture():
    root = Path(".scratch/civ6")
    fu, fv, fw, fx = (ledger(root, key) for key in ("FU", "FV", "FW", "FX"))
    initial, traded, sent = (frame(fu, n) for n in (85, 169, 186))
    assert initial["congress"]["favor"] == 209 and initial["congress"]["max_votes"] == 10
    assert "TERMS_MATCH" in result(fu[104]) and result(fu[109]).startswith("EVALUATION_REJECTED")
    for n in (96, 125):
        assert "Favor: 209" in result(fu[n]) and "Favor: 25" in result(fu[n])
    assert result(fu[131]).startswith("ACCEPTED|") and "TRADE_CONFIRMATION_PENDING" in result(fu[145])
    assert json.loads(result(fu[153]))["pending"]["diplomacy"]
    assert "cleanup confirmed" in result(fu[164])
    assert traded["congress"]["favor"] == 169 and traded["congress"]["max_votes"] == 9
    assert traded["congress"]["favor_costs"] == initial["congress"]["favor_costs"][:-1]
    assert result(fu[178]) == result(fv[10]) == result(fw[24]) == result(fx[24]) == result(fx[100])
    assert result(fu[178]).split() == ["242", "169", "65", "2", "3", "GOLD", "1", "30", "242"]
    for data, remaining, effective in [(traded, 12, 20), (sent, 11, 21)]:
        assert data["envoys"]["tokens_available"] == remaining
        assert data["envoys"]["city_states"][0]["effective_envoys"] == effective
    assert sent == frame(fv, 7)
    assert "handler unavailable" in result(fv[29])
    assert result(fv[79]).splitlines()[:2] == ["true\ttrue\ttrue"] * 2
    control = frame(fv, 65)
    assert control["congress"]["favor"] == 173 and control["overview"]["favor_per_turn"] == 4
    assert result(fx[38]).startswith("WC_VOTING_OPEN") and "ALREADY_OPEN" in result(fx[46])
    agenda = result(fv[26])
    before, first, plan = vote_branch(fw, 21, 38, 41, 57, agenda, 83)
    again, second, reverse = vote_branch(fx, 21, 35, 51, 67, agenda, 127)
    third, aligned, changed = vote_branch(fx, 97, 111, 114, 130, agenda, 17)
    assert before == again == third
    assert plan == reverse[::-1] and changed == [plan[0], plan[1] | {"target": 2}, plan[2] | {"target": 2, "option": 2}]
    for branch in (first, second, aligned):
        assert {k for k in branch if branch[k] != control[k]} <= {"overview", "congress", "victory"}
    return initial["congress"]["favor_costs"], plan


if __name__ == "__main__":
    print(capture())
