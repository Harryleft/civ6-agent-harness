"""Offline source-to-model checks. Run with --refresh only when reviewing new evidence."""
import argparse
import ast
import asyncio
import csv
import hashlib
import io
from itertools import product
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SRC = ROOT / "src/civ_mcp"
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from check import catalog, POLICY
from civ_mcp import server
from civ_mcp.actions import _ActionScope, _PendingAction, ActionLifecycle
from civ_mcp.lua._helpers import _LUA_ACTION_SCOPE
from civ_mcp.native_action_recovery import ScopeConflict, read_scoped
from civ_mcp.operations import OPERATIONS
from test_crash_gameplay_effects import runtime
from test_tile_purchase_confirmation import TileConn

if not __debug__:
    raise RuntimeError("Run without -O")


def function(src, file, name):
    fn, = [n for n in ast.parse((src / file).read_text()).body
           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    return fn


def boolean(expr):
    """Closed translation grammar. Only total, pure atoms over validated journal rows."""
    if isinstance(expr, ast.BoolOp):
        op = {ast.And: " && ", ast.Or: " || "}[type(expr.op)]
        return "(" + op.join(map(boolean, expr.values)) + ")"
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return "(!" + boolean(expr.operand) + ")"
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.comparators[0], ast.Set):
        values = ast.literal_eval(expr.comparators[0])
        if ast.unparse(expr.left) == "row['state']":
            assert values <= {"recorded", "submitting", "unknown"}
            test = "(" + " || ".join("state == ." + x for x in sorted(values)) + ")"
        else:
            assert ast.unparse(expr.left) == "tool_name" and values == {"restart_run", "restart_and_load"}
            test = "recovery"
        return {ast.In: "", ast.NotIn: "!"}[type(expr.ops[0])] + test
    return {"is_int(receipt_id, 1)": "positive", "receipt is None": "(!present)",
            "receipt['journal_id'] != receipt_id": "(!equalId)", "receipt['journal_id'] == receipt_id": "equalId",
            "is_hex32(witness.get('request_id'))": "validId",
            "isinstance(witness, dict)": "isDict", "witness.get('scope_invalid', False) is False": "(!bad)",
            "witness.get('probe_open', False) is False": "(!inFlight)",
            "witness.get('request_id') == orig.get('action_request_id')": "sameId",
            "row['tool'] == 'skip_remaining_units'": "batch",
            "row['controller_epoch'] != epoch": "old", "row['journal_id'] not in owners": "(!owned)",
            "journal.delivery() is not None": "receipt", "detached": "detached",
            "cap.readonly": "readOnly"}[ast.unparse(expr)]


