"""Extract the two native preflights and the ordinary turn-confirmation path."""

import ast
import json
import re

from effects import match, method, reject_mutations
from guards import translate

from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua.notifications import build_end_turn


def native():
    code = build_end_turn(50, ("CIVILIZATION_SUMERIA", 1, 0), request_token="a" * 32)
    assert code.count("UI.RequestAction(") == 1 and code.count("pcall(preflight,") == 2
    start = code.index("local function preflight(final)")
    install = code.index("local function retireAttempt", start)
    final = code.index("ok,reason=pcall(preflight,true)", install)
    # Callback bodies can mutate all facts between samples. The final gate
    # cannot rely on values acquired before listeners were installed.
    assert "attempt.entered=true" not in code[:final]
    assert "advance.entered=true" not in code[:final]
    assert (
        code[final:].split("advance.returned=UI.RequestAction(")[0].strip()
        == """ok,reason=pcall(preflight,true)
if not ok then reason="UNKNOWN" end
reason=reason or scopeReason()
if reason then retireAttempt(advance);retireAttempt(attempt);retireAttempt(production);stop(reason);return end
attempt.entered=true
advance.entered=true"""
    )
    block = code[start:install].strip()

    def guard(test):
        # For these exact tests "or" chains have no observable side
        # effects except failure of the enclosing pcall, which blocks.
        parts = test.split(" or ")
        terms = {
            "not p": "!x.present",
            "me~=Game.GetLocalPlayer()": "!x.owner",
            "p:IsTurnActive() ~= true": "x.active != .flag true",
            "p:IsTurnActiveComplete() ~= true": "x.complete != .flag true",
            "sent": "x.sent == .flag true",
            "unready": "x.unready == .flag true",
            "processing": "x.processing == .flag true",
            "not allowed": "x.allowed == .flag false",
            "blocker == nil": "!x.blockerKnown",
            "EndTurnBlockingTypes.NO_ENDTURN_BLOCKING == nil": "!x.constantKnown",
            "blocker ~= EndTurnBlockingTypes.NO_ENDTURN_BLOCKING": "!x.equal",
            'type(mode) ~= "number"': "!x.numericMode",
            'type(InterfaceModeTypes.SELECTION) ~= "number"': "!x.numericSelection",
            "final and mode~=InterfaceModeTypes.SELECTION": "(final && !x.selection)",
            'localReadiness.reason~="NONE"': 'luaReason x.blocker x.queued x.tactics.moves x.tactics.attack != .text "NONE"',
            "mismatch": "!x.scope",
        }
        for k in ("processing", "sent", "unready", "allowed"):
            terms[f'type({k}) ~= "boolean"'] = f"!(asBool x.{k}).isSome"
        return " || ".join(terms[part] for part in parts)

    tests = []

    def capture(m):
        tests.append(guard(m[1]))
        return "if GUARD then"

    skeleton = re.sub(
        r"if (.*?) then",
        capture,
        block.split("local ok, reason = pcall(preflight,false)")[0],
    )
    assert (
        skeleton.strip()
        == """local function preflight(final)
    local mismatch = scopeReason()
    if GUARD then return mismatch end
    local p=Players[me]
    if GUARD then return "NOT_READY" end
    local processing, sent, unready, allowed = UI.IsProcessingMessages(), UI.HasSentTurnComplete(), p:CanUnreadyTurn(), UI.CanEndTurn()
    if GUARD then return "UNKNOWN" end
    if GUARD then return "ALREADY_SENT" end
    if GUARD then return "UI_PROCESSING" end
    local blocker = NotificationManager.GetFirstEndTurnBlocking(me)
    if GUARD then return "UNKNOWN" end
    if GUARD then return "BLOCKED" end
    if GUARD then return "CANNOT_END_TURN" end
    local localReadiness=localTurnReadiness(me)
    if GUARD then
        for _,detail in ipairs(localReadiness.details) do print("END_TURN_DETAIL|"..detail) end
        return localReadiness.reason
    end
    local mode = UI.GetInterfaceMode()
    if GUARD then return "UNKNOWN" end
    if GUARD then return "UNKNOWN" end
    return nil
end"""
    )
    assert block.endswith("""local ok, reason = pcall(preflight,false)
if not ok then stop("UNKNOWN"); return end
if reason then stop(reason); return end
reason = scopeReason()
if reason then stop(reason); return end
if UI.GetInterfaceMode() ~= InterfaceModeTypes.SELECTION then
    UI.SetInterfaceMode(InterfaceModeTypes.SELECTION)
end
reason = scopeReason()
if reason then stop(reason); return end""")
    return " &&\n  ".join(f"!({g})" for g in tests)


