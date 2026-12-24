"""Lower RuntimeJournal SQL predicates and deliver's branch order into Lean."""
import ast

from effects import match, method, reject_mutations
from guards import translate


def transaction(name):
    block, *rest = method("runtime_journal.py", name).body
    assert isinstance(block, ast.With) and len(block.items) == 1
    assert ast.unparse(block.items[0].context_expr) == "self._db" and block.items[0].optional_vars is None
    match(rest, "return receipt_id" if name == "deliver" else "")
    return block.body


def sql(stmt, prefix, bindings):
    assert isinstance(stmt, ast.Assign) and [ast.unparse(t) for t in stmt.targets] == ["changed"]
    call = stmt.value
    assert ast.unparse(call.func) == "self._db.execute" and not call.keywords
    text, args = call.args
    assert ast.unparse(args) == bindings
    before, where = ast.literal_eval(text).split(" WHERE ")
    assert before == prefix
    # Equality against the selected primary key. A batch reads rows ordered
    # by that key. No other row can satisfy the first conjunct.
    assert where.startswith("id=? AND ")
    fields = {
        "epoch=?": "(r.epoch == epoch)",
        "retired_by IS NULL": "r.batch.isNone",
        "state=?": "(r.state == prior)",
        "state='unknown'": "(r.state == .unknown)",
        "state IN ('submitting','unknown')": "(r.state == .submitting || r.state == .unknown)",
        "(state='recorded' OR (state='submitting' AND ?))": "(r.state == .recorded || (r.state == .submitting && zero))",
    }
    # The only parenthesized disjunction is the final discard predicate.
    clauses = where.removeprefix("id=? AND ").split(" AND ", 2)
    return " && ".join(fields[c] for c in clauses)


def extract():
    match(method("runtime_journal.py", "record").body, """
with self._db:
    insert = self._db.execute("INSERT INTO pending (epoch, session, tool, arguments, client_request_id, state) VALUES (?, ?, ?, ?, ?, 'recorded')",
                              (self.epoch, session, tool, json.dumps(arguments, ensure_ascii=False, allow_nan=False), client_request_id))
    return insert.lastrowid
""")
    match(transaction("bind_action_request"), """
changed = self._db.execute("UPDATE pending SET action_request_id = ? WHERE id = ? AND epoch = ? AND action_request_id IS NULL AND retired_by IS NULL",
                           (request_id, journal_id, self.epoch))
if changed.rowcount != 1:
    raise ValueError("The journal cannot bind a new action to this request")
""")
    update, check = transaction("_transition")
    match([check], """if changed.rowcount != 1:
    raise ValueError(f'Cannot move request {journal_id} from {before} to {after}')""")
    for method_name, old, new in (("submitting", "recorded", "submitting"), ("unknown", "submitting", "unknown")):
        match(method("runtime_journal.py", method_name).body, f"self._transition(journal_id, '{old}', '{new}')")
    remove, *rest = method("runtime_journal.py", "_discard").body
    match(rest, """
if changed.rowcount != 1: raise ValueError("Only the current unsubmitted request can be discarded")
self._db.execute("DELETE FROM native_action WHERE id=?", (journal_id,))
""")
    match(transaction("discard"), "self._discard(journal_id, zero_sends)")
    select, present, newest, recovery, loop, *finish = transaction("deliver")
    match([select, present, newest, recovery], """
requests = [row for row in self.requests() if row["journal_id"] in ids]
if not requests or len(requests) != len(ids):
    raise ValueError("Delivery must identify existing, active original requests")
receipt_id = requests[-1]["journal_id"]
if retirement_reason:
    required = {"verified_checkpoint": ("restart_and_load", "checkpoint_verified"),
                "abandoned_run": ("restart_run", "run_restarted")}.get(retirement_reason)
    outcome = getattr(result, "outcome", {})
    recovery = requests[-1]
    if (not required or tool != required[0] or recovery["tool"] != tool
        or recovery["controller_epoch"] != self.epoch or recovery["state"] != "submitting"
        or outcome.get("status") != "confirmed" or outcome.get("data", {}).get(required[1]) is not True):
        raise ValueError("Retirement requires a verified result from the current recovery request")
""")
    match(finish, """
receipt = {"journal_id": receipt_id, "tool": tool, "result": str(result), "outcome": getattr(result, "outcome", None),
           "requests": requests, "checkpoint_recovery": retirement_reason == "verified_checkpoint"}
if retirement_reason: receipt["retirement_reason"] = retirement_reason
check_skip_delivery(receipt)
encoded = json.dumps(receipt, ensure_ascii=False, allow_nan=False)
self._db.execute("INSERT INTO delivery (id, receipt) VALUES (?, ?)", (receipt_id, encoded))
if retirement_reason: self._db.execute("INSERT INTO retirement (id, receipt) VALUES (?, ?)", (receipt_id, encoded))
""")
    assert isinstance(loop, ast.For) and not loop.orelse
    assert ast.unparse(loop.target) == "row" and ast.unparse(loop.iter) == "requests"
    number, retire, checked = loop.body
    match([number, checked], """
number = row["journal_id"]
if changed.rowcount != 1: raise ValueError("Original request no longer permits delivery")
""")
    (older,) = retire.body
    (discard,) = retire.orelse
    match(discard.body, """
if number != receipt_id: raise ValueError("Only the newest request may be discarded at settlement")
self._discard(number, False)
continue
""")
    reject, settle = discard.orelse
    assert not reject.orelse
    match(reject.body, 'raise ValueError("Only native readback can settle another epoch")')
    atoms = {
        "retirement_reason": "c.reason.isSome",
        "number != receipt_id": "(r.id != c.key)",
        "number == discard_id": "(some r.id == c.discard)",
        "row['state'] == 'recorded'": "(r.state == .recorded)",
        "row['controller_epoch'] == self.epoch": "(r.epoch == c.epoch)",
        "row['controller_epoch'] != self.epoch": "(r.epoch != c.epoch)",
        "probe": "c.probe",
        "row['state'] == 'unknown'": "(r.state == .unknown)",
    }
    return TEMPLATE.replace("@transition@", sql(update, "UPDATE pending SET state=?", "(after, journal_id, self.epoch, before)")).replace(
        "@delete@", sql(remove, "DELETE FROM pending", "(journal_id, self.epoch, zero_sends)")).replace(
        "@archive@", sql(older, "UPDATE pending SET state='retired', retired_by=?, retirement_reason=?",
                         "(receipt_id, retirement_reason, number)")).replace(
        "@settle@", sql(settle, "UPDATE pending SET state='settled', retired_by=?", "(receipt_id, number, row['controller_epoch'])")).replace(
        "@older@", translate(retire.test, atoms)).replace("@discard@", translate(discard.test, atoms)).replace(
        "@reject@", translate(reject.test, atoms))


