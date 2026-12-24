"""Lower the status read transaction and owner guards to the Lean read model."""

import ast
import json
import re

from effects import match, method, reject_mutations
from guards import translate


def transaction():
    path = "runtime_journal.py"
    body = method(path, "status_snapshot").body
    query, read, ret = body
    match([ret], "return self._inspect(read, ([], None, {}))")
    # Use the SQL text from both branches. Reject unknown isolation modes,
    # joins or statements; do not infer that a read-only connection pins.
    inspect = method(path, "_inspect").body
    match(
        inspect,
        """
if self._db is not None: return read(self._db)
try: self.path.stat()
except FileNotFoundError: return missing
with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
    db.execute("BEGIN")
    return read(db)
""",
    )
    match(
        [read],
        """
def read(db):
    if db.in_transaction: return snapshot(db)
    with db:
        db.execute("BEGIN")
        return snapshot(db)
""",
    )
    match(
        [query],
        """
def snapshot(db):
    records = self._read(db)
    delivery = self._read_delivery(db)
    witnesses = {}
    if records and delivery is None and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_action'").fetchone():
        for key, raw in db.execute("SELECT n.id, n.witness FROM native_action n JOIN pending p ON p.id=n.id WHERE p.retired_by IS NULL"):
            if not is_int(key,1) or key in witnesses: raise ValueError("Invalid or duplicate native witness key")
            witnesses[key] = raw
    return records, delivery, witnesses
""",
    )
    match(
        method(path, "_read").body,
        """
cursor = db.execute("SELECT * FROM pending WHERE retired_by IS NULL ORDER BY id")
cursor.row_factory = sqlite3.Row
requests = []
for row in cursor:
    request = RuntimeJournal._request(row)
    if request["state"] not in {"recorded","submitting","unknown"}:
        raise ValueError("An active Runtime request has a terminal state")
    if requests and request["journal_id"] <= requests[-1]["journal_id"]:
        raise ValueError("Ambiguous active Runtime journal key")
    requests.append(request)
return requests
""",
    )
    match(
        method(path, "decode_witness").body,
        """
data = loads_strict(raw)
if not isinstance(data,dict): raise ValueError("Malformed native action witness")
return data
""",
    )
    match(
        method(path, "native_action").body,
        """
def read(db):
    if self._db is None and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_action'").fetchone():
        return None
    rows = db.execute("SELECT witness FROM native_action WHERE id = ?", (journal_id,)).fetchmany(2)
    if not rows: return None
    if len(rows) != 1: raise ValueError("Duplicate native witness key")
    return decode_witness(rows[0][0])
return self._inspect(read, None)
""",
    )
    op = {"BEGIN": ".begin"}
    observer = op[ast.literal_eval(inspect[-1].body[0].value.args[0])]
    writer = op[ast.literal_eval(read.body[-1].body[0].value.args[0])]
    selects = [
        {"_read": ".requests", "_read_delivery": ".delivery"}[s.value.func.attr]
        for s in query.body[:2]
    ]
    sql = ast.literal_eval(query.body[3].body[0].iter.args[0])
    relation, field = re.search(
        r"ON p.id(=|<>)n.id WHERE p\.(\w+) IS NULL", sql
    ).groups()
    assert field == "retired_by"
    return observer, writer, ", ".join(selects), {"=": "==", "<>": "!="}[relation]


