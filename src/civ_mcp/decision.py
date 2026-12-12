from dataclasses import asdict, is_dataclass
import time

from civ_mcp import lua as lq, narrate as nr
from civ_mcp.connection import LuaError
from civ_mcp.lua.notifications import LUA_TURN_WORLD
from civ_mcp.snapshot import pending_facts
from civ_mcp.observation import observed
from civ_mcp.lua.units import observe_units_response, observe_threat_scan_response
from civ_mcp.lua.cities import observe_cities_response
from civ_mcp.lua.notifications import observe_notifications_response, observe_end_turn_blocking
from civ_mcp.lua.overview import observe_gameover_response
from civ_mcp.lua.victory import observe_victory_progress_response

def close_units(units):
    for unit in units:
        unit.game_over = True
        unit.ready_to_move = unit.can_upgrade = unit.needs_promotion = False
        unit.targets, unit.valid_improvements = [], []


def close_diplomacy(civs):
    for civ in civs:
        civ.game_over, civ.available_actions = True, []


def close_research(status):
    status.game_over = True
    status.available_techs, status.available_civics = [], []


def close_trade(status):
    status.game_over = True
    for trader in status.traders:
        trader.has_moves = False


def close_production(options):
    for option in options:
        option.can_produce = False
        option.production_reasons.insert(0, "GAME_OVER")
        for quote in option.purchases:
            quote.can_purchase = False
            quote.reasons.insert(0, "GAME_OVER")


def readers(include=(), city_ids=()):
    result = {
        "overview": (lq.build_overview_query(), observed(lq.parse_overview_response), nr.narrate_overview),
        "units": (lq.build_units_query(), observe_units_response, nr.narrate_units),
        "cities": (lq.build_cities_query(), observe_cities_response, lambda v: nr.narrate_cities(*v)),
        "threats": (lq.build_threat_scan_query(), observe_threat_scan_response, None),
        "victory": (lq.build_victory_progress_query(), observe_victory_progress_response, nr.narrate_victory_progress),
        "notifications": (lq.build_notifications_query(), observe_notifications_response, nr.narrate_notifications),
        "blockers": (lq.build_end_turn_blocking_query(), observe_end_turn_blocking, None),
        "outcome": (lq.build_gameover_check(), observe_gameover_response, None),
    }
    optional = {
        "research": (lq.build_tech_civics_query, observed(lq.parse_tech_civics_response), nr.narrate_tech_civics),
        "diplomacy": (lq.build_diplomacy_query, observed(lq.parse_diplomacy_response), nr.narrate_diplomacy),
        "trade": (lq.build_trade_routes_query, observed(lq.parse_trade_routes_response), nr.narrate_trade_routes),
    }
    for key in dict.fromkeys(include):
        if key not in optional:
            raise ValueError(f"Unknown decision section: {key}")
        builder, parser, render = optional[key]
        result[key] = (builder(), parser, render)
    for city_id in dict.fromkeys(city_ids):
        if type(city_id) is not int or city_id < 0:
            raise ValueError("Production city IDs must be nonnegative native integers")
        result[f"production_{city_id}"] = (lq.build_city_production_query(city_id),
                                          observed(lambda rows, city=city_id: lq.parse_city_production_response(rows, expected_city=city)),
                                          nr.narrate_city_production)
    return result


def build_query(selected):
    parts = [LUA_TURN_WORLD, 'local decisionBefore=turnWorld()']
    for name, (source, _, _) in selected.items():
        parts.append(f'''do
print("DECISION_BEGIN|{name}")
local ok,err=pcall(function()
{source}
end)
if not ok then print("DECISION_ERROR|"..tostring(err):gsub("[\\r\\n]"," ")) end
print("DECISION_END|{name}")
end''')
    parts.append('printTurnWorld(decisionBefore)')
    return "\n".join(parts)


def unpack_sections(rows, selected):
    sections, current = {}, None
    for row in rows:
        if row.startswith("DECISION_BEGIN|"):
            name = row.split("|", 1)[1]
            if current is not None or name not in selected or name in sections:
                raise ValueError("Invalid or duplicate decision section frame")
            sections[name] = {"rows": [], "complete": False}
            current = name
        elif row.startswith("DECISION_END|"):
            if current != row.split("|", 1)[1]:
                raise ValueError("Mismatched decision section frame")
            sections[current]["complete"] = True
            current = None
        elif current is not None and row != lq.SENTINEL:
            sections[current]["rows"].append(row)
    return sections


def json_data(value):
    if is_dataclass(value):
        return json_data(asdict(value))
    if isinstance(value, dict):
        return {key: json_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_data(item) for item in (sorted(value) if isinstance(value, set) else value)]
    return value


