"""Swap intact observations, including pairs from the same turn. No game calls."""
from collections import Counter
from itertools import permutations
import json
from statistics import median
from time import perf_counter

from test_domain_batch import check_shared_facts, readers
from test_domain_transitions import AMANI, EGYPT_CITIES, PARTNERS, TRANSFER


def observations():
    points = [point for path in (AMANI, TRANSFER) for point in json.loads(path.read_text(encoding="utf-8"))]
    assert all(p["world"] == ["CIVILIZATION_EGYPT", 54122368, 0] for p in points)
    return {p["source"]: p["frames"] for p in points}


def check_captives(state):
    # A negotiated release can be unavailable. A listed captive must be held
    # by the source and belong to the recipient in this complete roster.
    held = {(s.holder, s.owner, f"{s.name} (name index {s.name_index})")
            for s in state["spies"] if hasattr(s, "holder")}
    for player in PARTNERS:
        options = state[f"trade_{player}"]
        assert all((0, player, who) in held for who in options.our_captive_offers or ())
        assert all((player, 0, who) in held for who in options.their_captive_offers or ())


def shared_values(state):
    # All original frames have already passed the full checks. On a single
    # swap only facts shared by the changed section and its peers can conflict.
    partners = [state[f"trade_{p}"] for p in PARTNERS]
    budget = partners[0].our_gold, partners[0].our_gpt
    common = dict(congress=state["congress"].favor,
                  diplomacy=tuple((o.other_civ_name, o.current_alliance, o.is_at_war) for o in partners))
    held, offered = set(), set()
    for s in state["spies"]:
        if hasattr(s, "holder"):
            held.add((s.holder, s.owner, f"{s.name} (name index {s.name_index})"))
    for o in partners:
        player = o.other_player_id
        key = f"trade_{player}"
        common[key] = (budget, o.our_favor, o.other_civ_name, o.current_alliance, o.is_at_war)
        offered.update((0, player, who) for who in o.our_captive_offers or ())
        offered.update((player, 0, who) for who in o.their_captive_offers or ())
    priced = {k for k, items in state.items() if k.startswith("production_")
              and any(q.currency == "YIELD_GOLD" and q.balance is not None
                      for item in items for q in item.purchases)}
    return common, held, offered, priced, budget[0]


def changed_sections(base, other):
    common, held, offered, _, gold = base
    new, new_held, new_offers, priced, new_gold = other
    conflicts = {key for key, value in common.items() if new[key] != value}
    if new_gold != gold:
        conflicts.update(priced)
    if not offered <= new_held:
        conflicts.add("spies")
    for holder, owner, _ in new_offers - held:
        conflicts.add(f"trade_{owner if holder == 0 else holder}")
    return conflicts


def audit(points, *, reuse):
    selected = readers(EGYPT_CITIES, PARTNERS, routes=True)

    def parse(frames):
        return {key: selected[key][1](rows) for key, rows in frames.items()}

    states = {}
    for source, frames in points.items():
        state = parse(frames)
        check_shared_facts(state)
        check_captives(state)
        if reuse:
            states[source] = shared_values(state)

    outcomes = {}
    for target, donor in permutations(points, 2):
        if reuse:
            conflicts = changed_sections(states[target], states[donor])
        for key in selected:
            if points[target][key] == points[donor][key]:
                continue
            if reuse:
                outcomes[target, donor, key] = "conflict" if key in conflicts else "undetermined"
                continue
            mixed = parse({**points[target], key: points[donor][key]})
            try:
                check_shared_facts(mixed)
                check_captives(mixed)
            except AssertionError:
                outcomes[target, donor, key] = "conflict"
            else:
                outcomes[target, donor, key] = "undetermined"
    return outcomes


def test_stale_releases_and_missing_capture():
    points = observations()
    observed = audit(points, reuse=True)
    assert observed == audit(points, reuse=False)
    assert observed["DQ419", "DQ362", "spies"] == "conflict"
    assert observed["DQ362", "DQ419", "spies"] == "undetermined"
    assert observed["DQ362", "DQ419", "congress"] == "conflict"


if __name__ == "__main__":
    points = observations()
    reference = None
    runs = {True: [], False: []}
    for first in (True, False, True):
        for reuse in (first, not first):
            start = perf_counter()
            observed = audit(points, reuse=reuse)
            runs[reuse].append(perf_counter() - start)
            if reference is None:
                reference = observed
            assert observed == reference
    print(len(reference), Counter(reference.values()))
    slow, fast = median(runs[False]), median(runs[True])
    print(f"Local replay only, full parse {slow:.4f}s, reuse {fast:.4f}s, {slow/fast:.2f}x")
