"""Adversarial changes to genuine observations, isolated from the game.

Only one domain changes at a time. Validate every clean input before probing.
The fast path reuses the independent, unchanged reads and identical mutations.
"""
from collections import Counter
import json
from statistics import median
from time import perf_counter

from test_domain_batch import SAMPLE, readers
from test_domain_invariants import capture
from test_domain_transitions import EGYPT_CITIES, EIFFEL


def observations():
    yield "CY251", capture()
    for path in [EIFFEL, *sorted(SAMPLE.parent.glob("domain-*.json")),
                 *(SAMPLE.with_name(f"{name}-mali.json") for name in ("ballot", "branch", "geneva", "two-routes", "voting", "reverse", "terminal"))]:
        for entry in json.loads(path.read_text(encoding="utf-8")):
            yield entry["source"], entry["frames"]


def changes(key, lines):
    if key in ("diplomacy", "spies", "congress"):
        prefix, raw = lines[0].split("|", 1)
        frame = json.loads(raw)
        rows = frame["rows"]

        def edit(index, column, value):
            copy = list(rows)
            copy[index] = list(rows[index])
            copy[index][column] = value
            return [prefix + "|" + json.dumps(dict(frame, rows=copy), ensure_ascii=False), *lines[1:]]

        power = center = slot = resolution = None
        declaring = {r[1] for r in rows if r[0] == "ACTIONS" and "DECLARE_WAR" in r[2]}
        hidden = {r[1] for r in rows if r[0] == "CIV" and r[8] < 3}
        for i, r in enumerate(rows):
            if r[0] == "CIV" and not r[4]:
                yield "unmet", edit(i, 10, True)
            elif r[0] == "CIV":
                yield "empty_contact", edit(i, 2, " ")
                yield "empty_relationship", edit(i, 6, "")
                yield "negative_access", edit(i, 8, -1)
                if r[1] in declaring:
                    yield "war_twice", edit(i, 5, True)
            elif r[0] == "ACTIONS":
                yield "invented_action", edit(i, 2, ["SEND_FREE_GOLD"])
            elif r[0] == "MILITARY":
                if power is not None:
                    yield "own_strength", edit(i, 3, power + 1)
                power = r[3]
            elif r[0] == "MOD":
                yield "modifier_tail", edit(i, slice(4, None), ["extra"])
                yield "unrecognized_detail", edit(i, 0, "MODIFIER")
            elif r[0] == "ECITY":
                yield "nameless_center", edit(i, 2, "")
                yield "negative_walls", edit(i, 8, -1)
                if center is not None:
                    yield "city_center", edit(i, slice(3, 5), center)
                center = r[3:5]
            elif r[0] == "AGENDA" and r[1] in hidden and r[2] == "HIDDEN":
                yield "hidden_agenda", edit(i, 4, "disclosed")
            elif r[0] == "OFFMAP_SPY":
                yield "invalid_destination", edit(i, 2, -10000)
            elif r[0] == "SPY":
                yield "fractional_moves", edit(i, 7, 0.25)
                if r[9] >= 0:
                    yield "unnamed_station", edit(i, 8, " ")
                if r[12] == "on_mission":
                    yield "invalid_current_mission", edit(i, 11, "INVALID")
                    yield "offmap_on_mission", edit(i, 3, -9999)
                if r[12] == "idle":
                    yield "transit_in_city", edit(i, slice(10, None), [[], "none", "in_transit", [], [], {}, None])
                if slot is not None:
                    yield "two_generations", edit(i, 1, slot + 65536)
                slot = r[1]
                if r[12] != "idle" or len(r) < 16:
                    continue
                yield "unknown_action", edit(i, 14, ["IMPOSSIBLE_ACTION"])
                if r[15].get("TRAVEL"):
                    yield "duplicate_destination", edit(i, 15, dict(r[15], TRAVEL=r[15]["TRAVEL"] * 2))
            elif r[0] == "WC_RES":
                if resolution is not None:
                    yield "split_resolution_hash", edit(i, 2, resolution)
                resolution = r[2]
                yield "fabricated_hash", edit(i, 2, f"HASH_{r[1]+1}")
                yield "empty_resolution_title", edit(i, 3, " ")
                if r[7]:
                    yield "invalid_winner", edit(i, 8, -2)
                yield "missing_resolution", edit(i, 2, " ")
                if r[7]:
                    yield "wrong_phase", edit(i, 7, False)
        if key == "congress":
            for i, line in enumerate(lines):
                if line.startswith("WC_PHASE|"):
                    fields = line.split("|")
                    if fields[4] == "NONE":
                        yield "unbound_allocation", [*lines, "WC_ALLOCATION|resolution:1 option=1 votes=1 cost=0"]
                    if fields[1] == "false":
                        yield "inactive_stale", [*lines[:i], "|".join([*fields[:4], "STALE", *fields[5:]]), *lines[i+1:]]
                    fields[3] = "-1"
                    yield "negative_turn", [*lines[:i], "|".join(fields), *lines[i+1:]]
                if line.startswith("WC_ALLOCATION|"):
                    yield "conflicting_allocation", [*lines, line + " extra"]
        return

    names, balances = {}, {}
    for i, line in enumerate(lines):
        row = line.split("|")

        def replace(column, value):
            fields = list(row)
            fields[column] = value
            return [*lines[:i], "|".join(fields), *lines[i+1:]]

        if row[0] == "CS":
            yield "empty_minor", replace(2, " ")
            if row[5] not in ("-1", "?"):
                if row[5] in names:
                    yield "suzerain_identity", replace(6, names[row[5]] + "!")
                names[row[5]] = row[6]
        elif row[0] in ("UNIT", "BUILDING", "DISTRICT", "PROJECT"):
            # Preserve group and detail keys. A missing item must still fail.
            yield "blank_order", [l.replace(f"|{row[1]}|", "| |") for l in lines]
            if row[0] in ("DISTRICT", "PROJECT"):
                yield "unquoted_gold", replace(4, "99")
        elif row[0] == "PURCHASE":
            if row[5] != "nil":
                if row[3] in balances:
                    yield "split_budget", replace(5, str(float(row[5]) + 1))
                balances[row[3]] = row[5]
            if row[6] == "true":
                yield "blocked_purchase", replace(8, "BUILDING_ALREADY_PRESENT")
            if row[8] == "CURRENCY_NOT_SUPPORTED":
                yield "unsupported_price", replace(4, "15") if row[3] == "YIELD_FAITH" else replace(7, "true")


