from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from types import MappingProxyType

from civ_mcp.scenario import COMMANDS as SCENARIO_COMMANDS
from civ_mcp._runtime_helpers import loads_strict


@dataclass(frozen=True)
class Operation:
    readonly: bool = False
    game_io: bool = True
    bounded_read: bool = False
    may_confirm_pending: bool = True
    reject_shared_pending: bool = False
    allowed_pending: frozenset[str] = frozenset()
    destructive: bool = False
    idempotent: bool = False

    def allows_pending(self, domain: str) -> bool:
        return self.readonly or domain in self.allowed_pending


_w = lambda s: frozenset(s.split())
_READERS = _w(
    "probe_runtime_action get_runtime_status get_game_snapshot get_decision_context get_city_yields get_city_growth get_city_workforce "
    "search_knowledge search_research get_knowledge get_public_report get_game_overview get_combat_preview get_units get_artifact_choices "
    "get_unit_status get_air_targets get_wmd_status get_heroes get_mode_actions get_unit_formations get_unit_naming get_rock_band_status get_coastal_raid_targets get_scenario_unit_actions get_formation_production get_spies get_cities get_city_production get_map_area get_settle_advisor get_pathing_estimate get_global_settle_advisor "
    "get_builder_tasks get_empire_resources get_strategic_map get_diplomacy get_tech_civics get_pending_trades get_policies get_notifications "
    "get_pending_diplomacy get_governors get_unit_promotions get_city_states get_pantheon_beliefs get_religion_beliefs get_dedications "
    "get_trade_options get_turn_status get_trade_routes get_trade_origins get_trade_destinations get_city_queue get_district_advisor get_district_purchase_quote get_wonder_advisor get_purchasable_tiles "
    "get_great_people get_gp_advisor get_world_congress get_victory_progress get_religion_defense get_religion_spread list_saves")
_MUTATIONS = _w(
    "ack_runtime_result silo_strike set_unit_formation spy_action appoint_governor review_governor_idle assign_governor promote_governor promote_unit send_envoy keep_envoys choose_pantheon "
    "name_rock_band name_unit choose_artifact add_belief found_religion upgrade_unit choose_dedication respond_to_trade negotiate_incoming_trade propose_trade propose_peace "
    "set_policies respond_to_diplomacy close_diplomacy_session send_diplomatic_action form_alliance city_action unit_action skip_remaining_units "
    "set_city_production edit_city_queue train_formation purchase_item purchase_district set_research end_turn purchase_tile change_government recruit_great_person patronize_great_person "
    "reject_great_person open_world_congress queue_wc_votes set_city_focus dismiss_popup run_lua save_game load_save load_game_save "
    "reload_game_save kill_game return_to_main_menu launch_game load_save_from_menu restart_and_load restart_run")
_DESTRUCTIVE = _w("end_turn run_lua load_save load_game_save reload_game_save kill_game return_to_main_menu launch_game load_save_from_menu restart_and_load restart_run")
_IDEMPOTENT = _w("get_runtime_status search_knowledge search_research get_knowledge")
OFFLINE_TOOLS = _IDEMPOTENT | {"ack_runtime_result"}
STRICT_READERS = _w("get_game_snapshot get_decision_context get_city_yields get_city_growth get_city_workforce get_combat_preview")
_CONFIRMING_READERS = _w("get_units get_cities probe_runtime_action")
_RECOVER = _w("restart_and_load restart_run")
_RECOVER_POPUP = _RECOVER | {"dismiss_popup"}
_ALLOWED_PENDING = {
    # The hotseat broker checks exact seat, session, epoch and tool before Gate.
    "handoff": _w("begin_hotseat_turn end_hotseat_turn"),
    "congress": _RECOVER_POPUP | _w("open_world_congress queue_wc_votes end_turn"),
    "popup": _RECOVER_POPUP, "replacement": _RECOVER, "save": _RECOVER, "action": _RECOVER_POPUP,
    "diplomacy": _RECOVER_POPUP | _w("end_turn test_trade propose_trade negotiate_incoming_trade respond_to_trade respond_to_diplomacy"),
    "turn": _RECOVER_POPUP | _w("end_turn respond_to_diplomacy respond_to_trade negotiate_incoming_trade queue_wc_votes open_world_congress"),
}
_INTERNAL_ALIASES = {"city_attack": "city_action", "resolve_city_capture": "city_action", "test_trade": "propose_trade", "diplomacy_respond": "respond_to_diplomacy", "respond_to_deal": "respond_to_trade"}
_HOTSEAT = _w("begin_hotseat_turn end_hotseat_turn hotseat_actions")
OPERATIONS = MappingProxyType({
    n: Operation(n in _READERS, n not in OFFLINE_TOOLS, n in _READERS, n not in _READERS or n in _CONFIRMING_READERS, n in STRICT_READERS,
                 frozenset(d for d, ns in _ALLOWED_PENDING.items() if n in ns), n in _DESTRUCTIVE, n in _IDEMPOTENT)
    for n in _READERS | _MUTATIONS | _HOTSEAT
})
HOTSEAT_EXCLUDED = {"run_lua", "end_turn", "save_game", "list_saves", "load_save",
            "load_game_save", "reload_game_save", "kill_game", "launch_game",
            "load_save_from_menu", "restart_and_load", "restart_run", "return_to_main_menu"}
