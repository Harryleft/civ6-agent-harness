"""Extract the tool-facing Gate (direct=False) and explicit confirmation path."""

import ast
import inspect
import textwrap

from check import POLICY

from civ_mcp import server
from civ_mcp.gate import Gate


def body(fn):
    (node,) = ast.parse(textwrap.dedent(inspect.getsource(fn))).body
    return node.body


def test(node, env):
    if isinstance(node, ast.BoolOp):
        op = {ast.And: " && ", ast.Or: " || "}[type(node.op)]
        return "(" + op.join(test(sub, env) for sub in node.values) + ")"
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return "(!" + test(node.operand, env) + ")"
    return env[ast.unparse(node)]


def guard(node, action):
    assert isinstance(node, ast.If) and not node.orelse
    (result,) = node.body
    assert ast.unparse(result) == action
    return node.test


def action():
    init, arg, sub, explicit, absent, unit, own, ids, dep, wait, tail = body(
        Gate._check_action
    )
    assert [ast.unparse(n) for n in (init, arg, sub, unit, ids, tail)] == [
        "game, entity, entry = (self.game, self.game.pending_action_entity, self.game.pending_action_confirmation_entry)",
        "action = params.get('action')",
        "subcommand = action.lower() if isinstance(action, str) else action",
        "unit = entity[0] == 'unit'",
        "unit_id, kind = (params.get('unit_id'), game.pending_action_kind)",
        "return None",
    ]
    assert (
        isinstance(wait, ast.If)
        and not wait.orelse
        and ast.unparse(wait.test) == "dependent"
    )
    call, check = wait.body
    assert ast.unparse(call) == "confirmation = await game.confirm_pending_action()"
    assert (
        isinstance(dep, ast.Assign)
        and len(dep.targets) == 1
        and ast.unparse(dep.targets[0]) == "dependent"
    )
    atoms = {
        "isinstance(entry, tuple)": "s.hasEntry",
        "capability.allows_pending('action')": "p.action",
        "entry != (name, subcommand)": "(!s.sameEntry)",
        "isinstance(entity, tuple)": "s.hasEntity",
        "name in (game.pending_action_tool, 'set_city_production')": "s.originalOrProduction",
        "name == 'unit_action'": "s.unitCommand",
        "unit": "s.unit",
        "game.pending_action_blocks_mutations is True": "s.exclusive",
        "kind == 'contribution'": "s.contribution",
        "isinstance(unit_id, int)": "s.hasUnitId",
        "entity[1] == unit_id % 65536": "s.sameSlot",
        "kind in ('pillage', 'contribution')": "(s.pillage || s.contribution)",
        "entity[0] == 'city'": "s.city",
        "entity[1] == params.get('city_id')": "s.sameCity",
        "name == 'run_lua'": "s.extension",
        "name == 'skip_remaining_units'": "s.skipUnits",
        "game.pending_action_entity == entity": "s.stillPending",
    }
    steps = [
        (
            guard(explicit, "return game.explicit_action_confirmation_required()"),
            "true",
        ),
        (guard(absent, "return None"), "false"),
        (guard(own, "return None"), "false"),
    ]
    unchanged = guard(check, "return self._blocked('action', False, confirmation)")
    return "".join(
        f"  if {test(expr, atoms)} then {ret} else\n" for expr, ret in steps
    ) + (f"  if {test(dep.value, atoms)} then {test(unchanged, atoms)} else false")


