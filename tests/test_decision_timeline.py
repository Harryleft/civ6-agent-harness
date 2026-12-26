"""Replay one real branch. Absence from its joint observations is a coverage gap only."""
import hashlib
import json
from itertools import product
from math import prod
from pathlib import Path
from statistics import median
from time import perf_counter

from test_domain_batch import SAMPLE

TRACE = SAMPLE.with_name("decision-timeline.json")
HOLDOUT = SAMPLE.with_name("decision-listening.json")
POINTS = {"FI": [7, 46, 63, 89, 106, 129, 152, 208, 239, 256, 297, 355, 385, 434],
          "FJ": [7, 44, 58]}
DOMAINS = ("diplomacy", "spies", "envoys", "production", "congress")


def project(name, digest, report):
    assert report["status"] == "ready" and all(report["checks"].values())
    def data(key):
        return report["sections"][key]["data"]
    assert report["identity"] == dict(civilization="egypt", seed=54122368, player_id=0, turn=data("overview")["turn"])
    congress = data("congress")
    envoys = data("envoys")
    city, = envoys["city_states"]
    assert city["player_id"] == 4 and city["suzerain_name"] == next(
        c["civ_name"] for c in data("diplomacy") if c["player_id"] == city["suzerain_id"])
    assert congress["favor"] == data("overview")["diplomatic_favor"]
    roster = {u["unit_id"]: u for u in data("units") if u["unit_type"] == "UNIT_SPY"}
    spies = {}
    for spy in data("spies"):
        uid = spy["unit_id"]
        if uid is not None:
            u = roster.pop(uid)
            assert (u["x"], u["y"]) == (spy["x"], spy["y"])
            if "needs_promotion" in spy:
                assert spy["needs_promotion"] == u["needs_promotion"]
        else:
            assert spy["status"] == "in_transit"
        assert spy["name"] not in spies  # Unique within this particular branch.
        spies[spy["name"]] = [uid, spy["current_mission"], spy["mission_end_turn"], spy["rank"],
                              spy["xp"], spy.get("needs_promotion"), spy["return_turn"]]
    assert not roster
    orders = {str(c["city_id"]): [c["currently_building"], c["production_turns_left"]]
              for c in data("cities")["cities"]}
    return dict(source=name, digest=digest, turn=report["identity"]["turn"],
                diplomacy={str(c["player_id"]): [c["diplomatic_state"], c["relationship_score"], c["has_embassy"]]
                           for c in data("diplomacy")},
                spies=spies, envoys=[envoys["tokens_available"], city["effective_envoys"], city["suzerain_id"]],
                production=orders, congress=[congress["favor"], congress["turns_until_next"]])


def capture(root):
    points = {}
    for session, ids in POINTS.items():
        raw = (root / f"AdvancedSeven-20261212-{session}" / "debug.jsonl").read_bytes().splitlines()
        records = {json.loads(b)["sequence"]: b for b in raw}
        def response(n):
            return json.loads(records[n])["result"]["content"][0]["text"]
        if session == "FI":
            assert json.loads(response(189))["status"] == "blocked"
            brief = json.loads(response(30))["sections"]
            for n, key in zip(range(12, 28, 3), ("spies", "envoys", "congress", "diplomacy",
                                                "production_65536", "production_131073"), strict=True):
                assert brief[key]["data"] == response(n)
            congress = json.loads(response(355))["sections"]["congress"]["data"]
            votes = congress["vote_review"]
            assert all(v["status"] == "RECORDED" and v["expected"] == v["observed"] for v in votes)
            assert [v["observed"] for v in votes] == [[2, 1], [1, 6], [1, 5], [1, 3]]
            facts = congress["review_facts"]
            assert [f["status"] for f in facts if f["kind"] == "target"] == ["MATCH"] * 3
            assert [f["status"] for f in facts if f["kind"] == "debit"] == ["UNKNOWN"]
        for n in ids:
            key = f"{session}{n}"
            points[key] = project(key, hashlib.sha256(records[n]).hexdigest(), json.loads(response(n)))
    return points


def capture_holdout(root):
    records = (root / "AdvancedSeven-20261212-FJ" / "debug.jsonl").read_bytes().splitlines()
    points = {}
    for raw in records:
        record = json.loads(raw)
        n = record["sequence"]
        if n not in (106, 123, 164, 183, 194):
            continue
        report = json.loads(record["result"]["content"][0]["text"])
        point = project(f"FJ{n}", hashlib.sha256(raw).hexdigest(), report)
        sections = report["sections"]
        tower, = [p for p in sections["production_131073"]["data"] if p["item_name"] == "BUILDING_EIFFEL_TOWER"]
        point["tower"] = [tower["can_produce"], tower["production_progress"]]
        point["access"] = next(c["access_level"] for c in sections["diplomacy"]["data"] if c["player_id"] == 1)
        points[point["source"]] = point
    return points