def acknowledgement(src):
    """Translate the complete single-receipt transaction, rejecting unfamiliar AST/SQL."""
    journal, = [n for n in ast.parse((src / "runtime_journal.py").read_text()).body
                if isinstance(n, ast.ClassDef) and n.name == "RuntimeJournal"]
    ack, = [n for n in journal.body if isinstance(n, ast.FunctionDef) and n.name == "acknowledge"]
    # Cover the wrapper as well as the journal method. Check every statement,
    # including the exceptional exit. The locked claim is assumed to leave
    # delivery unchanged and the decoder either validates the row or aborts.
    wrapper = function(src, "server.py", "ack_runtime_result")
    app, locked = wrapper.body
    assert isinstance(locked, ast.AsyncWith) and len(locked.items) == 1
    assert ast.unparse(app) == "app = ctx.request_context.lifespan_context"
    assert ast.unparse(locked.items[0]) == "app.lock"
    available, missing = locked.body
    assert isinstance(available, ast.If) and not available.orelse
    assert ast.unparse(available.test) == "app.journal is not None"
    transaction, = available.body
    assert isinstance(transaction, ast.Try) and not transaction.finalbody and not transaction.orelse
    claim, report = transaction.body
    assert ast.unparse(claim) == "app.game.conn.controller_epoch = app.journal.claim()"
    assert isinstance(report, ast.If) and not report.orelse
    reply, = report.body
    assert ast.unparse(reply) == "return query_result({'status': 'observed', 'acknowledged': receipt_id})"
    accepted = {"app.journal.acknowledge(receipt_id)": "ok",
                "not app.journal.acknowledge(receipt_id)": "!ok"}[ast.unparse(report.test)]
    handler, = transaction.handlers
    assert ast.unparse(handler.type) == "(OSError, sqlite3.Error, ValueError)"
    fail, = handler.body
    for error in (fail, missing):
        assert isinstance(error, ast.Return) and isinstance(error.value, ast.Call)
        assert ast.unparse(error.value.func) == "_journal_error"
        assert [ast.unparse(x) for x in error.value.keywords] == ["submitted=False"]
        msg, = error.value.args
        assert isinstance(msg, (ast.Constant, ast.JoinedStr))
        assert not any(isinstance(x, ast.Call) for x in ast.walk(msg))
    delivery, = [n for n in journal.body if isinstance(n, ast.FunctionDef) and n.name == "delivery"]
    assert not delivery.decorator_list and [ast.unparse(x) for x in delivery.body] == [
        "return self._inspect(self._read_delivery, None)"]
    decode, = [n for n in journal.body if isinstance(n, ast.FunctionDef) and n.name == "_read_delivery"]
    links, query, absent, load, validate, batch, progress, result = decode.body
    assert ast.unparse(progress) == "check_skip_delivery(receipt)"
    assert ast.unparse(links) == "RuntimeJournal._check_links(db)"
    assert ast.unparse(batch) == "RuntimeJournal._check_batch(db, receipt)"
    assert ast.unparse(query) == "row = db.execute('SELECT id, receipt FROM delivery ORDER BY id').fetchone()"
    assert ast.unparse(absent) == "if row is None:\n    return None"
    assert ast.unparse(load) == "receipt = loads_strict(row[1])"
    assert isinstance(validate, ast.If) and not validate.orelse
    invalid, = validate.body
    assert isinstance(invalid, ast.Raise)
    assert ast.unparse(validate.test) == "not valid_delivery(receipt) or receipt['journal_id'] != row[0]"
    assert ast.unparse(result) == "return receipt"
    import settlement
    outer, block = ack.body
    assert not ack.decorator_list and isinstance(block, ast.With) and len(block.items) == 1
    assert ast.unparse(block.items[0]) == "self._db"
    begin, read, reject, native_keys, archived_keys, counts, before, delete, failed, native, pending, changed, success = block.body
    settlement.guards(outer, native_keys, archived_keys, counts, before, failed, changed)
    assert ast.unparse(begin) == "self._db.execute('BEGIN IMMEDIATE')"
    assert ast.unparse(read) == "receipt = self.delivery()"
    assert ast.unparse(delete) == "removed = self._db.execute('DELETE FROM delivery WHERE id = ?', (receipt_id,))"
    assert ast.unparse(success) == "return True"
    assert isinstance(reject, ast.If) and not reject.orelse and [ast.unparse(x) for x in reject.body] == ["return False"]
    assert ast.unparse(reject.test.values[0]) == "not is_int(receipt_id, 1)"
    assert ast.unparse(reject.test.values[1]) == "receipt is None" and isinstance(reject.test.op, ast.Or)
    guard = boolean(reject.test)
    selectors = []
    for stmt, head, tail in [
        (native, "DELETE FROM native_action WHERE id IN (SELECT id FROM pending WHERE ", ")"),
        (pending, "DELETE FROM pending WHERE ", ""),
    ]:
        assert isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call)
        assert [ast.unparse(t) for t in stmt.targets] == ["native" if stmt is native else "pending"]
        sql, ids = stmt.value.args
        assert ast.unparse(stmt.value.func) == "self._db.execute" and not stmt.value.keywords
        assert ast.unparse(ids) == "(receipt_id,)"
        match = re.fullmatch(re.escape(head) + r"state='settled' (AND|OR) retired_by=\?" + re.escape(tail), ast.literal_eval(sql))
        op = {"AND":"&&", "OR":"||"}[match.group(1)]
        selectors.append(f"(settled {op} sameBatch)")
    return f"""
def pythonAckReport (ok : Bool) : Bool := {accepted}
def pythonAckReject (positive present equalId : Bool) : Bool := {guard}
def sqlCleanup (settled sameBatch : Bool) : Bool × Bool := ({selectors[0]}, {selectors[1]})
"""


