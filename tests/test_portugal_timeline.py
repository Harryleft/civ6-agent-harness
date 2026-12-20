"""Run directly against the two local Portugal T237–239 sessions."""
from pathlib import Path
import json

from test_trade_timeline import ledger, result


def frame(log, n):
    report = json.loads(result(log[n]))
    assert report["status"] == "ready" and not any(report["pending"].values())
    return {key: section["data"] for key, section in report["sections"].items()}


def verify(root):
    previous, old, new = (ledger(root, suffix) for suffix in ("HV", "HW", "HX"))
    for log in (old, new):
        last = json.loads(log[max(log)])
        assert last["event"] == "session_closing" and not last["unresolved"]
        assert not json.loads(log[max(log)-2])["runtime"]["has_pending"]
    assert frame(previous, 323) == frame(old, 6) == frame(new, max(new)-4)
    assert frame(old, 34) == frame(old, 390)
    pairs = [(34, 6), (73, 28), (215, 142), (240, 164), (282, 183), (343, 241), (363, 255)]
    for a, b in pairs:
        assert len(frame(old, a)) == 17 and frame(old, a) == frame(new, b)
    for a, b in [(51, 9), (76, 31), (232, 156), (366, 258),
                 (54, 12), (59, 15), (79, 34), (84, 39), (235, 159)]:
        assert json.loads(old[a-1])["arguments"] == json.loads(new[b-1])["arguments"]
        before, after = json.loads(old[a]), json.loads(new[b])
        left, right = before["disposition"], after["disposition"]
        assert left["submitted"] is False and right["submitted"] is False
        assert right["next_command"] == "trade routes"
        outcome = after["result"]["structuredContent"]["outcome"]
        assert outcome["data"]["next_command"] == "trade routes"
        assert result(old[a]).splitlines()[0] == result(new[b])
        if before["tool"] == "get_trade_destinations":
            assert left["code"] == "TOOL_REPORTED_ERROR" and left["next_command"] == "pending"
            assert outcome["code"] == "TRADE_DESTINATIONS_UNAVAILABLE"
        else:
            assert left["next_command"].startswith("help unit ")
            assert "reason" not in before["result"]["structuredContent"]["outcome"]["data"]
            assert outcome["data"]["reason"] == result(new[b]).split("|")[-1]
    for a, b in [(62, 20), (227, 148), (259, 170), (274, 178), (352, 244)]:
        assert result(old[a]) == result(new[b])
        assert json.loads(new[b])["disposition"]["status"] == "confirmed"
    assert "cost:225" in result(new[20]) and "moves_remaining:0" in result(new[148])
    assert "COMMEMORATION_ESPIONAGE" in result(new[170])
    assert frame(new, 183)["spies"][0]["status"] == "in_transit"
    assert "population fell from 7 to 6" in result(new[233])
    assert "Food:2 Prod:2 Gold:4 Faith:1" in result(new[238])
    before, after = frame(new, 241), frame(new, 255)
    assert [p["trade"]["active_count"] for p in (before, after)] == [4, 5]
    assert {p["trade"]["capacity"] for p in (before, after)} == {7}
    trader, = [t for t in after["trade"]["traders"] if t["unit_id"] == 1769488]
    assert trader["on_route"] and trader["route_dest"] == "里斯本"
    a, b = [next(c for c in p["cities"]["cities"] if c["city_id"] == 196610) for p in (before, after)]
    assert (a["food_surplus"], b["food_surplus"]) == (-2, 0)
    assert [b[k]-a[k] for k in ("food", "production", "gold", "faith")] == [2, 2, 4, 1]
    assert (a["production_turns_left"], b["production_turns_left"]) == (10, 9)
    print("Portugal T237–239 verified. Seven paired decisions, nine refusals, Egypt restored.")


if __name__ == "__main__":
    verify(Path(".scratch/civ6"))