def test_independent_holdout_after_civic_and_early_counterspy_release():
    initial = json.loads(TRACE.read_text(encoding="utf-8"))["FJ58"]
    points = json.loads(HOLDOUT.read_text(encoding="utf-8"))
    before, after, reopened, arrived, assigned = [points[k] for k in ("FJ106", "FJ123", "FJ164", "FJ183", "FJ194")]
    assert initial["envoys"] == [9, 17, 1] and before["envoys"] == [12, 17, 1]
    assert after["envoys"] == assigned["envoys"] == [11, 18, 1]
    assert before["tower"] == [False, 37] and after["tower"] == [True, 37]
    assert reopened["turn"] == after["turn"] == 226 and reopened["spies"]["哈马迪"][1] == "none"
    assert reopened["production"]["131073"] == ["BUILDING_EIFFEL_TOWER", 53]
    assert arrived["turn"] == assigned["turn"] == 227 and assigned["tower"] == [True, 56]
    assert arrived["production"] == assigned["production"]
    assert arrived["spies"]["费米"][:2] == [1900553, "none"]
    assert assigned["spies"]["费米"][:3] == [1900553, "LISTENING_POST", 231]
    assert (arrived["access"], assigned["access"]) == (1, 2)
    assert assigned["spies"]["阿梅斯"] == initial["spies"]["阿梅斯"]
    assert assigned["spies"]["哈马迪"][1:3] == ["COUNTERSPY", 235]


def test_egypt_simultaneous_orders_ballot_and_spy_turnover():
    points = json.loads(TRACE.read_text(encoding="utf-8"))
    assert [p["turn"] for p in points.values()] == sorted(p["turn"] for p in points.values())
    assert all(sum(p["envoys"][:2]) == 26 for p in points.values())
    for key, p in points.items():
        assert p["source"] == key
        assert p["congress"][1] == (222 - p["turn"]) % 20
    assert points["FI7"]["envoys"] == [17, 9, 1] and points["FJ58"]["envoys"] == [9, 17, 1]
    assert points["FI297"]["spies"]["阿梅斯"][-1] == 224
    assert points["FI385"]["spies"]["阿梅斯"][0] == 1769472
    for city in ("65536", "196610"):
        assert points["FI297"]["production"][city] == ["UNIT_SPY", 1]
    assert points["FI355"]["production"]["196610"] == ["UNIT_SPY", 2]
    assert "费米" not in points["FI385"]["spies"]
    assert points["FI434"]["spies"]["费米"][0] == 1835017
    assert points["FI385"]["spies"]["哈马迪"][1:3] == ["COUNTERSPY", 231]
    assert points["FJ7"]["spies"]["哈马迪"][1:6] == ["none", None, 1, 15, True]
    last = points["FJ58"]
    assert last["spies"]["哈马迪"][1:6] == ["COUNTERSPY", 233, 2, 15, False]
    assert last["spies"]["费米"][-1] == 227
    assert last["spies"]["阿梅斯"][1:3] == ["FABRICATE_SCANDAL", 232]
    assert last["diplomacy"]["3"][2] is False


def coverage(points, indexed, *, per_city=False):
    # Encode distinct projected states. Do not cross the different spy schemas by
    # interpreting a missing promotion flag as False.
    cities = sorted(next(iter(points.values()))["production"]) if per_city else []
    dictionaries = [{} for _ in range(len(DOMAINS) + max(0, len(cities) - 1))]
    rows = set()
    for p in points.values():
        values = [p[k] for k in DOMAINS if k != "production"]
        values.extend([p["production"][k] for k in cities] if cities else [p["production"]])
        rows.add(tuple(d.setdefault(json.dumps(v, sort_keys=True), len(d))
                       for d, v in zip(dictionaries, values, strict=True)))
    sizes = tuple(map(len, dictionaries))
    if not indexed:
        bitmap = bytes(combo in rows for combo in product(*map(range, sizes)))
    else:
        bitmap = bytearray(prod(sizes))
        for row in rows:
            offset = 0
            for width, i in zip(sizes, row, strict=True):
                offset = offset * width + i
            bitmap[offset] = 1
        bitmap = bytes(bitmap)
    return sizes, bitmap


def test_exact_joint_coverage_matches_enumeration():
    points = json.loads(TRACE.read_text(encoding="utf-8"))
    for split in (False, True):
        assert coverage(points, True, per_city=split) == coverage(points, False, per_city=split)


if __name__ == "__main__":
    points = capture(Path(".scratch/civ6"))
    holdout = capture_holdout(Path(".scratch/civ6"))
    if not HOLDOUT.exists():
        HOLDOUT.write_text(json.dumps(holdout, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert holdout == json.loads(HOLDOUT.read_text(encoding="utf-8"))
    if not TRACE.exists():
        TRACE.write_text(json.dumps(points, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert points == json.loads(TRACE.read_text(encoding="utf-8"))
    for split in (False, True):
        samples = {False: [], True: []}
        for i in range(7):
            outputs = {}
            for fast in (bool(i % 2), not bool(i % 2)):
                start = perf_counter()
                sizes, outputs[fast] = coverage(points, fast, per_city=split)
                samples[fast].append(perf_counter() - start)
            assert outputs[True] == outputs[False]
        slow, fast = map(median, samples.values())
        print(sizes, len(outputs[True]), sum(outputs[True]), slow, fast, slow / fast)
