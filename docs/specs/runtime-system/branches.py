"""Compare registered callbacks with the reviewed domain bindings, offline."""

import ast
import asyncio
import csv
import importlib.util
import inspect
import io
import json
from contextlib import ExitStack
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from check import AIR, COORDS, MODE_HERE, MODE_XY, SCENARIO_HERE, SCENARIO_XY, SPECIAL, STRIKES, catalog

from civ_mcp import knowledge, server
from civ_mcp.game_state import (
    CongressProgress,
    DiplomacyProgress,
    GameState,
    TurnProgress,
)
from civ_mcp.runtime_journal import RuntimeJournal
from civ_mcp.snapshot import read_snapshot

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
UNITS = dict(
    zip(
        "activate alert attack automate build_route cancel_move condemn_heretic delete excavate fortify found_city heal improve launch_inquisition move pillage rebase religious_attack remove_feature remove_heresy remove_improvement repair sacrifice_charges skip sleep spread_religion teleport trade_route wake".split(),
        "activate_great_person alert_unit attack_unit automate_explore build_route cancel_unit_move condemn_heretic delete_unit excavate_unit fortify_unit found_city heal_unit improve_tile launch_inquisition move_unit pillage_unit rebase_unit religious_attack remove_feature remove_heresy remove_improvement repair_improvement sacrifice_builder_charges skip_unit sleep_unit spread_religion teleport_to_city make_trade_route wake_unit".split(),
        strict=True,
    )
)
MODE = MODE_HERE | MODE_XY | {"recruit_followers"}
SCENARIO = SCENARIO_HERE | SCENARIO_XY
SIMPLE_IDS = {
    "concert", "pillage_route", "evangelize_belief", "convert_barbarians", "religious_heal", "designate_park",
    "repair_route", "clear_contamination", "harvest_resource", "plant_forest", "wonder_production",
    "district_production", "building_production", "sacrifice_to_gdr", "crippled_gdr_melee", "air_pillage",
    "priority_target", "cancel_explore",
}
UNITS.update({**{name: name for name in SIMPLE_IDS}, "immortal_melee": "immortal_melee",
              "coastal_raid": "coastal_raid_unit", **dict.fromkeys(AIR, "air_action"),
              **dict.fromkeys(STRIKES, "wmd_strike"), **dict.fromkeys(MODE, "mode_action"),
              **dict.fromkeys(SCENARIO, "scenario_unit_action")})
ALIASES = {
    "get_game_snapshot": "snapshot.read_snapshot",
    "get_game_overview": "get_game_overview",
    "search_knowledge": "knowledge.search",
    "get_knowledge": "knowledge.get",
    "search_research": "knowledge.research",
    "get_cities": "observe_cities",
    "get_notifications": "observe_notifications",
    "get_city_production": "list_city_production",
    "get_global_settle_advisor": "get_global_settle_scan",
    "get_great_people": "get_great_people_report",
    "get_pending_diplomacy": "get_diplomacy_sessions",
    "get_pending_trades": "get_pending_deals",
    "get_religion_beliefs": "get_religion_founding_status",
    "get_religion_spread": "get_religion_status",
    "get_pantheon_beliefs": "get_pantheon_status",
    "get_trade_options": "get_deal_options",
    "set_unit_formation": "change_unit_formation",
    "respond_to_diplomacy": "diplomacy_respond",
    "respond_to_trade": "respond_to_deal",
    "run_lua": "execute_lua",
    "load_save_from_menu": "load_game_save",
    "ack_runtime_result": "journal.acknowledge",
    "get_runtime_status": "journal.status_snapshot",
    "probe_runtime_action": "journal.native_action",
    "hotseat_actions": "batch.call_tool",
    "begin_hotseat_turn": "seat.begin",
    "end_hotseat_turn": "seat.end",
}


def target_for(name, variant):
    if name == "unit_action":
        return UNITS[variant]
    if name == "city_action":
        return "city_attack" if variant == "attack" else "resolve_city_capture"
    if name == "spy_action":
        return "spy_" + variant
    if name == "set_research" and variant == "civic":
        return "set_civic"
    if name == "propose_trade" and variant == "test":
        return "test_trade"
    return ALIASES.get(name, name)


