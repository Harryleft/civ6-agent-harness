"""Check the local HR–HT recordings. Run directly with the matching live logs present."""
import json
from pathlib import Path

from civ_api import planning
from test_power_timeline import frame
from test_trade_timeline import ledger, result


def report(records, n, balance, own, rival):
    status = frame(records, n)["envoys"]
    assert status["can_keep_envoys"] is False and status["tokens_available"] == balance
    city, = status["city_states"]
    assert city["player_id"] == 4 and city["suzerain_id"] == 0 and city["effective_envoys"] == own
    assert city["known_rival_envoys"] == {"1": rival, "2": 0, "3": 0}


def check(root):
    hr, hs, ht = (ledger(root, key) for key in ("HR", "HS", "HT"))
    for before, after in [(122, 6), (6, 28), (57, 58), (77, 76), (88, 82), (109, 88), (122, 94)]:
        old, new = frame(hr, before), frame(hs, after)
        assert len(new) == 18
        new["envoys"].pop("can_keep_envoys")
        new["envoys"]["city_states"][0].pop("known_rival_envoys")
        assert old == new
    assert frame(ht, 6) == frame(hs, 94) and frame(ht, 54) == frame(hs, 28)
    assert result(hr[15]) == result(hs[25]) == result(ht[60])
    assert result(hr[51]) == result(hs[67])
    assert result(hr[128]) == result(hs[100])
    for records, seq in [(hr, 46), (hs, 53)]:
        assert "阿梅斯在库马西成功除掉了敌方使者" in result(records[seq])
    assert result(hr[9]) == result(hr[54])
    for turn, seq, rival in [(231, 25, 19), (232, 67, 16)]:
        assert result(hs[seq]).splitlines() == [
            f"turn={turn} tokens=9 suzerain=0 reviewed=true", "major=0 effective=20",
            f"major=1 effective={rival}", "major=2 effective=0", "major=3 effective=0"]
    for seq, rival in [(31, 19), (61, 16)]:
        assert f"player 1={rival}" in result(hs[seq]) and "city-state keep" not in result(hs[seq])
    report(hs, 28, 9, 20, 19)
    report(hs, 58, 9, 20, 16)
    report(hs, 76, 8, 21, 16)
    report(hs, 94, 7, 22, 16)

    def compare(key, first, last):
        return planning.read_pair(root / f"AdvancedSeven-20261212-{key}" / "debug.jsonl", first, last)[1]

    mission = compare("HS", 28, 58)
    assert mission["envoys"] == {"city_states": {"4": {"known_rival_envoys": {"1": [19, 16]}}}}
    spy = mission["spies"]["on_map"]["1769472"]
    assert spy["status"] == ["on_mission", "escaping"] and spy["xp"] == [0, 15]
    for key, (a, b, c, d) in [("HR", (77, 88, 109, 122)), ("HS", (76, 82, 88, 94))]:
        delta = compare(key, a, b)["envoys"]
        assert delta["tokens_available"] == [8, 7] and delta["city_states"]["4"]["effective_envoys"] == [21, 22]
        assert compare(key, b, c)["spies"]["on_map"]["1769472"]["rank"] == [1, 2]
        assert compare(key, c, d)["spies"] == {"missing_on_map_ids": [1769472], "new_on_map_ids": []}
    assert "ESCAPE_ROUTE_CONFIRMED" in result(hs[91])
    for old, new, reason in [(131, 12, "NOT_A_CITY_STATE"), (134, 15, "SELF_TARGET"),
                             (137, 18, "NOT_A_CITY_STATE"), (91, 21, "NO_ENVOY_REVIEW")]:
        before, after = (json.loads(raw)["result"]["structuredContent"]["outcome"]
                         for raw in (hr[old], ht[new]))
        assert before["status"] == after["status"] == "not_submitted"
        assert "reason" not in before["data"] and after["data"]["reason"] == reason
        assert "stack traceback" not in result(ht[new])
    assert result(ht[9]) == result(ht[24])
    assert "remaining:6|spent:1|effective_envoys:22->23" in result(ht[27])
    report(ht, 33, 6, 23, 16)
    assert "major=0 effective=23" in result(ht[36])
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(ht[46])
    assert result(ht[57]) == result(hs[31])
    for records in (hr, hs, ht):
        close = json.loads(records[max(records)])
        assert close["event"] == "session_closing" and not close["unresolved"]
    print("HR–HT verified: 18 sections, influence, spy transitions, refusals and T231 restore")


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
