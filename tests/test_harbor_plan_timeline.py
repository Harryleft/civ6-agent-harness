"""Run against local game receipts. Each observation pair stays inside one loaded game."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from civ_api import planning, observation_changes
from test_trade_timeline import ledger, result

BASE = Path("docs/acceptance/2026-12-12-advanced-seven")
HARBOR = "DISTRICT_HARBOR"


def data(log, n):
    frame = json.loads(result(log[n]))
    assert frame["status"] == "ready" and not any(frame["pending"].values())
    return {k: row["data"] for k, row in frame["sections"].items()}


def check(root):
    old, new = (ledger(root, key) for key in ("IC", "ID"))
    for log in old, new:
        assert data(log, 6) == data(log, 129)
        assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(log[115])
        assert not any(json.loads(log[131])["runtime"]["pending"].values())
        assert not json.loads(log[max(log)])["unresolved"]
        assert "16,11" in result(log[21]) and "underway at (16,11)" in result(log[33])
        assert "existing unfinished site (16,11)" in result(log[45])
        assert result(log[24]) == result(log[48]) == "PRODUCING|DISTRICT_HARBOR|1 turns"
        assert "底比斯 finished building DISTRICT_HARBOR" in result(log[96])
        assert "HARBOR(16,11) [complete]" in result(log[107])
    for n in (6, 15, 18, 27, 30, 39, 42, 54, 93, 101):
        before, after = data(old, n), data(new, n)
        for key, rows in after.items():
            if key.startswith("production_"):
                for order in rows:
                    site = order.pop("resume_site")
                    if site:
                        assert n in (39, 42) and key == "production_196610"
                        assert order["item_name"] == HARBOR and site == "16,11"
        assert before == after
    for n in (18, 30, 42):
        a, b = (json.loads(log[n])["plan"] for log in (old, new))
        assert a["preferences"] == b["preferences"]
        assert not a["submitted"] and not b["submitted"]
        assert a["context"]["district_sites_to_verify"] == {"196610": [HARBOR]}
        assert bool(b["context"]["district_sites_to_verify"]) == (n == 18)
        if n == 42:
            assert a["upper"] == 2 and b["lower"] == b["upper"] == 25
            assert b["first_decisions"][0]["choice"] == "produce:DISTRICT:DISTRICT_HARBOR:resume@16,11"

    def compare(a, b):
        return planning.read_pair(root / "AdvancedSeven-20261212-ID/debug.jsonl", a, b)[1]

    buy = compare(6, 15)["cities"]["196610"]["orders"]["changed"]
    assert buy[HARBOR]["can_produce"] == [False, True]
    assert buy["UNIT_BUILDER"]["purchases"]["YIELD_GOLD"]["can_purchase"] == [True, False]
    pause = compare(15, 39)["cities"]["196610"]
    assert pause["districts"]["added"] == ["DISTRICT_HARBOR@16,11"]
    assert "completed_districts" not in pause and "currently_building" not in pause
    shot = compare(54, 93)["cities"]["131073"]
    assert shot["attack_targets_known"] == [True, False] and "attack_targets" not in shot
    turn = compare(93, 101)
    assert turn["trade"] == {"capacity": [2, 3]}
    assert turn["congress"] == {"turns_until_next": [11, 10], "favor": [86, 90]}
    assert turn["envoys"]["city_states"]["4"]["known_rival_envoys"]["1"] == [19, 16]
    assert turn["spies"]["on_map"]["1769472"]["status"] == ["on_mission", "escaping"]
    city = turn["cities"]["196610"]
    assert city["buildings"]["added"] == ["LIGHTHOUSE", "SHIPYARD"]
    assert city["completed_districts"]["added"] == ["DISTRICT_HARBOR@16,11"]
    assert city["orders"]["removed"] == [HARBOR] and "BUILDING_SEAPORT" in city["orders"]["added"]
    assert [p["fully_powered"] for p in city["power"]] == [True, False]
    other = turn["cities"]["131073"]
    assert other["garrison_hp"] == [171, 144] and other["wall_hp"] == [185, 142]
    assert other["occupied_repairs"]["added"] == other["pillaged_improvements"]["added"] == ["MINE@11,8"]
    print("T231-T232: original decision restored, verified site, new capacity, damage and mission changes.")


def reorder(root):
    # Independently perturb each roster without changing its game facts.
    count = 0
    indexed = {}
    for path in (BASE / "live-receipts.jsonl", BASE / "live-followup.jsonl"):
        for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()):
            if row.get("tool") == "get_decision_context" and row["disposition"] == "ready":
                indexed.setdefault(row["session"], {})[row["sequence"]] = row["raw_line_sha256"]
    for key, entries in indexed.items():
        logs = ledger(root, key)
        for n, digest in entries.items():
            assert hashlib.sha256(logs[n]).hexdigest() == digest
            frame = json.loads(result(logs[n]))
            if ("presentation" in frame or not isinstance(frame["sections"]["overview"]["data"], dict)
                    or frame["sections"]["outcome"]["data"] is not None):
                continue
            shuffled = deepcopy(frame)
            for name, row in shuffled["sections"].items():
                if name.startswith("production_"):
                    row["data"].reverse()
                    for order in row["data"]:
                        order["purchases"].reverse()
                elif name in ("spies", "diplomacy", "units"):
                    row["data"].reverse()
                elif name == "overview" and row["data"].get("gold_installments"):
                    row["data"]["gold_installments"].reverse()
                elif name in ("cities", "trade", "congress", "envoys", "victory"):
                    field = dict(cities="cities", trade="traders", congress="resolutions",
                                 envoys="city_states", victory="players")[name]
                    row["data"][field].reverse()
            delta = observation_changes(frame, shuffled)
            assert not any(value for field, value in delta.items() if field != "turns"), (key,n)
            count += 1
    print(count, "ready decisions unchanged by roster and quote permutations")


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
    reorder(Path(".scratch/civ6"))