BATCH_TOOLS = OPERATIONS.keys() - HOTSEAT_EXCLUDED - _HOTSEAT - {"ack_runtime_result", "probe_runtime_action"}
_UNKNOWN = Operation()


def operation(name: str) -> Operation:
    return OPERATIONS.get(_INTERNAL_ALIASES.get(name, name), _UNKNOWN)


def tool_annotations(name: str) -> dict[str, bool]:
    s = OPERATIONS[name]
    return {k: True for k, f in (("readOnlyHint", s.readonly), ("destructiveHint", s.destructive), ("idempotentHint", s.idempotent)) if f}


@dataclass(frozen=True)
class ActionArguments:
    required: tuple[str, ...] = ()
    optional_coordinates: bool = False
    message: str | None = None


_XY, _NONE = ActionArguments(("target_x", "target_y")), ActionArguments()
AIR_ACTIONS = MappingProxyType({
    "airlift": "AIRLIFT", "paradrop": "PARADROP", "move_jump": "MOVE_JUMP",
    "deploy": "DEPLOY", "air_patrol": "DEPLOY", "return_to_base": "REBASE",
})
WMD_TYPES = MappingProxyType({"nuclear_strike": "WMD_NUCLEAR_DEVICE", "thermonuclear_strike": "WMD_THERMONUCLEAR_DEVICE"})
# Native commands without a plot must never silently ignore a caller's target.
MODE_ACTIONS = MappingProxyType({
    "resource_inspire": _NONE, "transform_unit": _XY, "beowulf_challenge": _XY,
    "complete_district": _NONE, "destroy_development": _NONE, "restore_unit_moves": _XY,
    "create_random_resource": _NONE, "oya_storm": _NONE, "naval_gold_raid": _XY,
    "grant_envoy": _NONE, "force_levy_military": _NONE, "recruit_followers": ActionArguments(optional_coordinates=True),
    "cause_disaster": _NONE, "soothsayer_sacrifice": _XY, "release_levy": _NONE,
})
_UNIT_OVERRIDES = {
    "sacrifice_to_gdr": _XY, "crippled_gdr_melee": _XY,
    "move": _XY, "rebase": _XY, "coastal_raid": _XY, "air_pillage": _XY, "attack": _XY, "priority_target": _XY, "immortal_melee": _XY, "religious_attack": _XY, "spread_religion": ActionArguments(optional_coordinates=True),
    "improve": ActionArguments(("improvement",), True, "improve requires improvement name (e.g. IMPROVEMENT_FARM). To repair a pillaged improvement, use action='repair' instead."),
    "trade_route": ActionArguments(("target_x", "target_y"), False, "trade_route requires target_x and target_y of destination city"),
    "teleport": ActionArguments(("target_x", "target_y"), False, "teleport requires target_x and target_y of the destination city"),
}
UNIT_ACTIONS = MappingProxyType({n: _UNIT_OVERRIDES.get(n, _NONE) for n in (
    "move rebase coastal_raid air_pillage cancel_move cancel_explore pillage pillage_route attack priority_target immortal_melee fortify skip found_city improve repair remove_improvement remove_feature build_route repair_route clear_contamination district_production building_production wonder_production harvest_resource plant_forest "
    "automate heal alert sleep wake delete trade_route excavate concert activate sacrifice_charges sacrifice_to_gdr crippled_gdr_melee teleport spread_religion evangelize_belief launch_inquisition "
    "condemn_heretic remove_heresy religious_attack convert_barbarians religious_heal designate_park").split()} | dict.fromkeys((*AIR_ACTIONS, *WMD_TYPES), _XY) | MODE_ACTIONS | {
    n: _XY if spec.targeted else _NONE for n, spec in SCENARIO_COMMANDS.items()
})
CITY_ACTIONS = MappingProxyType({"attack": _XY, **{n: _NONE for n in ("keep", "reject", "raze", "liberate_founder", "liberate_previous")}})
SPY_ESCAPE_DISTRICTS = ("DISTRICT_AERODROME", "DISTRICT_HARBOR", "DISTRICT_COMMERCIAL_HUB", "DISTRICT_CITY_CENTER")
_NONNEG_INT_FIELDS = ("unit_id", "city_id", "target_unit_id", "individual_id", "other_player_id", "player_id", "unit_index", "dedication_index", "artifact_index", "save_index", "target_owner", "joint_war_target")
_issue = lambda path, rule, message: [{"path": path if isinstance(path, list) else [path], "rule": rule, "message": message}]


