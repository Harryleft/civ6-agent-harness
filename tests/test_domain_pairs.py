"""Check two stale sections from one earlier read against a later live observation.

A shared fact is compared only where both readers actually know it. All original
observations must agree before using the directed conflict graph.
"""
from collections import Counter
from itertools import combinations
import json
from statistics import median
from time import perf_counter

from test_domain_batch import SAMPLE, decision, lua, readers


def facts(key, value, lines):
    result = {}
    if key == "diplomacy":
        for civ in value:
            pid = civ.player_id
            result["major", pid] = True
            result["met", pid] = civ.has_met
            if civ.has_met:
                result["name", pid] = civ.civ_name
                result["war", pid] = civ.is_at_war
                result["alliance", pid] = civ.alliance_type
    elif key == "envoys":
        for cs in value.city_states:
            result["major", cs.player_id] = False
            if cs.capital_city_id is not None:
                result["city_name", cs.player_id, cs.capital_city_id] = cs.name
            if cs.suzerain_id is not None and cs.suzerain_id >= 0:
                result["met", cs.suzerain_id] = True
                if cs.suzerain_name != "Unknown":
                    result["name", cs.suzerain_id] = cs.suzerain_name
    elif key == "spies":
        for spy in value:
            if getattr(spy, "city_owner", -1) >= 0 and spy.status in ("idle", "on_mission"):
                result["met", spy.city_owner] = True
    elif key == "congress":
        result["turn"] = lua.parse_congress_phase(lines)[2]
        result["favor"] = value.favor
    elif key == "queues":
        for city in value:
            if city.owner_id is not None:
                result["city_name", city.owner_id, city.city_id] = city.name
            result["owned_name", city.city_id] = city.name
            result["owned_pop", city.city_id] = city.population
            if city.production_turns_left > 0:
                result["turns", city.city_id, city.currently_building] = city.production_turns_left
    elif key == "governors":
        for governor in value.appointed:
            if governor.assigned_city_id >= 0 and governor.assigned_city_owner is not None:
                result["city_name", governor.assigned_city_owner, governor.assigned_city_id] = governor.assigned_city_name
    elif key == "routes":
        # New traders consume capacity even before they start their first route.
        result["trader_capacity_full"] = len(value.traders) >= value.capacity
    elif key.startswith("production_"):
        city_id = int(key.split("_")[1])
        for option in value:
            if option.item_name == "UNIT_TRADER" and (option.can_produce or any(q.can_purchase for q in option.purchases)):
                result["trader_capacity_full"] = False
            if option.can_produce and option.turns is not None and option.turns > 0:
                result["turns", city_id, option.item_name] = option.turns
            for quote in option.purchases:
                if quote.balance is not None:
                    assert result.setdefault(quote.currency, quote.balance) == quote.balance, (key, quote.currency)
    elif key.startswith("trade_"):
        pid = value.other_player_id
        result["met", pid] = True
        result["name", pid] = value.other_civ_name
        result["alliance", pid] = value.current_alliance
        result["war", pid] = value.is_at_war
        result["favor"] = value.our_favor
        result["YIELD_GOLD"] = value.our_gold
        result["our_gpt"] = value.our_gpt
        for city in value.our_cities:
            result["owned_name", city.city_id] = city.name
            if city.population is not None:
                result["owned_pop", city.city_id] = city.population
    return result


def timelines():
    for path in sorted(SAMPLE.parent.glob("domain-*.json")):
        points = json.loads(path.read_text())
        assert len({tuple(p["world"]) for p in points}) == 1
        assert all(a["turn"] <= b["turn"] for a, b in zip(points, points[1:])), path
        yield points


def audit(groups, *, reuse):
    outcomes = {}
    for points in groups:
        keys = points[0]["frames"].keys()
        selected = readers([int(k[11:]) for k in keys if k.startswith("production_")],
                           [int(k[6:]) for k in keys if k.startswith("trade_")],
                           routes="routes" in keys, governors="governors" in keys, queues="queues" in keys)
        if "queues" in keys:
            selected["queues"] = (None, lambda rows: decision.observe_cities_response(rows, require_count=True).require_complete()[0])
        assert selected.keys() == keys
        bits = {key: 1 << i for i, key in enumerate(selected)}

        def decode(point):
            return {k: facts(k, parse(point[k]), point[k]) for k, (_, parse) in selected.items()}

        def conflict(state, turn):
            known = {"turn": turn}
            for row in state.values():
                for k, v in row.items():
                    if known.setdefault(k, v) != v:
                        return True
            return False

        states = {}
        for p in points:
            state = decode(p["frames"])
            assert not conflict(state, p["turn"]), p["source"]
            states[p["source"]] = state

        for old, new in combinations(points, 2):
            donor, target = old["source"], new["source"]
            changed = [k for k in selected if old["frames"][k] != new["frames"][k]]
            if len(changed) < 2:
                continue
            if reuse:
                # Donor-donor and target-target facts already agree. Each edge
                # points to a conflicting target that would need replacing too.
                index = {}
                for k, row in states[target].items():
                    for name, value in row.items():
                        index.setdefault(name, []).append((bits[k], value))
                index.setdefault("turn", []).append((1 << len(bits), new["turn"]))
                edges = {}
                for k in changed:
                    mask = 0
                    for name, value in states[donor][k].items():
                        for bit, other in index.get(name, ()):
                            if value != other:
                                mask |= bit
                    edges[k] = mask
            for a, b in combinations(changed, 2):
                if reuse:
                    invalid = bool((edges[a] | edges[b]) & ~(bits[a] | bits[b]))
                else:
                    mixed = {**new["frames"], a: old["frames"][a], b: old["frames"][b]}
                    invalid = conflict(decode(mixed), new["turn"])
                outcomes[donor, target, a, b] = invalid
    return outcomes


def test_two_stale_sections():
    groups = list(timelines())
    result = audit(groups, reuse=True)
    assert set(result.values()) == {False, True}
    # Every distinct outcome and field pair gets a reference check in the CLI.
    sample = [g[:3] for g in groups]
    assert audit(sample, reuse=True) == audit(sample, reuse=False)


def test_pledge_replay_detects_split_income_and_stale_training_time():
    from test_domain_transitions import PLEDGE
    points = {p['source']: p for p in json.loads(PLEDGE.read_text())}
    groups = [[points[k] for k in pair] for pair in (("EM725", "EM744"), ("EN198", "EN224"))]
    for mode in (False, True):
        observations = audit(groups, reuse=mode)
        # Both accounts still show 936.9375 gold, but income differs by 3.
        assert observations["EM725", "EM744", "spies", "trade_1"]
        # Policy changes the active spy order and its quote from 12 to 8.
        assert observations["EN198", "EN224", "routes", "queues"]
        assert not observations["EN198", "EN224", "production_65536", "queues"]


if __name__ == "__main__":
    groups = list(timelines())
    def timed(reuse):
        start = perf_counter()
        result = audit(groups, reuse=reuse)
        return result, perf_counter() - start
    runs = [timed(flag) for _ in range(3) for flag in (False, True)]
    expected = runs[0][0]
    assert all(result == expected for result, _ in runs)
    base, fast = [median(s for _, s in runs[i::2]) for i in range(2)]
    print(len(expected), Counter(expected.values()), f"full={base:.4f}s edges={fast:.4f}s {base/fast:.2f}x")
