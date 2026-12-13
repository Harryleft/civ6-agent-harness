"""Check every subset of late-game sections that may outlive a terminal turn."""
import hashlib
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from test_power_timeline import frame
from test_trade_timeline import ledger

SAMPLE = Path(__file__).resolve().parents[1] / "docs/acceptance/2026-12-12-advanced-seven/terminal-actions.json"


def permissions(data):
    """Only fields that must be cleared at game over. History remains admissible."""
    council = data["congress"]
    science = data["research"]
    flags = {
        "diplomacy": any(c["available_actions"] for c in data["diplomacy"]),
        "spies": any(s["needs_promotion"] or s["available_ops"] or s["unknown_ops"] or
                     s["escape_routes"] or s["mission_targets"] for s in data["spies"]),
        "envoys": any(c["can_send_envoy"] for c in data["envoys"]["city_states"]),
        "congress": bool(council["proposals"] or council["max_votes"] or council["favor_costs"]
                         or (council["is_in_session"] and council["resolutions"])),
        "trade": any(t["has_moves"] for t in data["trade"]["traders"]),
        "research": bool(science["available_techs"] or science["available_civics"]),
        "units": any(u["can_upgrade"] or u["needs_promotion"] or u["ready_to_move"] or
                     u["targets"] or u["valid_improvements"] for u in data["units"]),
        "notifications": any(n["is_action_required"] or n["resolution_hint"] for n in data["notifications"]),
        "cities": any(c["attack_targets"] for c in data["cities"]["cities"]),
        "blockers": bool(data["blockers"]),
    }
    for key in sorted(k for k in data if k.startswith("production_")):
        flags[key] = any(o["can_produce"] or any(q["can_purchase"] for q in o["purchases"]) for o in data[key])
    return flags


def capture():
    rows = {}
    for session in ("FO", "FP", "FQ", "FR"):
        records = ledger(Path(".scratch/civ6"), session)
        for n, raw in records.items():
            e = json.loads(raw)
            if (e["event"] != "tool_result" or e["tool"] != "get_decision_context"
                    or e["disposition"]["status"] != "ready" or (session, n) == ("FP", 65)):
                continue  # FP65 requested only envoys.
            data = frame(records, n)
            flags = permissions(data)
            assert len(flags) == 14
            if not rows:
                fields = list(flags)
            assert list(flags) == fields
            rows[session + str(n)] = dict(digest=hashlib.sha256(raw).hexdigest(),
                                         turn=data["overview"]["turn"], final=bool(data["outcome"]),
                                         offered=[k for k, offered in flags.items() if offered])
    return dict(fields=fields, rows=rows)


def combinations(old, current, width, fast):
    # Bit i selects the old value for section i. The outcome always stays final.
    if not fast:
        return bytes(bool((choice & old) | (~choice & current)) for choice in range(1 << width))
    # Appending one binary choice doubles the table. If that section already
    # violates the terminal rule, every combination in its half fails.
    table = b"\x00"
    for i in range(width):
        bit = 1 << i
        fail = b"\x01" * bit
        table = (fail if current & bit else table) + (fail if old & bit else table)
    return table


def sweep(sample, fast):
    bits = {key: 1 << i for i, key in enumerate(sample["fields"])}
    masks = {k: sum(bits[v] for v in r["offered"]) for k, r in sample["rows"].items()}
    return [combinations(masks[k], masks[end], len(bits), fast)
            for end, target in sample["rows"].items() if target["final"]
            for k, row in sample["rows"].items() if not row["final"]]


def test_terminal_replay_distinguishes_historical_actions_and_stale_sections():
    sample = json.loads(SAMPLE.read_text())
    rows = sample["rows"]
    assert {k: set(r["offered"]) for k, r in rows.items() if r["final"]} == {
        "FQ364": {"cities", "notifications", "blockers"}, "FR7": set()}
    assert set().union(*(r["offered"] for r in rows.values())) == set(sample["fields"])
    assert sweep(sample, False) == sweep(sample, True)


if __name__ == "__main__":
    sample = capture()
    assert sample == json.loads(SAMPLE.read_text())
    times = {False: [], True: []}
    for i in range(7):
        results = {}
        for fast in (bool(i % 2), not bool(i % 2)):
            start = perf_counter()
            results[fast] = sweep(sample, fast)
            times[fast].append(perf_counter() - start)
        assert results[False] == results[True]
    slow, fast = map(median, times.values())
    print(len(sample["rows"]), "frames", sum(map(len, results[True])), "combinations",
          sum(map(sum, results[True])), "flagged", slow, fast, slow / fast)
