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
