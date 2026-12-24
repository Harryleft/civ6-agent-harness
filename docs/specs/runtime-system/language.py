"""Translate the closed scalar fragment of the actual Lua and Python turn guards."""

import ast
import inspect
import json
import re
import textwrap
from itertools import product

from lupa.lua51 import LuaRuntime

from civ_mcp import end_turn as turn
from civ_mcp.lua.turn_readiness import LUA_TURN_READINESS


def pybody(fn):
    (node,) = ast.parse(textwrap.dedent(inspect.getsource(fn))).body
    return node.body


def combine(op, terms):
    first, *rest = terms
    if not rest:
        return first
    return f"({op} {first} {combine(op, rest)})"


def expr(node, lang, fields):
    name = ast.unparse(node)
    if name in fields:
        return fields[name]
    if isinstance(node, ast.Constant):
        if node.value is None:
            return ".absent"
        if type(node.value) is bool:
            return f"(.flag {str(node.value).lower()})"
        if isinstance(node.value, str) and re.fullmatch(r"[A-Z_01?]+", node.value):
            return f"(.text {json.dumps(node.value)})"
    if isinstance(node, ast.BoolOp):
        op = {ast.And: "both", ast.Or: "either"}[type(node.op)]
        return combine(
            f"{op} .{lang}", [expr(item, lang, fields) for item in node.values]
        )
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        op, right = node.ops[0], node.comparators[0]
        if isinstance(op, ast.In) and isinstance(right, ast.Tuple):
            value = expr(node.left, lang, fields)
            return combine(
                "either .py",
                [f"(same {value} {expr(x, lang, fields)})" for x in right.elts],
            )
        if isinstance(op, (ast.Is, ast.Eq)):
            return f"(same {expr(node.left, lang, fields)} {expr(right, lang, fields)})"
    if isinstance(node, ast.IfExp):
        return f"(choose .{lang} {expr(node.test, lang, fields)} {expr(node.body, lang, fields)} {expr(node.orelse, lang, fields)})"
    raise ValueError(f"untranslated {lang} term: {name}")


def pyblock(nodes, fields, otherwise=None):
    """Preserve fall-through across nested if statements."""
    result = otherwise
    for statement in reversed(nodes):
        if isinstance(statement, ast.Return):
            assert result is None
            result = expr(statement.value, "py", fields)
        else:
            assert isinstance(statement, ast.If) and result and not statement.orelse
            yes = pyblock(
                statement.body,
                fields,
                None if isinstance(statement.body[-1], ast.Return) else result,
            )
            result = f"(choose .py {expr(statement.test, 'py', fields)} {yes} {result})"
    assert result
    return result


def lua(source, fields):
    # This grammar admits no calls except the exact type test below. Equality
    # binds more tightly than and/or in both parsers. Reject chained tests.
    source = " ".join(source.strip().split())
    assert re.fullmatch(r'[A-Za-z0-9_ .()="?]+', source)
    return expr(ast.parse(source, mode="eval").body, "lua", fields)


