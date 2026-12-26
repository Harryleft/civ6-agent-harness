"""Read-only multi-domain probes. Emit commands only, never connect or advance a turn."""
import argparse
import json
from pathlib import Path
from functools import partial
import shlex
from datetime import datetime
from statistics import median
from time import perf_counter_ns

import pytest

from civ_api import decision, decode_rows, end_turn, lua, narrate


def read_queues(rows):
    # A quote is not proof that the order is active. Keep the raw queue and
    # its own native duration even when the item is absent from the chooser.
    cities, _ = decision.observe_cities_response(rows, require_count=True).require_complete()
    return {c.city_id: (c.currently_building, c.production_turns_left) for c in cities}


def readers(cities, partners=(), *, routes=False, governors=False, queues=False):
    selected = {
        "diplomacy": (lua.build_diplomacy_query(), lua.parse_diplomacy_response),
        "spies": (lua.build_get_spies_query(), lua.parse_spies_response),
        "envoys": (lua.build_city_states_query(), lua.parse_city_states_response),
        "congress": (lua.build_world_congress_query(), lua.parse_world_congress_response),
    }
    for city in cities:
        if type(city) is not int or city < 0 or f"production_{city}" in selected:
            raise ValueError("Invalid or repeated city ID")
        selected[f"production_{city}"] = (lua.build_city_production_query(city), lua.parse_city_production_response)
    for player in partners:
        if type(player) is not int or not 0 <= player <= 62 or f"trade_{player}" in selected:
            raise ValueError("Invalid or repeated trade partner")
        selected[f"trade_{player}"] = (lua.build_deal_options_query(player),
                                       partial(lua.parse_deal_options_response, expected_player=player))
    if routes:
        selected['routes'] = (lua.build_trade_routes_query(), lua.parse_trade_routes_response)
    if governors:
        selected['governors'] = (lua.build_governors_query(True), lua.parse_governors_response)
    if queues:
        selected['queues'] = (decision.readers()['cities'][0], read_queues)
    return selected


def command(selected, *, packed=True, json_call=False):
    code = decision.build_query({key: (src, parser, None) for key, (src, parser) in selected.items()})
    if packed:
        # Avoid hundreds of separate FireTuner messages. Keep every row and
        # delimiter identical to the independent section calls.
        code = ('local flush,buffer=print,{}; local function print(row) '
                'buffer[#buffer+1]=row end; ' + code + r' flush(table.concat(buffer,"\n"))')
    code = code.replace('print("' + lua.SENTINEL + '")', 'do end')
    code = ' '.join(s.strip() for s in code.splitlines() if not s.lstrip().startswith('--'))
    if json_call:
        # Same developer-only run_lua tool. Avoid shlex tokenization of large generated probes.
        return "call run_lua " + json.dumps(dict(code=code, context="ingame"), ensure_ascii=False)
    return "developer lua " + shlex.quote(code) + " --context ingame --execute"


def unpack(report, selected):
    lines = report.splitlines()
    scope = end_turn._world_observation(lines)
    (civ, seed, owner), turn = scope
    observed = [line for line in lines if line.startswith("TURN_WORLD_SEEN|")]
    if observed != [f"TURN_WORLD_SEEN|{civ}|{seed}|{owner}|{turn}"] * 2:
        raise ValueError("World changed during batch")
    frames = decision.unpack_sections(lines, selected)
    if set(frames) != set(selected) or not all(f['complete'] for f in frames.values()):
        raise ValueError("Incomplete probe")
    result = {}
    for name, frame in frames.items():
        rows = frame["rows"]
        if not rows or any(r.startswith(('ERR:', 'SPY_ESCAPE_QUERY_UNKNOWN', 'SPY_TRAVEL_QUERY_UNKNOWN',
                                         'SPY_ONMAP_QUERY_UNKNOWN', 'SPY_CAPTIVE_QUERY_UNKNOWN', 'DECISION_ERROR|')) for r in rows):
            raise ValueError(f"Unavailable: {name}")
        if name == "congress" and lua.parse_congress_phase(rows)[2] != turn:
            raise ValueError("Congress from another turn")
        if name == "spies":
            owners = [r for r in decode_rows(rows, "SPY_JSON") if r[0] == "SPY_OWNER"]
            if owners != [["SPY_OWNER", owner]] or type(owners[0][1]) is not int:
                raise ValueError("Spies from another player")
        result[name] = rows
    return scope, result


