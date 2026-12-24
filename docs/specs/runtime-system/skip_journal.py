"""Translate the skip child result, checkpoint comparison and SQL ownership tests."""

import ast

from effects import match, method
from guards import translate


def child():
    fn = method("_runtime_helpers.py", "skip_completed")
    assert ast.get_docstring(fn) and not fn.decorator_list
    header, data, payload, entity, identity, success, noop = fn.body[1:]
    match([data, entity], "data=outcome.get('data')\nentity=data.get('entity')")
    for branch in (header, payload, identity):
        assert isinstance(branch, ast.If) and not branch.orelse
        match(branch.body, "return False")
    # The type check makes list equality exact on the numeric field even
    # though Python treats both a float and a bool as equal to some ints.
    match(
        [identity],
        "if entity != ['unit', uid] or type(entity[1]) is not int: return False",
    )
    assert not success.orelse
    (yes,) = success.body
    assert isinstance(yes, ast.Return) and isinstance(noop, ast.Return)
    atoms = {
        "isinstance(outcome, dict)": "v.isObject",
        "is_int(outcome.get('version'), 1, 1)": '(intField (v.field "version") 1)',
        "outcome.get('kind') != 'action'": '(!(v.field "kind").sameText "action")',
        "'code' not in outcome": '(!v.has "code")',
        "outcome['code'] is not None": '(!(v.field "code").isNull)',
        "isinstance(data, dict)": "d.isObject",
        "data.get('action') != 'skip'": '(!(d.field "action").sameText "skip")',
        "outcome.get('status') == 'confirmed'": '(v.field "status").sameText "confirmed"',
        "data.get('submitted') is True": '(d.field "submitted").isFlag true',
        "data.get('noop', False) is False": '(defaultFalse d "noop")',
        "is_hex32(data.get('request_id'))": '((stringKey (d.field "request_id")).any hex32)',
        "outcome.get('status') == 'not_submitted'": '(v.field "status").sameText "not_submitted"',
        "data.get('noop') is True": '(d.field "noop").isFlag true',
        "data.get('submitted', False) is False": '(defaultFalse d "submitted")',
    }
    return f"""
open Runtime.Data

def intField (v : Value) (n : Nat) := v.isInt && v.number == (n : Int)
def defaultFalse (d : Value) (key : String) := !d.has key || (d.field key).isFlag false

def rightUnit (e : Value) (n : Nat) : Bool :=
  match e with
  | .array [k, i] => k.sameText "unit" && intField i n
  | _ => false

def skipCompleted (n : Nat) (v : Value) : Bool :=
  if {translate(header.test, atoms)} then false else
  let d := v.field "data"
  if {translate(payload.test, atoms)} then false else
  if !rightUnit (d.field "entity") n then false else
  if {translate(success.test, atoms)} then {translate(yes.value, atoms)}
  else {translate(noop.value, atoms)}
"""