def admission(src=SRC):
    stmt, = function(src, "runtime_journal.py", "unresolved_without_owner").body
    assert isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.ListComp)
    gen, = stmt.value.generators
    assert (ast.unparse(stmt.value.elt), ast.unparse(gen.target), ast.unparse(gen.iter), gen.is_async) == ("row", "row", "records", 0)
    condition, = gen.ifs
    fn = function(src, "server.py", "_logged")
    block, = [t.body for t in ast.walk(fn) if isinstance(t, ast.Try)
              and any(ast.unparse(s).startswith("detached = unresolved_without_owner(") for s in t.body)]
    assert ast.unparse(block[1]) == "records = journal.requests_before_dispatch()"
    assert ast.unparse(block[2]) == "detached = unresolved_without_owner(records, journal.epoch, _owner_ids(app.game))"
    assert ast.unparse(block[3].test) == "detached and tool_name in {'get_game_snapshot', 'get_decision_context'}"
    assert all(OPERATIONS[name].readonly for name in ast.literal_eval(block[3].test.values[1].comparators[0]))
    assert ast.unparse(block[6].test) == "not cap.readonly"
    guards = []
    for branch in block[4:6]:
        assert isinstance(branch, ast.If) and not branch.orelse
        ret, = branch.body
        assert isinstance(ret, ast.Return) and ast.unparse(ret.value.func) == "_journal_error"
        assert ast.unparse(ret.value.keywords[0]) == "submitted=False"
        guards.append(boolean(branch.test))
    return acknowledgement(src) + f"""
inductive RowState where
  | recorded | submitting | unknown
  deriving DecidableEq

def pythonOrphan (state : RowState) (old owned batch : Bool) : Bool :=
  {boolean(condition)}

def pythonReject (readOnly receipt detached recovery : Bool) : Bool :=
  {" || ".join(guards)}
"""


