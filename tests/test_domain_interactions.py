"""Rank unobserved feature pairs separately from impossible shared facts."""
from collections import Counter
from itertools import permutations
import json
from statistics import median
from time import perf_counter

from test_domain_batch import CITIES, check_shared_facts, readers
from test_domain_transitions import INDONESIA, SESSION


def observations():
    samples = [p for path in (INDONESIA, SESSION) for p in json.loads(path.read_text())]
    assert all(p["world"] == ["CIVILIZATION_INDONESIA", 2064122368, 0] for p in samples)
    return {p["source"]: p["frames"] for p in samples}


def features(state):
    # These are hypotheses to replay, never rules about other games or leaders.
    hk, = (c for c in state["envoys"].city_states if c.player_id == 7)
    kongo, = (c for c in state["diplomacy"] if c.player_id == 2)
    pairs = dict(
        diplomacy=(kongo.diplomatic_state, kongo.alliance_type),
        trade_2=(state["trade_2"].our_favor, state["trade_2"].current_alliance),
        envoys=(hk.effective_envoys, hk.suzerain_id),
        spies=tuple(sorted((u.city_owner, u.status, u.current_mission) for u in state["spies"])),
        routes=sum(u.on_route and u.route_dest == hk.name for u in state["routes"].traders),
        congress=tuple((v.name, v.chosen_thing, v.chosen_label) for v in state["congress"].resolutions),
        governors=tuple((g.assigned_city_owner, g.assigned_city_id, g.is_established)
                        for g in state["governors"].appointed if g.governor_type.endswith("_AMBASSADOR")),
    )
    for city in CITIES:
        key = f"production_{city}"
        pairs[key] = tuple((o.item_name, o.cost, o.can_produce) for o in state[key])
    return pairs


def dependencies(state):
    # One trading partner in this sample. Compare only the facts shared across each edge.
    trade = state["trade_2"]
    civ, = (c for c in state["diplomacy"] if c.player_id == 2 and c.has_met)
    links = {"diplomacy": (civ.civ_name, civ.alliance_type), "congress": state["congress"].favor}
    expected = {"diplomacy": (trade.other_civ_name, trade.current_alliance), "congress": trade.our_favor}
    for city in CITIES:
        key = f"production_{city}"
        balances = {q.balance for o in state[key] for q in o.purchases
                    if q.currency == "YIELD_GOLD" and q.balance is not None}
        if balances:
            links[key], = balances
            expected[key] = trade.our_gold
    return links, expected, trade.our_gold


def audit(points, *, reuse):
    selected = readers(CITIES, [2], routes=True, governors=True)

    cache = {}

    def parse(rows):
        if not reuse:
            return {k: selected[k][1](v) for k, v in rows.items()}
        state = {}
        for k, lines in rows.items():
            key = k, tuple(lines)
            if key not in cache:
                cache[key] = selected[k][1](lines)
            state[k] = cache[key]
        return state

    states = {source: parse(rows) for source, rows in points.items()}
    for state in states.values():
        check_shared_facts(state)
        assert next(c.name for c in state["envoys"].city_states if c.player_id == 7) == "香港"
    values = {source: features(s) for source, s in states.items()}
    # Each edge is directed so the report identifies the transplanted section.
    seen = {(k, v[k], other, v[other]) for v in values.values() for k, other in permutations(selected, 2)}
    if reuse:
        edges = {source: dependencies(s) for source, s in states.items()}
    results = {}
    for a, b in permutations(points, 2):
        for k in selected:
            if points[a][k] == points[b][k]:
                continue
            if reuse:
                links, expected, gold = edges[a]
                donor, terms, donor_gold = edges[b]
                if k == "trade_2":
                    conflict = any(value != terms.get(key, donor_gold) for key, value in links.items())
                else:
                    conflict = k in donor and donor[k] != expected.get(k, gold)
                base, graft = values[a], values[b][k]
            else:
                mixed = parse({**points[a], k: points[b][k]})
                base = features(mixed)
                graft = base[k]
                try:
                    check_shared_facts(mixed)
                except AssertionError:
                    conflict = True
                else:
                    conflict = False
            if conflict:
                result = ("conflict",)
            else:
                result = tuple(other for other in selected if k != other and
                               (k, graft, other, base[other]) not in seen)
            results[a, b, k] = result
    return results


def test_priorities_distinguish_unobserved_interactions_from_conflicts():
    points = observations()
    results = audit(points, reuse=True)
    assert results["DU314", "DU377", "congress"] == ("conflict",)
    assert "envoys" in results["DS39", "DS715", "governors"]
    assert "production_65536" in results["DS39", "DS677", "spies"]
    # Run the independent slow oracle on a small subset during routine CI.
    subset = {k: points[k] for k in ("DS39", "DS715", "DS677", "DU314", "DU377")}
    assert audit(subset, reuse=False) == audit(subset, reuse=True)


if __name__ == "__main__":
    points = observations()
    elapsed = {True: [], False: []}
    oracle = None
    for first in (False, True, False):
        for reuse in (first, not first):
            start = perf_counter()
            report = audit(points, reuse=reuse)
            elapsed[reuse].append(perf_counter() - start)
            if oracle is None:
                oracle = report
            assert report == oracle
    print(len(report), Counter("conflict" if v == ("conflict",) else "new pair" if v else "seen pairs"
                               for v in report.values()))
    slow, fast = median(elapsed[False]), median(elapsed[True])
    print(f"Local replay only, full {slow:.4f}s, reuse {fast:.4f}s, {slow / fast:.2f}x")


def test_new_production_and_spy_combination_observed_in_later_live_game():
    from test_domain_transitions import RETURN

    selected = readers(CITIES, [2], routes=True, governors=True)

    def pair(rows):
        state = {k: selected[k][1](v) for k, v in rows.items()}
        f = features(state)
        return f["spies"], f["production_65536"]

    earlier = observations()
    known = {pair(rows) for rows in earlier.values()}
    later = {p["source"]: pair(p["frames"]) for p in json.loads(RETURN.read_text())}
    assert later["DV195"] not in known
    assert any(spies == later["DV195"][0] for spies, _ in known)
