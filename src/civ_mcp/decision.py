from dataclasses import asdict, is_dataclass
import time
from math import isclose

from civ_mcp import lua as lq, narrate as nr
from civ_mcp.actions import _ActionScope
from civ_mcp.connection import LuaError
from civ_mcp.lua._json_wire import decode_rows
from civ_mcp.lua.espionage import _spy_history
from civ_mcp.lua.notifications import LUA_TURN_WORLD
from civ_mcp.snapshot import pending_facts
from civ_mcp.observation import observed
from civ_mcp.lua.units import observe_units_response, observe_threat_scan_response
from civ_mcp.lua.cities import observe_cities_response
from civ_mcp.lua.notifications import observe_notifications_response, observe_end_turn_blocking
from civ_mcp.lua.overview import observe_gameover_response
from civ_mcp.lua.victory import observe_victory_progress_response


def close_cities(cities):
    for city in cities:
        city.game_over, city.attack_targets = True, []


def close_notifications(notices):
    for notice in notices:
        notice.game_over = True
        notice.is_action_required, notice.resolution_hint = False, None


def close_units(units):
    for unit in units:
        unit.game_over = True
        unit.ready_to_move = unit.can_upgrade = unit.needs_promotion = False
        if unit.unit_type == "UNIT_MISSIONARY":
            unit.native_can_spread = False
        unit.upgrade_target, unit.upgrade_cost, unit.upgrade_resource, unit.upgrade_reasons = "", 0, None, []
        unit.targets, unit.valid_improvements = [], []
        unit.attacks_remaining = unit.ranged_attack = None
        if unit.unit_type in ("UNIT_NATURALIST", "UNIT_CANADA_MOUNTIE"):
            unit.park_candidates, unit.can_designate_park = [], False
        if unit.priority_targets is not None:
            unit.priority_targets = []
        unit.rebase_targets, unit.rebase_targets_known = [], None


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
        option.resume_site = None
        option.production_reasons.insert(0, "GAME_OVER")
        for quote in option.purchases:
            quote.can_purchase = False
            quote.reasons.insert(0, "GAME_OVER")


def parse_spies(lines):
    if "SPY_ESCAPE_QUERY_UNKNOWN" in lines: raise LuaError("Current spy escape identity or legal routes are unknown; no route was selected.")
    if "SPY_CAPTIVE_QUERY_UNKNOWN" in lines: raise LuaError("Captive spy roster is incomplete.")
    if "SPY_ONMAP_QUERY_UNKNOWN" in lines: raise LuaError("On-map spy roster is incomplete.")
    if "SPY_TRAVEL_QUERY_UNKNOWN" in lines: raise LuaError("Own off-map spy roster is unknown; travelling spies could not be listed.")
    return lq.parse_spies_response(lines)


def close_spies(roster):
    for spy in roster:
        spy.game_over = True
        if isinstance(spy, lq.SpyInfo):
            spy.needs_promotion = False
            spy.available_ops, spy.unknown_ops, spy.escape_routes, spy.mission_targets = [], [], [], {}


def close_congress(status):
    status.game_over, status.turns_until_next = True, -1
    status.proposals, status.max_votes, status.favor_costs = [], 0, []
    status.proposal_status = status.vote_cost_status = "GAME_OVER"
    # Past rules are evidence even after the game ends. Ballot choices are not.
    if status.is_in_session:
        status.resolutions = []


def readers(include=(), city_ids=(), *, congress_parser=lq.parse_world_congress_response):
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
        "spies": (lq.build_get_spies_query, observed(parse_spies), nr.narrate_spies),
        "envoys": (lq.build_city_states_query, observed(lq.parse_city_states_response), nr.narrate_city_states),
        "congress": (lq.build_world_congress_query, observed(congress_parser), nr.narrate_world_congress),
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


def _production_conflict(overview, city, options):
    balances = {"YIELD_GOLD": overview.gold, "YIELD_FAITH": overview.faith}
    for option in options:
        if option.resume_site is not None:
            site = option.item_name + "@" + option.resume_site
            if (city.currently_building == option.item_name or site not in city.districts
                    or city.completed_districts is None or site in city.completed_districts):
                return "District resume site differs from the city's unfinished sites"
        for quote in option.purchases:
            if quote.balance is not None and quote.currency in balances and quote.balance != balances[quote.currency]:
                return f"{quote.currency} balance differs from overview"
        if (city.currently_building == option.item_name and city.production_turns_left > 0
                and option.turns is not None and option.turns != city.production_turns_left):
            return "Production duration differs from the current queue"
    return None