def congress():
    body = method("end_turn.py", "_check_congress_phase").body
    match(
        body[:4],
        """
rows=await gs.conn.execute_write(build_congress_phase_query())
if any(not row.startswith(("WC_PHASE|","WC_ALLOCATION|")) for row in rows):
    raise ValueError("Unexpected World Congress phase result")
session,stage,turn,receipt=parse_congress_phase(rows)
if expected_turn is not None and turn!=expected_turn:
    if pending and turn==expected_turn+1 and not session and stage=="NONE" and receipt in ("NONE","FINISHED"):
        raise _CongressOneTurnAhead("World Congress phase belongs to the next turn")
    raise ValueError("World Congress phase belongs to another turn")
""",
    )
    idle, label, unknown, voting, answer = body[4:]
    assert (
        isinstance(label, ast.Assign)
        and ast.unparse(label.targets[0]) == "prefix"
        and isinstance(label.value, ast.IfExp)
    )
    assert (
        isinstance(answer, ast.Return)
        and ast.unparse(answer.value.test) == "pending"
        and ast.unparse(answer.value.body) == "None"
        and isinstance(answer.value.orelse, ast.JoinedStr)
    )
    assert all(
        isinstance(x, ast.If)
        and not x.orelse
        and len(x.body) == 1
        and isinstance(x.body[0], ast.Return)
        for x in (idle, unknown, voting)
    )
    assert ast.unparse(idle.body[0]) == "return None"
    assert all(
        ast.unparse(x.body[0].value).startswith("f'{prefix} World Congress")
        for x in [unknown, voting]
    )
    # Admission is evaluated after parse_congress_phase has checked its enums.
    atoms = {"pending": "pending", "session": "c.session"}
    for node in (idle, unknown, voting):
        for cmp in ast.walk(node.test):
            if isinstance(cmp, ast.Compare):
                assert len(cmp.ops) == 1 and isinstance(cmp.left, ast.Name)
                name = cmp.left.id
                assert name in ("stage", "receipt")
                values = ast.literal_eval(cmp.comparators[0])
                if isinstance(cmp.ops[0], ast.Eq):
                    assert isinstance(values, str)
                    values = (values,)
                else:
                    assert isinstance(cmp.ops[0], ast.In) and isinstance(values, tuple)
                atoms[ast.unparse(cmp)] = (
                    "("
                    + " || ".join(f"c.{name} == {json.dumps(s)}" for s in values)
                    + ")"
                )
    return [translate(n.test, atoms) for n in (idle, unknown, voting)]


