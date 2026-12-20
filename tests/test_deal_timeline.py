"""Recheck the native Egypt T231 trade and envoy sequence using local game logs."""
import json
from pathlib import Path

from test_power_timeline import frame
from test_trade_timeline import ledger, result


def empty(records, n):
    assert result(records[n]).splitlines()[0] == "count=0 session=nil pending=false"


def check(root):
    hj, hk, hl, hm = (ledger(root, name) for name in ("HJ", "HK", "HL", "HM"))
    baseline = frame(hj, 6)
    assert baseline["overview"]["turn"] == 231 and len(baseline) == 18
    for records, points in ((hj, [106]), (hk, [6]), (hl, [6, 33, 103]), (hm, [6, 106, 232])):
        for n in points:
            assert frame(records, n) == baseline
    assert "id=4 major=false" in result(hj[38]) and "库马西 (player 4)" in result(hj[22])
    assert "TARGET_NOT_MAJOR" in result(hk[9]) and "Our tradeable resources" not in result(hk[9])
    assert "石油 x25" in result(hj[15]) and "RESOURCE_OIL" not in result(hj[15])
    assert "RESOURCE_" in json.loads(hj[30])["message"]
    assert "石油=RESOURCE_OIL (one-time)" in result(hk[12])
    assert "玉=RESOURCE_JADE (30 turns)" in result(hk[12])
    assert "RESOURCE_OIL" not in result(hk[18]) and "巴西" in result(hk[18])
    assert "We give: Oil" in result(hk[21]) and "Jade (30 turns)" in result(hj[60])
    before, after = (json.loads(raw)["disposition"] for raw in (hj[28], hk[15]))
    assert before["submitted"] is None and before["next_command"] == "pending"
    assert after["submitted"] is False and after["next_command"] == "trade options 1"
    assert "EXISTING_DRAFT" in result(hl[12])
    assert result(hk[38]) == result(hl[9]) == result(hl[15])
    assert "239 0" in result(hl[15]) and "239 0" not in result(hk[32])
    assert "count=2" in result(hk[32]) and "count=2" in result(hk[38])
    empty(hl, 36)
    for records, old, new, outcome in (
        (hk, 21, 39, "TERMS_MATCH"), (hk, 29, 45, "counter-offer"),
        (hj, 123, 51, "REJECTED"), (hk, 35, 57, "TERMS_UNAVAILABLE"),
    ):
        assert outcome in result(records[old]) and outcome in result(hl[new])
        assert result(records[old+3]).startswith("count=2 session=nil pending=false")
        empty(hl, new+3)

    # The six caps are native maxima, not the rounded values in the economy panel.
    assert result(hk[43]) == result(hm[9])
    for old, new, owner, kind, duration, cap, at_cap in (
        (57,12,0,"GOLD",0,238,74), (65,26,0,"GOLD",30,4,56), (71,32,0,"FAVOR",0,86,80),
        (77,38,1,"GOLD",30,181,92), (83,44,1,"FAVOR",0,52,98), (89,50,1,"GOLD",0,661,86),
    ):
        enum = 99290615 if kind == "GOLD" else -1992090236
        assert f"1 {owner} {enum} {enum} {duration} true {cap}" in result(hm[9]).splitlines()
        assert json.loads(hl[old-2])["input"] == json.loads(hm[new-2])["input"]
        assert "TERMS_UNAVAILABLE" in result(hl[old])
        assert f"CURRENCY_LIMIT owner={owner} type={kind} turns={duration} max={cap} requested={cap+1}" in result(hm[new])
        assert json.loads(hm[new])["disposition"]["submitted"] is False
        assert "Trade test with 中国" in result(hm[at_cap])
        empty(hm, new+3)
        empty(hm, at_cap+3)

    assert "TERMS_MATCH" in result(hm[18]) and "EVALUATION_REJECTED" in result(hm[117])
    for n in (130, 146, 159):
        assert "DECLINED" in result(hm[n])
    for n in (170, 183):
        assert "HUMAN_ACCEPT_DEAL" in result(hm[n])
    assert "SESSION_CLOSED" in result(hm[178]) and "cleanup confirmed" in result(hm[183])
    for n, ours, theirs in ((167,238,0), (188,237,1)):
        text = result(hm[n])
        assert "巴西" in text and f"Our gold: {ours}.50390625" in text and f"Their gold: {theirs} (" in text
    empty(hm, 191)
    assert frame(hm, 194)["overview"]["gold"] == baseline["overview"]["gold"] - 1
    assert "max=237 requested=238" in result(hm[197])
    assert "remaining:8|spent:1|effective_envoys:20->21" in result(hm[200])
    assert "KEEP_ENVOYS_REFUSED" in result(hm[211])
    assert result(hm[203]) == result(hm[214]) and "tokens available: 8" in result(hm[214])
    assert result(hm[112]) == result(hm[235]) and result(hm[167]) == result(hm[238])
    empty(hm, 241)
    empty(hm, 244)
    assert not any(json.loads(hm[246])["runtime"]["pending"].values())
    assert frame(hm, 208)["overview"]["gold"] == baseline["overview"]["gold"] - 1


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
    print("Trade inventory, draft isolation, six caps, one native transfer and one envoy verified.")