def _check_contacts(status, diplomacy, overview):
    # Rankings enumerate living, met majors even when diplomacy wasn't requested.
    known = {c.player_id: c.civ_name for c in overview.rankings or ()}
    known[overview.player_id] = overview.civ_name
    majors = known.keys() | {c.player_id for c in diplomacy or ()}
    for cs in status.city_states:
        if cs.player_id in majors:
            raise ValueError("City-state is also reported as a major player")
        if any(int(pid) not in known or int(pid) == overview.player_id for pid in cs.known_rival_envoys or ()):
            raise ValueError("Rival envoy owner differs from the diplomatic roster")
        if cs.suzerain_id is None or cs.suzerain_id == -1:
            continue
        if (cs.suzerain_id not in known
                or known[cs.suzerain_id].replace("|", "/") != cs.suzerain_name):
            raise ValueError("Suzerain differs from the diplomatic roster")


def _check_standings(overview, victory, diplomacy):
    # Both native readers enumerate the same living, met majors. The older
    # VFACT packet doesn't carry the PLAYER census or its military fields.
    progress = {c.player_id: c for c in victory.players}
    scores = {c.player_id: c.score for c in overview.rankings or ()}
    scores[overview.player_id] = overview.score
    if scores != {pid: p.score for pid, p in progress.items()}:
        raise ValueError("Victory roster or scores differ from the current ranking")
    local = progress[overview.player_id]
    if local.num_cities != overview.num_cities:
        raise ValueError("Local city count differs from victory progress")
    for civ in diplomacy or ():
        if not civ.has_met:
            continue
        player = progress.get(civ.player_id)
        if not player or player.num_cities != civ.num_cities:
            raise ValueError("Diplomatic city count differs from victory progress")
        if hasattr(civ, "_our_military") and (civ.military_strength != player.military_strength
                                             or civ._our_military != local.military_strength):
            raise ValueError("Military comparison differs from victory progress")


def _source_turns(records, spies, sites, owned):
    sources, cities = {}, {}
    for row in records:
        if row[0] != "SPY_SOURCE":
            continue
        if len(row) != 4 or any(type(v) is not int or v < 0 for v in row[1:]):
            return None
        _, uid, city_id, turns = row
        spy = spies.get(uid)
        if not spy or spy.city_owner < 0 or uid in sources:
            return None
        center = sites.get((spy.x, spy.y))
        if center is not None and owned[center] != city_id:
            return None
        # One player-wide bonus per city, even when spies share a station.
        value = (spy.city_name, turns)
        if cities.setdefault((spy.city_owner, city_id), value) != value:
            return None
        sources[uid] = dict(unit_id=uid, city_id=city_id, turns=turns)
    return list(sources.values())