def extract():
    idle, unknown, voting = congress()
    check_rows()
    final = check_loop()
    return (
        """-- Generated by polling.py
import Turn
namespace Runtime.Poll
open Runtime.Lang

-- ok includes exceptions, also when an earlier call returns no result.
structure Native where
  ok : Bool
  scope : Bool
  present : Bool
  owner : Bool
  active : V
  complete : V
  processing : V
  sent : V
  unready : V
  allowed : V
  blockerKnown : Bool
  constantKnown : Bool
  equal : Bool
  blocker : Option Bool
  queued : Option Bool
  tactics : Tactical
  numericMode : Bool
  numericSelection : Bool
  selection : Bool

def permits (x : Native) (final : Bool) :=
  x.ok &&
  """
        + native()
        + """

-- The scope comparisons occur after the first check, after changing
-- modes and immediately before the sole request site.
def submits (first last : Native) (beforeMode afterMode installed lastScope : Bool) :=
  permits first false && beforeMode && afterMode && installed && permits last true && lastScope

structure Congress where
  clean : Bool
  turn : Nat
  session : Bool
  stage : String
  receipt : String

def clearCongress (pending : Bool) (turn : Nat) (c : Congress) :=
  if !c.clean || c.turn != turn then false else
  if """
        + idle
        + """ then true else
  if """
        + unknown
        + """ then false else
  if """
        + voting
        + ''' then false else pending

def noSession (rows : List String) := rows == ["DIPLOMACY_NONE"]

def noPopup (rows : List String) :=
  let packet := if rows.getLast? == some "'''
        + SENTINEL
        + """" then rows.dropLast else rows
  packet.getLast? == some "INFORMATION_POPUPS|DONE" && packet.dropLast.isEmpty

-- A spy receipt carries a non-travel operation and two optional native
-- integers. The signed event payload has no documented causal meaning.
def reopenSuffix (signed : String → Option Int) (missions : List String) : List String → Bool
  | [] => true
  | [op] => op == "AUTOMATE_EXPLORE"
  | [tag,op,due,raw] =>
    tag == "SPY" && op != "TRAVEL" && missions.contains op &&
      (due == "?" || (signed due).any fun i => decide (0 ≤ i ∧ i ≤ 2147483647)) &&
      (raw == "?" || (signed raw).any fun i => decide (-2147483648 ≤ i ∧ i ≤ 2147483647))
  | _ => false

-- The lexer splits the sole row at every pipe. An unreadable or
-- non-native integer is none. The unit ID must round-trip.
def reopened (number : String → Option Nat) (signed : String → Option Int)
    (missions : List String) (token turn : String)
    (rows : List (List String)) : Option Nat :=
  match rows with
  | [tag :: t :: n :: reason :: unit :: extra] =>
    if [tag,t,n,reason] != ["TURN_REOPENED",token,turn,"ENDTURN_BLOCKING_UNITS"] ||
       !reopenSuffix signed missions extra then none
    else (number unit).filter fun i => decide (i ≤ 4294967295) && toString i == unit
  | _ => none

-- Reading a complete observation is required for this path. Missing
-- local evidence is recorded as a read error by read_turn_status.
abbrev World := String × Int × Nat

structure Sample where
  world : Option World
  turn : Option Nat
  active : V
  complete : V
  processing : V
  errors : Bool
  reason : Local

def Sample.ready (s : Sample) :=
  pyReady (parseFlag (fact s.active)) (parseFlag (fact s.complete))
    (readUI s.processing) s.errors s.reason

-- Decoded rows. parseOK includes tag cardinality, width, word and
-- decimal parsing and error rows. key/seen retain the original spelling.
structure Packet where
  parseOK : Bool
  key : List String
  seen : List (List String)
  world : World
  turn : Nat
  label : Nat

structure Views where
  core : Packet
  ui : Packet
  active : V
  complete : V
  processing : V
  localOK : Bool
  changed : Bool
  turn : Nat
  tactics : Tactical
  blocker : Option Bool
  queued : Option Bool
  moves : Option Bool
  attack : Option Bool
  reason : V

def Packet.valid (p : Packet) :=
  p.parseOK && !(p.seen.any fun x => x != p.key)

-- Positive ready/phase projection for the include_local=true call.
-- For a failed read, unassigned fields are immaterial to positive readiness.
def sample (v : Views) : Sample :=
  let foreignUI := """
        + status_source()
        + """
  let bad := !v.core.valid || v.core.label != v.core.turn || !v.ui.valid || foreignUI ||
    !v.localOK || v.changed || v.turn != v.core.label ||
    !summariesOK v.tactics v.moves v.attack ||
    v.reason != pyReason v.blocker v.queued v.moves v.attack
  ⟨some v.core.world, some v.core.label, v.active, v.complete, v.processing, bad,
    localClass v.blocker v.queued v.moves v.attack⟩

structure Round where
  initial : Sample
  phase : Congress
  diplomacy : List String
  popups : List String
  last : Sample
  invalidated : Bool
  completed : Bool

-- Only ordinary advances. A failed/cancelled probe cannot complete this
-- path. A terminal or same-turn result has a separate return site.
def confirm (world : World) (before : Nat) (r : Round) :=
  let turn := r.initial.turn
  pyAdvance before turn r.initial.ready (r.initial.world == some world) == .flag true &&
    clearCongress true (turn.getD 0) r.phase && noSession r.diplomacy &&
    noPopup r.popups && r.completed && !r.invalidated &&
    """
        + final
        + """

end Runtime.Poll
"""
    )