def tactical():
    # Only the primitive Boolean/nil fragment of Lua's "==" is admitted.
    # Returning no values supplies nil at these single-value use sites.
    def one(pattern):
        (match,) = re.findall(pattern, LUA_TURN_READINESS, re.MULTILINE)
        return match

    assert one(r"^ local function turnRead\(fn,kind\) (.*) end$") == (
        "local ok,v=pcall(fn); if ok and type(v)==kind then return v end"
    )
    negative, positive = one(
        r"^ local function turnBoth\(a,b\) if (.+?) then return false end; if (.+?) then return true end end$"
    )
    env = {"a": "a", "b": "b", "true": "(.flag true)", "false": "(.flag false)"}
    fields = (
        "auto_end_turn",
        "city_range_turn_blocking",
        "allow_tactical_commands",
        "first_ready_unit_present",
        "city_range_notification",
    )

    def summary(name):
        raw = one(r"^ r\." + name + r"=(.*)$")

        def visit(term):
            if isinstance(term, ast.Attribute):
                assert ast.unparse(term.value) == "r" and term.attr in fields
                return "(tri f." + term.attr + ")"
            assert (
                isinstance(term, ast.Call)
                and ast.unparse(term.func) == "turnBoth"
                and not term.keywords
            )
            left, right = term.args
            return f"(turnBoth {visit(left)} {visit(right)})"

        return visit(ast.parse(raw, mode="eval").body)

    py = pyblock(pybody(turn._turn_all), {k: f"(tri {k})" for k in "abc"})
    body = pybody(turn.read_local_readiness)
    (check, reason, done) = body[-3:]
    assert (
        ast.unparse(body[-4]) == "facts = {k: _BOOL.get(v) for k, v in values.items()}"
    )
    assert ast.unparse(reason.test) == (
        "reason != _local_reason(facts['native_blocker'], facts['queued_move_current'], facts['units_have_moves'], facts['city_range_attack'])"
    )
    for branch in [check, reason]:
        assert (
            not branch.orelse
            and len(branch.body) == 1
            and isinstance(branch.body[0], ast.Raise)
        )
        assert ast.unparse(branch.body[0].exc.func) == "ValueError"
    assert (
        ast.unparse(done)
        == "return LocalTurnReadiness(reason, facts, tagged_values(rows, 'TURN_LOCAL_DETAIL|'))"
    )
    assert isinstance(check.test, ast.BoolOp) and isinstance(check.test.op, ast.Or)

    def key(t):
        assert isinstance(t, ast.Subscript) and ast.unparse(t.value) == "facts"
        return ast.literal_eval(t.slice)

    def test(cmp):
        assert (
            isinstance(cmp, ast.Compare)
            and len(cmp.ops) == 1
            and isinstance(cmp.ops[0], ast.IsNot)
        )
        (call,) = cmp.comparators
        assert ast.unparse(call.func) == "_turn_all" and not call.keywords
        dest = {"units_have_moves": "moves", "city_range_attack": "attack"}[
            key(cmp.left)
        ]
        args = [key(t) for t in call.args]
        assert len(args) == 3 and set(args) <= set(fields)
        return f"(tri {dest} != pyAll " + " ".join(f"f.{k}" for k in args) + ")"

    rejects = " || ".join(map(test, check.test.values))
    decl = "\n".join(f"  {k} : Option Bool" for k in fields)
    return f"""
def readBoolean (values : Option (List V)) : V :=
  let r := match values with
    | none => (V.flag false, V.text "error")
    | some xs => (V.flag true, xs.headD .absent)
  choose .lua (both .lua r.1 (flagType r.2)) r.2 .absent

def turnBoth (a b : V) : V :=
  choose .lua {lua(negative, env)} (.flag false)
    (choose .lua {lua(positive, env)} (.flag true) .absent)

def pyAll (a b c : Option Bool) : V :=
  {py}

structure Tactical where
{decl}

def luaMoves (f : Tactical) := {summary("units_have_moves")}
def luaAttack (f : Tactical) := {summary("city_range_attack")}
def summariesOK (f : Tactical) (moves attack : Option Bool) :=
  !({rejects})
"""


