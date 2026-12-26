"""One-cell substitutions preserve counts. Replay the native read before mutating it."""
from collections import Counter
import json
from time import perf_counter

import pytest

from test_domain_batch import CITIES, SAMPLE, parse_sections, readers, unpack


def substitutions(key, row):
    tag = row[0]
    if key == "diplomacy":
        if tag == "CIV":
            yield 7, True
            yield 8, 0.5
        elif tag == "MOD":
            yield 2, True
        elif tag == "ACTIONS":
            yield 2, "DECLARE_WAR"
            yield 2, row[2] * 2
        elif tag == "ALLIANCE":
            yield 3, 1.5
        elif tag == "ECITY":
            yield 3, -1
            yield 5, 0
        elif tag == "CIVCITIES":
            yield 2, 0  # Each participant in this capture has visible cities.
        elif tag == "MILITARY":
            yield 2, -1
    elif key == "spies" and tag == "SPY":
        yield 6, -1
        yield 7, -1
        yield 9, 64
        if row[11] == "COUNTERSPY":
            yield 12, "idle"
            yield 9, 2  # Counterspies protect the local player's districts.
    elif key == "envoys" and tag == "CS":
        yield 6, "None" if row[5] != "-1" else "印加"
        yield 5, "5" if row[1] != "5" else "4"  # Another known minor player.
    elif key == "congress":
        if tag == "WC_STATUS":
            yield 2, -2
            yield 3, -1
        if tag == "WC_RES":
            yield 7, False  # Leave a winning option and target on an undecided resolution.
            yield 9, False
    elif key.startswith("production_"):
        if tag in ("UNIT", "BUILDING", "DISTRICT", "PROJECT"):
            yield 2, "nan"
            yield 3, "1.5"
            yield 4, "inf"
            if tag in ("UNIT", "BUILDING") and len(row) == 5:
                yield 4, "9999999"  # Disagrees with the gold quote from this same read.
        if tag == "PRODUCTION_FACTS":
            yield 3, "nan"
            yield 4, "-1"
        if tag == "PRODUCIBLE":
            yield 3, "0"
            if row[3] == "true":
                yield 3, "false"  # Only test if the matching option includes a duration.
        if tag == "PURCHASE":
            yield 6, "1"
            if row[6] == "true" and float(row[4]) > 0:
                yield 5, "0"
                yield 5, "nil"
            if row[4] == "nil":
                yield 6, "true"


def variants(key, lines):
    if key in ("diplomacy", "spies", "congress"):
        prefix, raw = lines[0].split("|", 1)
        payload = json.loads(raw)
        rows = payload["rows"]
    else:
        rows = [line.split("|") for line in lines]
        payload = None
    for i, row in enumerate(rows):
        for pos, bad in substitutions(key, row):
            if row[0] == "PRODUCIBLE" and bad == "false" and rows[i-2][3] == "nil":
                continue
            original = row[pos]
            row[pos] = bad
            if payload is not None:
                changed = [prefix + "|" + json.dumps(payload, ensure_ascii=False), *lines[1:]]
            else:
                changed = [*lines[:i], "|".join(row), *lines[i+1:]]
            row[pos] = original
            yield f"{row[0]}[{pos}]={bad}", changed


def audit(key, lines):
    selected = readers(CITIES)
    parse_sections(selected, {key: lines})
    missed = Counter()
    total = 0
    for name, changed in variants(key, lines):
        total += 1
        try:
            parse_sections(selected, {key: changed})
        except ValueError:
            continue
        except (IndexError, TypeError, KeyError, OverflowError) as exc:
            name += " -> " + type(exc).__name__
        missed[name] += 1
    return total, dict(missed)


def capture():
    scope, frames = unpack(SAMPLE.with_name("CY251.txt").read_text(encoding="utf-8"), readers(CITIES))
    assert scope == (("CIVILIZATION_GRAN_COLOMBIA", -435812224, 0), 227)
    return frames


@pytest.mark.parametrize("key", readers(CITIES))
def test_same_size_corruptions_are_rejected(key):
    total, missed = audit(key, capture()[key])
    assert total > 0 and not missed, missed


@pytest.mark.parametrize("source,key,tag,pos,value", [
    ("DQ440", "spies", "OFFMAP_SPY", 1, " "),
    ("DQ440", "spies", "OFFMAP_SPY", 4, 0),
    ("DQ440", "spies", "OFFMAP_SPY", 5, -1),
    ("DQ440", "spies", "OFFMAP_SPY", 7, 64),
    ("DQ419", "spies", "SPY", 13, ["DISTRICT_CAMPUS"]),
    ("DQ419", "spies", "SPY", 13, ["DISTRICT_AERODROME"] * 2),
    ("DQ565", "spies", "SPY", 11, "SIPHON_FUNDS"),
    ("DQ565", "spies", "SPY", 14, ["UNKNOWN_OP"]),
    ("DQ467", "trade_1", "CAPTIVES", 2, ["龙 (name index -1)", "费 (name index 1)"]),
    ("DQ467", "trade_1", "CAPTIVES", 2, ["龙 (name index 1)", "费 (name index 1)"]),
    ("DQ565", "routes", "ROUTE", 6, True),
    ("DQ565", "routes", "ROUTE", 7, True),
])
def test_transfer_rejects_contradictory_choices(source, key, tag, pos, value):
    from test_domain_batch import replace_json

    points = json.loads(SAMPLE.with_name("domain-transfer.json").read_text(encoding="utf-8"))
    lines, = [p["frames"][key] for p in points if p["source"] == source]
    parse = readers([], [1], routes=True)[key][1]
    parse(lines)

    def change(rows):
        row = next(r for r in rows if r[0] == tag and
                   (tag != "SPY" or (r[12] == "escaping" if pos == 13 else r[11] == "COUNTERSPY"))
                   and (tag != "CAPTIVES" or r[1] == "OURS"))
        assert row[pos] != value
        row[pos] = value

    damaged = replace_json(lines, change)
    with pytest.raises(ValueError):
        parse(damaged)


if __name__ == "__main__":
    frames = capture()
    start = perf_counter()
    for key, lines in frames.items():
        count, missed = audit(key, lines)
        print(key, count, missed)
    print(f"{(perf_counter()-start)*1000:.2f} ms")