def check_rows():
    match(
        method("game_lifecycle.py", "visible_information_popups").body[2:],
        """
if lines and lines[-1] == lq.SENTINEL:
    lines = lines[:-1]
if not lines or lines[-1] != "INFORMATION_POPUPS|DONE":
    return None
visible = []
for line in lines[:-1]:
    if not line.startswith("INFORMATION_POPUPS|VISIBLE|"):
        return None
    name=line.split("|",2)[2]
    if name not in INFORMATION_POPUPS or name in visible:
        return None
    visible.append(name)
return visible
""",
    )
    d = method("end_turn.py", "_check_mid_turn_diplomacy")
    match(
        d.body[1:2],
        """
if observed == ["DIPLOMACY_NONE"]:
    return None, False
""",
    )
    assert sum(isinstance(x, ast.Return) for x in ast.walk(d)) == 2
    assert ast.unparse(d.body[5]).startswith("lines = ['Turn paused")
    assert ast.unparse(d.body[-1]) == r"return ('\n'.join(lines), False)"
    match(
        method("end_turn.py", "_parse_reopened").body,
        """
if len(rows)!=1:return None
fields=rows[0].split("|")
if len(fields) not in (5,6,9) or fields[:4]!=["TURN_REOPENED",token,str(turn),"ENDTURN_BLOCKING_UNITS"]:return None
uid=native_integer(fields[4],minimum=0,maximum=2**32-1)
if str(uid)!=fields[4]:return None
if len(fields)==5:return uid,None,None,None
if len(fields)==6:return (uid,fields[5],None,None) if fields[5]=="AUTOMATE_EXPLORE" else None
tag,mission,finish,data1=fields[5:]
if tag!="SPY" or mission=="TRAVEL" or mission not in SPY_OPERATIONS:return None
due=None if finish=="?" else native_integer(finish,minimum=0,maximum=2**31-1)
raw=None if data1=="?" else native_integer(data1,minimum=-(2**31),maximum=2**31-1)
return uid,mission,due,raw
""",
    )
    match(
        method("end_turn.py", "_reopened_outcome").body[:3],
        """
parsed=_parse_reopened(rows,token,turn)
if parsed is None:return None
uid,mission,due,raw=parsed
""",
    )


def check_loop():
    body = method("end_turn.py", "execute").body
    match(body[6:8], """
early_polls=_early_poll_delays()
recheck_congress=False
""")
    protected = body[9]
    (loop,) = protected.body[0].body
    assert isinstance(loop, ast.While) and not loop.orelse and not protected.finalbody
    assert ast.unparse(body[5]).endswith("False, False)")
    match(
        body[10:12],
        """
if self._scope_invalid: return self._scope_error()
if advance_confirmed: return await self._report_advance(gs,turn_before,turn_after)
""",
    )
    assert (
        sum(
            isinstance(n, ast.Name)
            and isinstance(n.ctx, ast.Store)
            and n.id == "advance_confirmed"
            for n in ast.walk(method("end_turn.py", "execute"))
        )
        == 2
    )
    match(
        loop.body[1:2],
        """
with watch_scope(self._invalidate_witness):
    status=await read_turn_status(gs,row_observer=self._observe_rows)
    self.observe(status)
    turn_after,ready=status.observed_turn,status.ready
""",
    )
    # 国会先读到下一回合只能触发复核，不能直接确认或重发请求。
    match(loop.body[5:7], """
if recheck_congress and (turn_after!=turn_before+1 or status.world!=self.world or status.errors):
    return self._congress_unavailable()
advance_ready=turn_after is not None and turn_after>turn_before and ready is True and status.world==self.world
""")
    vote, init, dialog, pop = loop.body[8:12]
    match([init], "dialogue=None")
    for n, condition in [
        (vote, "recheck_congress or advance_ready or timing.due('congress', CONGRESS_PROBE_SECONDS)"),
        (dialog, "advance_ready or timing.due('diplomacy', DIPLOMACY_PROBE_SECONDS)"),
        (
            pop,
            "dialogue or advance_ready or timing.due('information', INFORMATION_PROBE_SECONDS)",
        ),
    ]:
        assert ast.unparse(n.test) == condition and not n.orelse
        if n is vote:
            t, reset = n.body
            match([reset], "recheck_congress=False")
        else:
            (t,) = n.body
        assert isinstance(t, ast.Try) and not t.finalbody and not t.orelse
        if n is vote:
            mismatch, unavailable = t.handlers
            assert ast.unparse(mismatch.type) == "ValueError" and mismatch.name == "exc"
            match(mismatch.body, """
if isinstance(exc,_CongressOneTurnAhead) and turn_after==turn_before:
    recheck_congress=True
    continue
return self._congress_unavailable()
""")
            match(unavailable.body, """
fail()
if advance_ready or recheck_congress:
    return self._outcome("World Congress status unavailable. Run congress show, then turn end to confirm.", status="unknown")
""")
        elif n is dialog:
            # If an advance is possible, any caught probe failure returns.
            for h in t.handlers:
                last = h.body[-1]
                assert isinstance(last, ast.Return) or (
                    ast.unparse(last.test) == "advance_ready"
                    and isinstance(last.body[0], ast.Return)
                )
    (gate,) = vote.body[0].body
    assert (
        ast.unparse(gate.test)
        == "(congress := (await _check_congress_phase(gs, pending=True, expected_turn=turn_after)))"
    )
    assert isinstance(gate.body[0], ast.Return) and not gate.orelse
    match(
        dialog.body[0].body,
        "dialogue=(await _check_mid_turn_diplomacy(gs,'',turn_before))[0]",
    )
    read, shown, missing = pop.body[0].body
    match([read], "popups=await visible_information_popups(gs.conn)")
    assert (
        ast.unparse(shown.test) == "popups"
        and isinstance(shown.body[0], ast.Return)
        and not shown.orelse
    )
    assert ast.unparse(missing.test) == "popups is None"
    (clear,) = missing.orelse
    assert ast.unparse(clear.test) == "advance_ready and (not dialogue)"
    reread, invalid, decision, fail = clear.body
    match(
        [reread, invalid],
        """
with watch_scope(self._invalidate_witness):
    final=await read_turn_status(gs,row_observer=self._observe_rows)
    self.observe(final)
if self._scope_invalid:return self._scope_error()
""",
    )
    assert not decision.orelse
    match(decision.body, "advance_confirmed=True\nbreak")
    match([fail], "fail()")
    return translate(
        decision.test,
        {
            "final.world == self.world": "r.last.world == some world",
            "final.observed_turn == turn_after": "r.last.turn == turn",
            "final.ready is True": "r.last.ready == .flag true",
        },
    )