def extract():
    (tracker,) = [
        n
        for n in ast.walk(method("server.py", "_logged"))
        if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "tracker"
    ]
    match(
        [tracker],
        """tracker=SubmissionTracker(journal_id,journal.submitting if journal is not None else None,
       on_skip=journal.checkpoint_skips if journal_id is not None and tool_name=="skip_remaining_units" else None)""",
    )
    match(
        method("submission.py", "checkpoint_skips").body,
        """
t=_current.get()
if t is not None and t.journal_id is not None and t.on_skip is not None:
    t.on_skip(t.journal_id,units,completed)
""",
    )
    match(
        method("runtime_journal.py", "valid_skip_units").body,
        """
return (isinstance(units,list) and all(is_int(uid,0,0xffffffff) for uid in units)
  and units==sorted(units) and len({uid%65536 for uid in units})==len(units))
""",
    )
    match(
        method("runtime_journal.py", "valid_skip_prefix").body,
        """
if not valid_skip_units(units) or not isinstance(results,list) or len(results)>len(units):
    return False
return all(isinstance(step,dict) and type(step.get("unit_id")) is int and step["unit_id"]==uid
           and skip_completed(uid,step.get("outcome")) for uid,step in zip(units,results))
""",
    )
    body = method("runtime_journal.py", "checkpoint_skips").body
    sql = [
        n.value
        for n in ast.walk(ast.Module(body=body, type_ignores=[]))
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and n.value.startswith("UPDATE pending")
    ]
    first, more = sql
    match(
        body,
        f"""
if not valid_skip_prefix(units,completed): raise ValueError('Invalid skip checkpoint')
roster=dumps_json(units,compact=True)
results=dumps_json(completed,compact=True,sort_keys=True)
try:
    with self._db:
        if not completed:
            changed=self._db.execute({first!r},(roster,results,journal_id,self.epoch))
        else:
            previous=dumps_json(completed[:-1],compact=True,sort_keys=True)
            changed=self._db.execute({more!r},(results,journal_id,self.epoch,roster,previous))
        if changed.rowcount!=1: raise ValueError('Skip checkpoint does not follow the current batch')
except sqlite3.Error as exc:
    raise ValueError('Cannot persist skip checkpoint') from exc
""",
    )

    def where(stmt, setting):
        start, tests = stmt.split(" WHERE ")
        if start != "UPDATE pending SET " + setting:
            raise ValueError(start)
        atoms = {
            "id=?": "r.id == id",
            "epoch=?": "r.epoch == epoch",
            "tool='skip_remaining_units'": "r.batch",
            "retired_by IS NULL": "r.active",
            "state='recorded'": 'r.state == "recorded"',
            "state='submitting'": 'r.state == "submitting"',
            "skip_units IS NULL": "r.plan.isNone",
            "skip_results IS NULL": "r.results.isNone",
            "skip_units=?": "r.plan == some plan",
            "skip_results=?": "r.results == some previous",
        }
        clauses = tests.split(" AND ")
        if [x for x in clauses if "?" in x] != ["id=?", "epoch=?"] + (
            [] if stmt == first else ["skip_units=?", "skip_results=?"]
        ):
            raise ValueError(clauses)
        return " && ".join(atoms[x] for x in clauses)

    return f"""-- Generated by skip_journal.py
import Units
import JournalTrace
import Composition
namespace Runtime.Skip
open Runtime.Data Runtime.Signals

-- Typed list inputs after the list/int guards, on JSON values.
def validPrefix (ns : List Nat) (steps : List Value) :=
  ns.all (fun i => decide (i ≤ 4294967295)) && ns == ns.mergeSort &&
  decide (ns.map (· % 65536)).Nodup && decide (steps.length ≤ ns.length) &&
  (ns.zip steps).all fun (i,s) => s.isObject && intField (s.field "unit_id") i &&
    skipCompleted i (s.field "outcome")

structure Slot where
  id : Nat
  epoch : Nat
  batch : Bool
  active : Bool
  state : String
  plan : Option String
  results : Option String

-- Database text equality, without any injectivity assumption on JSON.
def eligible (r : Slot) (id epoch : Nat) (first : Bool) (plan previous : String) : Bool :=
  if first then {where(first, "skip_units=?, skip_results=?")}
  else {where(more, "skip_results=?")}

def persist (r : Slot) (id epoch : Nat) (ns : List Nat) (steps : List Value)
    (roster : List Nat → String) (encode : List Value → String) (commit : Bool) : Slot × Bool :=
  if validPrefix ns steps &&
    eligible r id epoch steps.isEmpty (roster ns) (encode steps.dropLast) && commit then
    ({{r with plan := if steps.isEmpty then some (roster ns) else r.plan, results := some (encode steps)}},true)
  else (r,false)

-- A cut before a call, while waiting for its result, before a successful
-- commit (including a rollback), or after that commit. "called" counts
-- child entries, not native sends. Failed preflight has zero child entries.
inductive Cut where
  | before | waiting | rollback | after | normal
  deriving DecidableEq

structure Trace where
  called : List Nat
  durable : List Nat
  confirmed : Bool

def trace (reply : Nat → Reply) (cut : Nat → Cut) : List Nat → Trace
  | [] => ⟨[],[],true⟩
  | n :: ns =>
    if cut n == .before then ⟨[],[],false⟩ else
    if cut n == .waiting || !proceed n (reply n) || cut n == .rollback then ⟨[n],[],false⟩ else
    if cut n == .after then ⟨[n],[n],false⟩ else
    let rest := trace reply cut ns
    ⟨n :: rest.called,n :: rest.durable,rest.confirmed⟩
{delivery()}
end Runtime.Skip
"""


