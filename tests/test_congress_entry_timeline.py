"""Local replay of two native branches. No game connection and no new votes."""

import json
from pathlib import Path

from test_power_timeline import frame
from test_trade_timeline import ledger, result


def capture():
    gl, gm, fx = [ledger(Path(".scratch/civ6"), tag) for tag in ("GL", "GM", "FX")]
    assert "OPEN_BORDERS" in result(gl[73]) and "OPEN_BORDERS" not in result(gm[9])
    assert result(gl[76]) == result(gm[15])
    assert result(gm[15]).splitlines()[-1].split() == ["source", "3", "0"]
    assert "Open borders from 巴西: active" in result(gm[12])
    assert "Open borders granted to 巴西: not active" in result(gm[12])
    assert "OPEN_BORDERS_OPTIONS_MISSING_OR_AMBIGUOUS" in result(gl[45]) and "OPEN_BORDERS_OPTIONS_MISSING_OR_AMBIGUOUS" in result(gm[28])
    assert "They give: 3 gold" in result(gm[23])
    assert "OPEN_BORDERS" in result(gm[129]) and result(gm[132]).count("quoted") == 2
    assert "TERMS_MATCH" in result(gm[138]) and result(gm[138]).count("Open Borders (duration=20 turns)") == 2

    for events, n in [(gl, 40), (fx, 38), (fx, 46)]:
        assert json.loads(events[n])["disposition"]["submitted"] is None
    for n, status, sent in [(18, "not_submitted", False), (63, "confirmed", True),
                            (68, "confirmed", False), (73, "not_submitted", False)]:
        disposition = json.loads(gm[n])["disposition"]
        assert disposition["submitted"] is sent and disposition["status"] == status
        assert disposition["next_command"] == "congress show"
    assert "WC_OPEN_UNAVAILABLE" in result(gl[40]) and "WC_OPEN_UNAVAILABLE" in result(gm[18])
    assert "WC_VOTING_OPEN|" in result(gm[63]) and "WC_VOTING_ALREADY_OPEN|" in result(gm[68])
    assert "WC_VOTE_PREFERENCES" in result(gm[73]) and "Favor: 116" in result(gm[78])
    assert json.loads(gm[75])["runtime"]["pending"]["congress"] is False

    before, after = frame(gm, 33), frame(gm, 110)
    assert [r["overview"]["turn"] for r in (before, after)] == [222, 223]
    assert "Turn 222 -> 223" in result(gm[105])
    plan = json.loads(json.loads(gm[80])["arguments"]["votes"])
    costs = before["congress"]["favor_costs"]
    assert "Cumulative favor: 1=0" in result(gm[60])
    assert sum(costs[item["votes"] - 1] for item in plan) == before["congress"]["favor"] == 116
    assert "favor=116/116" in result(gm[81]) and "WC_STAGE_FINISHED" in result(gm[97])
    assert json.loads(gm[83])["runtime"]["pending"]["congress"]
    assert not json.loads(gm[99])["runtime"]["pending"]["congress"]
    review = after["congress"]
    assert len(plan) == len(review["vote_review"]) == 4
    for entry, record in zip(plan, review["vote_review"], strict=True):
        assert record["key"] == str(entry.get("hash", entry.get("proposal_key")))
        assert record["status"] == "RECORDED" and record["observed"] == [entry["option"], entry["votes"]]
    facts = review["review_facts"]
    assert {r["key"] for r in facts if r["kind"] == "target" and r["status"] == "MATCH"} == {
        str(v["hash"]) for v in plan if "hash" in v}
    debit, = [r for r in facts if r["kind"] == "debit"]
    assert review["favor"] == 61 and debit["status"] == "UNKNOWN" and debit["data"]["observed_debit"] is None
    original = frame(gl, 12)
    assert len(original) == 18 and original == frame(gm, 126) == frame(gm, 146)
    assert "No pending diplomacy" in result(gm[141]) and not json.loads(gm[148])["runtime"]["has_pending"]


if __name__ == "__main__":
    capture()
    print("Verified one-way and reciprocal offers, voting entry, four ballots and 18 restored sections.")
