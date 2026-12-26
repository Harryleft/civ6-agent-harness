"""Extract the typed native observations used by unit and combat readback."""

import ast
import json
import re

import skip_journal
from effects import match, method, reject_mutations
from lupa.lua51 import LuaRuntime

from civ_mcp.lua import cities, units


def replay():
    vm = LuaRuntime()
    for code, expected in (
        ("return true", "true"),
        ("return false", "false"),
        ('return "false"', "unknown"),
        ("return 0", "unknown"),
        ("return nil", "unknown"),
        ("return", "unknown"),
        ("return nil,false", "unknown"),
        ("return false,true", "false"),
        ("error('busy')", "unknown"),
        (
            'return setmetatable({},{__tostring=function() return "false" end})',
            "unknown",
        ),
    ):
        script = "local UI={IsGameCoreBusy=function() " + code + " end}\n"
        assert (
            vm.execute(script + units._LUA_CORE_BUSY + "return coreBusyText()")
            == expected
        ), code
    print(
        "10 Lua core status observations, including nil, extra returns and __tostring"
    )


def extract():
    # Match complete scalar functions and both Python consumers. The
    # caller supplies framing, lexical decoding and world/identity guards.
    assert units._LUA_UNIT_READINESS.strip() == (
        "local function unitReady(unit) local ok,v=pcall(function() return unit:IsReadyToMove() end); "
        'if ok and type(v)=="boolean" then return v end; return nil end'
    )
    yes, no, other = re.fullmatch(
        r"""local function coreBusyText\(\)
 local ok,v=pcall\(function\(\) return UI.IsGameCoreBusy\(\) end\)
 if ok and type\(v\)=="boolean" then return v and ("\w+") or ("\w+") end
 return ("\w+")
end""",
        units._LUA_CORE_BUSY.strip(),
    ).groups()
    for code, count in [
        (units.build_unit_position_query(1, 2, 3), 1),
        (units.build_attack_followup_query(2, 3, 1), 2),
        (cities.build_city_attack_followup(1, 2, 3, "t"), 1),
        (units.build_cancel_unit_move_query(1, "t"), 1),
        (units.build_unit_readiness_query(1, "skip", "t"), 1),
    ]:
        assert code.count(units._LUA_CORE_BUSY) == 1
        assert code.count("coreBusyText()") == count + 1
    # 用带代次的完整编号核对槽位查询，读回仍必须匹配原始单位和命令。
    ready = units.build_unit_readiness_query(65537, "fortify", "t")
    assert """local function scopeInteger(value)
 return type(value)=="number" and value==value and math.abs(value)<math.huge and value==math.floor(value)
end""" in ready
    prefix = units.W_CORE + units._LUA_CORE_BUSY + units._LUA_UNIT_READINESS
    activity = re.fullmatch(
        r"""local me=Game\.GetLocalPlayer\(\); local r,u=__civmcpReadinessRequest,UnitManager\.GetUnit\(me,1\)
if r and r\.token=="t" and r\.kind=="fortify" and r\.returned==true and sameScope\(r\)
 and u and u:GetOwner\(\)==me and r\.id==u:GetID\(\) then
 local busy=coreBusyText\(\)
 local matched,observed=pcall\(function\(\)
  local expected
  if r\.kind=="skip" then expected=ActivityTypes\.ACTIVITY_(\w+)
  elseif r\.kind=="fortify" then expected=ActivityTypes\.ACTIVITY_(\w+) end
  local actual=UnitManager\.GetActivityType\(u\)
  if scopeInteger\(expected\) and actual==expected then return true end
  -- [^\n]*
  if r\.started~=true or not scopeInteger\(actual\) then return false end
  return actual==ActivityTypes\.ACTIVITY_(\w+) or actual==ActivityTypes\.ACTIVITY_(\w+)
   or \(r\.label==("\w+") and actual==ActivityTypes\.ACTIVITY_(\w+)\)
 end\)
 if matched and observed==true then
  if busy=="false" and unitReady\(u\)==false then wRetire\(r\) end
  print\("READINESS\|"\.\.r\.token\.\."\|"\.\.r\.owner\.\."\|"\.\.r\.id\.\."\|ready:"\.\.tostring\(unitReady\(u\)\)\.\."\|busy:"\.\.busy\.\."\|result:"\.\.r\.label\)
 else
  local ok,act=pcall\(function\(\) return UnitManager\.GetActivityType\(u\) end\)
  print\("READINESS_OBSERVED\|activity:"\.\.tostring\(ok and act\)\.\."\|started:"\.\.tostring\(r\.started==true\)\.\."\|ready:"\.\.tostring\(unitReady\(u\)\)\)
 end
end
print\("---END---"\)""",
        ready.removeprefix(prefix).strip(),
    )
    assert activity, "单位就绪查询已变更，请复核活动状态和原生事件条件"
    hold, sleep, operation, waiting, label, sentry = activity.groups()
    activities = {"HOLD": "hold", "SLEEP": "sleep", "OPERATION": "operation", "SENTRY": "sentry"}
    cancel = units.build_cancel_unit_move_query(1, "t")
    assert (
        """ local busy=coreBusyText()
 local known,tgt=pcall(function() return UnitManager.GetQueuedDestination(u) end)
 print("CANCEL_MOVE|"..r.token.."|"..me.."|"..r.id.."|from:"..r.x..","..r.y.."|now:"..u:GetX()..","..u:GetY()
  .."|queue:"..(known and tgt==nil and "none" or "unknown").."|busy:"..busy.."|entered:true")
end"""
        in cancel
    )
    ready_body = method("lua/units.py", "confirm_unit_readiness").body
    fields = ready_body[2].test.values[-1].comparators[0]
    want_ready, want_busy = map(json.dumps, ast.literal_eval(fields))
    fields.elts = [ast.Constant("ready:false"), ast.Constant("busy:false")]
    match(
        ready_body,
        """
matched = [row.split("|") for row in rows if row.startswith("READINESS|")]
if len(matched) != 1 or len(r := matched[0]) != 7: return None
if r[1] != token or r[2] != str(owner) or not _matches_unit_id(r[3], unit_id) or r[4:6] != ["ready:false", "busy:false"]: return None
if not r[6].startswith("result:") or kind not in ("skip", "fortify"): return None
label = r[6].removeprefix("result:")
return f"{label}|unit:{r[3]}|ready:false" if label in ({"SKIPPED"} if kind == "skip" else {"FORTIFIED", "SLEEPING"}) else None
""",
    )
    match(
        method("lua/units.py", "confirm_cancel_move").body,
        """
matched = [row.split("|") for row in rows if row.startswith("CANCEL_MOVE|")]
if len(matched) != 1 or len(r := matched[0]) != 9: return None
if (r[1] == token and r[2] == str(owner) and _matches_unit_id(r[3], unit_id)
        and re.fullmatch(r"from:[0-9]+,[0-9]+", r[4]) and r[5] == r[4].replace("from:", "now:", 1) and r[6:] == ["queue:none", "busy:false", "entered:true"]):
    return f"MOVE_CANCELLED|unit:{r[3]}|at:{r[4][5:]}|Position retained; choose the next unit intent separately."
return None
""",
    )
    match(
        method("lua/scout_cancel.py", "confirm").body,
        """
row = one_row(rows, "SCOUT_CANCEL_OBSERVED|", 5)
if not row or row[1:] != [token, str(data["unit_id"]), str(data["x"]), str(data["y"])]:
    return None
try:
    core = unit_status.parse_scout_operation([line for line in rows if line.startswith("SCOUT_OPERATION|")], data)
except ValueError:
    return None
if not core["auto_exploring"] and not core["has_pending_operations"]:
    return f'EXPLORATION_CANCELLED|unit:{data["unit_id"]}|at:{data["x"]},{data["y"]}|no pending operation'
""",
    )
    return f"""-- Generated by signals.py
import Turn
import Business
import Receipt
namespace Runtime.Signals
open Runtime.Lang Runtime.Business

abbrev Returns := Option (List V)
def coreText (raw : Returns) : String :=
  match readBoolean raw with
  | .flag b => if b then {yes} else {no}
  | _ => {other}

def readyText (raw : Returns) : String :=
  match readBoolean raw with
  | .flag b => if b then "ready:true" else "ready:false"
  | _ => "ready:nil"

-- Project only integral native activity codes. Missing, invalid, and
-- exceptional observations have no code. Preserve signed native enums.
inductive Kind where | skip | fortify deriving DecidableEq
structure Activities where
  hold : Option Int
  sleep : Option Int
  operation : Option Int
  sentry : Option Int
  observed : Option Int
  started : Bool

def matched (k : Kind) (a : Activities) (label : String) : Bool :=
  let want := if k == .skip then a.{activities[hold]} else a.{activities[sleep]}
  match a.observed with
  | some n => want == some n ||
      (a.started && (a.{activities[operation]} == some n || (a.{activities[waiting]} == some n ||
        (label == {label} && a.{activities[sentry]} == some n))))
  | _ => false

structure Binding where
  rows : Nat
  width : Nat
  token : String
  owner : String
  canonical : Bool
  id : Nat
  requested : Nat

def bound (r : Binding) (token owner : String) (n : Nat) : Bool :=
  r.rows == 1 && r.width == n && r.token == token && r.owner == owner &&
    pythonUnit r.canonical r.id r.requested

def readiness (k : Kind) (a : Activities) (r : Binding) (token owner : String)
    (ready busy : Returns) (label : String) : Bool :=
  matched k a label && bound r token owner 7 &&
    readyText ready == {want_ready} && ("busy:" ++ coreText busy) == {want_busy} &&
    (if k == .skip then label == "SKIPPED" else label == "FORTIFIED" || label == "SLEEPING")

def cleared : Returns → Bool
  | none => false
  | some xs => xs.headD .absent == .absent

-- The coordinate lexer supplies the two canonical digit pairs; equality
-- compares their original text, including any leading zeroes.
def cancelled (r : Binding) (token owner : String) (busy queue : Returns)
    (digits : Bool) (origin now : String) : Bool :=
  bound r token owner 9 && digits && now == origin && cleared queue && coreText busy == "false"

def scoutCancelled (lines : List Line) (token unitId x y : String)
    (exploring pending : Option Bool) : Bool :=
  decide (readOne lines (· == 5) = some ["SCOUT_CANCEL_OBSERVED", token, unitId, x, y]) &&
    exploring == some false && pending == some false

{roster()}
end Runtime.Signals
"""


