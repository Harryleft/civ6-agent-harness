"""Translate closed control-flow fragments, failing on new statements or exits."""

import ast
import json
import os
import re
import subprocess
from pathlib import Path

from guards import translate

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src/civ_mcp"


def method(path, name):
    tree = ast.parse((SRC / path).read_text())
    (fn,) = [
        f
        for f in ast.walk(tree)
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name == name
    ]
    return fn


def match(stmts, expected):
    # Comparing the AST, not source substrings, also checks for inserted
    # control flow, calls in arguments, loop else/finally and early returns.
    actual = [ast.dump(n) for n in stmts]
    wanted = [ast.dump(n) for n in ast.parse(expected).body]
    if actual != wanted:
        raise ValueError("Unsupported effect fragment: " + ast.unparse(stmts)[:450])


def interruptions():
    audit = method("submission.py", "audited_observation")
    match(
        audit.body,
        """tracker = _current.get()
if tracker is None:
    yield
    return
before, tracker.audited = tracker.audited, True
try:
    yield
except BaseException:
    tracker.observation_failed = True
    raise
finally:
    tracker.audited = before
""",
    )
    match(
        method("submission.py", "track_submission").body,
        """token = _current.set(tracker)
try:
    yield
finally:
    _current.reset(token)
""",
    )
    match(
        method("submission.py", "enter_untracked_send").body,
        """
if (t := _current.get()) is not None and t.journal_id is not None and not t.audited:
    t.enter()
""",
    )
    match(
        method("submission.py", "enter").body,
        """
if self.state == "not_entered":
    if self.on_enter is not None and self.journal_id is not None:
        self.on_enter(self.journal_id)
    self.state = "entered"
self.external |= external
return self.journal_id
""",
    )
    external, audit_guard, counter = method("server.py", "_zero_submission").body
    assert (
        not external.orelse
        and not audit_guard.orelse
        and isinstance(counter, ast.Return)
    )
    match(external.body, "return False")
    match(audit_guard.body, "return True")
    atoms = {
        "tracker.external": "external",
        "tracker.state == 'not_entered'": "(!entered)",
        "tracker.audited": "audited",
        "tracker.observation_failed": "failed",
        "type(before) is int": "counted",
        "conn.send_attempts == before": "(!sent)",
    }
    (handler,) = [
        n
        for n in ast.walk(method("server.py", "_logged"))
        if isinstance(n, ast.ExceptHandler) and ast.unparse(n.type) == "BaseException"
    ]
    match(
        handler.body,
        """
if journal_id is not None:
    if not tracker.continued and _zero_submission(tracker, sends_before, app.game.conn):
        if journal_id in _owner_ids(app.game):
            app.game.release_unsubmitted(journal_id)
        journal.discard(journal_id, zero_sends=tracker.state == 'entered')
    else:
        if tracker.state == 'not_entered':
            tracker.enter()
        journal.unknown(journal_id)
raise
""",
    )
    return (
        f"""
def zero (external entered audited failed counted sent : Bool) : Bool :=
  if {translate(external.test, atoms)} then false else
  if {translate(audit_guard.test, atoms)} then true else
  {translate(counter.value, atoms)}

def cancelDiscard (continued external entered audited failed counted sent : Bool) :=
  !continued && zero external entered audited failed counted sent
"""
        + """
-- Nested observation scopes restore the prior permission, including on
-- unwind. A caught read failure may only justify discarding a preflight.
inductive Event where
  | read | auditFailure | enter | opaqueSend | write | external | continued

structure Tracker where
  entered : Bool := false
  failed : Bool := false
  sent : Bool := false
  external : Bool := false
  continued : Bool := false

def update (s : Tracker) : Event → Tracker
  | .read => {s with sent := true}
  | .auditFailure => {s with failed := true}
  | .enter => {s with entered := true}
  | .opaqueSend | .write => {s with entered := true, sent := true}
  | .external => {s with entered := true, external := true}
  | .continued => {s with continued := true}

"""
    )