def status_source():
    _, core, ui, skip, local, ret = method("end_turn.py", "read_turn_status").body
    for t in (core, ui, local):
        assert not t.orelse and not t.finalbody and len(t.handlers) == 1
        assert ast.unparse(t.handlers[0].body[0]).startswith("status.errors.append(")
    match([skip, ret], "if not include_local: return status\nreturn status")
    match(
        local.body,
        "status.local_readiness=await read_local_readiness(gs,status.observed_turn,world=core_world,row_observer=row_observer)",
    )
    match(
        core.body[1:],
        """
core_world,core_turn=_observe_world(lines,status,world_observer,row_observer)
if len(rows:=tagged_parts(lines,"TURN_STATE|")) != 1 or len(rows[0]) != 4:
    raise ValueError("Malformed native turn state")
_,turn,active,complete=rows[0]
if (obs_turn:=native_integer(turn,minimum=0))!=core_turn:raise ValueError("Invalid native turn")
status.observed_turn,status.local_turn_active,status.local_turn_complete=obs_turn,_BOOL.get(active),_BOOL.get(complete)
""",
    )
    match(
        ui.body[1:4],
        """
ui_world,ui_turn=_observe_world(lines,status,world_observer,row_observer)
if len(rows:=tagged_parts(lines,"TURN_UI_READY|")) != 1 or len(rows[0]) != 7:
    raise ValueError("Malformed native UI turn state")
_,turn,ready,sent,can_end,can_unready,mode=rows[0]
""",
    )
    assert (
        not ui.body[4].orelse
        and len(ui.body[4].body) == 1
        and isinstance(ui.body[4].body[0], ast.Raise)
    )
    mismatch = translate(
        ui.body[4].test,
        {
            "native_integer(turn, minimum=0) != status.observed_turn": "v.ui.label != v.core.label",
            "ui_turn != status.observed_turn": "v.ui.turn != v.core.label",
            "ui_world != core_world": "v.ui.world != v.core.world",
        },
    )
    match(
        ui.body[5:8],
        """
status.ui_processing = {"1":False,"0":True}.get(ready)
status.has_sent_turn_complete,status.can_end_turn,status.can_unready_turn = _BOOL.get(sent),_BOOL.get(can_end),_BOOL.get(can_unready)
status.interface_mode,status.world=None if mode=="?" else int(mode),core_world
""",
    )
    match(
        method("end_turn.py", "_world_observation").body[:5],
        """
records=tagged_parts(rows,"TURN_WORLD|")
if len(records)!=1 or len(records[0])!=5:raise ValueError("Native world identity unavailable")
_,civ,seed,player,turn=records[0]
seen=tagged_parts(rows,"TURN_WORLD_SEEN|")
if any(row[1:]!=records[0][1:] for row in seen) or any(row.startswith(("ERR:","MAYBE:","Error:")) for row in rows):
    raise ValueError("Contradictory native world evidence")
""",
    )
    match(
        method("end_turn.py", "read_local_readiness").body[4:],
        """
if any(row.startswith("TURN_WORLD_SEEN|") for row in rows):
    raise ValueError("World changed or was unavailable during local readiness")
if rows and rows[-1]==lq.SENTINEL: rows=rows[:-1]
headers=tagged_parts(rows,"TURN_LOCAL|")
if len(headers)!=1 or rows.count("TURN_LOCAL_DONE")!=1 or rows[-1]!="TURN_LOCAL_DONE" or any(s.startswith(("ERR:","MAYBE:","Error:")) for s in rows):
    raise ValueError("Native local-turn readiness unavailable")
_,turn,reason,*fields=headers[0]
if native_integer(turn,minimum=0)!=expected_turn or reason not in LOCAL_ACTION_REASONS | {"NONE","READINESS_UNKNOWN"}:
    raise ValueError("Native local-turn readiness does not match the observed turn")
values=dict(f.split("=",1) for f in fields)
if set(values)!=set(LOCAL_READINESS_FACTS) or len(fields)!=len(values) or any(v not in {"0","1","?"} for v in values.values()):
    raise ValueError("Malformed native local-turn readiness")
facts={k:_BOOL.get(v) for k,v in values.items()}
if facts["units_have_moves"] is not _turn_all(facts["auto_end_turn"],facts["allow_tactical_commands"],facts["first_ready_unit_present"]) or facts["city_range_attack"] is not _turn_all(facts["city_range_turn_blocking"],facts["allow_tactical_commands"],facts["city_range_notification"]):
    raise ValueError("Local readiness summary conflicts with native observations")
if reason!=_local_reason(facts["native_blocker"],facts["queued_move_current"],facts["units_have_moves"],facts["city_range_attack"]):
    raise ValueError("Local readiness reason conflicts with native fields")
return LocalTurnReadiness(reason,facts,tagged_values(rows,"TURN_LOCAL_DETAIL|"))
""",
    )
    return mismatch