def test_lua_batch_compiles_before_submission():
    from lupa import LuaRuntime
    selected = readers([65536, 131073, 196610, 262147], [1, 2, 3])
    code = shlex.split(command(selected))[2]
    assert json.loads(command(selected, json_call=True).removeprefix("call run_lua ")) == {
        "code": code, "context": "ingame"}
    assert '\n' not in code and lua.SENTINEL not in code
    assert not any(s in code for s in ("RequestOperation(", "RequestCommand(", "RequestPlayerOperation("))
    LuaRuntime().compile(code)


SAMPLE = Path(__file__).resolve().parents[1] / "docs/acceptance/2026-12-12-advanced-seven/CL260.txt"
CITIES = [65536, 131073, 196610]


def sample():
    return unpack(SAMPLE.read_text(encoding="utf-8"), readers(CITIES))[1]


def replace_json(rows, change):
    tag, payload = rows[0].split('|', 1)
    frame = json.loads(payload)
    change(frame["rows"])
    return [tag + '|' + json.dumps(frame, ensure_ascii=False), *rows[1:]]


def test_live_diplomacy_preserves_local_and_foreign_pacts():
    rows = sample()['diplomacy']
    russia, scotland, unmet = lua.parse_diplomacy_response(rows)
    assert russia.defensive_pacts == [2] and scotland.defensive_pacts == [1]
    assert scotland.defensive_pact_with_us and not russia.defensive_pact_with_us
    assert 'DEFENSIVE PACTS with: us, 俄罗斯 (player 1)' in narrate.narrate_diplomacy([russia, scotland, unmet])


def test_diplomacy_parent_order_does_not_change_relations():
    rows = sample()['diplomacy']
    moved = replace_json(rows, lambda records: records.sort(key=lambda r: r[0] == 'CIV'))
    assert lua.parse_diplomacy_response(moved) == lua.parse_diplomacy_response(rows)


def test_conflicting_diplomacy_parent_cannot_replace_a_known_player():
    rows = sample()["diplomacy"]
    duplicate = replace_json(rows, lambda rs: rs.append(["CIV", 1, *next(r[2:] for r in rs if r[:2] == ["CIV", 2])]))
    with pytest.raises(ValueError):
        lua.parse_diplomacy_response(duplicate)



@pytest.mark.parametrize("change", [
    lambda r: r.append(r[1]),
    lambda r: r[1].__setitem__(1, True),
    lambda r: r[1].__setitem__(1, 1376262.5),
    lambda r: r[1][-1].append("TRAVEL"),
    lambda r: r[1].__setitem__(12, "on_mission"),
    lambda r: r[1].pop(3),
    lambda r: r.append(["SPY_OWNER", 1]),
])
def test_spy_roster_cannot_claim_conflicting_facts(change):
    with pytest.raises(ValueError):
        lua.parse_spies_response(replace_json(sample()['spies'], change))


@pytest.mark.parametrize("change", [
    lambda r: r.pop(1),
    lambda r: r.append(r[1]),
    lambda r: r[1].__setitem__(1, True),
    lambda r: r[1].__setitem__(1, 0),
    lambda r: r[1][-1].pop(),
    lambda r: r[1][-1].__setitem__(3, 1),
    lambda r: r[1][-1].__setitem__(0, False),
    lambda r: r[1][-1].__setitem__(2, 12.5),
    lambda r: r.append(r[2]),
])
def test_congress_requires_consistent_phase_prices_and_resolution_ids(change):
    with pytest.raises(ValueError):
        lua.parse_world_congress_response(replace_json(sample()['congress'], change))


@pytest.mark.parametrize("change", [
    lambda r: r.__delitem__(slice(0, 5)),
    lambda r: r.extend(r[:5]),
    lambda r: r.pop(1),
    lambda r: r.pop(2),
    lambda r: r.pop(3),
    lambda r: r.insert(4, r[3]),
    lambda r: r.__setitem__(3, r[3].replace("|135|", "|nan|")),
    lambda r: r.__setitem__(3, r[3].replace("|135|", "|-1|")),
    lambda r: r.append("PRODUCTION_COUNT|65536|50"),
])
def test_production_cannot_silently_change_stock_or_quotes(change):
    rows = sample()["production_65536"] + ["PRODUCTION_COUNT|65536|50"]
    change(rows)
    with pytest.raises(ValueError):
        lua.parse_city_production_response(rows)


def test_spliced_production_does_not_belong_to_the_requested_city():
    rows = sample()["production_65536"] + ["PRODUCTION_COUNT|65536|50"]
    with pytest.raises(ValueError):
        lua.parse_city_production_response(rows, expected_city=131073)