def columns():
    # Recognize the complete statement sequence. The expressions which
    # construct the dict are lowered in insertion order, without using
    # key names to infer the SQL column being read.
    statements = method("runtime_journal.py", "_request").body
    build = statements[7]
    assert isinstance(build, ast.Assign) and ast.unparse(build.targets[0]) == "request"
    fields = []
    for name, value in zip(build.value.keys, build.value.values, strict=True):
        if isinstance(value, ast.Subscript) and ast.unparse(value.value) == "row":
            source = "x.sql " + json.dumps(ast.literal_eval(value.slice))
        elif ast.unparse(value) == "arguments":
            source = "args"
        elif (
            ast.unparse(value)
            == """row['state'] if 'state' in columns else 'unknown'"""
        ):
            source = 'if x.has "state" then x.sql "state" else .text "unknown"'
        else:
            raise ValueError(ast.unparse(value))
        fields.append(f"({json.dumps(ast.literal_eval(name))}, {source})")
    match(
        statements[:7] + statements[8:],
        """
columns = set(row.keys())
if not {"id","epoch","session","tool","arguments"} <= columns:
    raise ValueError("Incomplete Runtime request schema")
if ("skip_units" in columns) != ("skip_results" in columns):
    raise ValueError("Incomplete skip batch schema")
if not is_int(row["id"],1) or not is_int(row["epoch"],1):
    raise ValueError("Invalid Runtime journal or controller id")
if not isinstance(row["session"],str) or not isinstance(row["tool"],str):
    raise ValueError("Invalid Runtime request owner")
arguments = loads_strict(row["arguments"])
if not isinstance(arguments,dict):
    raise ValueError("Invalid Runtime request arguments")
for field in ("client_request_id","action_request_id"):
    if field in columns and row[field] is not None:
        if not isinstance(row[field],str):
            raise ValueError("Invalid Runtime request identifier")
        request[field] = row[field]
if "confirmation_client_request_ids" in columns and row["confirmation_client_request_ids"] is not None:
    request["confirmation_client_request_ids"] = loads_strict(row["confirmation_client_request_ids"])
    if not valid_confirmations(request):
        raise ValueError("Invalid or ambiguous confirmation owners")
if "skip_units" in columns and (row["skip_units"] is not None or row["skip_results"] is not None):
    units,results=loads_strict(row["skip_units"]),loads_strict(row["skip_results"])
    if row["tool"] != "skip_remaining_units" or not valid_skip_prefix(units,results):
        raise ValueError("Invalid skip batch progress")
    request["skip_progress"]={"candidates":units,"completed_units":units[:len(results)],"results":results}
return request
""",
    )
    required = sorted(ast.literal_eval(statements[1].test.operand.left))
    return (
        """-- Generated by status_reads.py
import Skip
namespace Runtime.Columns
open Runtime.Data Runtime.Ingress

-- Cells represent one sqlite3.Row. The JSON lexer supplies the pre-hook
-- tree, or none for non-text and invalid syntax. SQL NULL is .null.
structure Cells where
  names : List String
  sql : String → Value
  tree : String → Option Value

def Cells.has (x : Cells) (s : String) := x.names.contains s
def Cells.present (x : Cells) (s : String) := x.has s && !(x.sql s).isNull
def Cells.decoded (x : Cells) (s : String) :=
  if (x.sql s).isText then parse (x.tree s) else none

def header (x : Cells) :=
  """
        + json.dumps(required)
        + """.all x.has &&
  (x.has "skip_units" == x.has "skip_results") &&
  atLeast (x.sql "id") 1 && atLeast (x.sql "epoch") 1 &&
  (x.sql "session").isText && (x.sql "tool").isText

def basic (x : Cells) (args : Value) : List (String × Value) :=
  ["""
        + ",\n   ".join(fields)
        + """]

def ids (x : Cells) : Option (List (String × Value)) := do
  let names := ["client_request_id","action_request_id"].filter x.present
  if !names.all (fun s => (x.sql s).isText) then none
  else some (names.map fun s => (s,x.sql s))

def confirm (x : Cells) (base : List (String × Value)) : Option (List (String × Value)) := do
  let name := "confirmation_client_request_ids"
  if !x.present name then some base else
  let cs ← x.decoded name
  let out := base ++ [(name,cs)]
  if !safeOwners (.object out) then none else some out

def progress (x : Cells) : Option (List (String × Value)) := do
  if !(x.present "skip_units" || x.present "skip_results") then return []
  let units ← x.decoded "skip_units"
  let results ← x.decoded "skip_results"
  let ns := units.items.map fun n => n.number.toNat
  if !(x.sql "tool").sameText "skip_remaining_units" || !units.isArray ||
     !(units.items.all (fun n => atLeast n 0)) || !results.isArray ||
     !Skip.validPrefix ns results.items then none else
    some [("skip_progress", .object [("candidates", units),
          ("completed_units", .array (units.items.take results.items.length)), ("results",results)])]

def request (x : Cells) : Option Value := do
  if !header x then none else
  let args ← x.decoded "arguments"
  if !args.isObject then none else
  let identifiers ← ids x
  let base ← confirm x (basic x args ++ identifiers)
  let tail ← progress x
  return .object (base ++ tail)

def activeState (row : Value) :=
  ["recorded","submitting","unknown"].any (row.field "state").sameText

-- Prior key starts at zero, strictly below a well-formed first id.
def cursor (previous : Int) : List Cells → Option (List Value)
  | [] => some []
  | x :: xs => do
    let row ← request x
    if !activeState row || decide ((key row).number ≤ previous) then none else
    let rest ← cursor (key row).number xs
    return row :: rest

def indexed (seen : List Nat) : List Nat → Option (List Nat)
  | [] => some seen
  | k :: ks =>
    if k == 0 || seen.contains k then none else indexed (k :: seen) ks

end Runtime.Columns
"""
    )