def mutations(work, lean, generated):
    reject_mutations(
        work,
        lean,
        "Poll",
        "Polling",
        generated,
        [
            ("x.allowed == .flag false", "x.allowed == .flag true", "preflightLive"),
            ("permits last true", "permits first true", "nativeSend"),
            ("c.turn != turn", "c.turn < turn", "inactiveExact"),
            (
                '(c.receipt == "REGISTERED") && (!pending)',
                '(c.receipt == "REGISTERED") && pending',
                "inactiveExact",
            ),
            (
                'rows == ["DIPLOMACY_NONE"]',
                'rows.contains "DIPLOMACY_NONE"',
                "emptyDiplomacy",
            ),
            ("packet.dropLast.isEmpty", "true", "emptyPopup"),
            ("i ≤ 4294967295", "i ≤ 4294967296", "reopenExact"),
            ('op == "AUTOMATE_EXPLORE"', 'op != "AUTOMATE_EXPLORE"', "reopenExact"),
            ('op != "TRAVEL"', 'op == "TRAVEL"', "reopenExact"),
            ("-2147483648 ≤ i", "-2147483649 ≤ i", "reopenExact"),
            (
                "r.last.ready == .flag true",
                "r.initial.ready == .flag true",
                "confirmationWindow",
            ),
            ("v.ui.world != v.core.world", "v.ui.world != v.ui.world", "sameReadExact"),
            ("!v.localOK || v.changed", "!v.localOK && v.changed", "sameReadExact"),
        ],
    )
