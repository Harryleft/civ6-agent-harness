"""Check simultaneous stale sections from one earlier read against a later live observation.

A shared fact is compared only where both readers actually know it. All original
observations must agree before using the directed conflict graph.
"""
from collections import Counter
from functools import lru_cache
from itertools import combinations
import json
from statistics import median
from time import perf_counter

from test_domain_batch import SAMPLE, decision, lua, readers


def facts(key, value, lines, buildings=()):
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
                for city in civ.visible_cities:
                    result["station", city.x, city.y] = (pid, city.name)
    elif key == "envoys":
        result["final"] = value.game_over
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
                key = ("station", spy.x, spy.y)
                station = (spy.city_owner, spy.city_name)
                assert result.setdefault(key, station) == station
    elif key == "congress":
        result["turn"] = lua.parse_congress_phase(lines)[2]
        result["favor"] = value.favor
    elif key == "queues":
        for city in value:
            if city.owner_id is not None:
                result["city_name", city.owner_id, city.city_id] = city.name
                result["station", city.x, city.y] = (city.owner_id, city.name)
            result["owned_name", city.city_id] = city.name
            result["owned_pop", city.city_id] = city.population
            if city.building_damage_known:
                for item in buildings:
                    result["damaged", city.city_id, item] = item in city.pillaged_buildings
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
            if option.category == "BUILDING":
                result["damaged", city_id, option.item_name] = option.is_repair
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


def timelines(*, terminal=False):
    for path in sorted(SAMPLE.parent.glob("domain-*.json")):
        points = json.loads(path.read_text(encoding="utf-8"))
        assert len({tuple(p["world"]) for p in points}) == 1
        assert all(a["turn"] <= b["turn"] for a, b in zip(points, points[1:])), path
        if terminal and path.name == "domain-mali-spain.json":
            # ES10 and ES22 bracket this sample with native defeat receipts.
            # Do not infer completion from turn count or an old unmarked report.
            final, = json.loads(path.with_name("terminal-mali.json").read_text(encoding="utf-8"))
            assert final["source"] == "ES15" and final["world"] == points[-1]["world"]
            assert final["turn"] > points[-1]["turn"]
            points.append(dict(final, final=True))
        yield points
    if terminal:
        # Same world, different checkpoint branches. Never pair a donor from
        # the T237 ballot replay with a target in the separate T250 reload.
        for name in ("ballot-mali.json", "branch-mali.json", "geneva-mali.json", "two-routes-mali.json", "eiffel-egypt.json"):
            points = json.loads(SAMPLE.with_name(name).read_text(encoding="utf-8"))
            if name == "branch-mali.json":
                assert points[-1]["source"] == "EV211"
                points[-1]["final"] = True  # EV203 and EV217
            if name == "geneva-mali.json":
                assert points[-1]["source"] == "EX211"
                points[-1]["final"] = True
            yield points