def owner_guards():
    fn = method("server.py", "_enrich_pending")
    setup, loop = fn.body
    assert isinstance(loop, ast.For) and not loop.orelse
    assert (ast.unparse(loop.target), ast.unparse(loop.iter)) == ("owner", "owners")
    lookup, refusal, action, state, handoff = loop.body
    match(
        [setup, lookup, state, handoff],
        """
by_id = {r["journal_id"]: r for r in records}
row = by_id.get(owner.get("journal_id"))
owner["state"] = row["state"]
if owner["owner"] == "handoff":
    if row["tool"] == "begin_hotseat_turn": owner["next_command"] = "hotseat begin"
    if row["tool"] == "end_hotseat_turn": owner["next_command"] = "hotseat end"
""",
    )
    assert not action.orelse
    token, invalid, update = action.body
    match(
        [token, update],
        """
token = owner.get("request_id")
for field in ("client_request_id", "confirmation_client_request_ids"):
    if field in row: owner[field] = row[field]
""",
    )
    for branch in (refusal, invalid):
        assert not branch.orelse
        match(branch.body, "continue")
    gate = translate(
        refusal.test,
        {
            "row is None": "missing",
            "row['session_id'] != session": "(r.session != session)",
            "row['controller_epoch'] != epoch": "(some r.epoch != epoch)",
        },
    )
    is_action = translate(
        action.test, {"owner['owner'] == 'action'": '(o.kind == "action")'}
    )
    mismatch = translate(
        invalid.test,
        {
            "is_hex32(token)": "(o.token.any hex32)",
            "row.get('action_request_id') != token": "(r.token != o.token)",
        },
    )
    return gate, is_action, mismatch