TEMPLATE = """-- Generated by delivery.py. Row contains all columns of one selected key.
import Guarded
import Finalization
namespace Runtime.Delivery
open Runtime.Journal

structure Row extends Stored where
  reason : Option String
  session : String
  tool : String
  arguments : String
  client : Option String
  action : Option String
  confirmations : Option String
  roster : Option String
  results : Option String
  native : Option String
  deriving DecidableEq

def record (key epoch : Nat) (session tool encoded : String) (client : Option String) : Row :=
  ⟨⟨key,epoch,.recorded,none⟩,none,session,tool,encoded,client,none,none,none,none,none⟩

def bindAction (r : Row) (key epoch : Nat) (rid : String) : Option Row :=
  if r.id == key && r.epoch == epoch && r.action.isNone && r.batch.isNone
    then some { r with action := some rid } else none

structure Batch where
  key : Nat
  epoch : Nat
  probe : Bool
  discard : Option Nat
  reason : Option String

def advance (r : Row) (epoch : Nat) (prior next : Stage) : Option Row :=
  if @transition@ then some { r with state := next } else none

def remove (r : Row) (epoch : Nat) (zero : Bool) := @delete@

-- Outer none aborts the transaction. Inner none deletes pending and native_action.
def write (c : Batch) (r : Row) : Option (Option Row) :=
  if @older@ then
    if @archive@ then
      some (some { r with state := .retired, batch := some c.key, reason := c.reason })
    else none
  else if @discard@ then
    if r.id != c.key then none else if remove r c.epoch false then some none else none
  else if @reject@ then none
  else
    let epoch := r.epoch
    if @settle@ then some (some { r with state := .settled, batch := some c.key })
    else none

end Runtime.Delivery
"""


def mutations(work, lean, generated):
    reject_mutations(work, lean, "Delivery", "Writes", generated, [
        ("key,epoch,.recorded,none", "key,epoch,.unknown,none", "insertExact"),
        ("r.action.isNone &&", "true &&", "bindActionExact"),
        ("(r.state == prior)", "true", "advanceRowExact"),
        ("&& zero", "|| zero", "removeExact"),
        ("c.probe &&", "true &&", "writeExact"),
        ("reason := c.reason", "reason := none", "writeExact"),
    ])