def hotseat_module():
    spec = importlib.util.spec_from_file_location("offline_seat", ROOT / "scripts/hotseat_agent.py")
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    return agent


class Captured(BaseException):
    """Immediately stop at the domain boundary, before any side effect."""


def location(fn):
    name = Path(inspect.getsourcefile(fn)).resolve().relative_to(ROOT).as_posix()
    return name + ":" + str(inspect.getsourcelines(fn)[1])


def implementation(target, agent):
    if target.startswith("knowledge."):
        return getattr(knowledge, target.split(".")[1])
    if target.startswith("journal."):
        return getattr(RuntimeJournal, target.split(".")[1])
    if target.startswith("seat."):
        return getattr(agent, target.split(".")[1] + "_hotseat_turn")
    if target == "batch.call_tool":
        return agent.hotseat_actions
    if target == "snapshot.read_snapshot":
        return read_snapshot
    return getattr(GameState, target)


def capture(target, *args, **kw):
    if target.startswith("journal."):
        values = dict(zip(["id"], args))
    elif target in {"batch.call_tool", "seat.begin", "seat.end"}:
        values = dict(args[0])
    elif target == "snapshot.read_snapshot":
        values = {}
    else:
        fn = implementation(target, None)
        if not target.startswith("knowledge."):
            args = (None, *args)
        bound = inspect.signature(fn).bind(*args, **kw)
        bound.apply_defaults()
        values = dict(bound.arguments)
        for k in ["self", "on_confirmation"]:
            values.pop(k, None)
        for k in ["options", "region"]:
            if k in values:
                values.update(values.pop(k))
    raise Captured(target, values)


class Receiver:
    pending_action_tool = pending_action_entity = pending_action_kind = None
    pending_action_summary = last_action_confirmation = None
    conn = NS(is_connected=True)

    async def get_game_identity(self):
        return ("rome", 123)

    def __getattr__(self, name):
        if name.endswith("_pending") or name.startswith("pending_"):
            return False
        if not callable(getattr(GameState, name, None)):
            raise AttributeError(name)
        return lambda *a, **kw: capture(name, *a, **kw)


class Journal:
    epoch = 2

    def __init__(self, name):
        self.name = name

    def claim(self):
        return self.epoch

    def status_snapshot(self):
        capture("journal.status_snapshot")

    def requests(self):
        return [{"journal_id": 73, "controller_epoch": 1, "tool": "purchase_tile"}]

    def delivery(self):
        return None

    def acknowledge(self, key):
        capture("journal.acknowledge", key)

    def native_action(self, key):
        capture("journal.native_action", key)


async def trace(name, args, tool, agent):
    ctx = NS(request_context=NS(lifespan_context=NS(game=Receiver(), journal=Journal(name), lock=asyncio.Lock())))

    async def intercept(ctx, route, params, fn, **opts):
        assert not opts.get("validation_error"), (name, args, opts)
        journal = Variable("journal_id", "journal") if tool == "symbolic" else 77
        return await (fn(journal) if opts.get("pass_journal_id") else fn())

    async def guarded(ctx, route, params, action):
        capture({"begin_hotseat_turn": "seat.begin", "end_hotseat_turn": "seat.end"}[route], params)

    async def child(route, arguments, context):
        capture("batch.call_tool", {"tool": route, "arguments": arguments})

    with ExitStack() as stack:
        stack.enter_context(patch.object(server, "_logged", intercept))
        stack.enter_context(patch.object(server, "read_snapshot", lambda game: capture("snapshot.read_snapshot")))
        for key in ("search_knowledge", "get_knowledge", "search_research"):
            opts = server._SPEC_OPTS[key]
            actual = opts["target"]
            stack.enter_context(
                patch.dict(opts, target=lambda *a, t=actual, **kw: capture("knowledge." + t.__name__, *a, **kw))
            )
        try:
            if tool == "symbolic":
                stack.enter_context(patch.object(server, "_validation_msg", return_value=None))
                stack.enter_context(
                    patch.object(server, "parse_ballot_json", lambda v: Variable(v.name, "parsed"))
                )
                await getattr(server, name)(ctx, **args)
            elif tool:
                await tool.run(args, context=ctx)
            else:
                stack.enter_context(patch.object(agent, "guarded_logged", guarded))
                stack.enter_context(patch.object(server.mcp._tool_manager, "call_tool", child))
                await getattr(agent, name)(ctx=ctx, **args)
        except Captured as ex:
            return ex.args
    raise AssertionError((name, args, "callback not reached"))