def queue():
    # semantics.acknowledgement validates the enclosing transaction,
    # SELECT, bound parameters, rejection predicate and both cleanup queries.
    ack = method("runtime_journal.py", "acknowledge")
    delete = ack.body[1].body[7].value
    condition = {
        "DELETE FROM delivery WHERE id = ?": "k != a.id",
        "DELETE FROM delivery WHERE id != ?": "k == a.id",
    }[ast.literal_eval(delete.args[0])]
    # A claim must not alter existing deliveries. The only SQL statement
    # referring to that table creates it if absent.
    claim = method("runtime_journal.py", "claim")
    delivery_sql = [
        ast.literal_eval(n.args[0])
        for n in ast.walk(claim)
        if isinstance(n, ast.Call)
        and ast.unparse(n.func) == "db.execute"
        and "delivery" in ast.unparse(n.args[0]).lower()
    ]
    assert delivery_sql == [
        "CREATE TABLE IF NOT EXISTS delivery (id INTEGER PRIMARY KEY, receipt TEXT NOT NULL)"
    ]
    return f"""
-- The SQL input is a list of distinct keys ordered by id. Erasure here is
-- the actual WHERE id=? filter on the whole list, not a head/tail operation.
def sqlAck (keys : List Nat) (a : Attempt) : List Nat :=
  if a.finish == .abort || pythonAckReject a.valid keys.head?.isSome (keys.head? == some a.id)
    then keys else keys.filter (fun k => {condition})

"""


def probe_selection():
    (allowed,) = method("server.py", "_probe_available").body
    match([allowed], 'return not any(pending.values()) and not any(r["tool"] in _REPLACEMENT_TOOLS for r in records)')
    (tools,) = [
        ast.literal_eval(node.value)
        for node in ast.parse((SRC / "server.py").read_text()).body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "_REPLACEMENT_TOOLS"
    ]
    probe = method("server.py", "probe_runtime_action")
    (guard,) = [n for n in ast.walk(probe) if isinstance(n, ast.If) and "_probe_available(" in ast.unparse(n.test)]
    match([ast.Expr(guard.test)], """
orig is not None and orig["controller_epoch"] != journal.epoch and journal.delivery() is None and _probe_available(pending_facts(app.game), records)
""")
    (attempt,) = [node for node in ast.walk(probe) if isinstance(node, ast.Try) and guard in node.body]
    assert attempt.body[-1] is guard and not guard.orelse
    match(attempt.body[:-1], """
app.game.conn.controller_epoch = journal.claim()
records = journal.requests()
orig = next((r for r in records if r["journal_id"] == journal_id), None)
""")
    from check import SCENARIO_HERE, SCENARIO_XY
    from civ_mcp import server

    # The generated predicate uses the actual registered actions. Check
    # membership against the reviewed request branches before extraction.
    assert server.UNIT_EFFECT_INTENTS == SCENARIO_HERE | SCENARIO_XY | {
        "move", "attack", "immortal_melee", "crippled_gdr_melee", "sacrifice_to_gdr",
    }
    witness, check = guard.body
    match([witness], "witness = journal.native_action(journal_id)")
    assert ast.unparse(check.test) == "_can_probe_witness(witness, orig)"
    return """
-- Values are from a stable journal view. Action is already lower-cased.
structure Candidate where
  key : Nat
  row : Row
  tool : String
  action : String
  object : Bool
  conflict : Bool
  interrupted : Bool
  token : Bool
  same : Bool

def Candidate.witness (c : Candidate) :=
  pythonWitness c.object c.conflict c.interrupted c.token c.same

def replacements : List String := """ + json.dumps(sorted(tools)) + """

def available (pending : List Bool) (rows : List Candidate) :=
  !(pending.any id) && !(rows.any fun c => replacements.contains c.tool)

def unitEffectIntents : List String := """ + json.dumps(sorted(server.UNIT_EFFECT_INTENTS)) + """

def candidate (c : Candidate) :=
  c.row.old &&
  (["purchase_tile","purchase_item","end_turn","city_attack"].contains c.tool ||
    (c.tool == "unit_action" && unitEffectIntents.contains c.action)) && c.witness

def suggest (pending : List Bool) (receipt : Option Nat) (rows : List Candidate) :=
  if receipt.isSome || !available pending rows then none
  else (rows.filter (·.row.orphan)).find? candidate

def probeStart (key : Nat) (pending : List Bool) (receipt : Option Nat) (rows : List Candidate) :=
  match rows.find? (·.key == key) with
  | none => false
  | some c => c.row.old && receipt.isNone && available pending rows && c.witness
"""