def scope_guards(src=SRC, lua_source=_LUA_ACTION_SCOPE):
    """Translate the two field checks on the common domain of classified values.

    Python ValueError corresponds to not (ok and valid). The comparison
    with an optional second turn is Lua-only. Numeric/string classifiers
    and wire conversion themselves remain outside this translation.
    """
    module = ast.parse((src / "actions.py").read_text())
    cls, = [n for n in module.body if isinstance(n, ast.ClassDef) and n.name == "ActionLifecycle"]
    fn, = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "observe_scope"]
    init, identity, loop, result = fn.body
    assert ast.unparse(init) == "p, known = (self.pending, True)"
    assert ast.unparse(identity) == "ident = p.identity if p else None"
    assert ast.unparse(result) == "return known"
    assert isinstance(loop, ast.For) and not loop.orelse and ast.unparse(loop.target) == "(val, parse, exp)"
    assert [ast.unparse(x.elts[0]) for x in loop.iter.elts] == ["civilization", "seed", "turn", "owner"]
    skip, read = loop.body
    assert ast.unparse(skip) == "if val is None:\n    continue"
    assert isinstance(read, ast.Try) and not read.finalbody and len(read.body) == 1
    assert ast.unparse(read.body[0]) == "obs = parse(val)"
    handler, = read.handlers
    assert ast.unparse(handler.type) == "ValueError"
    failure, = handler.body
    assert isinstance(failure, ast.Assign) and ast.unparse(failure.targets[0]) == "known"
    known = {"True": "true", "False": "false"}[ast.unparse(failure.value)]
    conflict, = read.orelse
    assert isinstance(conflict, ast.If) and not conflict.orelse and len(conflict.body) == 1
    assert ast.unparse(conflict.body[0]) == "p.invalidate_scope()"
    assert isinstance(conflict.test, ast.BoolOp) and isinstance(conflict.test.op, ast.And)
    assert [ast.unparse(x) for x in conflict.test.values[:2]] == ["ident is not None", "exp is not None"]
    mismatch, = conflict.test.values[2:]
    test = {"obs != exp": "!equalValue", "obs == exp": "equalValue"}[ast.unparse(mismatch)]

    # Parse the complete local function. Refuse unfamiliar syntax.
    block, = re.findall(r"local function check\(.*?\n end\n", lua_source, re.S)
    match = re.fullmatch(
        r"local function check\(read,valid,expected,alternate\)\s+local ok,value=pcall\(read\)\s+"
        r"if (.*?) then known=(true|false)\s+elseif (.*?) then r.invalid=(true|false) end\s+end\s*", block)
    assert match, block
    unavailable, on_error, different, on_conflict = match.groups()
    missing = {"not ok": "!ok", "not valid(value)": "!valid"}
    unequal = {"value~=expected": "!equalValue", "value~=alternate": "!alternate"}
    fail = " || ".join(missing[x] for x in unavailable.split(" or "))
    diff = " && ".join(unequal[x] for x in different.split(" and "))

    probe = function(src, "server.py", "probe_runtime_action")
    guard, = [n for n in ast.walk(probe) if isinstance(n, ast.If) and ast.unparse(n.test) == "_can_probe_witness(witness, orig)"]
    begin, attempt = guard.body
    assert ast.unparse(begin) == "journal.begin_probe(journal_id, witness)"
    assert not guard.orelse and isinstance(attempt, ast.Try)
    assert len(attempt.orelse) == 2 and "journal.settle_request(orig, res)" in ast.unparse(attempt.orelse[0])
    assert ast.unparse(attempt.orelse[1]) == "journal.finish_inconclusive_probe(journal_id)"
    assert not attempt.finalbody
    assert ast.unparse(attempt.handlers[0]) == "except ScopeConflict:\n    journal.invalidate_native_action(journal_id)"
    eligible, = function(src, "server.py", "_can_probe_witness").body
    assert isinstance(eligible, ast.Return)
    gate = boolean(eligible.value)
    status = function(src, "server.py", "get_runtime_status")
    assert "_can_probe_witness(decode_witness(witnesses[r['journal_id']]), r)" in ast.unparse(status)
    return f"""
def pythonField (known bad parsed equalValue : Bool) : Bool × Bool :=
  if !parsed then ({known}, bad) else if {test} then (known, true) else (known, bad)

def luaField (known bad ok valid equalValue alternate : Bool) : Bool × Bool :=
  if {fail} then ({on_error}, bad)
  else if {diff} then (known, {on_conflict}) else (known, bad)

def pythonWitness (isDict bad inFlight validId sameId : Bool) : Bool := {gate}
"""