def extraction():
    (fact,) = re.findall(
        r"^local function fact\(fn\) local ok,v=pcall\(fn\); return (.*) end\n?$",
        turn._LUA_FACT,
    )
    assert turn._BOOL == {"1": True, "0": False}
    parser = inspect.getsource(turn.read_turn_status)
    assert "fact(function() return p:IsTurnActive() end)" in parser
    assert "fact(function() return p:IsTurnActiveComplete() end)" in parser
    assert 'if type(pr)~="boolean" then return nil end; return not pr end)' in parser
    body = ast.parse(parser)
    assignments = {
        ast.unparse(n.targets[0]): ast.unparse(n.value)
        for n in ast.walk(body)
        if isinstance(n, ast.Assign)
    }
    assert assignments[
        "(status.observed_turn, status.local_turn_active, status.local_turn_complete)"
    ] == ("(obs_turn, _BOOL.get(active), _BOOL.get(complete))")
    assert assignments["status.ui_processing"] == "{'1': False, '0': True}.get(ready)"
    execute = ast.parse(textwrap.dedent(inspect.getsource(turn.TurnProgress.execute)))
    (advance,) = [
        n
        for n in ast.walk(execute)
        if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "advance_ready"
    ]
    assert any(
        isinstance(n, ast.Assign)
        and ast.unparse(n) == "turn_after, ready = (status.observed_turn, status.ready)"
        for n in ast.walk(execute)
    )
    advance_code = expr(
        advance.value,
        "py",
        {
            "turn_after is not None": "(.flag after.isSome)",
            "turn_after > turn_before": "(later before after)",
            "ready is True": "(same ready (.flag true))",
            "status.world == self.world": "(.flag sameWorld)",
        },
    )
    fact_code = lua(
        fact, {"ok": "r.1", "v": "r.2", "type(v) == 'boolean'": "(flagType r.2)"}
    )
    (reason,) = re.findall(
        r"\n r.reason=(.+?)\n return r\nend\s*$", LUA_TURN_READINESS, re.DOTALL
    )
    names = (
        "native_blocker",
        "queued_move_current",
        "units_have_moves",
        "city_range_attack",
    )
    args = ("blocker", "queued", "moves", "attack")
    lua_code = lua(
        reason,
        {**{"r." + k: f"(tri {v})" for k, v in zip(names, args)}, "nil": ".absent"},
    )
    assert tuple(inspect.signature(turn._local_reason).parameters) == args
    py_code = pyblock(pybody(turn._local_reason), {k: f"(tri {k})" for k in args})
    init, *ready = pybody(turn.TurnStatus.ready.fget)
    assert (
        ast.unparse(init)
        == "facts = (self.local_turn_active, self.local_turn_complete)"
    )
    assert turn.LOCAL_ACTION_REASONS == {
        "BLOCKED",
        "QUEUED_MOVE_CURRENT",
        "UNITS_HAVE_MOVES",
        "CITY_RANGE_ATTACK",
    }
    fields = {
        "self.local_turn_active": "(tri a)",
        "self.local_turn_complete": "(tri c)",
        "self.ui_processing": "(tri p)",
        "False in facts": "(either .py (same (.flag false) (tri a)) (same (.flag false) (tri c)))",
        "all((f is True for f in facts))": "(both .py (same (.flag true) (tri a)) (same (.flag true) (tri c)))",
        "self.errors": "(.collection (!errors))",
        "self.local_readiness": "(localValue reason)",
        "self.local_readiness.reason": "(reasonValue reason)",
        "self.local_readiness.reason in LOCAL_ACTION_REASONS": "(.flag (reason == .blocked))",
    }
    ready_code = pyblock(ready, fields)
    phase_code = pyblock(pybody(turn.TurnStatus.phase.fget), fields)
    return f"""-- Generated from end_turn.py and Lua turn_readiness.py.
import Language
namespace Runtime.Lang

def fact (v : V) : V :=
  let r := pcall v
  {fact_code}

def luaReason (blocker queued moves attack : Option Bool) : V :=
  {lua_code}

def pyReason (blocker queued moves attack : Option Bool) : V :=
  {py_code}

inductive Local where | missing | unknown | clear | blocked deriving DecidableEq
def localValue (r : Local) : V := if r == .missing then .absent else .collection false
def reasonValue : Local → V
  | .missing => .failed
  | .unknown => .text "READINESS_UNKNOWN"
  | .clear => .text "NONE"
  | .blocked => .text "BLOCKED"

def pyReady (a c p : Option Bool) (errors : Bool) (reason : Local) : V :=
  {ready_code}

def pyPhase (a c p : Option Bool) (errors : Bool) (reason : Local) : V :=
  {phase_code}

def later (before : Nat) : Option Nat → V
  | none => .failed
  | some n => .flag (decide (n > before))

def pyAdvance (before : Nat) (after : Option Nat) (ready : V) (sameWorld : Bool) : V :=
  {advance_code}
{tactical()}
end Runtime.Lang
"""


def replay():
    vm = LuaRuntime()
    fact = vm.execute(turn._LUA_FACT + "return fact")
    for code, want in [
        ("return true", "1"),
        ("return false", "0"),
        ("return nil", "?"),
        ("return 0", "?"),
        ("return 1", "?"),
        ("return ''", "?"),
        ("return {}", "?"),
        ("error('missing')", "?"),
        ("return false,true", "0"),
        ("return", "?"),
    ]:
        assert fact(vm.eval("function() " + code + " end")) == want
    (term,) = re.findall(
        r"\n r.reason=(.+?)\n return r\nend\s*$", LUA_TURN_READINESS, re.DOTALL
    )
    classify = vm.execute("return function(r) return " + term + " end")
    names = (
        "native_blocker",
        "queued_move_current",
        "units_have_moves",
        "city_range_attack",
    )
    for values in product((True, False, None), repeat=4):
        assert classify(vm.table_from(dict(zip(names, values)))) == turn._local_reason(
            *values
        )
    conjunction = vm.execute(
        LUA_TURN_READINESS
        + "\nreturn function(a,b,c) return (turnBoth(turnBoth(a,b),c)) end"
    )
    for values in product((True, False, None), repeat=3):
        assert conjunction(*values) is turn._turn_all(*values)
    print(
        "10 Lua protected-call cases, 81 local readiness vectors, 27 tactical triples"
    )