def parse_sections(selected, frames):
    values = {}
    for name, rows in frames.items():
        if name.startswith('production_'):
            city = int(name.split('_')[1])
            values[name] = lua.parse_city_production_response(rows, expected_city=city)
        else:
            values[name] = selected[name][1](rows)
    return values


def check_shared_facts(values):
    if "queues" in values:
        for key in values:
            if key.startswith("production_"):
                assert int(key.split("_")[1]) in values["queues"], "Quote has no matching city"
    partners = [value for key, value in values.items() if key.startswith("trade_")]
    if not partners:
        return
    civs = {c.player_id: c for c in values["diplomacy"] if c.has_met}
    for options in partners:
        civ = civs[options.other_player_id]
        assert options.other_civ_name == civ.civ_name and options.current_alliance == civ.alliance_type
        assert options.is_at_war == civ.is_at_war
        assert options.our_favor == values["congress"].favor
        assert (options.our_gold, options.our_gpt) == (partners[0].our_gold, partners[0].our_gpt)
    balances = {quote.balance for key, items in values.items() if key.startswith("production_")
                for item in items for quote in item.purchases if quote.currency == "YIELD_GOLD"
                and quote.balance is not None}
    if balances:
        assert balances == {partners[0].our_gold}


def test_egypt_directed_trade_and_repair_transition():
    selected = readers([*CITIES, 262147], [1, 2, 3])
    snapshots = []
    for turn, file in [(213, "DJ151.txt"), (214, "DL156.txt")]:
        scope, frames = unpack(SAMPLE.with_name(file).read_text(encoding="utf-8"), selected)
        assert scope == (("CIVILIZATION_EGYPT", 54122368, 0), turn)
        values = parse_sections(selected, frames)
        check_shared_facts(values)
        assert sum(exercise(frames).values()) == 2136
        snapshots.append(values)
        china = values["trade_1"]
        assert china.our_strategics == ["硝石 x25"] and not any("硝石" in r for r in china.their_strategics)
        assert all(c.city_id != 65536 for c in china.our_cities + china.their_cities)
        assert {c.name for c in china.their_cities if c.population is not None} == {"邯郸"}
        spy, = values["spies"]
        assert (spy.unit_id, spy.city_owner, spy.current_mission) == (1572875, 0, "COUNTERSPY")
        cs, = values["envoys"].city_states
        assert (cs.player_id, cs.suzerain_id, cs.suzerain_name) == (4, 1, china.other_civ_name)
        assert cs.effective_envoys + values["envoys"].tokens_available == 26
    before, after = snapshots
    assert [s["envoys"].tokens_available for s in snapshots] == [23, 20]
    assert [(s["congress"].turns_until_next, s["congress"].favor) for s in snapshots] == [(9, 88), (8, 91)]
    assert [{i.item_name for i in s["production_131073"] if i.is_repair} for s in snapshots] == [
        {"DISTRICT_GOVERNMENT"}, {"BUILDING_GOV_TALL", "DISTRICT_COMMERCIAL_HUB"}]
    # These individually valid responses are stale in the other turn.
    for name in ("trade_1", "congress", "production_131073"):
        with pytest.raises(AssertionError):
            check_shared_facts({**before, name: after[name]})


def verify(path, cities, first, repeats, packed, partners=(), json_call=False, routes=False, governors=False, queues=False):
    events = {e["sequence"]: e for e in map(json.loads, path.read_text(encoding="utf-8").splitlines())}
    selected = readers(cities, partners, routes=routes, governors=governors, queues=queues)
    scope, oracle, singles = None, {}, {}
    stride = 3 if json_call else 4

    def read(i, selection):
        nonlocal scope
        event, start = events[i], events[i-stride+1]
        assert start['input'] == command(selection, packed=packed, json_call=json_call)
        assert event['tool'] == 'run_lua' and event['request'] == i-1 and not event['is_error']
        text = event['result']['content'][0]['text']
        here, frames = unpack(text, selection)
        if scope is None:
            scope = here
        assert here == scope
        elapsed = datetime.fromisoformat(event["timestamp"]) - datetime.fromisoformat(start["timestamp"])
        return frames, elapsed.total_seconds() * 1000, text

    for index, (key, reader) in enumerate(selected.items()):
        rows, singles[key], _ = read(first + index * stride, {key: reader})
        oracle.update(rows)
    expected = parse_sections(selected, oracle)
    check_shared_facts(expected)
    durations = []
    for n in range(repeats):
        rows, ms, text = read(first + (len(selected) + n) * stride, selected)
        assert rows == oracle and parse_sections(selected, rows) == expected
        durations.append(ms)
    print(scope, "single reads ms", {k: round(t, 2) for k,t in singles.items()})
    total = sum(singles.values())
    print(f"{repeats} batches identical, singles {total:.2f}, batch median {median(durations):.2f} ms "
          f"({total / median(durations):.2f}x)")
    replay_times = []
    for _ in range(101):
        start = perf_counter_ns()
        here, frames = unpack(text, selected)
        assert here == scope and frames == oracle and parse_sections(selected, frames) == expected
        replay_times.append((perf_counter_ns() - start) / 1e6)
    print(f"Saved snapshot unpack, parse and compare median {median(replay_times):.3f} ms")
    print(f"Frozen replay vs {len(selected)} separate fresh queries {total / median(replay_times):.2f}x "
          "(excludes acquisition, no new game state)")
    return oracle