def audit(samples, *, fast):
    selected = readers(EGYPT_CITIES)
    counts, missed = Counter(), {}
    verified = {}

    def accept(key, rows):
        try:
            selected[key][1](list(rows))
        except ValueError:
            return False
        return True

    for source, frames in samples:
        original = {k: tuple(v) for k, v in frames.items() if k in selected}
        for key, lines in original.items():
            identity = key, lines
            if fast and identity in verified:
                counts.update(verified[identity])
                continue
            assert accept(key, lines), (source, key)
            cases = Counter()
            for name, changed in changes(key, lines):
                cases[name] += 1
                if not fast:
                    for other, rows in original.items():
                        if other != key:
                            assert accept(other, rows)
                if accept(key, changed):
                    missed.setdefault(name, (source, key))
            counts.update(cases)
            if fast:
                verified[identity] = cases
    return counts.total(), counts, missed


def test_five_domains_against_live_projections():
    n, counts, missed = audit(observations(), fast=True)
    assert n > 0 and not missed, (counts, missed)
    assert set(counts) == {
        "unmet", "own_strength", "city_center", "hidden_agenda", "unknown_action",
        "duplicate_destination", "wrong_phase", "negative_turn", "unbound_allocation",
        "conflicting_allocation", "empty_minor", "suzerain_identity", "split_budget",
        "blocked_purchase", "unsupported_price", "negative_access", "war_twice", "invented_action",
        "two_generations", "missing_resolution", "inactive_stale",
        "blank_order", "unquoted_gold",
        "empty_contact", "empty_relationship", "nameless_center", "negative_walls",
        "modifier_tail", "unrecognized_detail", "invalid_destination", "fractional_moves",
        "unnamed_station", "invalid_current_mission", "offmap_on_mission", "transit_in_city",
        "split_resolution_hash", "fabricated_hash", "empty_resolution_title", "invalid_winner",
    }


if __name__ == "__main__":
    samples = list(observations())
    def measure(fast):
        start = perf_counter()
        result = audit(samples, fast=fast)
        return result, perf_counter() - start

    runs = [measure(flag) for _ in range(3) for flag in (False, True)]
    first = runs[0][0]
    assert all(result == first for result, _ in runs) and not first[2], first
    base, fast = [median(s for _, s in runs[i::2]) for i in range(2)]
    print(len(samples), first, f"full={base:.3f}s incremental={fast:.3f}s ratio={base/fast:.2f}x")