def parse_trade_resources(value: str) -> dict[str, int]:
    if not isinstance(value, str):
        raise ValueError("Expected a resource list")
    result = {}
    for raw in value.split(",") if value else ():
        match = re.fullmatch(r"(RESOURCE_[A-Z0-9_]+)(?::([1-9][0-9]{0,9}))?", raw.strip())
        if not match or match[1] in result or int(match[2] or 1) > 2147483647:
            raise ValueError("Invalid or repeated resource")
        result[match[1]] = int(match[2] or 1)
    return result


def trade_items(gold: int, gpt: int, resources: str, favor: int, open_borders: bool, captive: int | None = None) -> list[dict]:
    items = ([{"type": "GOLD", "amount": gold, "duration": 0}] if gold > 0 else []) + ([{"type": "GOLD", "amount": gpt, "duration": 30}] if gpt > 0 else [])
    items.extend({"type": "RESOURCE", "name": name, "amount": n} for name, n in parse_trade_resources(resources).items())
    if favor > 0: items.append({"type": "FAVOR", "amount": favor})
    if open_borders: items.append({"type": "AGREEMENT", "subtype": "OPEN_BORDERS"})
    if captive is not None: items.append({"type": "CAPTIVE", "name_index": captive})
    return items


def parse_policy_assignments(value: str) -> dict[int, str]:
    if "=" not in value:
        raise ValueError("no valid assignments. Use SLOT=POLICY_ID.")
    normalized = re.sub(r"\s*=\s*", "=", value.strip())
    assignments = {}
    for pair in re.split(r"\s*,\s*|\s+", normalized):
        match = re.fullmatch(r"([0-9]+)=(POLICY_[A-Z0-9_]+|(?i:NONE))", pair)
        if match is None:
            raise ValueError(f"Malformed policy assignment: {pair!r}.")
        slot = int(match[1])
        if slot in assignments:
            raise ValueError(f"Duplicate policy slot: {slot}.")
        assignments[slot] = match[2].upper()
    return assignments


def parse_ballot_json(value: str) -> list[dict]:
    # The ballot travels as a JSON string inside a second JSON document.
    # Checking outer argument names alone misses conflicting vote directions.
    def unique(pairs):
        row = {}
        for key, item in pairs:
            if key in row:
                raise ValueError(f"Duplicate ballot field: {key}")
            row[key] = item
        return row

    return json.loads(value, object_pairs_hook=unique)