def mutations(work, lean):
    """Each mutated definition must compile; only the intended proof may fail first."""
    import os
    import subprocess
    from pathlib import Path
    from tempfile import TemporaryDirectory

    for module, proof, old, new, name in [
        (
            "Terms",
            "Turn",
            "xs.headD .absent",
            "xs.getLast?.getD .absent",
            "protectedReturns",
        ),
        (
            "Terms",
            "Turn",
            "same b (.flag false)",
            "same b (.flag true)",
            "tacticalExact",
        ),
        (
            "Terms",
            "Turn",
            "tri f.first_ready_unit_present",
            "tri f.city_range_notification",
            "luaTactical",
        ),
        ("Terms", "Turn", "tri moves != pyAll", "tri moves == pyAll", "summaryExact"),
        (
            "Terms",
            "Turn",
            "(flagType r.2)) (either",
            "(.flag true)) (either",
            "protectedFact",
        ),
        (
            "Terms",
            "Turn",
            '(tri queued) (.text "QUEUED_MOVE_CURRENT")',
            '(tri moves) (.text "QUEUED_MOVE_CURRENT")',
            "reasonExact",
        ),
        (
            "Terms",
            "Turn",
            "(.collection (!errors))",
            "(.collection true)",
            "statusExact",
        ),
        ("Terms", "Turn", "(later before after)", "(.flag true)", "advanceExact"),
        ("Gates", "Composition", "(!s.sameEntry)", "s.sameEntry", "actionExact"),
        (
            "Gates",
            "Composition",
            "(!p.turn && s.turn)",
            "(p.turn && s.turn)",
            "guardLaw",
        ),
        ("Frames", "Stream", "if f.done then", "if f.output then", "streamExact"),
    ]:
        with TemporaryDirectory(dir=work) as directory:
            tmp = Path(directory)
            env = {**os.environ, "LEAN_PATH": directory + os.pathsep + str(work)}
            src = (work / f"{module}.lean").read_text()
            assert src.count(old) == (2 if name == "statusExact" else 1), old
            (tmp / f"{module}.lean").write_text(src.replace(old, new))
            subprocess.run(
                [lean, "-o", f"{module}.olean", f"{module}.lean"],
                env=env,
                cwd=tmp,
                check=True,
            )
            code = (work / f"{proof}.lean").read_text()
            start = code.index("theorem " + name + " ")
            end = code.index("\n\n", start)
            (tmp / "Fault.lean").write_text(code[:end] + "\n")
            result = subprocess.run(
                [lean, "Fault.lean"],
                env=env,
                cwd=tmp,
                capture_output=True,
                text=True,
                check=False,
            )
            lines = [
                int(n)
                for n in re.findall(r"Fault.lean:(\d+):\d+: error", result.stdout)
            ]
            assert (
                result.returncode == 1
                and lines
                and min(lines) >= code[:start].count("\n") + 1
            ), (name, result.stdout[:500])
            assert "timeout" not in result.stdout.lower(), name
            print("Expected runtime rejection:", name)


def programs(terms):
    """Reify the extracted closed guards. Refuse unknown primitive reads."""
    cases = {
        "luaReason": ("lua", "(blocker queued moves attack : Option Bool)"),
        "pyReason": ("py", "(blocker queued moves attack : Option Bool)"),
        "pyReady": ("py", "(a c p : Option Bool) (errors : Bool) (reason : Local)"),
        "pyPhase": ("py", "(a c p : Option Bool) (errors : Bool) (reason : Local)"),
        "pyAdvance": ("py", "(before : Nat) (after : Option Nat) (ready : V) (sameWorld : Bool)"),
    }
    code = """-- Generated by language.py from the expressions in Terms.lean.
import Machine
namespace Runtime.Machine
open Runtime.Lang

"""
    for name, (lang, signature) in cases.items():
        marker = f"def {name} {signature} : V :=\n  "
        if terms.count(marker) != 1:
            raise ValueError(name)
        line = terms.split(marker)[1].splitlines()[0]
        for op in ("both", "either", "choose"):
            line = line.replace(f"({op} .{lang} ", f"(.{op} ")
        line = line.replace("(same ", "(.same ")
        # Primitive operands are already projected to V by the guard extractor.
        line = re.sub(r'\((?:tri|\.text|\.flag|\.collection|localValue|reasonValue|later) '
                      r'(?:\([^()]+\)|[^()]+)\)|\.absent\b|\bready\b', r'(.lit \g<0>)', line)
        code += f"def {name}Code {signature} : Expr :=\n  {line}\n\n"
    return code + "end Runtime.Machine\n"