def damaged_lines(rows):
    for i, row in enumerate(rows):
        if row.endswith(':'):
            continue
        yield rows[:i] + rows[i+1:]
        yield rows[:i] + [row] + rows[i:]


def damaged_records(rows):
    frame = json.loads(rows[0].split('|', 1)[1])
    assert frame["schema_version"] == 2 or (rows[0].startswith("TRADE_ROUTES_JSON|") and frame["schema_version"] == 1)
    for i in range(len(frame["rows"])):
        yield replace_json(rows, lambda rs: rs.pop(i))
        yield replace_json(rows, lambda rs: rs.insert(i, rs[i]))


def exercise(frames):
    counts = {}
    for key, rows in frames.items():
        variants = damaged_lines
        if key == "queues":
            parse = read_queues
            # Other city details are optional; this probe specifically tests
            # loss or duplication of a queue-bearing city or the city count.
            def variants(rows):
                records = json.loads(rows[0].split("|", 1)[1])["rows"]
                for i, record in enumerate(records):
                    if record[0] in ("CITY", "CITY_COUNT"):
                        yield replace_json(rows, lambda rs: rs.pop(i))
                        yield replace_json(rows, lambda rs: rs.insert(i, rs[i]))
        elif key == "envoys":
            parse = lua.parse_city_states_response
        elif key.startswith("production_"):
            def parse(lines):
                return lua.parse_city_production_response(lines, expected_city=int(key.split('_')[1]))
        else:
            variants = damaged_records
            partners = [int(key.split("_")[1])] if key.startswith("trade_") else []
            parse = readers([], partners, routes=key == "routes", governors=key == "governors")[key][1]
        parse(rows)
        counts[key] = 0
        for variant in variants(rows):
            try:
                parse(variant)
            except ValueError:
                counts[key] += 1
            else:
                raise AssertionError(f"Unnoticed corruption in {key} at case {counts[key]+1}")
    return counts


def test_every_lost_or_repeated_option_detail_and_envoy_row():
    frames = {k: v for k, v in sample().items() if k == "envoys" or k.startswith("production_")}
    for key, count in zip(CITIES, [50, 49, 55]):
        frames[f'production_{key}'].append(f'PRODUCTION_COUNT|{key}|{count}')
    assert sum(exercise(frames).values()) > 1300


@pytest.mark.parametrize("field,value", [(4, 1), (5, None), (10, "false")])
def test_diplomacy_cannot_turn_unknown_into_a_negative_fact(field, value):
    def mutate(rows):
        next(r for r in rows if r[0] == 'CIV')[field] = value

    with pytest.raises(ValueError):
        lua.parse_diplomacy_response(replace_json(sample()['diplomacy'], mutate))


@pytest.mark.parametrize("row", [
    ["ACTIONS", True, ["DECLARE_WAR"]], ["MOD", 1.5, -100, "Other player"],
    ["PACT", 1, 1, "DEFENSIVE"], ["PACT", 1, 2, "OTHER"],
    ["PACT", 1, 3, "DEFENSIVE"], ["PACT", 1, 62, "DEFENSIVE"],
])
def test_diplomacy_requires_identified_participants_and_pact_type(row):
    with pytest.raises(ValueError):
        lua.parse_diplomacy_response(replace_json(sample()['diplomacy'], lambda rs: rs.append(row)))


@pytest.mark.parametrize("field,value", [(7, 1), (8, True), (10, "AB"), (11, "C")])
def test_congress_never_invents_resolution_outcomes(field, value):
    with pytest.raises(ValueError):
        lua.parse_world_congress_response(replace_json(sample()['congress'], lambda rs: rs[2].__setitem__(field, value)))