def status():
    # status_reads.py verifies the transaction, SQL join and witness access.
    read = method("runtime_journal.py", "_read")
    match(
        read.body[:1],
        """cursor = db.execute("SELECT * FROM pending WHERE retired_by IS NULL ORDER BY id")""",
    )
    app, locked = method("server.py", "get_runtime_status").body
    match([app], "app = ctx.request_context.lifespan_context")
    assert isinstance(locked, ast.AsyncWith) and [
        ast.unparse(i) for i in locked.items
    ] == ["app.lock"]
    game, pending, owners, conf, check, result = locked.body
    match(
        [game, pending, owners, conf],
        """
game = app.game
pending = pending_facts(game)
owners = pending_requests(game, pending)
conf, crash_recovery = getattr(game, "last_action_confirmation", None), None
""",
    )
    assert ast.unparse(check.test) == "app.journal is not None" and not check.orelse
    (attempt,) = check.body
    assert isinstance(attempt, ast.Try) and not attempt.finalbody and not attempt.orelse
    (err,) = attempt.handlers
    assert ast.unparse(err.type) == "(OSError, sqlite3.Error, ValueError)"
    match(
        err.body,
        """crash_recovery = {"status":"unavailable","error":str(exc),"next_command":"pending"}""",
    )
    read, select, decision, enrich = attempt.body
    match(
        [read, select],
        """
records, delivery, witnesses = app.journal.status_snapshot()
detached = unresolved_without_owner(records, app.journal.epoch, _owner_ids(game))
""",
    )
    match([enrich], "_enrich_pending(owners, records, app.session_id, app.journal.epoch)")
    assert ast.unparse(decision.test) == "delivery is not None"
    match(
        decision.body,
        """
crash_recovery = {"status":"settled", "receipt":delivery, "requests":detached,
                  "next_command":f"pending --ack {delivery['journal_id']}"}
""",
    )
    (unresolved,) = decision.orelse
    assert ast.unparse(unresolved.test) == "detached" and not unresolved.orelse
    initial, choose, report = unresolved.body
    match([initial, choose], """
cand = None
if _probe_available(pending, records):
    cand = next((r for r in detached if r["controller_epoch"] != app.journal.epoch
                 and (r["tool"] in {"purchase_tile", "purchase_item", "end_turn", "city_attack"}
                      or (r["tool"] == "unit_action" and str(r["arguments"].get("action")).lower() in UNIT_EFFECT_INTENTS))
                 and r["journal_id"] in witnesses
                 and _can_probe_witness(decode_witness(witnesses[r["journal_id"]]), r)), None)
""")
    match(
        [report],
        """
crash_recovery = {"status":"pending", "requests":detached, "submitted":None,
                  "next_command":f"pending --probe {cand['journal_id']}" if cand else "save list"}
""",
    )
    assert ast.unparse(result.value.func) == "json.dumps"
    # Admission also checks the returned pending, has_pending and recovery fields.
    return """
inductive Recovery where
  | clear
  | pending (keys : List Nat)
  | settled (receipt : Nat) (keys : List Nat)
  | unavailable
  deriving DecidableEq

def status (enabled error : Bool) (receipt : Option Nat) (rows : List (Nat × Row)) : Recovery :=
  if !enabled then .clear else if error then .unavailable else
  let keys := (rows.filter (fun r => r.2.orphan)).map Prod.fst
  match receipt with
  | some n => .settled n keys
  | none => if keys.isEmpty then .clear else .pending keys
"""