def _check_spies(parsed, rows, player, turn):
    # Even an empty roster needs an owner and an explicit captive count.
    records = decode_rows(rows, "SPY_JSON")
    if ([r for r in records if r[0] == "SPY_OWNER"] != [["SPY_OWNER", player]]
            or not any(r[0] == "CAPTIVE_COUNT" for r in records)):
        raise ValueError("Spy owner or captive census unavailable")
    units = {u.unit_id: u for u in parsed["units"] if u.unit_type == "UNIT_SPY"}
    spies = {s.unit_id: s for s in parsed["spies"]
             if isinstance(s, lq.SpyInfo) and s.status != "in_transit"}
    if units.keys() != spies.keys():
        raise ValueError("Spy identifiers differ from unit roster")
    # A counterspy may stand on a district, away from the city center.
    centers = {(c.x, c.y): (civ.player_id, c.name) for civ in parsed.get("diplomacy", [])
               for c in civ.visible_cities or []}
    sites, owned = {}, {}
    for city in parsed["cities"][0] if "cities" in parsed else ():
        point = (city.x, city.y)
        centers[point] = (city.owner_id, city.name)
        owned[point] = city.city_id
        sites[point] = point
        for district in city.districts:
            location = district.split("@")[1]
            sites[tuple(map(int, location.split(",")))] = point
    for spy in parsed["spies"]:
        if not isinstance(spy, lq.SpyInfo):
            continue
        point = (spy.x, spy.y)
        station = sites.get(point, point)
        if spy.current_mission == "FABRICATE_SCANDAL" and (
                spy.city_owner == player or any(c.player_id == spy.city_owner for c in parsed.get("diplomacy", ()))):
            raise ValueError("Fabricate scandal requires a city-state, not a major player")
        observed_city = centers.get(station)
        if observed_city and (observed_city[0] != spy.city_owner
                              or _city_label(observed_city[1]) != _city_label(spy.city_name)):
            raise ValueError("Spy station differs from observed city or district")
        for target in map(tuple, spy.mission_targets.get("TRAVEL", ())):
            if target == station or (target in sites and sites[target] != target):
                raise ValueError("Spy travel requires another city center")
        for target in map(tuple, spy.mission_targets.get("COUNTERSPY", ())):
            if (target in sites and sites[target] != station) or (target in centers and target != station):
                raise ValueError("Counterspy target belongs to another city")

    for uid, spy in spies.items():
        unit = units[uid]
        if (unit.x, unit.y, unit.moves_remaining) != (spy.x, spy.y, spy.moves):
            raise ValueError("Spy position or moves differ from unit roster")
        if (spy.needs_promotion is not None and unit.needs_promotion is not None
                and spy.needs_promotion != unit.needs_promotion):
            raise ValueError("Spy promotion differs from unit roster")
        if spy.name != unit.name:
            raise ValueError("Spy name differs from unit roster")

    # Optional evidence is independent of the census. No reports differs
    # from an unavailable history, and zero turns differs from unknown.
    facts = {}
    if (history := _spy_history(records, turn)) is not None:
        facts["recent_missions"] = history
    if sources := _source_turns(records, spies, sites, owned):
        facts["source_turns"] = sources
    return facts


def _city_label(name):
    # Match the city reader's _cleanBar normalization, including custom names.
    return name.replace("|", "/").replace("\r", " ").replace("\n", " ")


