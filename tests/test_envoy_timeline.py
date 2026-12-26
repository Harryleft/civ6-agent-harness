"""Recheck real native readings against the FX–GB multi-domain captures."""
import json
from pathlib import Path

from test_power_timeline import frame, city
from test_trade_timeline import ledger, result

SAMPLES = Path("docs/acceptance/2026-12-12-advanced-seven")


def check_envoys(data, raw):
    head, *rows = result(raw).splitlines()
    turn, remaining, considered, pending, blocker = head.split()
    assert int(turn) == data["overview"]["turn"]
    assert int(remaining) == data["envoys"]["tokens_available"]
    assert sorted(tuple(map(int, row.split())) for row in rows) == sorted(
        (c["player_id"], c["effective_envoys"]) for c in data["envoys"]["city_states"])
    assert data["congress"]["favor"] == data["overview"]["diplomatic_favor"]
    return considered, pending, blocker


def contact(data):
    return next(c for c in data["diplomacy"] if c["player_id"] == 1)


def check_taruga(fy):
    samples = []
    for i, (n, raw) in enumerate([(93, 96), (110, 104), (144, 141), (155, 152)]):
        report = json.loads(result(fy[n]))
        assert report["status"] == "ready" and all(report["checks"].values())
        assert report["identity"] == dict(civilization="indonesia", seed=2064122368, player_id=0, turn=247)
        data = {k: v["data"] for k, v in report["sections"].items()}
        samples.append(data)
        assert check_envoys(data, fy[raw]) == ("true", "false", "23669119")
        assert data["overview"]["difficulty"] == "王子"
        assert data["overview"]["science_yield"] == 56.1
        assert data["overview"]["gold_per_turn"] == samples[0]["overview"]["gold_per_turn"] + i
        assert data["envoys"]["tokens_available"] == 4 - i
        assert next(s["effective_envoys"] for s in data["envoys"]["city_states"] if s["player_id"] == 6) == i
        for ident, duration in [(65536, 5), (196610, 8)]:
            assert city(data, ident)["currently_building"] == "PROJECT_ENHANCE_DISTRICT_CAMPUS"
            assert city(data, ident)["production_turns_left"] == duration
        assert contact(data)["leader_type"] == "LEADER_PERICLES"
        assert sorted(m["score"] for m in contact(data)["modifiers"]) == [-20, -6 if i else 12]
    assert [contact(s)["relationship_score"] for s in samples] == [-8, -26, -26, -26]
    assert {k for k in samples[0] if samples[0][k] != samples[1][k]} == {"overview", "victory", "diplomacy", "envoys"}
    assert samples[1]["diplomacy"] == samples[2]["diplomacy"] == samples[3]["diplomacy"]


def check_reminder(fx, fy, fz):
    assert [contact(frame(fx, n))["access_level"] for n in (148, 191)] == [1, 2]
    assert city(frame(fx, 191), 131073)["currently_building"] == "BUILDING_MARKET"
    assert result(fy[18]) == "ENVOY_SENT|player:4|remaining:10|spent:1|effective_envoys:21->22"
    assert frame(fy, 26)["overview"]["gold_per_turn"] == frame(fy, 7)["overview"]["gold_per_turn"] + 1
    assert all("NO_ENVOY_REVIEW" in result(fy[n]) for n in (10, 126, 289, 351))
    assert check_envoys(frame(fy, 280), fy[286]) == ("false", "false", "-2034242607")
    assert result(fy[306]).split() == ["226", "13", "false", "true", "-148733181", "4", "16"]
    before, after = [frame(fy, n) for n in (323, 345)]
    assert check_envoys(before, fy[320]) == ("false", "true", "-148733181")
    assert "Balance or turn changed" in result(fy[326]) and result(fy[331]) == result(fy[320])
    assert result(fy[337]) == "ENVOYS_KEPT|remaining:12|spent:0"
    assert check_envoys(after, fy[342]) == ("true", "false", "23669119")
    assert result(fy[342]) == result(fy[356])
    assert {k for k in before if before[k] != after[k]} == {"notifications", "blockers"}
    assert after == frame(fz, 7)
    for i, (n, raw) in enumerate([(7, 13), (26, 29), (40, 43), (54, 57)]):
        data = frame(fz, n)
        assert check_envoys(data, fz[raw]) == ("true", "false", "23669119")
        target, = data["envoys"]["city_states"]
        assert target["player_id"] == 4 and target["effective_envoys"] == 17 + i
        assert data["envoys"]["tokens_available"] == 12 - i
        assert target["suzerain_id"] == [1, 1, -1, 0][i]
        assert data["overview"]["favor_per_turn"] == [3, 3, 3, 4][i]


def check_arrivals(fz, ga, gb):
    assert "REOPENED_LOCAL|Turn 226" in result(fz[102])
    assert result(fz[158]).split() == ["131073", "1", "0", "-1", "850496935"]
    assert result(fz[166]).split() == ["131073", "1", "850496935", "12", "850496935"]
    assert [city(frame(fz, n), 131073)["currently_building"] for n in (7, 149, 199)] == [
        "BUILDING_BANK", "QUEUE_CURRENT_ITEM_UNKNOWN", "BUILDING_STOCK_EXCHANGE"]
    assert sorted(s["return_turn"] for s in frame(fz, 127)["spies"] if s["unit_id"] is None) == [228, 229]
    assert frame(fz, 245) == frame(ga, 7)
    assert {s["city_name"] for s in frame(ga, 7)["spies"]} == {"库马西"}
    assert result(fz[253]) == (SAMPLES / "FZ253-spies.txt").read_text(encoding="utf-8").strip()
    for n in (37, 70):
        assert {s["name"]: s["return_turn"] for s in frame(ga, n)["spies"] if s["unit_id"] is None} == {
            "哈马迪": 231, "费米": 231}
    for n in (114, 133, 152):
        assert result(ga[n]) == (SAMPLES / f"GA{n}-spies.txt").read_text(encoding="utf-8").strip()
    phases = [frame(ga, n) for n in (111, 130, 149)]
    assert [contact(p)["access_level"] for p in phases] == [1, 2, 2]
    assert [{s["unit_id"] for s in p["spies"] if "LISTENING_POST" in s["available_ops"]}
            for p in phases] == [{2162699, 2097165}, set(), set()]
    assert "CANNOT_ASSIGN_LISTENING_POST" in result(ga[136])
    assert json.loads(ga[136])["disposition"]["status"] == "not_submitted"
    assert {s["unit_id"]: (s["current_mission"], s["mission_end_turn"]) for s in phases[-1]["spies"]} == {
        1769472: ("FABRICATE_SCANDAL", 232), 2162699: ("GAIN_SOURCES", 235), 2097165: ("LISTENING_POST", 235)}
    assert phases[-1] == frame(gb, 6) and result(ga[152]) == result(gb[12])


if __name__ == "__main__":
    fx, fy, fz, ga, gb = (ledger(Path(".scratch/civ6"), k) for k in ("FX", "FY", "FZ", "GA", "GB"))
    check_taruga(fy)
    check_reminder(fx, fy, fz)
    check_arrivals(fz, ga, gb)
    print("Verified Taruga, Kumasi, production, simultaneous arrivals and mission exclusivity.")