def extraction():
    # Only the public invocation in _logged is translated. A direct Python
    # call runs a different final branch and has no journal by itself.
    status = body(server.get_runtime_status)
    output = status[-1].body[-1].value.args[0]
    assert isinstance(output, ast.Dict)
    fields_by_name = {
        ast.literal_eval(k): v for k, v in zip(output.keys, output.values, strict=True)
    }
    assert len(fields_by_name) == len(output.keys)
    assert ast.unparse(fields_by_name["has_pending"]) == "any(pending.values())"
    assert ast.unparse(fields_by_name["pending"]) == "pending"
    assert ast.unparse(fields_by_name["crash_recovery"]) == "crash_recovery"
    (journal,) = [
        n
        for n in ast.walk(inspect_node(server._logged))
        if isinstance(n, ast.If)
        and ast.unparse(n.test)
        == "detached and tool_name in {'get_game_snapshot', 'get_decision_context'}"
    ]
    assert len(journal.body) == 1 and isinstance(journal.body[0], ast.Return)
    (dispatch,) = [
        n
        for n in ast.walk(inspect_node(server._logged))
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "dispatch"
    ]
    validate, local, audited, final = dispatch.body
    assert (
        ast.unparse(validate.test) == "validation_error is not None"
        and not validate.orelse
    )
    assert len(validate.body) == 1 and isinstance(validate.body[0], ast.Return)
    assert ast.unparse(guard(local, "return await fn()")) == "not cap.game_io"
    assert (
        ast.unparse(audited)
        == "with audited_observation():\n    blocked = await Gate(app.game).check(tool_name, params)"
    )
    assert ast.unparse(final) == "return blocked or await execute_call()"
    assert inspect.signature(Gate.check).parameters["direct"].default is False
    init, exempt, fixed, dynamic, direct, tail = body(Gate.check)
    assert ast.unparse(init) == "game, capability = (self.game, operation(name))"
    assert ast.unparse(direct.test) == "direct" and not direct.orelse
    assert (
        ast.unparse(tail)
        == "return await self._check_action(name, capability, params or {})"
    )
    skip = test(
        guard(exempt, "return None"),
        {"capability.readonly": "readOnly", "capability.game_io": "io"},
    )
    for node in fixed, dynamic:
        assert (
            isinstance(node, ast.For)
            and not node.orelse
            and ast.unparse(node.target) == "domain"
        )
    assert (
        isinstance(dynamic.iter, ast.IfExp)
        and ast.unparse(dynamic.iter.test) == "direct"
    )
    early = ast.literal_eval(fixed.iter)
    later = ast.literal_eval(dynamic.iter.orelse)
    assert sorted(early + later + ("action",)) == sorted(POLICY)
    blocked = "return self._blocked(domain, direct)"
    (check,) = fixed.body
    cont, branch = dynamic.body
    allowed = guard(cont, "continue")
    assert ast.unparse(branch.test) == "domain == 'congress'"
    (congress,) = branch.body
    (normal,) = branch.orelse
    assert not congress.orelse
    (result,) = congress.body
    assert (
        ast.unparse(
            guard(
                result,
                "return self._blocked(domain, direct, result) if game.congress_pending is True else result",
            )
        )
        == "(result := (await game.congress_gate()))"
    )

    def atoms(d):
        return {
            "capability.allows_pending(domain)": f"p.{d}",
            "getattr(game, f'{domain}_pending')": f"s.{d}",
            "game.congress_pending is True": "s.congress",
            "game.popup_pending": "s.popup",
            "game.replacement_pending": "s.replacement",
            "game.save_pending": "s.save",
        }

    steps = [test(guard(check, blocked), atoms(d)) for d in early]
    for d in later:
        flags = atoms(d)
        condition = (
            f"({test(congress.test, flags)} && s.congressRefuses)"
            if d == "congress"
            else test(guard(normal, blocked), flags)
        )
        steps.append(f"(!{test(allowed, flags)} && {condition})")
    policy = ", ".join(f"n.testBit {i}" for i in range(len(POLICY)))
    fields = "".join(f"  {name} : Bool\n" for name in POLICY)
    gates = "".join(f"  if {check} then true else\n" for check in steps)
    return f"""-- Generated from gate.py and the tool invocation in server.py.
import Business
import Turn
namespace Runtime.Admission
structure Permissions where
{fields}
def flags (n : Nat) : Permissions := ⟨{policy}⟩

structure Facts where
  handoff : Bool
  popup : Bool
  replacement : Bool
  save : Bool
  congress : Bool
  congressRefuses : Bool
  diplomacy : Bool
  turn : Bool
  hasEntry : Bool
  sameEntry : Bool
  hasEntity : Bool
  originalOrProduction : Bool
  unitCommand : Bool
  unit : Bool
  exclusive : Bool
  contribution : Bool
  hasUnitId : Bool
  sameSlot : Bool
  pillage : Bool
  city : Bool
  sameCity : Bool
  extension : Bool
  skipUnits : Bool
  stillPending : Bool

def pythonHasPending (pending : List Bool) := pending.any id

def pythonAction (p : Permissions) (s : Facts) : Bool :=
{action()}

def pythonGate (readOnly io : Bool) (p : Permissions) (s : Facts) : Bool :=
  if {skip} then false else
{gates}  pythonAction p s

end Runtime.Admission
"""


def inspect_node(fn):
    return ast.parse(textwrap.dedent(inspect.getsource(fn)))


def engine_dependencies(row):
    """External contracts needed by a future end-to-end proof, not axioms in Lean."""
    name = row["entry"].split("/")[0]
    if row["class"] in {"local", "ack", "status"}:
        return "—"
    if name == "kill_game":
        return "E8"
    if name == "run_lua":
        return "E1 E10"
    if name == "probe_runtime_action":
        return "E1 E2 E3 E4 E5 E6 E7"
    if name in {"get_game_snapshot", "get_decision_context", "get_game_overview"}:
        return "E1 E2 E3 E4 E5 E6 E7"
    if name == "hotseat_actions":
        return "E1 E2 E3 E4 E5 E6 E7 E9"
    if name in {
        "end_turn",
        "get_turn_status",
        "begin_hotseat_turn",
        "end_hotseat_turn",
    }:
        return "E1 E2 E3 E4 E5 E6 E7" + (" E9" if row["class"] == "group" else "")
    if name in {
        "launch_game",
        "load_game_save",
        "load_save",
        "load_save_from_menu",
        "reload_game_save",
        "restart_and_load",
        "restart_run",
        "return_to_main_menu",
        "save_game",
        "list_saves",
    }:
        return "E1 E2 E3 E8"
    extra = {
        "cities_and_economy": "E4 E5",
        "units_and_combat": "E4 E5",
        "government_and_research": "E5",
        "religion_and_great_people": "E4 E5",
        "map_and_settlement": "E4 E5",
        "diplomacy_and_congress": "E4 E5 E6",
        "turn_and_recovery": "E7",
        "turn_victory_and_recovery": "E5 E7",
    }
    return "E1 E2 E3 " + extra[row["domain"]]


def projection(row):
    if row["entry"] == "hotseat_actions":
        return "批处理中单步是否允许继续"
    return {
        "local": "本地查询绕过游戏门禁",
        "read": "读取门禁及快照、决策的失联阻断",
        "write": "普通写入的日志与领域门禁",
        "recovery": "恢复写入的日志与领域门禁",
        "group": "席位检查通过后进入共用门禁",
        "external": "脚本提交门禁与已分类的输出帧",
        "ack": "签收提交、成功回复及重试",
        "probe": "接管证据资格检查",
        "status": "内存未决标志汇总",
    }[row["class"]]
