"""Fail-closed extraction for the supported Python and generated Lua expressions."""

import ast
import inspect
import os
import re
import subprocess
from pathlib import Path

from civ_mcp.lua import (
    _witness,
    city_decisions,
    item_purchase,
    tile_actions,
    tile_purchase,
    unit_effects,
    unit_tasks,
    units,
)

ROOT = Path(__file__).resolve().parents[3]


def translate(node, atoms):
    if isinstance(node, ast.BoolOp):
        op = {ast.And: " && ", ast.Or: " || "}[type(node.op)]
        return "(" + op.join(translate(part, atoms) for part in node.values) + ")"
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return "(!" + translate(node.operand, atoms) + ")"
    return atoms[ast.unparse(node)]


def body(fn):
    return ast.parse(inspect.getsource(fn)).body[0].body


def expr(text):
    return ast.parse(text, mode="eval").body


def row_gate():
    forbidden, select, count, take, length, result = body(_witness.one_row)
    for branch in (forbidden, count, length):
        assert not branch.orelse and [ast.unparse(s) for s in branch.body] == ["return None"]
    assert (
        ast.unparse(forbidden.test)
        == "any((line.startswith(('ERR:', 'MAYBE:', 'Error:', *forbidden)) for line in lines))"
    )
    assert ast.unparse(select) == "rows = [line.split('|') for line in lines if line.startswith(prefix)]"
    assert ast.unparse(take) == "row = rows[0]" and ast.unparse(result) == "return row"
    assert (
        ast.unparse(length.test)
        == "length is not None and (len(row) != length if isinstance(length, int) else len(row) not in length)"
    )
    op = {"len(rows) != 1": "!=", "len(rows) == 1": "=="}[ast.unparse(count.test)]
    return f"""
-- The input lexer supplies a tag classification and the split fields.
structure Line where
  forbidden : Bool
  selected : Bool
  fields : List String

def readOne (lines : List Line) (lengthOK : Nat → Bool) : Option (List String) :=
  if lines.any Line.forbidden then none else
  let rows := (lines.filter Line.selected).map Line.fields
  if rows.length {op} 1 then none else
  rows.head?.bind fun row => if lengthOK row.length then some row else none
"""