def mutations(work, lean, generated):
    reject_mutations(
        work,
        lean,
        "Units",
        "Signals",
        generated,
        [
            ('| _ => "unknown"', '| _ => "false"', "idleExact"),
            ('| _ => "ready:nil"', '| _ => "ready:false"', "notReadyExact"),
            ("a.hold else a.sleep", "a.sleep else a.hold", "activityExact"),
            ("a.started &&", "true &&", "activityExact"),
            ('label == "FORTIFIED" && a.sentry', 'label == "SLEEPING" && a.sentry', "activityExact"),
            ("r.rows == 1", "r.rows != 1", "boundUnit"),
            ("matched k a label && bound", "matched k a label || bound", "readinessExact"),
            ("| none => false", "| none => true", "destinationExact"),
            ("now == origin", "now != origin", "cancelExact"),
            ("exploring == some false", "exploring == some true", "scoutCancelExact"),
            ("pending == some false", "pending != some true", "scoutCancelExact"),
            ("n > 4294967295", "n > 4294967296", "rosterExact"),
            (
                "actual != requested",
                "actual % 65536 != requested % 65536",
                "pinnedExact",
            ),
            ('(v.field "version") 1', '(v.field "version") 2', "skipCompletedExact"),
            (
                '(d.field "submitted").isFlag true',
                '(d.field "submitted").isFlag false',
                "skipCompletedExact",
            ),
            ('k.sameText "unit"', 'k.sameText "city"', "rightUnitExact"),
            ("x.pending || !complete", "x.pending && !complete", "proceedExact"),
            ("if !proceed n (reply n)", "if proceed n (reply n)", "skipComplete"),
            ("n :: rest.called", "rest.called", "skipPrefix"),
        ],
    )