async def read_context(game, include=(), city_ids=(), view="brief"):
    pending = pending_facts(game)
    result = {"schema_version": 1, "status": "blocked", "pending": pending,
              "scope": "owned entities and current public/visible facts; not an atomic snapshot",
              "identity": None, "checks": {}, "sections": {}}
    if any(pending.values()):
        result.update(error="Decision facts were not collected because the Runtime has a pending request. Run pending to see its recovery route.",
                      submitted=False, next_command="pending")
        return result
    if view not in {"brief", "compact", "structured"}:
        raise ValueError("Decision view must be brief, compact or structured")
    selected = readers(include, city_ids)
    started = time.monotonic()
    rows = await game.conn.execute_write(build_query(selected), timeout=30.0)
    result["collection_seconds"] = round(time.monotonic() - started, 6)
    framed = unpack_sections(rows, selected)
    parsed = {}
    for name, (_, parse, _) in selected.items():
        try:
            frame = framed.get(name)
            if frame is None or not frame["complete"]:
                raise ValueError("Section response incomplete")
            data = frame["rows"]
            error = next((r for r in data if r.startswith(("DECISION_ERROR|", "ERR:", "Error:"))), None)
            if error:
                raise ValueError(error)
            observation = parse(data)
            if name == "blockers" and not observation.complete:
                section = {"status": "unknown", "error": "; ".join(observation.problems), "next_command": "turn status"}
                if observation.value:
                    section["data"] = json_data(observation.value)
                result["sections"][name] = section
                continue
            parsed[name] = observation.require_complete()
            result["sections"][name] = {"status": "ready"}
        except (ValueError, TypeError, IndexError, KeyError, LuaError) as exc:
            result["sections"][name] = {"status": "unknown", "error": str(exc)}

    from civ_mcp.end_turn import _world_observation
    try:
        world, turn = _world_observation(rows)
        civilization_type, seed, player_id = world
        civ = civilization_type.removeprefix("CIVILIZATION_").lower()
        result["identity"] = dict(civilization=civ, seed=seed, player_id=player_id, turn=turn)
        witnesses = [r.removeprefix("TURN_WORLD_SEEN|") for r in rows if r.startswith("TURN_WORLD_SEEN|")]
        stable = witnesses == [f"{civilization_type}|{seed}|{player_id}|{turn}"] * 2
    except ValueError:
        world, turn, stable = None, None, False
    overview = parsed.get("overview")
    units, cities = parsed.get("units"), parsed.get("cities")
    result["checks"] = {
        "stable_world_turn": stable,
        "overview_scope": bool(stable and overview and
            (overview.civilization_type, overview.player_id, overview.turn) == (civilization_type, player_id, turn)),
        "unit_scope": bool(overview and units is not None and len(units) <= overview.num_units
                           and len({u.unit_id for u in units}) == len(units)),
        "city_scope": bool(stable and overview and cities is not None and len(cities[0]) == overview.num_cities
            and len({c.city_id for c in cities[0]}) == len(cities[0])
            and all(c.owner_id == player_id and c.game_identity == (civ, seed) for c in cities[0])),
        "victory_scope": bool(stable and "victory" in parsed and
            (parsed["victory"].turn, parsed["victory"].local_player_id) == (turn, player_id)),
    }
    for city_id in city_ids:
        if cities is None or city_id not in {c.city_id for c in cities[0]}:
            name = f"production_{city_id}"
            parsed.pop(name, None)
            result["sections"][name] = {"status": "unknown", "error": "Requested city not in current owned-city scope"}
    # The bundled reader bypasses the single-report GameState methods.
    # Project the same terminal restrictions before *any* view is encoded.
    if parsed.get("outcome") is not None:
        close_units(parsed.get("units", []))
        close_diplomacy(parsed.get("diplomacy", []))
        if "research" in parsed:
            close_research(parsed["research"])
        if "trade" in parsed:
            close_trade(parsed["trade"])
        for city_id in set(city_ids):
            close_production(parsed.get(f"production_{city_id}", []))
    for name, value in parsed.items():
        render = selected[name][2]
        if view == "compact" and name == "units":
            value = nr.narrate_units(value, compact=True)
        elif view == "compact" and name == "cities":
            value = nr.narrate_cities(*value, compact=True)
        elif view == "compact" and name == "victory":
            value = nr.narrate_victory_progress(value, compact=True)
        elif view in {"brief", "compact"} and render:
            value = render(value)
        elif name == "cities":
            value = {"cities": value[0], "distances": value[1]}
        result["sections"][name]["data"] = json_data(value)
    result["status"] = "ready" if all(result["checks"].values()) and all(
        s["status"] == "ready" for s in result["sections"].values()) else "unknown"
    if result["status"] == "unknown":
        result["error"] = "Decision facts incomplete or inconsistent; inspect checks and section errors."
    return result