def city_guards():
    # Extract the complete protected observation block. Each engine call
    # is an opaque observation. Successful calls are classified by their
    # actual comparison with the original request, not assumed true.
    text = inspect.getsource(city_decisions.build_city_decision_query)
    raw = text.split("local ok=pcall(function()\n")[1].split("\nend)\nif ok then")[0]
    common, branches = raw.split(' if r.action=="keep" then\n')
    keep, branches = branches.split(' elseif r.action=="raze" then\n')
    raze, transfer = branches.split(" else\n")
    assert transfer.endswith("\n end")
    assert 'print("CITY_DECISION_CONFIRMED|{token}|{city_id}|{action}|"..r.source)' in text
    facts = {
        'type(r)=="table"': "record",
        "r.token=={j(token)}": "token",
        "r.id=={city_id}": "identifier",
        "r.action=={j(action)}": "action",
        "sameScope(r)": "scope",
        "r.entered==true": "entered",
        "r.returned==true": "returned",
        "r.started==true": "started",
        "UI.IsGameCoreBusy()==false": "idle",
        "not waiting or waiting:GetID()~=r.id": "resolved",
        "plot": "plotExists",
        "plot:GetIndex()==r.plot": "samePlot",
        "city": "cityExists",
        "city:GetID()==r.id": "sameCity",
        "city:GetOwner()==r.owner": "ours",
        "city:GetX()==r.x": "sameX",
        "city:GetY()==r.y": "sameY",
        "r.removed==true": "removed",
        "city==nil": "emptyPlot",
        "Players[r.owner]:GetCities():FindID(r.id)==nil": "gone",
        "r.transferredIds[city:GetID()]==true": "transferEvent",
        "city:GetOwner()==r.expectedOwner": "recipient",
        "city:GetOriginalOwner()==r.founder": "founder",
    }
    reads = [
        "local waiting=pendingCity(r.owner,r.source)",
        "local plot=Map.GetPlot(r.x,r.y)",
        "local city=CityManager.GetCityAt(r.x,r.y)",
    ]

    def checks(block):
        out = []
        for line in block.strip().splitlines():
            line = line.strip()
            if line.startswith("local "):
                assert line == reads.pop(0)
                continue
            assert line.startswith("assert(") and line.endswith(")")
            condition = line[7:-1].removesuffix(',"ORIGINAL_CITY_STILL_PENDING"')
            out.extend("v." + facts[a] for a in condition.split(" and "))
        return " && ".join(out)

    common = checks(common)
    assert not reads
    pre = inspect.getsource(city_decisions.build_city_decision)
    assert re.search(
        r"local city=checkedCity\(\)\s+assert\(CityManager.CanStartCommand\(city,r.command,r.params\)==true,.*?\n(?: --.*?\n)* return checkedCity\(\)",
        pre,
    )
    assert "assert(r.params[r.key]==r.directive and next(r.params)==r.key and next(r.params,r.key)==nil," in pre
    assert (
        pre.count("CityManager.RequestCommand(") == 1
        and "CityManager.RequestCommand(selected,r.command,{{[r.key]=r.directive}})" in pre
    )
    assert "local directive=CityDestroyDirectives.{DIRECTIVES[action]}" in pre
    assert "local r={{key=key,directive=directive,token=" in pre
    assert "expectedOwner=founder" in pre and "expectedOwner=integer(city:GetOwnerBeforeOccupation())" in pre
    assert "else expectedOwner=integer(PlayerManager.GetFreeCitiesPlayerID())" in pre
    names = {
        "keep": "keep",
        "raze": "raze",
        "reject": "reject",
        "liberate_founder": "libFounder",
        "liberate_previous": "libPrevious",
    }
    assert names.keys() == city_decisions.DIRECTIVES.keys()
    mappings = "\n".join("  | ." + k + ' => "' + city_decisions.DIRECTIVES[v] + '"' for v, k in names.items())
    select, reject, accept, last = body(city_decisions.parse_city_decision)
    assert (
        ast.unparse(select)
        == "row = one_row(lines, 'CITY_DECISION_CONFIRMED|', 5, forbidden=('CITY_DECISION_OBSERVED|',))"
    )
    assert (
        ast.unparse(reject.test)
        == "not row or row[1:4] != [token, str(city_id), action] or action not in DIRECTIVES"
    )
    assert ast.unparse(reject.body[0]) == ast.unparse(last) == "return None"
    assert (
        not reject.orelse
        and not accept.orelse
        and len(accept.body) == 1
        and isinstance(accept.body[0], ast.Return)
    )
    approval = translate(
        accept.test,
        {
            "row[4] == 'captured'": "captured",
            "row[4] == 'rebelled'": "rebelled",
            "action != 'reject'": "(a != .reject)",
            "action in {'keep', 'reject'}": "(a == .keep || a == .reject)",
        },
    )
    fields = "\n".join(f"  {name} : Bool" for name in facts.values())
    return f"""
inductive Decision where | keep | raze | reject | libFounder | libPrevious deriving DecidableEq
def directive : Decision → String
{mappings}

structure CityView where
{fields}

def luaCity (a : Decision) (v : CityView) : Bool :=
  ({common}) &&
    match a with
    | .keep => {checks(keep)}
    | .raze => {checks(raze)}
    | _ => {checks(transfer[:-5])}

def pythonCity (a : Decision) (uniqueFive matchHeader captured rebelled : Bool) : Bool :=
  uniqueFive && matchHeader && {approval}
"""


def unit_guards():
    guard, decode, accept = body(units._matches_unit_id)
    assert ast.unparse(guard.test) == "not re.fullmatch('0|[1-9][0-9]{0,9}', raw)"
    assert ast.unparse(guard.body[0]) == "return False" and ast.unparse(decode) == "actual = int(raw)"
    limit, choice = accept.value.values
    assert isinstance(accept.value.op, ast.And)
    assert ast.unparse(limit) == "actual <= 4294967295" and ast.unparse(choice.test) == "requested >= 65536"
    side = {
        "actual == requested": "(actual == requested)",
        "actual % 65536 == requested": "(actual % 65536 == requested)",
    }
    for f in [unit_tasks.parse_task_confirmation, tile_actions.parse_tile_action]:
        guards = [
            n
            for stmt in body(f)
            for n in ast.walk(stmt)
            if isinstance(n, ast.If) and "_matches_unit_id(" in ast.unparse(n.test)
        ]
        (branch,) = guards
        parts = [ast.unparse(a) for a in branch.test.values]
        assert isinstance(branch.test.op, ast.And)
        assert parts[-3:-1] == ["row[1:4] == [token, str(unit_id), kind]", "_matches_unit_id(row[4], unit_id)"]
        assert parts[-1].startswith("row[5] in ")
        assert all(
            isinstance(n.value, ast.Constant)
            and n.value.value is None
            or isinstance(n.value, ast.Call)
            and ast.unparse(n.value.func) == "confirmed_effect"
            for stmt in body(f)
            for n in ast.walk(stmt)
            if isinstance(n, ast.Return)
        )
    modes = {
        "spread": "spread",
        "condemn": "condemn",
        "inquisition": "inquisition",
        "prophet": "prophet",
        "great_person": "greatPerson",
        "great_work": "greatWork",
    }
    kinds = {
        "activate_great_person": "activate",
        "spread_religion": "spread",
        "launch_inquisition": "launch",
        "condemn_heretic": "condemn",
    }
    mapping = {}
    for stmt in body(unit_effects.parse_unit_effect_confirmation):
        for n in ast.walk(stmt):
            if isinstance(n, ast.If) and ast.unparse(n.test).startswith("row[4] =="):
                left, right = n.test.values
                assert isinstance(n.test.op, ast.And) and ast.unparse(right).startswith("kind == ")
                mapping[modes[left.comparators[0].value]] = kinds[right.comparators[0].value]
    assert set(mapping) == set(modes.values())
    arms = "\n".join("  | ." + m + " => ." + k for m, k in mapping.items())
    return f"""
def pythonUnit (canonical : Bool) (actual requested : Nat) : Bool :=
  canonical && decide (actual ≤ 4294967295) &&
    (if requested ≥ 65536 then {side[ast.unparse(choice.body)]} else {side[ast.unparse(choice.orelse)]})

inductive Mode where | spread | condemn | inquisition | prophet | greatPerson | greatWork deriving DecidableEq
inductive Action where | spread | activate | launch | condemn deriving DecidableEq
def pythonEffect : Mode → Action
{arms}
"""