# Independent bindings in terms of the public schema. An external ID, token,
# target, amount or request side must reach its own parameter.
def expected_args(name, variant, args, tool):
    if not tool:
        if name == "hotseat_actions":
            return json.loads(args["actions_json"])[0]
        return {}
    if name in SPECIAL:
        return {"id": next(iter(args.values()))} if args else {}
    supplied = inspect.signature(getattr(server, name)).bind(None, **args)
    supplied.apply_defaults()
    fields = dict(supplied.arguments)
    fields.pop("ctx")
    if name == "unit_action":
        if variant in SCENARIO:
            return dict(unit_id=fields["unit_id"], action=variant, x=fields["target_x"], y=fields["target_y"])
        if variant in MODE or variant in AIR or variant in STRIKES:
            return dict(unit_id=fields["unit_id"], action=variant,
                        target_x=fields["target_x"], target_y=fields["target_y"])
        by_id = SIMPLE_IDS | {"rebase", "religious_attack", "pillage", "excavate", "sacrifice_charges", "coastal_raid"}
        out = {"unit_id" if variant in by_id else "unit_index": fields["unit_id"]}
        if variant in COORDS or variant in {"spread_religion", "improve"}:
            out.update(target_x=fields["target_x"], target_y=fields["target_y"])
        if variant == "improve":
            out.update(improvement_name=fields["improvement"])
        return out
    if name == "city_action":
        if variant == "attack":
            fields.pop("action")
        else:
            fields.pop("target_x")
            fields.pop("target_y")
    elif name in {"get_pathing_estimate", "get_settle_advisor", "get_trade_destinations"}:
        fields["unit_index"] = fields.pop("unit_id")
    elif name == "send_envoy":
        fields["city_state_player_id"] = fields.pop("player_id")
    elif name == "set_research":
        return {"tech_name" if variant == "tech" else "civic_name": fields["tech_or_civic"]}
    elif name == "spy_action":
        if variant == "escape":
            return {"unit_id": args["unit_id"], "district_type": args["action"].split(":")[1].strip().upper()}
        fields["unit_index"] = fields.pop("unit_id")
        action = fields.pop("action")
        if variant == "mission":
            fields["mission_type"] = action.upper()
    elif name == "get_game_overview":
        return {"require_snapshot": False}
    elif name == "get_cities":
        return {"require_count": True}
    elif name == "get_decision_context":
        for k in ["include", "city_ids"]:
            fields[k] = fields[k] or ()
    elif name == "get_global_settle_advisor":
        return {k: v for k, v in fields.items() if k in ("center_x", "center_y", "radius") and v is not None}
    elif name == "get_map_area":
        fields["radius"] = min(4, max(1, fields["radius"]))
    elif name == "get_public_report":
        fields.pop("view")
        fields.pop("include_rules")
    elif name == "get_city_production":
        fields.pop("view")
    elif name == "form_alliance":
        fields["alliance_type"] = (
            Variable("alliance_type", "upper")
            if isinstance(args["alliance_type"], Variable)
            else fields["alliance_type"].upper()
        )
    elif name == "purchase_tile":
        fields["journal_id"] = Variable("journal_id", "journal") if isinstance(args["city_id"], Variable) else 77
    elif name == "load_save_from_menu":
        fields.update(source_run_id=None, expected_sha256=None)
    elif name == "queue_wc_votes":
        fields["votes"] = (
            Variable("votes", "parsed") if isinstance(args["votes"], Variable) else json.loads(args["votes"])
        )
    elif name == "set_policies":
        fields["assignments"] = {0: "POLICY_TEST"}
    elif name == "propose_trade":
        return {
            "other_player_id": args["other_player_id"],
            "offer_items": [{"type": "GOLD", "amount": args["offer_gold"], "duration": 0}],
            "request_items": [{"type": "GOLD", "amount": args["request_gold_per_turn"], "duration": 30}],
        }
    return fields