async def observations():
    # One canonical value per symbol. A missing fact is an empty field on the wire.
    scope = _ActionScope("CIVILIZATION_SUMERIA", 719665280, 41, 0)
    choices = (("CIVILIZATION_SUMERIA", None, "CIVILIZATION_ROME"), (scope.seed, None, 123),
               (41, None, 39, 42), (0, None, 3))
    conn = TileConn()
    conn.lua.execute("""
    PlayerConfigurations[0].GetCivilizationTypeName=function() return civ end
    Game.GetLocalPlayer=function() return owner end
    """)
    native = conn.lua.execute(_LUA_ACTION_SCOPE + """
    return function(prior,advance)
     local r={invalid=prior,civ="CIVILIZATION_SUMERIA",seed=719665280,turn=41,owner=0}
     local ok=sameScope(r,advance)
     return r.invalid,ok
    end""")
    lines = []
    for indices in product(*(range(len(v)) for v in choices)):
        vals = [v[i] for v, i in zip(choices, indices)]
        for key, v in zip(("civ", "seed", "turn", "owner"), vals):
            conn.lua.globals()[key] = v
        fields = "|".join("" if v is None else str(v) for v in vals)
        symbols = " ".join((".ok", ".missing", ".other", ".next")[i] for i in indices)
        for mode, prior in product(("live", "native", "advance"), (False, True)):
            if mode == "live":
                life = ActionLifecycle(conn)
                p = life.pending = _PendingAction("purchase_tile", ("city", 65537), "",
                    identity=scope.identity, owner=0, turn=41, observed=["ACTION_IDENTITY|" + fields],
                    details={"scope_invalid": prior})
                life._confirmed_action(p)
                invalid, allow = p.details["scope_invalid"], p.scope_confirmable
            else:
                advance = mode == "advance"
                invalid, allow = native(prior, advance)
                if not prior:
                    try:
                        rows = await read_scoped(conn, scope, 'print("ACTION_READ_OK")', advance=advance)
                        actual = False, rows == ["ACTION_READ_OK"]
                    except ScopeConflict:
                        actual = True, False
                    assert actual == (invalid, allow), (mode, indices, actual, invalid, allow)
            assert type(invalid) is bool and type(allow) is bool
            bits = [str(x).lower() for x in (prior, invalid, allow)]
            lines.append(f"  | .{mode}, {bits[0]}, {symbols.replace(' ', ', ')} => ({bits[1]}, {bits[2]})")
    return """
inductive Mode where | live | native | advance deriving DecidableEq
inductive Fact where | ok | missing | other deriving DecidableEq
inductive Turn where | ok | missing | other | next deriving DecidableEq

def observed : Mode → Bool → Fact → Fact → Turn → Fact → Bool × Bool
""" + "\n".join(lines) + "\n"


async def fork_trace(path):
    """Branch from an identical journal and request. Neither first probe reaches the effect code."""
    conn = TileConn()
    conn.is_connected = conn.lose_reply = True
    ctx, app = runtime(path / "base", conn)
    try:
        first = await server.purchase_tile(ctx, 65537, 11, 10)
        assert first.outcome["status"] == "unknown"
        original, = app.journal.requests()
        assert original["state"] == "unknown"
        n = original["journal_id"]
        witness = app.journal.native_action(n)
    finally:
        app.journal.close()
    out = []
    for seed, busy in ((123, False), (None, True), (None, False)):
        directory = path / f"{seed}-{busy}"
        shutil.copytree(path / "base", directory)
        ctx, app = runtime(directory, conn)
        try:
            conn.lua.globals().seed = seed
            res = await server.probe_runtime_action(ctx, n)
            assert res.outcome["status"] == "unknown" and app.journal.delivery() is None
            assert app.journal.requests() == [original]
        finally:
            conn.lua.globals().seed = 719665280
            app.journal.close()
        ctx, app = runtime(directory, conn)
        try:
            epoch = app.journal.claim()
            assert app.journal.requests() == [original] and epoch != original["controller_epoch"]
            assert app.journal.delivery() is None
            current = app.journal.native_action(n)
            invalid = current.pop("scope_invalid", False)
            assert current == witness and invalid == (seed is not None)
            conn.lua.globals().busy = busy
            result = await server.probe_runtime_action(ctx, n)
            delivered = app.journal.delivery() is not None
            assert app.journal.requests() == ([] if delivered else [original])
            assert result.outcome["status"] == ("confirmed" if delivered else "unknown")
            assert conn.lua.eval("#submissions") == 1
            out.append((epoch, n, invalid, busy, "delivered" if delivered else "detached"))
        finally:
            conn.lua.globals().busy = False
            app.journal.close()
    assert out[0][:2] == out[1][:2] == out[2][:2] and out[0][-1] == out[1][-1] != out[2][-1]
    print("probe after seed conflict vs missing (epoch, id, invalid, busy, phase)", out)
    return f"""
def replay : List (Phase × Nat × Bool × Phase) :=
  [(.detached, {n}, {str(out[0][2]).lower()}, .{out[0][-1]}),
   (.detached, {n}, {str(out[2][2]).lower()}, .{out[2][-1]})]

def busyReplay : List (Phase × Nat × Bool × Phase) :=
  [(.detached, {n}, {str(out[1][2]).lower()}, .{out[1][-1]}),
   (.detached, {n}, {str(out[2][2]).lower()}, .{out[2][-1]})]
"""