def debit_guards():
    result = body(_witness.purchase_balance_matches)[-1]
    py = translate(
        result.value, {"before - price == after": "exact", "price == 0": "free", "after < before": "decreased"}
    )
    out = []
    for label, read, submit in [
        ("Item", item_purchase.build_item_purchase_query, item_purchase.build_purchase_item),
        ("Tile", tile_purchase.build_tile_purchase_query, tile_purchase.build_purchase_tile),
    ]:
        (cond,) = re.findall(r"assert\((balance==r.balance-r.cost[^\n]*)\)", inspect.getsource(read))
        cond = cond.replace("r.balance", "before").replace("r.cost", "price").replace("balance", "after")
        lua = translate(
            expr(cond), {"after == before - price": "exact", "price == 0": "free", "after < before": "decreased"}
        )
        before = inspect.getsource(submit)
        (gate,) = re.findall(r'assert\(([^\n]+),"UNOBSERVABLE_DEBIT"\)', before)
        assert before.index("UNOBSERVABLE_DEBIT") < before.index("CityManager.RequestCommand(")
        pre = translate(
            expr(gate.replace("final.", "")), {"cost == 0": "free", "balance - cost < balance": "decreased"}
        )
        out.append(
            f"def lua{label}Debit (exact free decreased : Bool) := {lua}\ndef lua{label}Permit (free decreased : Bool) := {pre}"
        )
    return f"def pythonDebit (exact free decreased : Bool) := {py}\n" + "\n".join(out) + "\n"


def batch_guard():
    (fn,) = [
        f
        for f in ast.parse((ROOT / "scripts/hotseat_agent.py").read_text()).body
        if getattr(f, "name", "") == "hotseat_actions"
    ]
    (loop,) = [n for n in fn.body if isinstance(n, ast.For)]
    name, attempt, structured, tags = loop.body
    assert ast.unparse(attempt.handlers[0].body[-1]) == "break"
    assert ast.unparse(structured.test) == "isinstance(result, CallToolResult)"
    receipt = structured.body[-3]
    assert (
        ast.unparse(receipt.test) == "receipt is not None" and ast.unparse(receipt.body[-1]) == "return response"
    )
    reject = structured.body[-1]
    assert ast.unparse(reject.body[0]) == ast.unparse(tags.body[0]) == "break"
    assert ast.unparse(structured.orelse[-1]) == "if not operation(name).readonly or _unresolved_read(result):\n    break"
    formula = translate(
        reject.test,
        {
            "result.isError": "failed",
            "outcome": "valid",
            "outcome['code'] is not None": "coded",
            "outcome['status'] not in {'ready', 'observed', 'confirmed'}": "(!good)",
            "operation(name).readonly": "readOnly",
            "outcome['kind'] != 'action'": "(!action)",
            "outcome['status'] != 'confirmed'": "(!confirmed)",
        },
    )
    return f"""
def pythonContinue (structured receipt failed valid coded good readOnly action confirmed flagged : Bool) : Bool :=
  (if structured then !receipt && !{formula} else readOnly) && !flagged
"""