def validate_arguments(tool: str, arguments: dict) -> list[dict]:
    if tool == "restart_run" and arguments.get("abandon_current_run") is not True:
        return _issue("abandon_current_run", "const", "Explicit authorization to abandon the current run is required.")
    if tool == "queue_wc_votes":
        from civ_mcp.lua.congress import encode_vote_preferences
        try:
            encode_vote_preferences(parse_ballot_json(arguments.get("votes")))
            return []
        except (ValueError, TypeError, RecursionError) as exc:
            return _issue("votes", "ballot", str(exc))
    for name in _NONNEG_INT_FIELDS:
        if (v := arguments.get(name)) is not None and (type(v) is not int or v < 0):
            return _issue(name, "minimum", f"{name} must be a nonnegative integer.")
    if tool in {"name_rock_band", "name_unit", "get_unit_naming"}:
        if type(arguments.get("unit_id")) is not int or not 0 <= arguments["unit_id"] <= 0xFFFFFFFF:
            subject = "band's full native unit" if tool == "name_rock_band" else "unit's full native"
            return _issue("unit_id", "format", f"Use the current {subject} ID.")
    if tool in {"name_rock_band", "name_unit"}:
        field = "band_name" if tool == "name_rock_band" else "name"
        name = arguments.get(field)
        if not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name) > 48:
            label = "band name" if field == "band_name" else "name"
            return _issue(field, "format", f"Provide a nonblank printable {label} of up to 48 characters.")
    if tool == "set_research":
        category = arguments.get("category", "tech")
        if not isinstance(category, str) or category.lower() not in ("tech", "civic"):
            return _issue("category", "enum", "Research category must be tech or civic.")
    if tool == "propose_trade":
        if arguments.get("mode", "send") not in ("send", "test", "send_non_captive"):
            return _issue("mode", "enum", "Trade mode must be send or test.")
        for side in ("offer", "request"):
            field = f"{side}_captive"
            if (idx := arguments.get(field)) is not None:
                if type(idx) is not int or not 0 <= idx <= 2147483647:
                    return _issue(field, "range", f"{field} requires a captive name index (0..2147483647).")
                if arguments.get("mode") not in ("send", "test"):
                    return _issue("mode", "required", "A captive trade requires an explicit mode (test or send).")
            field = f"{side}_resources"
            raw = arguments.get(field, "")
            try:
                parse_trade_resources(raw)
            except ValueError:
                return _issue(field, "format", f"{field} requires distinct comma-separated RESOURCE_ identifiers with optional :amount (1..2147483647).")
            for kind in ("gold", "gold_per_turn", "favor"):
                field = f"{side}_{kind}"
                amount = arguments.get(field, 0)
                if type(amount) is not int or amount < 0:
                    return _issue(field, "minimum", f"{field} must be a nonnegative integer.")
        if arguments.get("joint_war_type") is not None and arguments.get("joint_war_target") is None:
            return _issue("joint_war_target", "dependentRequired", "joint_war_type requires an explicit joint_war_target.")
    if tool == "get_decision_context" and isinstance(arguments.get("city_ids"), list):
        for i, cid in enumerate(arguments["city_ids"]):
            if type(cid) is not int or cid < 0:
                return _issue(["city_ids", i], "minimum", "City IDs must be nonnegative integers.")
    if tool == "get_public_report" and "target_player" in arguments and (type(t := arguments["target_player"]) is not int or t < -1):
        return _issue("target_player", "minimum", "Use a nonnegative player ID, or -1 for the default report scope.")
    if tool == "choose_artifact" and (pid := arguments.get("player_id")) is not None and pid > 63:
        return _issue("player_id", "maximum", "Use a current native player ID from 0 to 63.")
    if tool == "set_city_production":
        kind, item = arguments.get("item_type"), arguments.get("item_name")
        if not isinstance(kind, str) or kind.upper() not in ("UNIT", "BUILDING", "DISTRICT", "PROJECT"):
            return _issue("item_type", "enum", "Use UNIT, BUILDING, DISTRICT or PROJECT.")
        if not isinstance(item, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", item):
            return _issue("item_name", "pattern", "Use the full native production item name.")
        x, y = arguments.get("target_x"), arguments.get("target_y")
        if (x is None) != (y is None):
            return _issue("target_x" if x is None else "target_y", "dependentRequired", "Provide both placement coordinates.")
        if x is not None and kind.upper() in ("UNIT", "PROJECT"):
            return _issue("target_x", "unexpected", "Units and projects do not accept placement coordinates.")
        for field, coordinate in (("target_x", x), ("target_y", y)):
            if coordinate is not None and (type(coordinate) is not int or coordinate < 0):
                return _issue(field, "minimum", "Placement coordinates must be nonnegative integers.")
    if tool == "get_city_production":
        it, name = arguments.get("item_type"), arguments.get("item_name")
        if (it is None) != (name is None):
            return _issue("item_type" if it is None else "item_name", "dependentRequired", "Provide both item_type and item_name to inspect a production item.")
        if it is not None and it not in ("UNIT", "BUILDING", "DISTRICT", "PROJECT"):
            return _issue("item_type", "enum", "Use UNIT, BUILDING, DISTRICT or PROJECT.")
        if name is not None and (not isinstance(name, str) or not re.fullmatch(it + r"_[A-Z0-9_]+", name)):
            return _issue("item_name", "pattern", "Use the full native production item name.")
        return []
    if tool == "spy_action":
        act = arguments.get("action")
        if isinstance(act, str) and act.partition(":")[0].lower() == "escape" and (route := act.partition(":")[2].strip().upper()) not in SPY_ESCAPE_DISTRICTS:
            return _issue("action", "enum", f"Unknown spy escape route {route!r}; choose {', '.join(SPY_ESCAPE_DISTRICTS)}")
        return []
    if tool == "respond_to_trade":
        fp = arguments.get("expected_fingerprint")
        if (arguments.get("accept") is True or fp is not None) and (not isinstance(fp, str) or not re.fullmatch(r"[0-9a-f]{64}", fp)):
            return _issue("expected_fingerprint", "fingerprint", "No response was submitted. Run trade pending and pass its reviewed fingerprint to trade respond using --fingerprint.")
        return []
    if tool == "get_air_targets" and arguments.get("action") not in (*AIR_ACTIONS, "rebase"):
        return _issue("action", "enum", f"Expected one of {', '.join((*AIR_ACTIONS, 'rebase'))}.")
    if tool == "silo_strike" or (tool == "unit_action" and str(arguments.get("action")).lower() in WMD_TYPES):
        if tool == "silo_strike" and str(arguments.get("action")) not in WMD_TYPES:
            return _issue("action", "enum", "Select nuclear_strike or thermonuclear_strike.")
        if arguments.get("improvement") is not None:
            return _issue("improvement", "unexpected", "A WMD strike does not accept an improvement.")
        for field in (("source_x", "source_y") if tool == "silo_strike" else ()) + ("target_x", "target_y"):
            v = arguments.get(field)
            if type(v) is not int or not 0 <= v <= 2147483647:
                return _issue(field, "range", f"{field} requires a nonnegative integer coordinate.")
        return []
    actions = UNIT_ACTIONS if tool == "unit_action" else CITY_ACTIONS if tool == "city_action" else None
    if actions is None:
        return []
    raw = arguments.get("action")
    action = raw.lower() if tool == "unit_action" and isinstance(raw, str) else raw
    if not isinstance(action, str) or action not in actions:
        label, suffix = ("action", "Valid") if tool == "unit_action" else ("city action", "Available")
        return _issue("action", "enum", f"Unknown {label} '{raw}'. {suffix}: {', '.join(actions)}")
    if tool == "unit_action" and action in ("concert", "evangelize_belief"):
        for field in ("target_x", "target_y", "improvement"):
            if arguments.get(field) is not None:
                return _issue(field, "unexpected", f"{action} operates on the current tile and accepts only a unit ID.")
    if action == "convert_barbarians":
        for field in ("target_x", "target_y", "improvement"):
            if arguments.get(field) is not None:
                return _issue(field, "forbidden", "convert_barbarians affects all adjacent barbarians. Supply only the Apostle ID.")
    if action == "religious_heal":
        for field in ("target_x", "target_y", "improvement"):
            if arguments.get(field) is not None:
                return _issue(field, "unexpected", "Guru healing uses the current tile and adjacent units. Supply only the Guru ID.")
    if action == "designate_park":
        for field in ("target_x", "target_y", "improvement"):
            if arguments.get(field) is not None:
                return _issue(field, "unexpected", "designate_park uses the unit's current tile. Move to a candidate first.")
    if tool == "unit_action" and action in SCENARIO_COMMANDS:
        for name in ("target_x", "target_y", "improvement"):
            if (v := arguments.get(name)) is not None:
                if name == "improvement" or not SCENARIO_COMMANDS[action].targeted:
                    return _issue(name, "unexpected", f"{action} does not accept {name}.")
                if type(v) is not int or v < 0:
                    return _issue(name, "minimum", "Scenario targets require nonnegative coordinates.")
    spec = actions[action]
    if missing := [f for f in spec.required if arguments.get(f) is None or (f == "improvement" and not arguments.get(f))]:
        return [{"path": [f], "rule": "required", "message": spec.message or f"{action} requires {' and '.join(spec.required)}"} for f in missing]
    if action in AIR_ACTIONS:
        for key in spec.required:
            if type(arguments[key]) is not int or not 0 <= arguments[key] <= 2147483647:
                return _issue(key, "range", f"{key} must be a nonnegative integer coordinate.")
    if action in MODE_ACTIONS:
        if arguments.get("improvement") is not None:
            return _issue("improvement", "conflict", f"{action} does not accept an improvement.")
        for key in ("target_x", "target_y"):
            value = arguments.get(key)
            if value is not None and spec == _NONE:
                return _issue(key, "conflict", f"{action} takes no target coordinates.")
            if value is not None and (type(value) is not int or not 0 <= value <= 2147483647):
                return _issue(key, "range", f"{key} must be a nonnegative integer coordinate.")
    if spec.optional_coordinates and ((arguments.get("target_x") is None) != (arguments.get("target_y") is None)):
        return _issue("target_x" if arguments.get("target_x") is None else "target_y", "dependentRequired", "Target coordinates must include both target_x and target_y")
    return []


@cache
def _argument_validator():
    # JSON Schema considers 1.0 an integer. Runtime requires an integer token
    # (including inside arrays), so preview must reject floats as well.
    from jsonschema import Draft202012Validator, validators
    types = Draft202012Validator.TYPE_CHECKER.redefine("integer", lambda _, x: type(x) is int)
    def pattern(validator, regex, value, schema):
        # The registered patterns are anchored. Python's $ also matches
        # before a trailing newline, which the Runtime rejects.
        if regex.startswith("^") and regex.endswith("$") and isinstance(value, str) and value.endswith("\n"):
            from jsonschema.exceptions import ValidationError
            yield ValidationError(f"Unexpected trailing newline for {regex!r}")
        else:
            yield from Draft202012Validator.VALIDATORS["pattern"](validator, regex, value, schema)
    return validators.extend(Draft202012Validator, {"pattern": pattern}, type_checker=types)


def wire_issues(tool: str, arguments: dict, schema: dict) -> list[dict]:
    from referencing import Registry
    errors = _argument_validator()(schema, registry=Registry()).iter_errors(arguments)
    return [{"path": list(e.absolute_path), "rule": e.validator, "message": e.message} for e in errors] or validate_arguments(tool, arguments)


def checked_batch(value: str, schemas: dict[str, dict]) -> list[dict]:
    """Validate every static field before even the first child can run."""
    commands = loads_strict(value)
    if not isinstance(commands, list) or not 1 <= len(commands) <= 20:
        raise ValueError("Expected 1..20 explicit tool calls")
    for index, command in enumerate(commands, 1):
        if not isinstance(command, dict) or command.keys() - {"tool", "arguments"}:
            raise ValueError(f"Invalid command fields at step {index}")
        name, args = command.get("tool"), command.get("arguments", {})
        if not isinstance(name, str) or name not in BATCH_TOOLS or name not in schemas or not isinstance(args, dict):
            raise ValueError(f"Unavailable tool or invalid arguments at step {index}")
        if issues := wire_issues(name, args, schemas[name]):
            raise ValueError(f"Invalid arguments at step {index} ({name}): {issues[0]['message']}")
    return commands
