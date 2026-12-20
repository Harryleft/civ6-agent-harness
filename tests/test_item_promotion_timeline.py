"""Replay the two purchase branches and promotion outcomes from local receipts."""

import json
from pathlib import Path

from test_power_timeline import city, frame
from test_trade_timeline import ledger, result


def outcome(log, n):
    return json.loads(log[n])["disposition"]


def check_refusals(gr, gs, gt):
    assert "BUILDING_WATER_MILL" not in result(gr[82]) and "UNIT_APOSTLE" not in result(gr[96])
    assert "CITY_ID_CHANGED" in result(gr[123])
    for old, new, reason in [
        (86, 10, "BUILDING_ALREADY_PRESENT"), (93, 17, "PREREQUISITE_BUILDINGS_ABSENT"),
        (103, 24, "PREREQUISITE_BUILDINGS_ABSENT"), (107, 31, "BUILDING_ALREADY_PRESENT"),
        (120, 38, "id:65536"), (132, 45, "id:65536"),
    ]:
        original = outcome(gr, old)
        assert original["submitted"] is False
        for log, n in [(gs, new), (gt, new + 46)]:
            after = outcome(log, n)
            assert after["submitted"] is False and after["code"] == original["code"]
            assert after["next_command"] != original["next_command"]
            assert json.loads(log[n+1])["input"] == after["next_command"]
            assert outcome(log, n+3)["status"] == "observed" and reason in result(log[n+3])


def faith_offer(report, city_id, item):
    option, = [o for o in report[f"production_{city_id}"] if o["item_name"] == item]
    quote, = [q for q in option["purchases"] if q["currency"] == "YIELD_FAITH"]
    assert quote["balance"] == report["overview"]["faith"]
    return quote["cost"], quote["can_purchase"]


def check_purchases(gr, gs, gt):
    start, band, both = [frame(gt, n) for n in (6, 33, 44)]
    assert start == frame(gr, 6) == frame(gs, 64)
    assert band == frame(gr, 57) and both == frame(gs, 6)
    for old, new in [(22, 10), (25, 13), (32, 17), (52, 30), (68, 41), (74, 47), (77, 50)]:
        assert result(gr[old]) == result(gt[new])
    assert "PRODUCING|BUILDING_WATER_MILL" in result(gt[10])
    assert "WATER_MILL" not in city(start, 65536)["buildings"] and "WATER_MILL" in city(band, 65536)["buildings"]
    assert city(band, 65536)["currently_building"] == "nothing"
    assert start["overview"]["gold"] - 135 == band["overview"]["gold"] == both["overview"]["gold"]
    assert start["overview"]["faith"] - 300 == band["overview"]["faith"] == both["overview"]["faith"] + 110
    assert "INSUFFICIENT_BALANCE" in result(gt[26]) and not outcome(gt, 26)["submitted"]
    assert not outcome(gt, 37)["submitted"] and "该地区有很多相同类型的单位" in result(gt[37])
    assert faith_offer(band, 65536, "UNIT_NATURALIST") == (300, False)
    assert faith_offer(band, 65536, "UNIT_CULTIST") == (110, True)
    for item, price, raised, uid in [("UNIT_ROCK_BAND", 300, 350, 2228226), ("UNIT_CULTIST", 110, 120, 2293775)]:
        assert faith_offer(start, 65536, item) == (price, True)
        assert faith_offer(both, 65536, item) == (raised, False)
        assert faith_offer(both, 131073, item) == (raised, True)
        unit, = [u for u in both["units"] if u["unit_id"] == uid]
        assert (unit["unit_type"], unit["x"], unit["y"]) == (item, 14, 9)
    assert "unit:2359312|cost:300" in result(gt[106]) and "faith 350 [can buy" in result(gt[114])


def check_promotion_and_escape(gt, gu):
    assert "Turn 231 -> 232" in result(gt[159]) and "XP:15/15" in result(gt[99])
    for old, new, status in [(179, 12, "unknown"), (195, 9, "unknown"), (198, 15, "partial")]:
        assert outcome(gt, old)["status"] == "observed" and outcome(gu, new)["status"] == status
        assert result(gt[old]).splitlines()[0] == result(gu[new]).splitlines()[0]
    assert result(gt[164]) == result(gu[18]) == result(gu[33])
    assert "Current candidate indices: 121,124,129" in result(gu[18])
    for n in (22, 26, 30, 52, 68, 72):
        assert outcome(gu, n)["submitted"] is False
    assert outcome(gu, 26)["next_command"] == "unit promotions 2228226"
    assert "PROMOTED|unit:2228226|PROMOTION_GOES_TO" in result(gu[37])
    assert result(gu[42]) == result(gu[55]) and "Acquired: PROMOTION_GOES_TO." in result(gu[42])
    assert "NEEDS PROMOTION" not in result(gu[48]) and "摇滚乐队可升级" not in result(gu[45])
    assert result(gu[58]) == result(gu[75]) and "routes: DISTRICT_CITY_CENTER" in result(gu[75])
    assert "ESCAPE_ROUTE_CONFIRMED|spy:1769472|DISTRICT_CITY_CENTER" in result(gu[79])
    assert "阿梅斯" not in result(gu[84]) and "阿梅斯在库马西执行捏造丑闻任务时被杀" in result(gu[87])
    assert {s["unit_id"] for s in frame(gu, 90)["spies"]} == {2162699, 2097165}


def capture():
    gr, gs, gt, gu = [ledger(Path(".scratch/civ6"), tag) for tag in ("GR", "GS", "GT", "GU")]
    check_refusals(gr, gs, gt)
    check_purchases(gr, gs, gt)
    check_promotion_and_escape(gt, gu)
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(gu[98])
    restored = frame(gu, 103)
    assert len(restored) == 18 and restored == frame(gr, 6)
    assert "No pending diplomacy" in result(gu[106]) and not json.loads(gu[108])["runtime"]["has_pending"]


if __name__ == "__main__":
    capture()
    print("Verified two T231 purchase branches, T232 promotion and escape, and 18 restored sections.")