def batch():
    path = ROOT / "scripts/hotseat_agent.py"
    _, parse, init, loop, output = method(path, "hotseat_actions").body
    match([parse,init], """
try:
    commands=checked_batch(actions_json,{t.name:t.parameters for t in server.mcp._tool_manager.list_tools()})
except ValueError as exc:
    return f"REFUSED|{exc}"
results=[]
""")
    match([output], "return json.dumps(results,ensure_ascii=False)")
    assert isinstance(loop, ast.For) and not loop.orelse
    assert (ast.unparse(loop.target), ast.unparse(loop.iter)) == ("command", "commands")
    name, call, split, tags = loop.body
    match(
        [name, call],
        """
name = command['tool']
try:
    result = await server.mcp._tool_manager.call_tool(name,command.get('arguments',{}),context=ctx)
except Exception as exc:
    results.append({'tool':name,'error':str(exc)})
    break
""",
    )
    match(
        split.body[:-1],
        """
payload = result.model_dump(mode="json")
results.append({"tool":name, "result":payload})
receipt = (result.structuredContent or {}).get("runtime_receipt")
if receipt is not None:
    response = JournaledText(json.dumps(results,ensure_ascii=False))
    response.runtime_receipt = receipt
    return response
outcome = explicit_outcome(payload)
""",
    )
    # guards.batch_guard translates the remaining structured guard.
    assert not split.body[-1].orelse and not tags.orelse
    match(
        split.orelse,
        """
results.append({"tool":name,"result":result})
if not operation(name).readonly or _unresolved_read(result):
    break
""",
    )
    match(
        [tags],
        """
if any(tag in str(result) for tag in ("OUTCOME_UNKNOWN","ERR:","WAIT|","BLOCKED|","REFUSED|","Error:","FAILED|","FAILED:","UNKNOWN|","INVALID|")):
    break
""",
    )
    empty, plain, parse, final = method(path, "_unresolved_read").body
    match(
        [empty, plain, parse],
        """
if not isinstance(result,str) or not result.strip():
    return True
if not result.lstrip().startswith("{"):
    return False
try:
    data = loads_strict(result)
except (ValueError, RecursionError):
    return True
""",
    )
    formula = translate(
        final.value,
        {
            "data.get('status', 'observed') not in ('ready', 'observed', 'confirmed')": "(!good)",
            "data.get('has_pending', False) is not False": "pending",
            "data.get('crash_recovery') is not None": "recovery",
            "data.get('error') is not None": "error",
        },
    )
    return (
        f"""
def unresolved (good pending recovery error : Bool) := {formula}
"""
        + """
-- A step binds the exact command to the result of its single await.
-- The caller supplies an arbitrary sequence of child effects, including
-- exceptions. No effect of a later step is evaluated after the first stop.
structure Child where
  command : String × String
  payload : String
  reply : Reply
  receipt : Option Nat
  raised : Bool
  cancelled : Bool

def Child.facts (x : Child) : Reply :=
  { x.reply with receipt := x.receipt.isSome }

inductive Finish where
  | normal | error | stopped | delivered (key : Nat) | cancelled
  deriving DecidableEq

structure Batch where
  calls : List (String × String)
  records : List (String × String × Bool)
  finish : Finish

def Child.record (x : Child) := (x.command.1, x.payload, x.raised)

def batch (acc : List (String × String × Bool)) : List Child → Batch
  | [] => ⟨[], acc, .normal⟩
  | x :: xs =>
    if x.cancelled then ⟨[x.command], acc, .cancelled⟩ else
    let rows := acc ++ [x.record]
    if x.raised then ⟨[x.command], rows, .error⟩ else
    if x.reply.structured && x.receipt.isSome then
      ⟨[x.command], rows, .delivered (x.receipt.getD 0)⟩ else
    if !go x.facts then ⟨[x.command], rows, .stopped⟩ else
    let rest := batch rows xs
    { rest with calls := x.command :: rest.calls }
"""
    )


def wrapper():
    fn = method("connection.py", "_locked_execute")
    assignment = fn.body[4]
    literal = "".join(
        v.value if isinstance(v, ast.Constant) else "@" + ast.unparse(v.value)
        for v in assignment.value.values
    )
    # Numeric Lua for-loop with the actual vararg count, including nil holes.
    expected = """do
local native_print = print
local function print(...)
    local values = {}
    for i = 1, select("#", ...) do values[i] = tostring(select(i, ...)) end
    native_print("@output_prefix" .. table.concat(values, "\\t"))
end
(function()
@lua_code
end)()
native_print("@completion")
end"""
    assert literal == expected, repr(literal)
    return (
        """
-- Values are the results of Lua tostring applied to the first value of
-- each select(i,...). Nil values occupy a position. Index i is one based.
def fill (args : List String) (i : Nat) : Nat → List String
  | 0 => []
  | n+1 => args[i-1]?.getD "" :: fill args (i+1) n

def luaPrint (args : List String) := String.intercalate """
        + json.dumps("\t")
        + """ (fill args 1 args.length)
"""
    )