def religion_guard():
    import textwrap

    from civ_mcp.game_state import GameState
    from civ_mcp.lua import religion_plan

    read, custom, args, header, suffix, kind, last = body(religion_plan.parse_religion_confirmation)
    # The receipt uses UTF-8 hex for the optional fourth field so a name
    # containing a separator cannot be confused with an extra belief.
    assert ast.unparse(custom.test) == "kind == 'found_religion' and expected is not None and (len(expected) == 4)"
    assert not custom.orelse and [ast.unparse(stmt) for stmt in custom.body] == [
        "expected = (*expected[:3], expected[3].encode('utf-8').hex())"
    ]
    assert (
        ast.unparse(read)
        == "row = one_row(lines, 'RELIGION_PLAN_CONFIRMED|', forbidden=('RELIGION_PLAN_READY|', 'RELIGION_PLAN_OBSERVED|'))"
    )
    assert all(
        not branch.orelse and [ast.unparse(line) for line in branch.body] == ["return None"]
        for branch in [args, header]
    )
    assert ast.unparse(kind.test) == "kind == 'choose_pantheon' and len(row) == 5"
    assert ast.unparse(kind.orelse[0].test) == (
        "kind == 'found_religion' and (len(row) == 7 or (len(row) == 8 and expected is not None))"
    )
    assert ast.unparse(kind.orelse[0].orelse[0]) == "return None" and isinstance(last, ast.Return)
    for entry, expected in [("choose_pantheon", "(belief_type,)"), ("found_religion", "intent")]:
        fn = ast.parse(textwrap.dedent(inspect.getsource(getattr(GameState, entry)))).body[0]
        calls = [
            n
            for n in ast.walk(fn)
            if isinstance(n, ast.Call) and ast.unparse(n.func) == "lq.parse_religion_confirmation"
        ]
        assert [ast.unparse(c) for c in calls] == [
            f"lq.parse_religion_confirmation(r, '{entry}', t, expected={expected})"
        ]
        if entry == "found_religion":
            validation, choices, intent, submit = fn.body
            assert isinstance(validation, ast.If) and not validation.orelse
            assert len(validation.body) == 1 and isinstance(validation.body[0], ast.Return)
            assert ast.unparse(choices) == "choices = (religion_type, follower_belief, founder_belief)"
            assert ast.unparse(intent) == "intent = choices if custom_name is None else (*choices, custom_name)"
            assert isinstance(submit, ast.Return)
    arguments = translate(
        args.test,
        {
            "expected is not None": "true",
            "row": "uniqueRow",
            "tuple(row[3:-1]) != expected": "(reported != requested)",
        },
    )
    status = translate(
        header.test,
        {
            "row": "uniqueRow",
            "row[1:3] != [token, kind]": "(!sameHeader)",
            "row[-1] not in {'CONFIRMED', 'UNCHANGED'}": "(!validStatus)",
        },
    )
    return f"""
def pythonReligion (requested reported : List String)
    (uniqueRow sameHeader validStatus pantheon : Bool) : Bool :=
  if {arguments} then false else
  if {status} then false else
  reported.length == (if pantheon then 1 else if requested.length = 4 then 4 else 3)
"""


def extract():
    return (
        "import Bound\nnamespace Runtime.Business\n"
        + row_gate()
        + city_guards()
        + unit_guards()
        + debit_guards()
        + batch_guard()
        + religion_guard()
        + "\nend Runtime.Business\n"
    )


def mutations(work, lean, wire):
    # Test proof sensitivity independently of the syntax checks. Recompile
    # only the generated declarations up to the theorem being challenged.
    proof = (work / "Business.lean").read_text().split("namespace Runtime.Business", 1)[1]
    for old, new, goal in [
        ("rows.length != 1", "rows.length == 1", "oneExact"),
        ('| .keep => "KEEP"', '| .keep => "RAZE"', "directiveExact"),
        ("v.removed && v.emptyPlot && v.gone", "v.removed && v.emptyPlot", "cityExact"),
        ("then (actual == requested)", "then (actual % 65536 == requested % 65536)", "unitExact"),
        ("| .spread => .spread", "| .spread => .activate", "effectExact"),
        (
            "luaItemDebit (exact free decreased : Bool) := (exact && (free || decreased))",
            "luaItemDebit (exact free decreased : Bool) := exact",
            "debitAgreement",
        ),
        ("(reported != requested)", "false", "religionExact"),
        ("!receipt && !(", "!(", "continueExact"),
    ]:
        assert wire.count(old) == 1, old
        start = proof.index("theorem " + goal + " ")
        stop = proof.index("\n\n", start)
        header = wire.replace(old, new).removesuffix("end Runtime.Business\n")
        (work / "Wrong.lean").write_text(header + proof[:stop] + "\nend Runtime.Business\n")
        proc = subprocess.run(
            [lean, "Wrong.lean"],
            cwd=work,
            env={**os.environ, "LEAN_PATH": str(work)},
            text=True,
            capture_output=True,
        )
        errors = [int(n) for n in re.findall(r"Wrong.lean:(\d+):\d+: error", proc.stdout)]
        assert proc.returncode == 1 and errors and min(errors) >= (header + proof[:start]).count("\n") + 1, (
            goal,
            proc.stdout[:320],
        )
        print("Expected business rejection:", goal)
