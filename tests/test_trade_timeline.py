"""Live T228–235. Do not infer a vote debit from balances across a turn."""
import hashlib
import json
from pathlib import Path

from test_decision_timeline import project
from test_trader_decision import SAMPLES, SOURCE

TRACE = SOURCE.with_name("trade-missions.json")


def ledger(root, suffix):
    records = (root / f"AdvancedSeven-20261212-{suffix}" / "debug.jsonl").read_bytes().splitlines()
    return {json.loads(raw)["sequence"]: raw for raw in records}


def result(raw):
    return json.loads(raw)["result"]["content"][0]["text"]


def capture(root):
    fj = ledger(root, "FJ")
    for n, key in [(241, "before"), (258, "after")]:
        rows = result(fj[n]).splitlines()
        if key == "before":
            rows = [r for r in rows if r.startswith("TRADE_")]
        assert SAMPLES[key] == dict(digest=hashlib.sha256(fj[n]).hexdigest(), rows=rows)
    fk = ledger(root, "FK")
    assert json.loads(result(fk[220]))["status"] == "blocked"
    points = {}
    for n in (28, 76, 101, 126, 174, 272, 361, 386):
        report = json.loads(result(fk[n]))
        point = project(f"FK{n}", hashlib.sha256(fk[n]).hexdigest(), report)
        sections = report["sections"]
        point["access"] = next(c["access_level"] for c in sections["diplomacy"]["data"] if c["player_id"] == 1)
        trade = sections["trade"]["data"]
        units = {u["unit_id"]: u for u in sections["units"]["data"] if u["unit_type"] == "UNIT_TRADER"}
        for trader in trade["traders"]:
            unit = units.pop(trader["unit_id"])
            assert (unit["x"], unit["y"], unit["moves_remaining"] > 0) == (
                trader["x"], trader["y"], trader["has_moves"])
        assert not units
        point["routes"] = {str(t["unit_id"]): [t["route_origin"], t["route_dest"], t["origin_yields"]]
                           for t in trade["traders"]}
        point["aid"] = any(o["item_name"] == "PROJECT_SEND_AID" and o["can_produce"]
                           for o in sections["production_262147"]["data"])
        point["notices"] = [r["type_name"] for r in sections["notifications"]["data"]]
        if n == 272:
            vote, = sections["congress"]["data"]["vote_review"]
            point["vote"] = vote
            point["debit"] = [r["status"] for r in sections["congress"]["data"]["review_facts"]
                              if r["kind"] == "debit"]
        points[point["source"]] = point
    return points


def test_two_traders_congress_and_concurrent_spy_endings():
    points = json.loads(TRACE.read_text())
    assert [p["turn"] for p in points.values()] == list(range(228, 236))
    idle = ["", "", ""]
    first = ["亚历山大", "埃赫塔吞", "Food:2 Prod:4 Gold:4 Faith:1"]
    second = ["底比斯", "亚历山大", "Food:3 Prod:1 Gold:4 Faith:1"]
    assert points["FK28"]["routes"] == {"1966093": idle}
    assert points["FK101"]["routes"] == {"1966093": first}
    assert points["FK126"]["routes"] == {"1966093": first, "2031618": idle}
    assert points["FK101"]["access"] == 2 and points["FK126"]["access"] == 1
    assert points["FK126"]["spies"]["费米"][1] == "none"
    assert points["FK126"]["spies"]["阿梅斯"][1:3] == ["FABRICATE_SCANDAL", 232]
    assert "阿梅斯" not in points["FK174"]["spies"]
    assert "NOTIFICATION_SPY_KILLED" in points["FK174"]["notices"]
    assert all(p["envoys"] == [11, 18, 1] for p in points.values())
    voted = points["FK272"]
    assert not points["FK174"]["aid"] and voted["aid"]
    assert voted["vote"] == dict(stage="STAGE2", kind="proposal", key="WC_EMERGENCY_REQUEST_AID_2_2",
                                 expected=[1, 3], observed=[1, 3], status="RECORDED")
    assert voted["debit"] == ["UNKNOWN"]
    assert "NOTIFICATION_REQUEST_FOR_AID_DECLARED" in voted["notices"]
    assert voted["routes"] == {"1966093": first, "2031618": second}
    prev, last = points["FK361"], points["FK386"]
    assert prev["production"]["262147"] == ["PROJECT_SEND_AID", 17]
    assert last["production"]["262147"] == ["PROJECT_SEND_AID", 16]
    assert "NOTIFICATION_SPY_CITY_SOURCES_GAINED" in last["notices"]
    for name, mission in [("费米", "GAIN_SOURCES"), ("哈马迪", "COUNTERSPY")]:
        assert prev["spies"][name][1:3] == [mission, 235]
        assert last["spies"][name][:3] == [prev["spies"][name][0], "none", None]


if __name__ == "__main__":
    root = Path(".scratch/civ6")
    assert capture(root) == json.loads(TRACE.read_text())
    fm = ledger(root, "FM")
    for n, received, granted in [(7, True, True), (25, False, False), (49, False, False),
                                  (79, False, True), (95, False, True)]:
        rows = result(fm[n]).splitlines()
        for label, flag in [("from", received), ("granted to", granted)]:
            assert f"  Open borders {label} 巴西: {'active' if flag else 'not active'}" in rows
    assert result(fm[36]).find("TERMS_MATCH") >= 0 and result(fm[41]).startswith("EVALUATION_REJECTED")
    assert result(fm[57]).startswith("DECLINED") and result(fm[68]).startswith("ACCEPTED")
    assert "cleanup confirmed" in result(fm[90]) and result(fm[98]).split() == ["0", "false", "true"]
    print("Verified FJ241/FJ258, eight FK decisions and the FM two-way/one-way branches.")