def extension():
    """Translate all exits and awaits after binding the developer arguments."""
    match(
        method("game_state.py", "execute_lua").body,
        "return await game_lifecycle.execute_lua(self.conn, code, context)",
    )
    validate, context, enter, route, report = method(
        "game_lifecycle.py", "execute_lua"
    ).body
    match(
        [validate, context, enter],
        r"""
if "\x00" in code:
    return "Error: Embedded NUL in Lua command; no command submitted."
if context not in {"ingame", "gamecore", "mainmenu"}:
    if not context.isdecimal():
        return "Error: Unknown Lua context; no command submitted."
    try:
        index = int(context)
    except ValueError:
        return "Error: Invalid Lua context index; no command submitted."
enter_submission()
""",
    )
    match([report], r'''return "\n".join(lines) if lines else "(no output)"''')
    calls = {
        "lines = await conn.execute_read(code)": "execute_read",
        "lines = await conn.execute_write(code)": "execute_write",
        "lines = await conn.execute_in_named_state('MainMenu', code)": "execute_in_named_state",
        "lines = await conn.execute_in_state(index, code)": "execute_in_state",
    }
    targets = {}
    for call, name in calls.items():
        (forward,) = method("connection.py", name).body
        assert isinstance(forward, ast.Return) and isinstance(forward.value, ast.Await)
        invocation = forward.value.value
        first, code, timeout = invocation.args
        assert (
            ast.unparse(invocation.func) == "self._execute_and_collect"
            and not invocation.keywords
        )
        assert ast.unparse(code) == "lua_code" and ast.unparse(timeout) == "timeout"
        targets[call] = {
            "'GameCore_Tuner'": ".core",
            "'InGame'": ".ui",
            "name": ".menu",
            "state_index": ".number n",
        }[ast.unparse(first)]
    branches = []
    while isinstance(route, ast.If):
        (call,) = route.body
        key = {
            "context == 'gamecore'": "core",
            "context == 'ingame'": "ui",
            "context == 'mainmenu'": "menu",
        }[ast.unparse(route.test)]
        branches.append(f"  | .{key} => some ({targets[ast.unparse(call)]}, code)")
        (route,) = route.orelse
    branches.append(f"  | .number n => some ({targets[ast.unparse(route)]}, code)")
    return (
        """
inductive Context where
  | core | ui | menu | number (n : Nat) | invalid
  deriving DecidableEq

-- The decoder classifies decimal conversion failure with unknown contexts.
def target (nul : Bool) (code : String) (context : Context) : Option (Context × String) :=
  if nul then none else
  match context with
  | .invalid => none
"""
        + "\n".join(branches)
        + r"""

def render (lines : List String) :=
  if lines.isEmpty then "(no output)" else String.intercalate "\n" lines

-- Preflight rejection, failure before send, interruption after send, or
-- a finite stream prefix. None never denotes a normal script response.
inductive WireExit where
  | beforeSend | interrupted | frames (xs : List Msg)

def runLua (nul : Bool) (code : String) (context : Context) (exit : WireExit) :
    List (Context × String) × Option String :=
  match target nul code context with
  | none => ([], none)
  | some request => match exit with
    | .beforeSend => ([], none)
    | .interrupted => ([request], none)
    | .frames xs => ([request], (collect [] xs).map render)
"""
    )


def extract():
    return (
        "-- Generated by effects.py\nimport Composition\nimport Stream\nnamespace Runtime.Effects\n"
        "open Runtime.Business Runtime.Transport\n"
        + interruptions()
        + queue()
        + status()
        + probe_selection()
        + batch()
        + wrapper()
        + extension()
        + "\nend Runtime.Effects\n"
    )