def detached_checks(path):
    """Exercise movement, combat and turn receipts with one contradictory field
    and a simultaneous unavailable field. Restore the world and restart again.
    """
    from unittest.mock import AsyncMock, patch
    from test_crash_gameplay_effects import (
        TargetMovementConn, app_of, attack_connection, end_turn, run_restarted, turn_connection,
    )

    async def turn(ctx):
        game = app_of(ctx).game
        return await server._logged(ctx, "end_turn", {}, lambda: game._turn_progress.execute(game))

    async def retry(directory, conn, count):
        ctx, app = runtime(directory, conn)
        try:
            original, = app.journal.requests()
            n = original["journal_id"]
            result = await server.probe_runtime_action(ctx, n)
            assert app.journal.native_action(n)["scope_invalid"] is True
            assert result.outcome["status"] == "unknown" and app.journal.delivery() is None
            assert count() == 1
        finally:
            app.journal.close()

    move, attack, end = TargetMovementConn(), attack_connection(), turn_connection()
    move.lua.execute("can_target=true;unit.GetOwner=function() return 0 end")
    change = """
    priorSeed,priorTurn=GameConfiguration.GetValue,Game.GetCurrentGameTurn
    GameConfiguration.GetValue=function(...)return priorSeed(...)+1 end
    Game.GetCurrentGameTurn=function()return nil end
    """
    with patch.object(end_turn, "_check_blockers", AsyncMock(return_value=None)):
        for name, conn, submit, count in [
            ("move", move, lambda ctx: server.unit_action(ctx, 6, "move", 20, 17), lambda: move.lua.eval("submissions")),
            ("attack", attack, lambda ctx: server.unit_action(ctx, 1245192, "attack", 19, 16), lambda: len(attack.operations)),
            ("turn", end, turn, lambda: end.lua.eval("requests")),
        ]:
            run_restarted(path / name, conn, submit, count, change, expected="unknown")
            conn.lua.execute("GameConfiguration.GetValue,Game.GetCurrentGameTurn=priorSeed,priorTurn")
            asyncio.run(retry(path / name, conn, count))
    print("3 mixed missing/conflicting observations survived restart: move, attack, end_turn")


