"""Compare recorded transitions, including changes within one turn. No game transport."""
from hashlib import sha256
import json
from pathlib import Path

from test_domain_batch import CITIES, SAMPLE, parse_sections, readers, unpack

# Select the related rows only. The full native receipts are verified by scan.py.
SERIES = SAMPLE.with_name("domain-transitions.json")
POINTS = [("CM", 127), ("CM", 210), ("CM", 274), ("CN", 41), ("CN", 55)]


def project(index):
    points = []
    selected = readers(CITIES)
    for session, seq in POINTS:
        path = Path(f".scratch/civ6/AdvancedSeven-20261212-{session}/debug.jsonl")
        raw = next(line for line in path.read_bytes().splitlines() if json.loads(line)['sequence'] == seq)
        cell = json.loads(raw)
        digest = sha256(raw).hexdigest()
        assert index[session, seq] == digest and cell["tool"] == "run_lua" and not cell["is_error"]
        (world, turn), frames = unpack(cell["result"]["content"][0]["text"], selected)
        parse_sections(selected, frames)
        for city in CITIES:
            key = f"production_{city}"
            frames[key] = [row for row in frames[key] if "|UNIT_CULTIST|" in row]
        points.append(dict(source=f"{session}{seq}", digest=digest, world=list(world), turn=turn, frames=frames))
    return points


def test_trajectory():
    selected = readers(CITIES)
    points = json.loads(SERIES.read_text())
    assert [p["source"] for p in points] == [f"{s}{i}" for s, i in POINTS]
    assert all(p['world'] == points[0]['world'] for p in points)
    assert [p['turn'] for p in points] == [212, 212, 213, 213, 213]
    observations = []
    for p in points:
        frames = p['frames']
        assert frames.keys() == selected.keys()
        # Production is a projection. Never present this as the full city list.
        observations.append({key: selected[key][1](rows) for key, rows in frames.items()})
    a, travel, arrival, promoted, bought = observations
    assert all(next(c for c in state['diplomacy'] if c.player_id == 2).defensive_pact_with_us for state in observations)
    assert [s["congress"].turns_until_next for s in observations] == [10, 10, 9, 9, 9]
    assert [(s["envoys"].tokens_available, s["envoys"].city_states[0].effective_envoys)
            for s in observations] == [(20, 10), (20, 10), (20, 12), (19, 13), (19, 13)]

    original, = a["spies"]
    moving, = travel["spies"]
    assert moving.unit_id is None and moving.status == 'in_transit' and moving.return_turn == 213
    assert len(arrival['spies']) == 2
    returned, = [s for s in arrival["spies"] if s.name == original.name == moving.name]
    assert returned.unit_id != original.unit_id and returned.city_name == moving.city_name
    assert {s.unit_id: s.status for s in promoted["spies"]} == {returned.unit_id: 'on_mission', 1572877: 'idle'}
    assert bought["spies"] == promoted["spies"]
    for city in CITIES:
        key = f"production_{city}"
        assert not arrival[key]
        quotes = []
        for state in (promoted, bought):
            item, = state[key]
            assert item.item_name == "UNIT_CULTIST" and item.can_produce is False
            faith, = [q for q in item.purchases if q.currency == 'YIELD_FAITH']
            quotes.append(faith)
        before, after = quotes
        assert before.can_purchase and before.cost == 100
        assert before.balance - after.balance == before.cost
        assert after.cost == 110 and after.can_purchase == (city != 196610)


if __name__ == "__main__":
    index = {(r['session'], r['sequence']): r["raw_line_sha256"]
             for r in map(json.loads, SAMPLE.with_name("live-receipts.jsonl").read_text().splitlines())}
    points = project(index)
    if SERIES.exists():
        assert json.loads(SERIES.read_text()) == points
    else:
        SERIES.write_text(json.dumps(points, ensure_ascii=False, indent=2) + "\n")
    test_trajectory()
    print("Verified five live observations against raw receipts")