@lru_cache(maxsize=16)
def subset_columns(n):
    """Bit j of column i selects donor section i for combination j."""
    if n > 16:
        raise ValueError("Split the observation into smaller groups before enumerating subsets")
    full = (1 << (1 << n)) - 1
    columns = tuple((full // ((1 << (1 << i)) + 1)) << (1 << i) for i in range(n))
    # Exclude the unchanged, singleton and pair cases from this benchmark.
    keep = full ^ 1
    for i in range(n):
        keep ^= 1 << (1 << i)
        for j in range(i):
            keep ^= 1 << ((1 << i) | (1 << j))
    return columns, keep


def stale_subsets(changed, bits, edges):
    columns, keep = subset_columns(len(changed))
    changeable = sum(bits[k] for k in changed)
    invalid = 0
    for a, source in zip(changed, columns):
        if edges[a] & ~changeable:  # Includes the immutable target turn.
            invalid |= source
        else:
            for b, target in zip(changed, columns):
                if edges[a] & bits[b]:
                    invalid |= source & ~target
    return invalid & keep


def audit(groups, *, reuse, higher=False):
    outcomes = {}
    decoded = {}
    groups = list(groups)
    # A complete damage roster covers even a building no longer offered by
    # the chooser. Missing quotes alone say nothing about a repair.
    buildings = {line.split("|", 2)[1] for group in groups for point in group
                 for key, lines in point["frames"].items() if key.startswith("production_")
                 for line in lines if line.startswith("BUILDING|")}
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
            if not reuse:
                return {k: facts(k, parse(point[k]), point[k], buildings) for k, (_, parse) in selected.items()}
            # Parsers are fixed by the section key for this audit. Cache only
            # identical wire rows, never by turn or by a partially decoded ID.
            result = {}
            for k, (_, parse) in selected.items():
                identity = k, tuple(point[k])
                if identity not in decoded:
                    decoded[identity] = facts(k, parse(point[k]), point[k], buildings)
                result[k] = decoded[identity]
            return result

        def anchors(point):
            return {key: point[key] for key in ("turn", "final") if key in point}

        def conflict(state, point):
            known = anchors(point)
            for row in state.values():
                for k, v in row.items():
                    if known.setdefault(k, v) != v:
                        return True
            return False

        states, indexes = {}, {}
        for p in points:
            state = decode(p["frames"])
            assert not conflict(state, p), p["source"]
            states[p["source"]] = state
            if reuse:
                index = {key: (1 << len(bits), value) for key, value in anchors(p).items()}
                for k, row in state.items():
                    for name, value in row.items():
                        mask = index[name][0] if name in index else 0
                        index[name] = (mask | bits[k], value)
                indexes[p["source"]] = index

        for old, new in combinations(points, 2):
            donor, target = old["source"], new["source"]
            changed = [k for k in selected if old["frames"][k] != new["frames"][k]]
            if len(changed) < 2:
                continue
            if reuse:
                # Donor-donor and target-target facts already agree. Each edge
                # points to a conflicting target that would need replacing too.
                index = indexes[target]
                edges = {}
                for k in changed:
                    mask = 0
                    for name, value in states[donor][k].items():
                        fact = index.get(name)
                        if fact and value != fact[1]:
                            mask |= fact[0]
                    edges[k] = mask
            if higher:
                n = len(changed)
                if n < 3:
                    continue
                if reuse:
                    verdict = stale_subsets(changed, bits, edges)
                else:
                    # Independent oracle. Decode once per observation,
                    # then merge the selected facts for every subset.
                    verdict = 0
                    for mask in range(1 << n):
                        if mask.bit_count() < 3:
                            continue
                        mixed = states[target].copy()
                        for i, key in enumerate(changed):
                            if mask & (1 << i):
                                mixed[key] = states[donor][key]
                        if conflict(mixed, new):
                            verdict |= 1 << mask
                outcomes[donor, target] = (tuple(changed), verdict)
                continue
            for a, b in combinations(changed, 2):
                if reuse:
                    invalid = bool((edges[a] | edges[b]) & ~(bits[a] | bits[b]))
                else:
                    mixed = {**new["frames"], a: old["frames"][a], b: old["frames"][b]}
                    invalid = conflict(decode(mixed), new)
                outcomes[donor, target, a, b] = invalid
    return outcomes


def test_final_result_invalidates_even_consistent_old_envoy_counts():
    from test_domain_transitions import SPAIN, FINAL_MALI
    donor = json.loads(SPAIN.read_text(encoding="utf-8"))[-1]
    target, = json.loads(FINAL_MALI.read_text(encoding="utf-8"))
    assert donor["world"] == target["world"]
    assert donor["source"] == "EP1615" and target["source"] == "ES15"
    # A stale spy and envoy pair agrees on city, owner, mission and balances.
    # Neither carries the turn. Only a separate win witness closes eligibility.
    for reuse in (False, True):
        verdicts = audit([[donor, dict(target, final=True)]], reuse=reuse)
        assert verdicts["EP1615", "ES15", "spies", "envoys"]


def test_two_stale_sections():
    groups = list(timelines())
    result = audit(groups, reuse=True)
    assert set(result.values()) == {False, True}
    # Every distinct outcome and field pair gets a reference check in the CLI.
    sample = [g[:3] for g in groups]
    assert audit(sample, reuse=True) == audit(sample, reuse=False)


def test_pledge_replay_detects_split_income_and_stale_training_time():
    from test_domain_transitions import PLEDGE
    points = {p['source']: p for p in json.loads(PLEDGE.read_text(encoding="utf-8"))}
    groups = [[points[k] for k in pair] for pair in (("EM725", "EM744"), ("EN198", "EN224"))]
    for mode in (False, True):
        observations = audit(groups, reuse=mode)
        # Both accounts still show 936.9375 gold, but income differs by 3.
        assert observations["EM725", "EM744", "spies", "trade_1"]
        # Policy changes the active spy order and its quote from 12 to 8.
        assert observations["EN198", "EN224", "routes", "queues"]
        assert not observations["EN198", "EN224", "production_65536", "queues"]


def test_repair_quote_cannot_survive_replacement_by_a_gilded_vault():
    from test_domain_transitions import SPAIN
    points = {p["source"]: p for p in json.loads(SPAIN.read_text(encoding="utf-8"))}
    groups = [[points["EP862"], points["EP917"]]]
    for reuse in (False, True):
        result = audit(groups, reuse=reuse)
        assert result["EP862", "EP917", "production_65536", "production_196610"]
        assert result["EP862", "EP917", "production_65536", "governors"]
        assert not result["EP862", "EP917", "production_65536", "queues"]


def test_joint_staleness_matches_direct_merge():
    from test_domain_transitions import SPAIN
    points = {p["source"]: p for p in json.loads(SPAIN.read_text(encoding="utf-8"))}
    groups = [[points[k] for k in ("EN486", "EN517", "EO320", "EO388")]]
    expected = audit(groups, reuse=False, higher=True)
    assert expected == audit(groups, reuse=True, higher=True)
    # Balance, income and favor agree across three stale trade sections,
    # but the current Congress and city purchase quotes contradict them.
    keys, verdict = expected["EN517", "EO320"]
    mask = sum(1 << keys.index(f"trade_{i}") for i in (1, 2, 3))
    assert (verdict >> mask) & 1
    assert not (verdict >> 3) & 1
    # Within T220, replacing all changed sections restores a coherent snapshot.
    keys, verdict = expected["EN486", "EN517"]
    assert verdict and not (verdict >> ((1 << len(keys)) - 1)) & 1


def test_spy_station_must_match_the_observed_city_at_the_same_coordinates():
    from test_domain_transitions import PLEDGE
    frames = next(p["frames"] for p in json.loads(PLEDGE.read_text(encoding="utf-8")) if p["source"] == "EM744")
    cities, _ = decision.observe_cities_response(frames["queues"], require_count=True).require_complete()
    spies = lua.parse_spies_response(frames["spies"])
    spy, = spies
    key = ("station", spy.x, spy.y)
    actual = facts("queues", cities, frames["queues"])
    assert actual[key] == facts("spies", spies, frames["spies"])[key]
    spy.city_name = "Other city"
    assert actual[key] != facts("spies", spies, frames["spies"])[key]


if __name__ == "__main__":
    import sys
    higher = "--higher" in sys.argv
    groups = list(timelines(terminal="--terminal" in sys.argv))
    def timed(reuse):
        start = perf_counter()
        result = audit(groups, reuse=reuse, higher=higher)
        return result, perf_counter() - start
    runs = [timed(flag) for _ in range(3) for flag in (False, True)]
    expected = runs[0][0]
    assert all(result == expected for result, _ in runs)
    base, fast = [median(s for _, s in runs[i::2]) for i in range(2)]
    if higher:
        total = sum((1 << len(k)) - 1 - len(k) * (len(k) + 1) // 2 for k, _ in expected.values())
        print(total, "subsets", sum(v.bit_count() for _, v in expected.values()), "conflicts",
              max(len(k) for k, _ in expected.values()), "max sections")
    else:
        print(len(expected), Counter(expected.values()))
    print(f"reference={base:.4f}s edges={fast:.4f}s {base/fast:.2f}x")