def inventory():
    raw = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                                   "--", "*.py", "*.lua"], cwd=ROOT).decode()
    # The supplementary TLC runner is local-only on some checkouts.
    tla = HERE.parent / "2026-11-26-formal-verification" / "tla"
    local = {p.relative_to(ROOT).as_posix() for p in tla.glob("*.py")}
    files = sorted(set(raw.strip("\0").split("\0")) | local)
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("file", "sha256", "functions", "evidence", "full_semantics"))
    partial = {"server.py": "stdio LF, typed SDK projection, dispatch, cancellation, status, ordered probe selection, live owner binding, shared recovery guard, witness predicates ACK wrapper and post-callback settlement selection", "runtime_journal.py": "record and bind, state and discard predicates, delivery branch and row changes, controller migration, batch keys and archive checks, typed delivery validation, ACK key validation, cleanup counts, atomic transaction and queue, status snapshot transaction and witness join, SQL request reconstruction, skip prefix CAS, skip receipt checks and orphan comprehension",
               "actions.py": "government phase propagation, player choice scope brackets and sticky invalidation", "lua/_helpers.py": "native integer and civilization parsing, field branch and finite sameScope observations",
               "native_action_recovery.py": "finite read_scoped observations", "operations.py": "capability table, strict JSON schema and batch preflight"}
    partial.update({
        "_runtime_helpers.py": "integer guards, nested duplicate keys, float finiteness and skip evidence",
        "results.py": "government transition validation, strict wire arguments, structured ACK response and explicit outcome checks",
        "devtools/debug.py": "batch validation, ACK acceptance, query binding, write ownership and save before ACK",
        "connection.py": "Lua varargs, context separation, token matching and single-send collection loop",
        "tuner_client.py": "little-endian body length, size limit, terminal NUL and UTF-8 decoding",
        "submission.py": "observation restoration, skip callback and entry before opaque send",
        "game_lifecycle.py": "developer script preflight, logical context, response formatting, popup clearance",
        "snapshot.py": "handoff flag and pending request projection",
        "scripts/hotseat_agent.py": "handoff guards, stdio filter, preflight, child call, record, stop and exception flow",
        "gate.py": "public Gate.check and _check_action over primitive tests",
        "lua/turn_readiness.py": "Lua blocker priority and three-valued summaries",
        "lua/_witness.py": "one-row filter, debit guard",
        "lua/city_decisions.py": "decision confirmation predicates",
        "lua/notifications.py": "two preflights, final turn submission guard and registered lifecycle callbacks",
        "lua/crash_effects.py": "detached turn identity and two-sided UI read guard",
        "civ6_knowledge/query.py": "search names, topic, alias fallback and result page",
        "knowledge.py": "standard snapshot recomputation, canonical JSON equality and publication checks",
        "lua/query_support.py": "owned-city integer range and second world comparison",
        "city_growth.py": "owned city selection, double enumeration and report status",
        "city_workforce.py": "matching city details, world check and report status",
        "lua/public_reports.py": "world check and main report status",
        "lua/choices.py": "player-choice ticket, research routing, dedication and government effective and transition readback",
        "lua/scout_cancel.py": "single classified receipt, exact token, unit and coordinates, two decoded core flags",
        "lua/units.py": "unit identity, protected core status, activity and queue readback",
        "lua/unit_effects.py": "mode/action pairing",
        "lua/religion_plan.py": "requested belief tuple",
    })
    for name in files:
        path = ROOT / name
        data = path.read_bytes().replace(b"\r\n", b"\n")
        count = sum(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in ast.walk(ast.parse(data))) if name.endswith(".py") else ""
        label = partial.get(name.removeprefix("src/civ_mcp/"), "unproved")
        if name in ("src/civ_mcp/lua/tile_purchase.py", "src/civ_mcp/lua/item_purchase.py"):
            label = "six-predicate receipt replay"
        if name in ("src/civ_mcp/game_state.py", "src/civ_mcp/end_turn.py", "src/civ_mcp/crash_effects.py"):
            label = "selected recovery traces"
        if name == "src/civ_mcp/crash_effects.py":
            label += "; detached turn receipt pair and intervening status/popup guard"
        if name == "src/civ_mcp/game_state.py":
            label += "; skip roster validation, per-unit continuation, checkpoint order, early stop and handoff flag"
        if name == "src/civ_mcp/end_turn.py":
            label += "; Lua fact and Python tactical/phase/readiness/advance guards, packet comparison and final readback"
        writer.writerow((name, hashlib.sha256(data).hexdigest(), count, label, "open"))
    print(len(files), "source files, including verification and tests")
    return stream.getvalue()


def verify_inventory(actual):
    # Local TLC adapters ship in the evidence archive, not in the Git checkout.
    expected = (HERE / "sources.csv").read_text()
    prefix = "docs/specs/2026-11-26-formal-verification/tla/"
    if not (ROOT / prefix).exists():
        expected = "".join(row for row in expected.splitlines(True) if not row.startswith(prefix))
    if expected != actual:
        raise RuntimeError("Source inventory changed, review before refreshing")