def coverage(row):
    """Do not promote a conditional projection to an unrestricted endpoint proof."""
    name = row["entry"]
    special = {
        "get_knowledge": (
            "externalExact externalMismatch",
            "各层次标准视图、规则字段投影、快照加载、外部输出解码和规范序列化",
        ),
        "search_knowledge": (
            "knowledgeLiteral knowledgeMatches rankedMatches knowledgePage externalExact externalMismatch externalPage",
            "仍需证明快照装载、别名及索引构造、外部输出解码、规范序列化与来源",
        ),
        "get_city_growth": (
            "cityNumber worldRechecked reportScope firstEnumeration secondEnumeration growthRechecked growthRequested",
            "逐项原生读数与回合绑定、派生计算、缺失字段、实际报文和摘要的对应",
        ),
        "get_city_workforce": (
            "cityNumber worldRechecked reportScope workforceRechecked",
            "原始管理数组键、可见性与地块归属、专家席位、实际报文和摘要的对应",
        ),
        "get_public_report": (
            "worldRechecked reportScope",
            "章节分派、接触和可见性过滤、分页元数据和结果内容逐项对应",
        ),
        "change_government": (
            "playerChoiceRow governmentPair governmentLines governmentWireEffect receivedSample receivedPoll receivedCommit governmentPreflight nativeEffects freshEffect freshCalls targetSpelling observedGovernment startedNeverPromoted recordedPhase requestedGovernmentEffective effectiveExact startedExact confirmedEffective transitionExact observedStatusExact transitionWitness confirmationWrites channelExact printedDelivery scopeWindow nativePolling governmentResult governmentPublished printedScope governmentStarted governmentCalls noDecision requestColumn sendRecorded governmentTransaction governmentDeliveryExact selectedPayload deliveredBody governmentEvidence governmentFlow cutAfterSend prepareExact sentOnlyOnce issuedReply dispatchDelivery frameClient repeatTarget originalOwner governmentSession phasePreserved sdkJournalAgreement failedDeliveryRetains",
            "已组合生效与过渡回执、身份、轮询、请求行和事务。仍需从实际调度推出观测与日志前提，贯通异常、接管和最终序列化",
        ),
        "choose_dedication": (
            "authenticExact activeIndexes activeMember dedicationReadback",
            "原始时代和候选数组校验、实际请求参数、回传解析、重试与日志的组合",
        ),
        "ack_runtime_result": (
            "ackFromValues badCallsRetain typedBarrier noHiddenErase rejectedRetains handoffTrace queueChangesIff onlyOriginalAck rawSettlement historyExact controllerAck ackReleasesIff onlyCurrentRaw",
            "回执元数据和额外检查布尔量仍需从原始 SQL 列、批次和 JSON 解码逐项推出，异常路径需与提交时点对应",
        ),
        "get_runtime_status": (
            "journalStatusExact readAfterAck handoffVisible guideExact firstProbe adviceAdmitted ownerUpdate singleVersion sqlEvidence visibleBarrier",
            "内存事实构造、SQL 与 JSON 词法解码、完整回执内容、响应封装与序列化",
        ),
        "hotseat_actions": (
            "badChildStopsAll rejectedNoCalls originalPrefix batchStop batchComplete",
            "JSON 词法解码、运行时校验库、业务约束、子调用结果到分类和回执交付",
        ),
        "run_lua": (
            "singleAttempt luaResponse printedResponse",
            "原生状态发现、实际字节流到帧的精化及外层日志",
        ),
        "end_turn": (
            "nativeSend reopenExact traceEvidence coherentPrefix detachedTrace",
            "原生调用、队列与交互事实来源，完整重开、终局与接管原始字段，持久状态和回合报告",
        ),
        "get_turn_status": (
            "localClear goodRead sameReadExact",
            "原生读取、词法解析和字段构造，交互、终局覆盖与输出报告",
        ),
        "probe_runtime_action": (
            "probeGuardExact detachedTrace adviceAdmitted",
            "接管原始字段、事件与持久状态绑定和其他动作的读回转换",
        ),
        "begin_hotseat_turn": ("ownerExact liveRequiresEvidence neverResubmit", "席位、回合与原生交接事件的绑定和持久化"),
        "end_hotseat_turn": ("ownerExact liveRequiresEvidence neverResubmit", "结束请求、终局与下一席位交接证据"),
    }
    if name in {"get_units", "get_cities"}:
        return (
            "queryBindingExact evidenceBeforeAck",
            "原生列表到查询、确认内容、内存状态和持久化回执的完整对应",
        )
    if name == "skip_remaining_units":
        return ("readinessExact skipSafe skipComplete skipPrefix skipPartition skipCompletedExact stepCommitted cutSafe batchBlocks rejectedBatchRetains",
                "原生名单完整性、文本解析、子调用与令牌来源、序列化保真、回执读取与模型输入的绑定、实际中断点到事务及恢复的映射")
    if name in {"unit_action/skip", "unit_action/fortify"}:
        return ("idleExact activityExact readinessExact",
                "原生身份与命令绑定、活动枚举含义、无操作返回和持久化")
    if name == "unit_action/cancel_explore":
        return ("oneExact scoutCancelExact",
                "命令前资格、探索与取消事件的顺序、双层操作和身份回读到分类字段的绑定及持久化")
    if name == "unit_action/cancel_move":
        return ("idleExact cancelExact",
                "命令前的队列归属与交易路线、原生身份、字段切分和持久化")
    if name in {"unit_action/attack", "city_action/attack", "unit_action/move"}:
        return "idleExact", "空闲状态以外的原生身份、战斗或移动结果、事件时序与持久化"
    if name in {"set_research/tech", "set_research/civic"}:
        return ("authenticExact researchOperation researchReadback",
                "原始目标到生成 Lua 的绑定、未完成或异常分支、完整输出与日志，及跨队列影响")
    if name in special:
        return special[name]
    return "", {
        "write": "原请求、原生目标及效果读回到返回值、异常和持久状态",
        "recovery": "恢复检查点、进程与世界替换、旧请求退役",
        "read": "原生读取、缺失或冲突值到返回字段和证据来源",
        "local": "查询参数、知识数据源与结果集合的等价性",
    }[row["class"]]