def test_post_congress_live_snapshot_rejects_every_single_record_loss_or_repeat():
    selected = readers(CITIES)
    scope, frames = unpack(SAMPLE.with_name("CT94.txt").read_text(encoding="utf-8"), selected)
    assert scope == (("CIVILIZATION_GRAN_COLOMBIA", -435812224, 0), 223)
    parsed = parse_sections(selected, frames)
    assert len(parsed["spies"]) == 3 and parsed["spies"][0].holder == 0
    assert parsed["envoys"].tokens_available == 20
    assert {c.player_id for c in parsed["diplomacy"]} == {1, 2, 3}
    assert parsed["congress"].turns_until_next == 19
    assert exercise(frames) == {
        "diplomacy": 118, "spies": 10, "envoys": 16, "congress": 10,
        "production_65536": 426, "production_131073": 434, "production_196610": 410,
    }


@pytest.mark.parametrize("damage,expected,bonus", [
    ("none", "MATCH", 3), ("wrong_target", "MISMATCH", 2),
    ("missing", "UNKNOWN", None), ("foreign", "UNKNOWN", None),
    ("proposal_missing", "MATCH", 3),
])
def test_diplomatic_points_combine_dedicated_resolution_and_all_winning_votes(damage, expected, bonus):
    _, frames = unpack(SAMPLE.with_name("CT94.txt").read_text(encoding="utf-8"), readers(CITIES))
    lines = frames['congress']
    token = next(row.split('|')[1] for row in lines if row.startswith("WC_NUMERIC|"))
    target = next(row for row in lines if row.startswith('WC_TARGET|') and '|1231809326|' in row)
    if damage == "wrong_target":
        lines[lines.index(target)] = target.rsplit('|', 1)[0] + '|K:OTHER'
    elif damage == "missing":
        lines.remove(target)
    elif damage == "foreign":
        lines[lines.index(target)] = target.replace(token, 'foreign')
    elif damage == "proposal_missing":
        lines = [r for r in lines if '|proposal|' not in r]
    report = lua.parse_world_congress_response(lines, vote_tokens={token})
    metric, = [f for f in report.review_facts if f.kind == 'numeric']
    assert metric.status == expected
    assert metric.data["observed_change"] == "5"
    assert metric.data["winning_vote_points"] == bonus


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cities", type=int, nargs="*")
    cli.add_argument('--section')
    cli.add_argument('--json-call', action='store_true')
    cli.add_argument('--routes', action='store_true')
    cli.add_argument('--governors', action='store_true')
    cli.add_argument('--queues', action='store_true')
    cli.add_argument('--partners', type=int, nargs='+', default=[])
    cli.add_argument('--unpacked', action='store_true')
    cli.add_argument('--verify', type=Path)
    cli.add_argument('--first', type=int, default=99)
    cli.add_argument('--repeats', type=int, default=11)
    args = cli.parse_args()
    selected = readers(args.cities, args.partners, routes=args.routes, governors=args.governors, queues=args.queues)
    if args.verify:
        data = verify(args.verify, args.cities, args.first, args.repeats, not args.unpacked,
                      args.partners, args.json_call, args.routes, args.governors, args.queues)
        start = perf_counter_ns()
        print(exercise(data), f"{(perf_counter_ns()-start)/1e6:.2f} ms")
    else:
        print(command({args.section: selected[args.section]} if args.section else selected, packed=not args.unpacked, json_call=args.json_call))


def test_queue_probe_rejects_missing_cities_and_preserves_unknown_orders():
    points = json.loads(SAMPLE.with_name("domain-mali-queues.json").read_text(encoding="utf-8"))
    frame = next(p["frames"]["queues"] for p in points if p["source"] == "EC813")
    assert exercise({"queues": frame}) == {"queues": 8}
    queues = read_queues(frame)
    assert queues[196610] == ("QUEUE_CURRENT_ITEM_UNKNOWN", -1)
    with pytest.raises(AssertionError, match="matching city"):
        check_shared_facts({"queues": queues, "production_262147": []})


@pytest.mark.parametrize("old,new", [
    ("TURN_WORLD_SEEN|CIVILIZATION_GRAN_COLOMBIA", "TURN_WORLD_SEEN|CIVILIZATION_MALI"),
    ("WC_PHASE|false|NONE|227|", "WC_PHASE|false|NONE|226|"),
    ('["SPY_OWNER",0]', '["SPY_OWNER",1]'),
])
def test_scope_cannot_be_overridden_by_a_single_clean_footer(old, new):
    report = SAMPLE.with_name("CY251.txt").read_text(encoding="utf-8")
    assert old in report
    with pytest.raises(ValueError):
        unpack(report.replace(old, new, 1), readers(CITIES))