def extract():
    observer, writer, selects, relation = transaction()
    gate, is_action, mismatch = owner_guards()
    return f"""-- Generated by status_reads.py
import ReadMachine
import JournalTrace
import Columns
namespace Runtime.Snapshot
open Runtime.Data Runtime.Ingress Runtime.Effects Runtime.Signals

def program (mode : Access) : List Op :=
  (match mode with
   | .observer => [{observer}]
   | .controller => [{writer}]
   | .nested => []) ++ [{selects}, .schema, .join]

def joins (r : Record) (n : Nat) := r.key {relation} n && r.retiredBy.isNone

def snapshot (mode : Access) (t : Timeline) : View :=
  ((program mode).foldl (execute joins t) (initial mode t)).view

def reject (missing : Bool) (session : String) (epoch : Option Nat) (r : Record) :=
  {gate}

def attach (session : String) (epoch : Option Nat) (o : Owner) (rows : List Record) : Option Update := do
  let key ← o.key
  let r ← rows.reverse.find? (·.key == key)
  if reject false session epoch r then none else
  if {is_action} then
    if {mismatch} then none else some ⟨r.state,r.client,r.confirmations,none⟩
  else some ⟨r.state,none,none,if o.kind == "handoff" then hotseat r.tool else none⟩

-- The generator in get_runtime_status forces a witness only after all
-- row-local eligibility guards. Missing table/key skips the candidate.
def classify (v : View) (m : Memory) (r : Record) : Choice :=
  let c := project v m r
  if !c.row.orphan || !c.row.old || !supported c then .skip else
  match v.witness r.key with
  | none => .skip
  | some raw =>
    match parse raw with
    | none => .fault
    | some w =>
      if !w.isObject then .fault else
      if c.witness then .found c else .skip

def advise (v : View) (m : Memory) : Choice :=
  if v.receipt.isSome || !available m.pending (v.rows.map (project v m)) then .skip
  else scanRows (classify v m) v.rows

def respond (v : View) (m : Memory) : Report :=
  if v.failed then failure else
  let recov := status true false v.receipt (v.rows.map fun r => (r.key, facts m r))
  let enriched := m.owners.map (fun o => attach m.session m.epoch o v.rows)
  match advise v m with
  | .fault => failure
  | .skip => ⟨recov,none,enriched⟩
  | .found c => ⟨recov,some c.key,enriched⟩

end Runtime.Snapshot
"""


def mutations(work, lean, generated):
    reject_mutations(
        work,
        lean,
        "Status",
        "StatusReads",
        generated,
        [
            (".observer => [.begin]", ".observer => []", "firstRead"),
            (".controller => [.begin]", ".controller => []", "firstRead"),
            (
                "r.key == n && r.retiredBy.isNone",
                "r.key != n && r.retiredBy.isNone",
                "joinExact",
            ),
            ("r.session != session", "r.session == session", "ownerUpdate"),
            ("r.token != o.token", "r.token == o.token", "ownerUpdate"),
            ("| none => .fault", "| none => .skip", "malformedWitness"),
            ("some r.epoch != epoch", "some r.epoch == epoch", "ownerUpdate"),
            (
                "if c.witness then .found c",
                "if !c.witness then .found c",
                "classifyExact",
            ),
            ("if v.failed then failure", "if !v.failed then failure", "failedRead"),
            (
                "v.receipt.isSome || !available",
                "v.receipt.isSome && !available",
                "adviceRefines",
            ),
            (
                "recov,some c.key,enriched",
                "recov,some (c.key+1),enriched",
                "statusProjection",
            ),
        ],
    )


def column_mutations(work, lean, generated):
    reject_mutations(
        work,
        lean,
        "Columns",
        "Rows",
        generated,
        [
            (
                'x.has "skip_units" == x.has "skip_results"',
                'x.has "skip_units" != x.has "skip_results"',
                "headerExact",
            ),
            (
                '("controller_epoch", x.sql "epoch")',
                '("controller_epoch", x.sql "id")',
                "fieldsExact",
            ),
            (
                '("journal_id", x.sql "id")',
                '("journal_id", x.sql "epoch")',
                "fieldsExact",
            ),
            (
                "units.items.take results.items.length",
                "units.items.take (results.items.length+1)",
                "storedPrefix",
            ),
            (
                "!safeOwners (.object out)",
                "safeOwners (.object out)",
                "confirmationsExact",
            ),
            (
                "(key row).number ≤ previous",
                "(key row).number < previous",
                "cursorStep",
            ),
            ("k == 0 || seen.contains k", "k == 0 && seen.contains k", "indexUnique"),
        ],
    )
