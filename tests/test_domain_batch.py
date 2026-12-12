"""Read-only multi-domain probes. Emit commands only, never connect or advance a turn."""
import argparse
import json
from pathlib import Path
import shlex

from civ_mcp import decision, lua
from civ_mcp.end_turn import _world_observation


def readers(cities):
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
    return selected


def command(selected):
    code = decision.build_query({key: (src, parser, None) for key, (src, parser) in selected.items()})
    code = code.replace('print("' + lua.SENTINEL + '")', 'do end')
    code = ' '.join(s.strip() for s in code.splitlines() if not s.lstrip().startswith('--'))
    return "developer lua " + shlex.quote(code) + " --context ingame --execute"


def unpack(report, selected):
    lines = report.splitlines()
    scope = _world_observation(lines)
    frames = decision.unpack_sections(lines, selected)
    if set(frames) != set(selected) or not all(f['complete'] for f in frames.values()):
        raise ValueError("Incomplete probe")
    result = {}
    for name, frame in frames.items():
        rows = frame["rows"]
        if not rows or any(r.startswith(('ERR:', 'SPY_ESCAPE_QUERY_UNKNOWN', 'SPY_TRAVEL_QUERY_UNKNOWN',
                                         'SPY_ONMAP_QUERY_UNKNOWN', 'DECISION_ERROR|')) for r in rows):
            raise ValueError(f"Unavailable: {name}")
        result[name] = rows
    return scope, result


def test_lua_batch_compiles_before_submission():
    from lupa import LuaRuntime
    code = shlex.split(command(readers([65536, 131073, 196610])))[2]
    assert '\n' not in code and lua.SENTINEL not in code
    assert not any(s in code for s in ("RequestOperation(", "RequestCommand(", "RequestPlayerOperation("))
    LuaRuntime().compile(code)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cities", type=int, nargs="*")
    cli.add_argument('--section')
    args = cli.parse_args()
    selected = readers(args.cities)
    print(command({args.section: selected[args.section]} if args.section else selected))


SAMPLE = Path(__file__).resolve().parents[1] / "docs/acceptance/2026-12-12-advanced-seven/CL260.txt"
CITIES = [65536, 131073, 196610]


def sample():
    return unpack(SAMPLE.read_text(), readers(CITIES))[1]


def replace_json(rows, change):
    tag, payload = rows[0].split('|', 1)
    frame = json.loads(payload)
    change(frame["rows"])
    return [tag + '|' + json.dumps(frame, ensure_ascii=False), *rows[1:]]


def test_live_diplomacy_preserves_local_and_foreign_pacts():
    from civ_mcp import narrate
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
    import pytest
    rows = sample()["diplomacy"]
    duplicate = replace_json(rows, lambda rs: rs.append(["CIV", 1, *next(r[2:] for r in rs if r[:2] == ["CIV", 2])]))
    with pytest.raises(ValueError):
        lua.parse_diplomacy_response(duplicate)


import pytest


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