def mutations(work, lean, generated):
    from effects import reject_mutations

    reject_mutations(
        work,
        lean,
        "Skip",
        "Checkpoints",
        generated,
        [
            (
                "(key row).number != (key v).number",
                "(key row).number == (key v).number",
                "envelopeExact",
            ),
            ("actual.take n", "actual.take (n + 1)", "alignedExact"),
            ("(actual.length != n + 1)", "(actual.length != n + 2)", "endingExact"),
            (
                '!row.has "skip_progress" ||',
                'row.has "skip_progress" ||',
                "signedExact",
            ),
            ("steps.length ≤ ns.length", "steps.length < ns.length", "prefixChecked"),
            (
                "r.results == some previous",
                "r.results != some previous",
                "eligibleExact",
            ),
            ('r.state == "recorded"', 'r.state == "submitting"', "eligibleExact"),
            ("&& commit then", "&& !commit then", "stepCommitted"),
            ("|| cut n == .rollback", "|| cut n == .normal", "rollbackStops"),
        ],
    )


def delivery():
    retire, loop = method("runtime_journal.py", "check_skip_delivery").body
    match([retire], "if receipt.get('retirement_reason') is not None: return")
    assert isinstance(loop, ast.For) and not loop.orelse
    assert (
        ast.unparse(loop.target) == "row"
        and ast.unparse(loop.iter) == "receipt['requests']"
    )
    bypass, unpack, header, lists, prefix, payload, compare, finish = loop.body
    match(
        [bypass, unpack, lists, payload],
        """
if 'skip_progress' not in row: continue
progress,outcome=row['skip_progress'],receipt.get('outcome')
units,results=progress.get('candidates'),progress.get('results')
data,n=outcome.get('data'),len(results)
""",
    )
    assert isinstance(finish, ast.If) and ast.unparse(finish.test) == "n == len(units)"
    (full,) = finish.body
    stopped, last, refused = finish.orelse
    match([last], "last=data['results'][n]")
    for branch in (header, prefix, compare, full, stopped, refused):
        assert isinstance(branch, ast.If) and not branch.orelse
        (error,) = branch.body
        assert (
            isinstance(error, ast.Raise)
            and not error.cause
            and isinstance(error.exc, ast.Call)
        )
        match(
            [error],
            "raise ValueError(" + repr(ast.literal_eval(error.exc.args[0])) + ")",
        )
    atoms = {
        "row.get('tool') != 'skip_remaining_units'": '(!(row.field "tool").sameText "skip_remaining_units")',
        "receipt.get('tool') != 'skip_remaining_units'": '(!(v.field "tool").sameText "skip_remaining_units")',
        "row['journal_id'] != receipt['journal_id']": "((key row).number != (key v).number)",
        "isinstance(progress, dict)": "p.isObject",
        "isinstance(outcome, dict)": "o.isObject",
        "is_int(outcome.get('version'), 1, 1)": '(intField (o.field "version") 1)',
        "outcome.get('kind') != 'action'": '(!(o.field "kind").sameText "action")',
        "outcome.get('code', False) is not None": '(!(o.has "code" && (o.field "code").isNull))',
        "valid_skip_prefix(units, results)": "(typedPlan p && validPrefix ns steps)",
        "isinstance(data, dict)": "d.isObject",
        "data.get('action') != 'skip_remaining_units'": '(!(d.field "action").sameText "skip_remaining_units")',
        "dumps_json(data.get('completed_units')) != dumps_json(units[:n])": '(json (d.field "completed_units") != ids)',
        "dumps_json(progress.get('completed_units')) != dumps_json(units[:n])": '(json (p.field "completed_units") != ids)',
        "isinstance(data.get('results'), list)": '(d.field "results").isArray',
        "dumps_json(data['results'][:n], sort_keys=True) != dumps_json(results, sort_keys=True)": "(sortedJSON (.array (actual.take n)) != sortedJSON (.array steps))",
        "row.get('state') == 'recorded'": '(row.field "state").sameText "recorded"',
        "units": "(!ns.isEmpty)",
        "outcome.get('status') != 'confirmed'": '(!(o.field "status").sameText "confirmed")',
        "'stopped_unit' in data": 'd.has "stopped_unit"',
        "len(data['results']) != n": "(actual.length != n)",
        "outcome.get('status') != 'stopped'": '(!(o.field "status").sameText "stopped")',
        "type(data.get('stopped_unit')) is not int": '(!(d.field "stopped_unit").isInt)',
        "data['stopped_unit'] != units[n]": '((d.field "stopped_unit").number != (next : Int))',
        "len(data['results']) != n + 1": "(actual.length != n + 1)",
        "isinstance(last, dict)": "last.isObject",
        "type(last.get('unit_id')) is not int": '(!(last.field "unit_id").isInt)',
        "last['unit_id'] != units[n]": '((last.field "unit_id").number != (next : Int))',
        "isinstance(last.get('outcome'), dict)": '(last.field "outcome").isObject',
        "last['outcome'].get('status') != 'not_submitted'": '(!((last.field "outcome").field "status").sameText "not_submitted")',
        "skip_completed(units[n], last['outcome'])": '(skipCompleted next (last.field "outcome"))',
    }

    def guard(branch):
        return translate(branch.test, atoms)

    return f"""
-- Strictly decoded dictionaries after valid_delivery (integer journal ids).
-- Ordinary JSON and sorted-key JSON are separate functions. The proof
-- compares their outputs and does not assume either encoding is injective.
def typedPlan (p : Value) :=
  (p.field "candidates").isArray && (p.field "results").isArray &&
  (p.field "candidates").items.all (fun i => atLeast i 0)

def rosterOf (p : Value) := (p.field "candidates").items.map (fun i => i.number.toNat)
def resultsOf (p : Value) := (p.field "results").items
def idsOf (p : Value) := Value.array ((p.field "candidates").items.take (resultsOf p).length)

def envelope (v row : Value) :=
  let p := row.field "skip_progress"
  let o := v.field "outcome"
  !{guard(header)}

def aligned (json sortedJSON : Value → String) (row p d : Value) :=
  let ns := rosterOf p
  let steps := resultsOf p
  let n := steps.length
  let actual := resultsOf d
  let ids := json (idsOf p)
  !{guard(compare)}

def ending (ns : List Nat) (n : Nat) (o : Value) :=
  let d := o.field "data"
  let actual := resultsOf d
  if n == ns.length then !{guard(full)}
  else
    let next := ns[n]?.getD 0
    let last := actual[n]?.getD .null
    !{guard(stopped)} && !{guard(refused)}

def allowRow (json sortedJSON : Value → String) (v row : Value) :=
  let p := row.field "skip_progress"
  let o := v.field "outcome"
  let ns := rosterOf p
  let steps := resultsOf p
  !row.has "skip_progress" || (envelope v row && !{guard(prefix)} &&
    aligned json sortedJSON row p (o.field "data") && ending ns steps.length o)

def deliverable (json sortedJSON : Value → String) (v : Value) :=
  !(v.field "retirement_reason").isNull ||
    (v.field "requests").items.all (allowRow json sortedJSON v)
"""