def _check_trade(status, units, cities):
    roster = {u.unit_id: u for u in units}
    traders = {t.unit_id for t in status.traders}
    # Modded trade-capable units may have their own UnitType.
    if any(u.unit_type == "UNIT_TRADER" and u.unit_id not in traders for u in units):
        raise ValueError("Trader missing from route roster")
    names = {_city_label(c.name) for c in cities}
    for t in status.traders:
        unit = roster.get(t.unit_id)
        if unit is None or (unit.x, unit.y) != (t.x, t.y):
            raise ValueError("Trader identity or position differs from unit roster")
        if (unit.moves_remaining > 0) != t.has_moves:
            raise ValueError("Trader movement differs from unit roster")
        if t.on_route and (_city_label(t.route_origin) not in names
                           or (t.is_domestic and _city_label(t.route_dest) not in names)):
            raise ValueError("Trade route endpoint missing from owned cities")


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
    selected = readers(include, city_ids, congress_parser=game.parse_congress)
    started = time.monotonic()
    rows = await game.conn.execute_write(build_query(selected), timeout=30.0)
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
    def reject(name, error):
        if name in parsed:
            parsed.pop(name)
            result["sections"][name] = {"status": "unknown", "error": error}

    if overview and cities is not None:
        result["checks"]["population"] = overview.total_population == sum(c.population for c in cities[0])
    if overview:
        result["checks"]["income"] = isclose(overview.gold_income - overview.total_maintenance,
                                               overview.gold_per_turn, abs_tol=1e-8)
    if not result["checks"]["unit_scope"]:
        reject("units", "Unit census differs from overview")
    if "units" not in parsed:
        reject("spies", "Cannot check on-map spies without the unit roster")
    owned = {c.city_id: c for c in cities[0]} if result["checks"]["city_scope"] else {}
    for city_id in city_ids:
        if city_id not in owned:
            name = f"production_{city_id}"
            parsed.pop(name, None)
            result["sections"][name] = {"status": "unknown", "error": "Requested city not in current owned-city scope"}
            continue
        key = f"production_{city_id}"
        if key in parsed and overview:
            if not result["checks"]["population"] or not result["checks"]["income"]:
                reject(key, "Cannot confirm production with inconsistent population or income")
                continue
            city = owned[city_id]
            if issue := _production_conflict(overview, city, parsed[key]):
                reject(key, issue)

    if overview and "diplomacy" in parsed:
        contacts = {c.player_id: c.civ_name for c in parsed["diplomacy"] if c.has_met}
        if (contacts != {c.player_id: c.civ_name for c in overview.rankings or ()}
                or any(c.player_id == overview.player_id for c in parsed["diplomacy"])):
            overview.rankings = None
            reject("diplomacy", "Diplomatic contacts differ from the current ranking")

    if (result["checks"]["overview_scope"] and result["checks"]["victory_scope"]
            and any(row[0] == "PLAYER" for row in decode_rows(framed["victory"]["rows"], "VICTORY_JSON"))):
        try:
            _check_standings(overview, parsed["victory"], parsed.get("diplomacy"))
        except ValueError as exc:
            result["checks"]["victory_scope"] = False
            reject("victory", str(exc))
            reject("diplomacy", str(exc))
    if "trade" in parsed:
        try:
            if "units" not in parsed or not result["checks"]["city_scope"]:
                raise ValueError("Trade requires verified unit and city rosters")
            _check_trade(parsed["trade"], units, owned.values())
        except ValueError as exc:
            reject("trade", str(exc))
    if "spies" in parsed:
        try:
            facts = _check_spies(parsed, framed["spies"]["rows"], player_id if stable else None, turn)
            if view == "structured":
                result["sections"]["spies"].update(facts)
        except ValueError as exc:
            reject("spies", str(exc))
    if "congress" in parsed:
        try:
            if lq.parse_congress_phase(framed["congress"]["rows"])[2] != turn:
                raise ValueError("Congress phase from another turn")
            if overview and parsed["congress"].favor != overview.diplomatic_favor:
                raise ValueError("Congress favor differs from overview")
        except ValueError as exc:
            reject("congress", str(exc))

    if "envoys" in parsed and result["checks"]["overview_scope"] and "outcome" in parsed:
        # The batch contains UI permissions only. Preserve the standalone
        # GameCore observation and final scope check, including late victory.
        scope = _ActionScope(civilization_type, seed, turn, player_id)
        try:
            if game._game_identity is not None and game._game_identity != scope.identity:
                raise ValueError("Envoy world differs from the current session")
            status = await game.confirm_city_states(scope, parsed["envoys"])
            if status.game_over != (parsed["outcome"] is not None):
                reject("outcome", "Outcome changed during envoy observation")
        except (ValueError, OSError, LuaError) as exc:
            result["checks"]["envoy_scope"] = False
            reject("envoys", str(exc))
        else:
            result["checks"]["envoy_scope"] = True
            try:
                if "diplomacy" in selected and "diplomacy" not in parsed:
                    raise ValueError("Cannot establish the major players for envoy decisions")
                _check_contacts(status, parsed.get("diplomacy"), overview)
                parsed["envoys"] = status
            except ValueError as exc:
                reject("envoys", str(exc))

    result["collection_seconds"] = round(time.monotonic() - started, 6)
    playable_scope = (result["checks"]["overview_scope"] and result["checks"].get("envoy_scope", True)
                      and "outcome" in parsed)
    if not playable_scope:
        for name in list(parsed):
            if name in {"units", "cities", "notifications", "blockers", "research", "diplomacy", "trade", "spies", "envoys", "congress"} or name.startswith("production_"):
                reject(name, "Cannot establish action eligibility without a stable world and known outcome")
    # Partial blocker evidence is stored outside parsed and can also outlive play.
    if not playable_scope or parsed.get("outcome") is not None:
        blockers = result["sections"]["blockers"]
        blockers.pop("data", None)
        blockers.pop("next_command", None)
    # The bundled reader bypasses the single-report GameState methods.
    # Project the same terminal restrictions before *any* view is encoded.
    if parsed.get("outcome") is not None:
        if "blockers" in parsed:
            parsed["blockers"] = []
        if "cities" in parsed:
            close_cities(parsed["cities"][0])
        close_notifications(parsed.get("notifications", []))
        close_units(parsed.get("units", []))
        close_spies(parsed.get("spies", []))
        if "congress" in parsed:
            close_congress(parsed["congress"])
        close_diplomacy(parsed.get("diplomacy", []))
        if "research" in parsed:
            close_research(parsed["research"])
        if "trade" in parsed:
            close_trade(parsed["trade"])
        for city_id in set(city_ids):
            close_production(parsed.get(f"production_{city_id}", []))
    for name, value in parsed.items():
        render = selected[name][2]
        if view in {"brief", "compact"} and name == "units":
            value = nr.narrate_units(value, trade_status=parsed.get("trade"), compact=view == "compact")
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