def mutations(work, lean, control):
    reject_mutations(
        work,
        lean,
        "Effects",
        "Control",
        control,
        [
            (
                "(!entered) && (audited || failed)",
                "((!entered) && audited || failed)",
                "cancellationExact",
            ),
            ("k != a.id", "k == a.id", "sqlToQueue"),
            (".settled n keys", ".settled n []", "journalStatusExact"),
            ("!(rows.any fun c => replacements.contains c.tool)", "true", "availableExact"),
            ("c.row.old &&\n  (", "!c.row.old &&\n  (", "candidateExact"),
            ("(rows.filter (·.row.orphan)).find?", "(rows.filter (·.row.orphan)).reverse.find?", "firstProbe"),
            ("c.row.old && receipt.isNone", "!c.row.old && receipt.isNone", "adviceAdmitted"),
            ("if x.cancelled then", "if !x.cancelled then", "batchPrefix"),
            ("args[i-1]?", "args[i]?", "fillExact"),
            ("| .ui => some (.ui, code)", "| .ui => some (.core, code)", "routeExact"),
        ],
    )


def reject_mutations(work, lean, module, dependency, generated, cases):
    proof = (Path(__file__).parent / f"{module}.lean").read_text()
    prefix = f"import {dependency}"
    assert proof.startswith(prefix)
    proof = proof.removeprefix(prefix)
    namespace = re.search(r"^namespace (\S+)$", proof, re.MULTILINE)[1]
    for old, new, goal in cases:
        assert generated.count(old) == 1, old
        begin = proof.index("theorem " + goal + " ")
        end = proof.index("\n\n", begin)
        header = generated.replace(old, new) + proof[:begin]
        source = header + proof[begin:end] + f"\nend {namespace}\n"
        (work / "Fault.lean").write_text(source)
        failure = subprocess.run(
            [lean, "Fault.lean"],
            check=False,
            cwd=work,
            env={**os.environ, "LEAN_PATH": str(work)},
            text=True,
            capture_output=True,
        )
        lines = [
            int(n) for n in re.findall(r"Fault.lean:(\d+):\d+: error", failure.stdout)
        ]
        assert (
            failure.returncode == 1
            and lines
            and header.count("\n") < min(lines) <= source.count("\n") - 1
        ), (goal, failure.stdout[:400])
        print("Expected", module, "rejection:", goal)