def normalize(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def scenarios(name, variant, tool, arguments):
    if not tool:
        yield {"actions_json": '[{"tool":"get_units","arguments":{}}]'} if name == "hotseat_actions" else {}
        return
    for seed in arguments(name, variant, tool.parameters):
        for offset in (0, 1):
            args = seed.copy()
            for k, v in {
                "source_x": 3,
                "source_y": 7,
                "target_x": 11,
                "target_y": 19,
                "unit_id": 131081,
                "city_id": 65539,
                "other_player_id": 13,
                "player_id": 7,
                "x": 23,
                "y": 34,
                "center_x": 10,
                "center_y": 8,
                "journal_id": 73,
                "receipt_id": 79,
            }.items():
                if k in args:
                    args[k] = v + (offset if k != "journal_id" else 0)
            for k, v in list(args.items()):
                if v == "TEST":
                    args[k] = k.upper() + "_TEST_" + str(offset)
            if name == "propose_trade":
                args.update(offer_gold=17 + offset, request_gold_per_turn=3 + offset)
            if name == "form_alliance":
                args["alliance_type"] = "military"
            if name == "get_combat_preview" and offset:
                args["immortal_melee"] = True
            if name == "get_map_area":
                args["radius"] = 9 if offset else 0
            if name == "get_global_settle_advisor" and offset:
                args.update(center_x=11, center_y=19, radius=5)
            if name == "get_public_report":
                args["section"] = "map-search" if args.get("view") == "brief" else "encountered"
            if name == "unit_action" and offset:
                args["action"] = variant.upper()
                if variant in ("spread_religion", "improve", "recruit_followers"):
                    args.pop("target_x")
                    args.pop("target_y")
            if name == "get_city_production" and offset:
                args.update(item_type="BUILDING", item_name="BUILDING_MONUMENT")
            if name == "purchase_item" and offset:
                args["yield_type"] = "YIELD_FAITH"
            if name == "respond_to_trade" and offset and variant == "reject":
                args.pop("expected_fingerprint")
            yield args


async def collect(arguments):
    tools = catalog()
    agent = hotseat_module()
    entries = list(csv.DictReader((HERE / "contracts.tsv").read_text().splitlines(), delimiter="\t"))
    for row in entries:
        name, _, variant = row["entry"].partition("/")
        tool = tools.get(name)
        target = target_for(name, variant)
        cases = []
        for args in scenarios(name, variant, tool, arguments):
            actual, values = await trace(name, args, tool, agent)
            expected = expected_args(name, variant, args, tool)
            if (actual, normalize(values)) != (target, normalize(expected)):
                raise AssertionError((row["entry"], args, actual, values, target, expected))
            cases.append((args, actual, values, target, expected))
        yield row["entry"], target, cases, implementation(target, agent)


def dependencies(fn):
    # Static references only. Do not execute any owner or engine code.
    todo = [fn]
    seen = set()
    names = set()
    while todo:
        f = inspect.unwrap(todo.pop())
        if f in seen or not inspect.isfunction(f):
            continue
        seen.add(f)
        module = f.__module__
        if module.startswith("civ_mcp.lua.") or module in {
            "civ_mcp.knowledge",
            "civ_mcp.runtime_journal",
            "civ_mcp.game_lifecycle",
            "civ_mcp.game_launcher",
            "civ_mcp.end_turn",
            "civ_mcp.congress",
            "civ_mcp.diplomacy",
            "civ_mcp.snapshot",
            "offline_seat",
        }:
            names.add(module.removeprefix("civ_mcp.") + "." + f.__qualname__)
            continue
        if not module.startswith("civ_mcp."):
            continue
        source = inspect.getsource(f)
        tree = ast.parse(("if True:\n" if source[0].isspace() else "") + source)
        local_lua = {item.asname or item.name: item.name for stmt in ast.walk(tree)
                     if isinstance(stmt, ast.ImportFrom) and stmt.module == "civ_mcp.lua" for item in stmt.names}
        nodes = ast.walk(tree)
        for n in nodes:
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                name = n.value.id
                if name in local_lua:
                    names.add(f"lua.{local_lua[name]}.{n.attr}")
                    continue
                ref = GameState if name == "self" and module == "civ_mcp.game_state" else f.__globals__.get(name)
                if name == "self" and n.attr in {
                    "_query",
                    "_action_gate",
                    "_execute_action",
                    "_submit_witness",
                    "_action_advice",
                    "_maybe_confirm_before_read",
                    "_gameplay_rows",
                    "_run_witness_action",
                    "_guarded_report",
                }:
                    continue
                obj = getattr(ref, n.attr, None) if inspect.ismodule(ref) or ref is GameState else None
            elif (
                isinstance(n, ast.Attribute)
                and isinstance(n.value, ast.Attribute)
                and isinstance(n.value.value, ast.Name)
                and n.value.value.id == "self"
            ):
                cls = {
                    "_turn_progress": TurnProgress,
                    "_diplomacy_progress": DiplomacyProgress,
                    "_congress_progress": CongressProgress,
                }.get(n.value.attr)
                obj = getattr(cls, n.attr, None)
            elif isinstance(n, ast.Name):
                obj = f.__globals__.get(n.id)
            else:
                continue
            if inspect.isfunction(obj):
                todo.append(obj)
            elif inspect.isclass(obj) and obj.__module__.startswith("civ_mcp.lua."):
                names.add(obj.__module__.removeprefix("civ_mcp.") + "." + obj.__qualname__)
    return sorted(names)


async def binding_inputs(arguments, matrix):
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    parsed = csv.DictReader(matrix.splitlines())
    writer.writerow(
        [*parsed.fieldnames, "domain_target", "source", "static_references", "callback_samples", "projection"]
    )
    actual_rows = []
    expected_rows = []
    observed = []
    async for key, target, cases, fn in collect(arguments):
        row = next(parsed)
        assert key == row["entry"]
        refs = dependencies(fn)
        assert refs, key
        facts = ["callBinding", "composedCalls"]
        name, _, variant = key.partition("/")
        extra = []
        if name in server._SPEC_OPTS:
            facts.append("symbolicForward")
        if name == "city_action" and variant != "attack":
            extra = ["oneExact", "directiveExact", "cityExact", "noRazeRebellion"]
        elif name == "unit_action" and variant in {
            "heal",
            "automate",
            "alert",
            "sleep",
            "wake",
            "improve",
            "remove_feature",
            "remove_improvement",
            "build_route",
            "repair",
            "fortify",
            "skip",
            "cancel_move",
        }:
            extra = ["unitExact", "otherGeneration"]
        elif name == "unit_action" and variant in {
            "activate",
            "launch_inquisition",
            "condemn_heretic",
            "spread_religion",
        }:
            extra = ["oneExact", "effectExact"]
        elif name in {"purchase_tile", "purchase_item"}:
            extra = ["oneExact", "debitAgreement", "paidWriteExact"]
        elif name in {"choose_pantheon", "found_religion"}:
            extra = ["oneExact", "religionExact"]
        elif name == "hotseat_actions":
            extra = ["continueExact", "stops", "unresolvedStops"]
        row["applicable_model_checks"] = " ".join([row["applicable_model_checks"], *extra])
        if any(ref.startswith("lua.") for ref in refs):
            facts.append("static Lua reference")
        for args, actual, values, spec, expected in cases:
            observed.append((key, args, actual, values))
        writer.writerow([*row.values(), target, location(fn), " ".join(refs), len(cases), " ".join(facts)])
        # Keep both sides separate. Only the expected side uses the reviewed
        # renaming and transformation rules, never the callback arguments.
        for rows, columns in [(actual_rows, (1, 2)), (expected_rows, (3, 4))]:
            c, d = columns
            facts = [(case[c], case[d]) for case in cases]
            rows.append("  (" + json.dumps(key) + ", " + json.dumps(normalize(facts)) + ")")
    assert next(parsed, None) is None
    print(len(actual_rows), "branch bindings,", len(observed), "callback samples")
    data = "import Project\nnamespace Runtime.Business\n"
    for name, records in [("bound", actual_rows), ("required", expected_rows)]:
        data += "def " + name + " : List (String × String) := [\n" + ",\n".join(records) + "]\n"
    data += await generic_forwarders()
    return output.getvalue(), data + "end Runtime.Business\n", normalize(observed) + "\n"


# Execute the shared forwarder with symbolic arguments after validation.
# The only value-dependent branches in this reviewed forwarder are None,
# drop_false, and or_empty. Re-audit them if the forwarder changes.
@dataclass(frozen=True, eq=False)
class Variable:
    name: str
    operation: str = "input"

    def __bool__(self):
        if self.name not in {"include", "city_ids", "include_ineligible", "immortal_melee"}:
            raise ValueError("Unmodelled truth test on " + self.name)
        return True

    def __eq__(self, other):
        raise ValueError("Unmodelled value comparison on " + self.name)

    def upper(self):
        assert self.operation == "input"
        return Variable(self.name, "upper")


def lean_binding(name, target, params):
    fields = []
    for dest, value in sorted(params.items()):
        if isinstance(value, Variable):
            term = "." + value.operation + " " + json.dumps(value.name)
        elif value is None or value is False or type(value) is tuple and not value:
            term = ".literal " + json.dumps(normalize(value))
        else:
            raise ValueError((name, dest, value))
        fields.append("(" + json.dumps(dest) + ", " + term + ")")
    return "  (" + json.dumps(name) + ", " + json.dumps(target) + ", [" + ", ".join(fields) + "])"


async def generic_forwarders():
    import hashlib

    reviewed = "31e3265d04bf75e53218672d779658e274bff9e65b64d3740b45818bf294e404"
    if hashlib.sha256(inspect.getsource(server._spec_dispatch).encode()).hexdigest() != reviewed:
        raise ValueError("Review control flow and symbolic input partitions in _spec_dispatch")
    observed = []
    spec = []
    for name, opts in sorted(server._SPEC_OPTS.items()):
        fields = list(inspect.signature(getattr(server, name)).parameters)[1:]
        present = {k: [Variable(k)] for k in fields}
        for k in fields if opts.get("drop_none_call") else opts.get("drop_none", ()):
            present[k].append(None)
        for k in opts.get("drop_false", ()):
            assert (name, k) in {("get_governors", "include_ineligible"), ("get_combat_preview", "immortal_melee")}
            present[k].append(False)
        for k in opts.get("or_empty", ()):
            assert k in {"include", "city_ids"}
            present[k].extend([None, []])
        for vs in product(*present.values()):
            args = dict(zip(fields, vs, strict=True))
            target, values = await trace(name, args, "symbolic", None)
            wanted = expected_args(name, "", args, True)
            observed.append(lean_binding(name, target, values))
            spec.append(lean_binding(name, target_for(name, ""), wanted))
    print(len(server._SPEC_OPTS), "shared forwarders,", len(observed), "symbolic partitions")
    code = """
inductive Expr where
  | input (name : String)
  | upper (name : String)
  | parsed (name : String)
  | literal (value : String)
  | journal (name : String)

abbrev Forward := String × String × List (String × Expr)
"""
    for label, rows in [("forwarded", observed), ("intended", spec)]:
        code += "def " + label + " : List Forward := [\n" + ",\n".join(rows) + "]\n"
    return code
