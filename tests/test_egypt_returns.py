"""Verify the two T246 return checkpoints, including actions after the routes diverged."""
import json
from pathlib import Path

from test_power_timeline import city, frame
from test_trade_timeline import ledger, result


def check_advice(fr, fs, ft):
    for n in (7, 10, 13, 16, 19, 22, 25, 28):
        assert "ERR:GAME_OVER" in result(fs[n]) and json.loads(fs[n])["disposition"]["submitted"] is False
    for n, header in [(26, "DISTRICT_AERODROME placement options (18"), (47, "Resume BUILDING_EIFFEL_TOWER"),
                      (50, "BUILDING_TAJ_MAHAL placement options (7"), (32, "=== BUILDER TASKS (54")]:
        assert result(fr[n]).startswith(header)
    assert sum(result(fr[n]).count("can buy yes") for n in (53, 56, 59)) == 32
    assert result(fs[39]) == result(fr[26]) and result(fs[45]) == result(fr[47])
    assert result(fs[42]).startswith("BUILDING_TAJ_MAHAL placement options (7")
    assert result(fs[48]).startswith("=== BUILDER TASKS (52")
    for n in (51, 54, 57, 60):
        assert result(fs[n]) == result(ft[n - 41])
    assert frame(fs, 36) == frame(ft, 7)


def check_purchase(ft):
    before, after = frame(ft, 7), frame(ft, 33)
    assert result(ft[22]) == "TILE_PURCHASED|(1,14)|city:262147|cost:150|gold:198.1328125->48.1328125"
    assert after["overview"]["gold"] == before["overview"]["gold"] - 150 == 48.1328125
    assert "IRON@1,14" not in city(before, 262147)["unimproved_resources"]
    assert "IRON@1,14" in city(after, 262147)["unimproved_resources"]
    assert "(1,14): IRON" in result(ft[39])
    assert result(ft[27]).count("INSUFFICIENT_GOLD") == 16 and "(1,14):" not in result(ft[27])
    assert result(ft[30]).count("INSUFFICIENT_GOLD") == 11
    assert json.loads(ft[36])["disposition"]["submitted"] is False
    for data, expected in [(before, 9), (after, 0)]:
        gold = [quote for key, options in data.items() if key.startswith("production_")
                for obj in options for quote in obj["purchases"] if quote["currency"] == "YIELD_GOLD"]
        assert {q["balance"] for q in gold if q["balance"] is not None} == {data["overview"]["gold"]}
        assert sum(q["can_purchase"] is True for q in gold) == expected


def agent(data, name):
    spy, = [s for s in data["spies"] if s["name"] == name]
    return spy


def check_routes(fq, ft, fu):
    harbor, center = frame(ft, 7), frame(ft, 161)
    assert {k for k in harbor if harbor[k] != center[k]} == {"spies", "notifications"}
    for records, before, after, turn, uid in [(fq, 106, 137, 247, 2293760),
                                              (ft, 67, 106, 248, 2293760),
                                              (ft, 247, 276, 250, 2359304)]:
        moving = agent(frame(records, before), "巴希蒂")
        assert moving["return_turn"] == turn and moving["unit_id"] is None
        data = frame(records, after)
        arrival = agent(data, "巴希蒂")
        assert data["overview"]["turn"] == turn
        assert (arrival["unit_id"], arrival["city_name"], arrival["xp"]) == (uid, "亚历山大", 15)
        assert arrival["needs_promotion"]
    for n, access in [(67, 1), (106, 2), (186, 1), (220, 1)]:
        assert next(c["access_level"] for c in frame(ft, n)["diplomacy"] if c["player_id"] == 1) == access
    free, occupied = frame(ft, 106), frame(ft, 141)
    for name in ["巴希蒂", "丹德拉"]:
        assert agent(free, name)["mission_targets"]["COUNTERSPY"] == [[14, 9], [15, 10]]
    assert agent(occupied, "丹德拉")["mission_targets"]["COUNTERSPY"] == [[14, 9]]
    assert json.loads(ft[136])["disposition"]["submitted"] is False
    assert "target:14,9" in result(ft[145]) and result(ft[148]).count("mission: COUNTERSPY") == 3
    travelers = {s["name"]: s["return_turn"] for s in frame(ft, 241)["spies"] if s["unit_id"] is None}
    assert travelers == {"丹德拉": 251, "巴希蒂": 250}
    assert frame(ft, 276) == frame(fu, 7)
    assert "routes:2/2" in result(ft[253]) and frame(fu, 44)["trade"]["active_count"] == 2
    final = frame(fu, 55)
    assert final["outcome"]["is_defeat"] and final["trade"]["active_count"] == 1
    assert "贸易路线遭掠夺" in result(fu[64])
    # Disappearance at the terminal boundary does not establish arrival or death.
    header, *native = result(fu[67]).splitlines()
    assert header.split() == ["251", "0", "0"]
    assert {int(row.split()[0]) for row in native} == {s["unit_id"] for s in final["spies"]} == {2359304, 1900553, 1703947}
    assert not any(s["name"] == "丹德拉" for s in final["spies"])


if __name__ == "__main__":
    fq, fr, fs, ft, fu = [ledger(Path(".scratch/civ6"), "F" + key) for key in "QRSTU"]
    check_advice(fr, fs, ft)
    check_purchase(ft)
    check_routes(fq, ft, fu)
    print("Verified three arrivals, shared treasury, competing assignments, sight, routes and the terminal census.")
