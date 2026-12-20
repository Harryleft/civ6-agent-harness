"""One coal, two legal ports. The native rejection bounds the feasible plan."""
import json
from pathlib import Path

from civ_api import planning
from test_congress_allocation_timeline import sections
from test_trade_timeline import ledger, result


def decision(log, n):
    report = json.loads(result(log[n]))
    assert report["status"] == "ready" and not any(report["pending"].values())
    return {key: row["data"] for key, row in report["sections"].items()}


def plan(log, n, value, choices, stock=None):
    p = json.loads(log[n])["plan"]
    assert p["status"] == "optimal" and not p["submitted"]
    assert p["lower"] == p["upper"] == value
    assert [d["choice"] for d in p["first_decisions"]] == choices
    assert p["budgets"].get("RESOURCE_COAL") == stock
    if stock is not None:
        fresh = planning.optimize(json.loads(result(log[n])), preferences=p["preferences"])
        assert fresh["first_decisions"] == p["first_decisions"]
        assert fresh["upper"] == fresh["lower"] == value


def check(root):
    old, fixed = (ledger(root, key) for key in ("IS", "IT"))

    def commands(log):
        return {n: r["input"] for n, raw in log.items() if (r := json.loads(raw))["event"] == "command"}

    assert commands(old) == commands(fixed) and len(commands(old)) == 176
    for n in (6, 97, 124, 153, 165, 252, 286, 308, 311, 322, 349, 366, 369, 383, 400, 403, 425, 433, 472):
        before, after = decision(old, n), decision(fixed, n)
        for key, rows in after.items():
            if key.startswith("production_"):
                for row in rows:
                    row.pop("strategic_cost")
                    row.pop("resource_upkeep")
            if key == "units":
                for row in rows:
                    row.pop("upgrade_resource")
        assert before == after, n
    iron, ship = "produce:UNIT:UNIT_IRONCLAD", "produce:UNIT:UNIT_BATTLESHIP"
    keep = "keep:UNIT_BATTLESHIP"
    for log in old, fixed:
        assert sections(log, 6) == sections(log, 472)
        assert "No pending trade deals" in result(log[478])
        assert not any(json.loads(log[480])["runtime"]["pending"].values())
        assert not json.loads(log[max(log)])["unresolved"]
        for n in (100, 328):
            assert result(log[n]).startswith("ACCEPTED|")
            assert "cleanup confirmed" in result(log[n+13])
        for n, stock, reserved in ((121, 1, 0), (141, 0, 1), (232, 1, 0), (297, 0, 1),
                                   (319, 1, 0), (346, 2, 0), (360, 0, 2), (394, 0, 0), (448, 0, 0)):
            assert f"COAL: {stock}/25 (+0/turn) [reserved for production {reserved}]" in result(log[n])
        assert "Slot 0 (Military): 公海" in result(log[277])
        assert "COAL\t1\t0\t0\t0" in result(log[291])
        assert "PRODUCING|UNIT_IRONCLAD|9 turns" in result(log[294])
        assert "CANNOT_START|UNIT_IRONCLAD" in result(log[300]) and "RESOURCE_COAL" in result(log[300])
        assert json.loads(log[300])["disposition"]["submitted"] is False
        for n in (352, 355, 428, 445):
            assert result(log[n]).startswith("PRODUCING|UNIT_BATTLESHIP")
        assert result(log[439]).startswith("PRODUCING|UNIT_TANK")
        for n in (436, 442):
            assert "COAL\t0\t0\t0\t0" in result(log[n])
        assert "Turn 231 -> 232" in result(log[386])
        assert "invested 36" in result(log[419]) and "invested 18" in result(log[411])
        plan(log, 308, 10, ["keep:UNIT_IRONCLAD"])
        plan(log, 366, 28, [keep, keep])
        plan(log, 400, 28, [keep, keep])
    plan(old, 286, 20, [iron, iron])
    plan(old, 322, 28, [ship, ship])
    plan(fixed, 286, 10, [iron], 1)
    plan(fixed, 322, 14, [ship], 1)
    plan(fixed, 349, 28, [ship, ship], 2)
    plan(fixed, 425, 28, [ship, keep], 0)
    for cid in (131073, 262147):
        row, = (x for x in decision(fixed, 286)[f"production_{cid}"] if x["item_name"] == "UNIT_IRONCLAD")
        assert row["can_produce"] is True and row["production_progress"] == 0
        assert row["strategic_cost"] == dict(resource="RESOURCE_COAL", amount=1, available=1)
        assert row["resource_upkeep"] == dict(resource="RESOURCE_COAL", amount=1)


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
