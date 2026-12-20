"""Recheck native T231 quotes, partial drafts and the two settled coal transfers."""
import json
from pathlib import Path

from test_congress_allocation_timeline import sections
from test_trade_timeline import ledger, result


def receipt(log, n):
    r = json.loads(log[n])
    data = r["result"]["structuredContent"]["outcome"]["data"]
    assert r["disposition"]["status"] == "confirmed"
    assert r["disposition"]["submitted"] is data["submitted"]
    return data


def check(root):
    old, staged, final = (ledger(root, key) for key in ("IK", "IL", "IM"))
    for log, restored in ((old, 77), (staged, 317), (final, 237)):
        assert sections(log, 6) == sections(old, 6) == sections(log, restored)
        assert not any(json.loads(log[restored+8])["runtime"]["pending"].values())
        assert "No pending trade deals" in result(log[restored+6])
        assert not json.loads(log[max(log)])["unresolved"]
        for n in (34, 39, 47):
            assert json.loads(log[n-1])["arguments"] == json.loads(old[n-1])["arguments"]
        for n, owner, item in ((34, 0, "OIL"), (39, 1, "IRON")):
            refusal = json.loads(log[n])["disposition"]
            assert refusal["submitted"] is False
            assert "RESOURCE_NOT_ELIGIBLE" in result(log[n])
            assert (f"owner={owner} type=RESOURCE_{item}" in result(log[n])) == (log is not old)
            assert (refusal["next_command"] == f"trade options {2-owner}") == (log is not old)
        assert "No pending trade deals" in result(log[44])
        assert ("DRAFT_PRESERVED" in result(log[39])) == (log is old)
        if log is old:
            assert "EXISTING_DRAFT" in result(log[47])
            continue
        assert "TERMS_MATCH" in result(log[47])
        assert "max=25 requested=26" in result(log[58]) and "max=40 requested=41" in result(log[63])
        assert "Oil x25" in result(log[68]) and "Coal x2" in result(log[73])
        assert "EVALUATION_REJECTED" in result(log[89])
        assert result(log[83]) == result(log[105])
        shift = 80 if log is final else 0
        def text(n):
            return result(log[n-shift])
        assert "13 gold, 4 gold/turn (30 turns)" in result(log[186 if log is staged else 111])
        assert "COAL: 0/25" in result(log[83]) and "COAL: 5/25" in text(212) and text(212) == text(234)
        assert "COAL: 3/25" in text(287)
        for i, ours, theirs in ((215, 5, 20), (231, 5, 20), (290, 3, 22)):
            left, right = text(i).split("Their tradeable resources:")
            assert f"煤 x{ours}" in left and f"煤 x{theirs}" in right
            assert "Our gold: 225.50390625" in left and "Their gold: 13 " in left
        assert "CURRENCY_UNAVAILABLE" in text(245) and "max=20 requested=21" in text(250)
        assert json.loads(text(221))["status"] == "blocked"
        for i in (237, 293):
            assert sections(log, i-shift)["overview"]["gold"] == sections(old, 6)["overview"]["gold"] - 13
        for first, close in ((196, 226), (266, 282)):
            assert json.loads(log[first-shift-1])["arguments"] == json.loads(log[close-shift-1])["arguments"]
            for n in (first, close):
                assert "HUMAN_ACCEPT_DEAL" in text(n)
                assert json.loads(staged[n])["disposition"]["submitted"] is None
            if log is final:
                a, b = receipt(log, first-shift), receipt(log, close-shift)
                assert a["request_id"] == b["request_id"] and a["target"] == b["target"] == 3
                assert a["submitted"] and not b["submitted"] and a["accepted"] and b["accepted"]
                assert not a["cleanup_confirmed"] and b["cleanup_confirmed"] and b["draft_empty_confirmed"]
    assert "offer limits" not in result(staged[231])
    assert "Our offer limits: gold 238, gold/turn (30 turns) 4" in result(final[108])
    assert "Our offer limits: gold 225, gold/turn (30 turns) unavailable" in result(final[151])
    assert "Their offer limits: gold 13, gold/turn (30 turns) 4" in result(final[151])
    for n, status in ((29, "preview"), (47, "preview"), (89, "rejected"), (100, "declined")):
        data = receipt(final, n)
        assert data["trade_status"] == status and not data["accepted"]
    print("Verified blocked draft, resource limits, two coal transfers, payment terms and T231 restoration.")


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