def mutations(work, lean, baseline):
    """Mutate isolated source copies. Demand a proof failure in the intended theorem."""
    cases = [
        ("server.py", "if app.journal.acknowledge(receipt_id):", "if not app.journal.acknowledge(receipt_id):", "reportExact"),
        ("runtime_journal.py", 'receipt["journal_id"] != receipt_id:', 'receipt["journal_id"] == receipt_id:', "ackExact"),
        ("runtime_journal.py", "DELETE FROM pending WHERE state='settled' AND retired_by=?", "DELETE FROM pending WHERE state='settled' OR retired_by=?", "cleanupExact"),
        ("runtime_journal.py", '{"recorded", "submitting", "unknown"} and row', '{"recorded", "submitting"} and row', "rowExact"),
        ("server.py", 'not cap.readonly and journal.delivery()', 'cap.readonly and journal.delivery()', "dispatchExact"),
        ("server.py", 'and witness.get("request_id") == orig.get("action_request_id")',
         'and not witness.get("request_id") == orig.get("action_request_id")', "probeGuardExact"),
        ("server.py", 'and witness.get("probe_open", False) is False', 'and not witness.get("probe_open", False) is False', "probeGuardExact"),
        ("actions.py", 'obs != exp: p.invalidate_scope()', 'obs == exp: p.invalidate_scope()', "fieldAgreement"),
        ("lua/_helpers.py", 'value~=alternate then r.invalid=true', 'value~=alternate then r.invalid=false', "fieldAgreement"),
    ]
    code = (work / "Refinement.lean").read_text()
    for file, old, new, theorem in cases:
        with TemporaryDirectory(dir=work) as sub:
            tmp = Path(sub)
            for path in ["actions.py", "server.py", "runtime_journal.py", "lua/_helpers.py"]:
                (tmp / path).parent.mkdir(exist_ok=True)
                shutil.copy(SRC / path, tmp / path)
            target = tmp / file
            assert target.read_text().count(old) == 1
            target.write_text(target.read_text().replace(old, new))
            helper = ast.parse((tmp / "lua/_helpers.py").read_text())
            lua, = [ast.literal_eval(n.value) for n in helper.body if isinstance(n, ast.Assign)
                    and ast.unparse(n.targets[0]) == "_LUA_ACTION_SCOPE"]
            mutated = admission(tmp) + scope_guards(tmp, lua)
            original = admission() + scope_guards()
            assert original in baseline and original != mutated
            body = baseline.replace(original, mutated).removesuffix("\nend Runtime\n")
            head = body + "\n" + code.split("namespace Runtime\n", 1)[1]
            # Trim immediately after the target theorem. Earlier failures are not accepted.
            start = head.index("theorem " + theorem + " ")
            stop = head.index("\n\n", start)
            (tmp / "Bad.lean").write_text(head[:stop] + "\nend Runtime\n")
            failed = subprocess.run([lean, "Bad.lean"], cwd=tmp, env={**os.environ, "LEAN_PATH": str(work)},
                                    capture_output=True, text=True)
            errors = [int(x) for x in re.findall(r"Bad.lean:(\d+):\d+: error", failed.stdout)]
            assert failed.returncode == 1 and errors and min(errors) >= head[:start].count("\n") + 1, failed.stdout[:500]
            print(f"Expected rejection: {file} → {theorem} ({len(errors)} diagnostics)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--lean", required=True, type=Path)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    catalog()
    for name, op in OPERATIONS.items():
        for domain, allowed in POLICY.items():
            assert op.allows_pending(domain) == (op.readonly or name in allowed), (name, domain)
    print(len(OPERATIONS) * len(POLICY), "operation/domain pairs")
    with TemporaryDirectory() as temp:
        work = Path(temp)
        extracted = ("-- Generated by semantics.py. Do not edit.\nimport System\nnamespace Runtime\n"
                     + admission() + scope_guards() + asyncio.run(observations()) + asyncio.run(fork_trace(work)) + "\nend Runtime\n")
        detached_checks(work)
        print(extracted.count(" => ("), "scope observations")
        for name in ["System", "Extracted", "Refinement"]:
            path = work / (name + ".lean")
            path.write_text(extracted if name == "Extracted" else (HERE / path.name).read_text())
            subprocess.run([args.lean.resolve(), "-DwarningAsError=true", "-o", name + ".olean", path.name],
                           cwd=work, env={**os.environ, "LEAN_PATH": temp}, check=True)
        if args.negative:
            mutations(work, args.lean.resolve(), extracted)
        files = [("Extracted.lean", extracted), ("sources.csv", inventory())]
        for name, content in files:
            if name == "sources.csv" and not args.refresh:
                verify_inventory(content)
                continue
            if args.refresh:
                (HERE / name).write_text(content)
            elif (HERE / name).read_text() != content:
                raise RuntimeError(f"{name} changed, review before refreshing")
    print("Lean source checks passed")


if __name__ == "__main__":
    main()