def roster():
    body = method("game_state.py", "skip_remaining_units").body
    compare = body[6].test.values[0].args[0].elt
    limit = ast.literal_eval(compare.comparators[0])
    compare.comparators[0] = ast.Constant(4294967295)
    match(
        body,
        r"""
if blocked := await self._action_gate(): return blocked
if isinstance(scope := await self._actions.prepare_scope(self._game_identity), str): return scope
try: lines = await self._query(scope.guard(lq.build_skip_remaining_units()))
except (OSError, TimeoutError, LuaError) as exc: return f"Error: READINESS_UNKNOWN|Candidate query failed: {exc}; no units submitted"
if not lines or not lines[-1].startswith("OK:READY_UNITS|"):
    return preparation_refusal(lines)
candidates = []
for line in lines[:-1]:
    if not (match := re.fullmatch(r"READY_UNIT\|(0|[1-9][0-9]{0,9})", line)):
        return preparation_refusal(lines)
    candidates.append(int(match[1]))
if (any(uid > 0xFFFFFFFF for uid in candidates)
        or len(candidates) != len({uid % 65536 for uid in candidates})
        or lines[-1] != "OK:READY_UNITS|" + ",".join(map(str, candidates))):
    return preparation_refusal(["ERR:READINESS_UNKNOWN|Malformed candidate list; no units submitted"])
results, outcomes, completed = [], [], []
candidates.sort()
checkpoint_skips(candidates, outcomes)
for uid in candidates:
    result = await self._set_unit_readiness(uid, "skip", scope=scope)
    results.append(f"unit:{uid}|{result}")
    outcome = result.outcome if isinstance(result, ResultText) else None
    outcomes.append({"unit_id": uid, "outcome": outcome})
    complete = skip_completed(uid, outcome)
    if self._actions.view is not None or not complete:
        uncertain = self._actions.view is not None or (outcome is not None and outcome.get("status") != "not_submitted")
        return ResultText("SKIP_BATCH_STOPPED|" + "\n".join(results), kind="action",
                          status="unknown" if uncertain else "stopped",
                          data={"action": "skip_remaining_units", "completed_units": completed, "stopped_unit": uid, "results": outcomes})
    completed.append(uid)
    checkpoint_skips(candidates, outcomes)
complete_submission(current_journal_id())
return ResultText(f"SKIPPED|{len(candidates)} candidates checked" + ("\n" + "\n".join(results) if results else ""),
                  kind="action", status="confirmed", data={"action": "skip_remaining_units", "completed_units": completed, "results": outcomes})
""",
    )
    (send,) = method("game_state.py", "_set_unit_readiness").body
    (builder,) = [k.value for k in send.value.value.keywords if k.arg == "build_submit"]
    assert (
        ast.unparse(builder)
        == "lambda t: lq.build_skip_unit(unit_index, t, exact_id=scope is not None) if kind == 'skip' else lq.build_fortify_unit(unit_index, t)"
    )
    match(
        method("lua/units.py", "build_skip_unit").body,
        'return _build_readiness_action(unit_index, "skip", witness_token, exact_id=exact_id)',
    )
    action = method("lua/units.py", "_build_readiness_action").body
    match(
        action[:1],
        '''identity = f"unit:GetID()~={unit_index}" if exact_id else f"unit:GetID()%65536~={unit_index % 65536}"''',
    )
    assert len(action) == 3
    for n in [0, 1, 65535, 65536, 4294967295]:
        src = units.build_skip_unit(n, exact_id=True)
        guard = f"if unit:GetOwner()~=me or unit:GetID()~={n} then "
        assert src.count(guard) == 1 and src.count("UnitManager.RequestOperation(") == 1
        assert src.index(guard) < src.index("UnitManager.RequestOperation(")
    return f"""
-- The lexer supplies canonical decimal syntax and footer equality.
def rosterOK (ids : List Nat) (lexical footer : Bool) : Bool :=
  lexical && !ids.any (fun n => decide (n > {limit})) &&
    decide (ids.map (· % 65536)).Nodup && footer

def pinned (me owner requested actual : Nat) : Bool :=
  !(owner != me || actual != requested)

{skip_journal.child()}

structure Reply where
  outcome : Runtime.Data.Value
  pending : Bool

def proceed (n : Nat) (x : Reply) : Bool :=
  let complete := skipCompleted n x.outcome
  !(x.pending || !complete)

structure Progress where
  called : List Nat
  done : List Nat
  stopped : Option Nat

-- Each id is unique after preflight, so the actual sequence of replies
-- on a terminating execution can be indexed by id, including noops.
def runSkips (reply : Nat → Reply) : List Nat → Progress
  | [] => ⟨[],[],none⟩
  | n :: ns =>
    if !proceed n (reply n) then ⟨[n],[],some n⟩ else
    let rest := runSkips reply ns
    ⟨n :: rest.called,n :: rest.done,rest.stopped⟩

def skipCalls (ids : List Nat) (lexical footer : Bool) (reply : Nat → Reply) : List Nat :=
  if rosterOK ids lexical footer then (runSkips reply ids.mergeSort).called else []
"""
