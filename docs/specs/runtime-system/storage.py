"""Translate the stdio filter, controller transaction and delivery-key projection."""

import ast
import copy
import re

from effects import SRC, match, method, reject_mutations


def ingress():
    match(
        method("server.py", "_checked_lines").body,
        r"""
async for raw in source:
    try:
        if not raw.endswith(b"\n"):
            raise ValueError("Incomplete stdio frame")
        line = raw.decode("utf-8")
        frame = loads_strict(line)
    except ValueError:
        await output.write('{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}\n')
        await output.flush()
        continue
    if type(frame) is dict and frame.get("method") == "tools/call" and not _valid_call(frame, line):
        rid = frame.get("id")
        error = {"jsonrpc": "2.0", "id": rid if type(rid) in (int, str) else None,
                 "error": {"code": -32600, "message": "Invalid Request"}}
        await output.write(json.dumps(error) + "\n")
        await output.flush()
        continue
    yield line
""",
    )
    match(
        method("server.py", "run_stdio").body[-3:],
        """
output = Output()
lines = _checked_lines(anyio.wrap_file(sys.stdin.buffer), output)
async with stdio_server(stdin=lines, stdout=output) as (reader, writer):
    service = mcp._mcp_server
    await service.run(reader, writer, service.create_initialization_options())
""",
    )
    match(method("server.py", "main").body[-1:], "asyncio.run(run_stdio())")
    hot = ast.parse((SRC.parents[1] / "scripts/hotseat_agent.py").read_text())
    (main,) = [
        n for n in hot.body if isinstance(n, ast.FunctionDef) and n.name == "main"
    ]
    match(main.body[-1:], "asyncio.run(server.run_stdio())")
    return """
-- Lexical projection only, before the additional tool guard in Checked.
def forward : List (Option Value) → List Value
  | [] => []
  | line :: rest =>
    match parse line with
    | none => forward rest
    | some v => v :: forward rest
"""


def controller():
    # Include both cleanup handlers and attribute publication. Detect changes
    # to SQL or its placement even when the same statements still occur.
    body = copy.deepcopy(method("runtime_journal.py", "claim").body)
    sql = body[3].body[2].body
    assert len(sql) == 18
    reset = sql[7].value
    assert (
        ast.unparse(reset.func) == "db.execute"
        and not reset.keywords
        and len(reset.args) == 1
    )
    first, second = re.fullmatch(
        r"UPDATE pending SET state='unknown' WHERE state IN \('(\w+)','(\w+)'\)",
        ast.literal_eval(reset.args[0]),
    ).groups()
    guard = sql[15].test.left.func.value
    assert (
        ast.unparse(guard.func) == "db.execute"
        and not guard.keywords
        and len(guard.args) == 2
    )
    (op,) = re.fullmatch(
        r"SELECT 1 FROM pending WHERE epoch(>=|>|<=|<)\? LIMIT 1",
        ast.literal_eval(guard.args[0]),
    ).groups()
    reset.args[0] = ast.Constant("reset")
    guard.args[0] = ast.Constant("freshness")
    match(
        body,
        """
if self._lease is not None: return self.epoch
self.directory.mkdir(mode=448, parents=True, exist_ok=True)
lease = (self.directory / 'controller.lock').open('a+b')
try:
    acquire(lease)
    db = sqlite3.connect(self.path, timeout=0, autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL)
    try:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS pending (id INTEGER PRIMARY KEY AUTOINCREMENT, epoch INTEGER NOT NULL, session TEXT NOT NULL, tool TEXT NOT NULL, arguments TEXT NOT NULL, retired_by INTEGER, client_request_id TEXT, action_request_id TEXT, confirmation_client_request_ids TEXT)')
        columns = {row[1] for row in db.execute('PRAGMA table_info(pending)')}
        for column in ('client_request_id','action_request_id','confirmation_client_request_ids','skip_units','skip_results'):
            if column not in columns: db.execute(f'ALTER TABLE pending ADD COLUMN {column} TEXT')
        if 'state' not in columns:
            db.execute("ALTER TABLE pending ADD COLUMN state TEXT NOT NULL DEFAULT 'unknown' CHECK(state IN ('recorded','submitting','unknown','settled','retired'))")
        if 'retirement_reason' not in columns:
            db.execute('ALTER TABLE pending ADD COLUMN retirement_reason TEXT')
        db.execute("reset")
        if 'state' not in columns:
            db.execute("UPDATE pending SET state='retired' WHERE retired_by IS NOT NULL AND state='unknown'")
        db.execute('CREATE TABLE IF NOT EXISTS native_action (id INTEGER PRIMARY KEY, witness TEXT NOT NULL)')
        db.execute('DELETE FROM native_action WHERE id NOT IN (SELECT id FROM pending)')
        db.execute('CREATE TABLE IF NOT EXISTS retirement (id INTEGER PRIMARY KEY, receipt TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS epochs (id INTEGER PRIMARY KEY AUTOINCREMENT)')
        db.execute('CREATE TABLE IF NOT EXISTS delivery (id INTEGER PRIMARY KEY, receipt TEXT NOT NULL)')
        epoch = db.execute('INSERT INTO epochs DEFAULT VALUES').lastrowid
        if db.execute("freshness", (epoch,)).fetchone() is not None:
            raise ValueError("Controller epoch did not advance past prior requests")
        db.execute("DELETE FROM epochs")
        db.commit()
    except BaseException:
        db.close()
        raise
except BaseException:
    lease.close()
    raise
self._db,self._lease,self.epoch = db,lease,epoch
return epoch
""",
    )
    match(
        method("runtime_journal.py", "_inspect").body,
        """
if self._db is not None: return read(self._db)
try: self.path.stat()
except FileNotFoundError: return missing
with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
    db.execute("BEGIN")
    return read(db)
""",
    )
    rel = {">=": "≥", "<=": "≤", ">": ">", "<": "<"}[op]
    return f"""
inductive Stage where
  | recorded | submitting | unknown | settled | retired
  deriving DecidableEq

structure Stored where
  id : Nat
  epoch : Nat
  state : Stage
  batch : Option Nat
  deriving DecidableEq

structure Disk where
  epoch : Nat
  legacy : Bool
  rows : List Stored
  queue : List Nat
  witness : List Nat
  payload : Nat → Option Value

structure Session where
  disk : Disk
  owner : Option Nat

-- The process lock is exclusive, and process death releases it. An
-- existing lease is local to this journal instance. "epoch" denotes
-- SQLite's last committed AUTOINCREMENT high-water mark.
inductive ClaimExit where
  | rollback | diedAfterCommit | normal
  deriving DecidableEq

def reset (legacy : Bool) (r : Stored) : Stored :=
  let s := if legacy then Stage.unknown else r.state
  let t := if s == .{first} || s == .{second} then Stage.unknown else s
  {{ r with state := if legacy && r.batch.isSome && t == .unknown then .retired else t }}

def migrate (d : Disk) : Disk :=
  {{ d with epoch := d.epoch + 1, legacy := false, rows := d.rows.map (reset d.legacy),
           witness := d.witness.filter fun n => d.rows.any (fun r => r.id == n) }}

def claim (s : Session) (who : Nat) (fault : ClaimExit) : Session × Bool :=
  if s.owner.isSome then (s,s.owner == some who) else
  let d := migrate s.disk
  if fault == .rollback || d.rows.any (fun r => decide (r.epoch {rel} d.epoch)) then (s,false)
  else if fault == .diedAfterCommit then (⟨d,none⟩,false)
  else (⟨d,some who⟩,true)
"""


def batch():
    from settlement import check_links

    check_links()
    nodes = copy.deepcopy(method("runtime_journal.py", "_check_batch").body)
    cmp = nodes[-2].test
    op = {ast.NotEq: "!=", ast.Eq: "=="}[type(cmp.ops[0])]
    cmp.ops[0] = ast.NotEq()
    match(
        nodes,
        """
number = receipt["journal_id"]
reason = receipt.get("retirement_reason")
if reason not in (None, "verified_checkpoint", "abandoned_run") or receipt.get("checkpoint_recovery") is not (reason == "verified_checkpoint"):
    raise ValueError("Invalid Runtime recovery metadata")
if reason is not None:
    archived = db.execute("SELECT receipt FROM retirement WHERE id=?", (number,)).fetchone()
    if archived is None or dumps_json(loads_strict(archived[0]), sort_keys=True) != dumps_json(receipt, sort_keys=True):
        raise ValueError("Retirement record does not match the delivery")
expected = []
for original in receipt["requests"]:
    if original.get("state") == "recorded" and reason is None:
        if original["journal_id"] != number:
            raise ValueError("Only the newest request may be an unsent confirmation")
        continue
    if original.get("state") not in ("submitting", "unknown"):
        raise ValueError("Invalid delivered request state")
    retired = reason is not None and original["journal_id"] != number
    expected.append(dict(original, state="retired" if retired else "settled", retirement_reason=reason if retired else None))
cursor = db.execute("SELECT * FROM pending WHERE retired_by=? ORDER BY id", (number,))
cursor.row_factory = sqlite3.Row
actual = []
for row in cursor:
    if "retirement_reason" not in row.keys() or row["retirement_reason"] not in (None, "verified_checkpoint", "abandoned_run"):
        raise ValueError("Invalid stored retirement reason")
    actual.append(dict(RuntimeJournal._request(row), retirement_reason=row["retirement_reason"]))
if [r["journal_id"] for r in expected] != [r["journal_id"] for r in actual]:
    raise ValueError("Runtime delivery has different settlement keys")
if dumps_json(expected, sort_keys=True) != dumps_json(actual, sort_keys=True):
    raise ValueError("Runtime receipt does not describe the complete settlement batch")
""",
    )
    request = method("runtime_journal.py", "_request").body
    (store,) = [
        stmt
        for stmt in request
        if isinstance(stmt, ast.Assign) and ast.unparse(stmt.targets[0]) == "request"
    ]
    assert (
        ast.unparse(store.value.values[0]) == "row['id']"
        and ast.literal_eval(store.value.keys[0]) == "journal_id"
    )
    assert ast.unparse(request[-1]) == "return request"
    return f"""
def linkError (queue : List Nat) (r : Stored) : Bool :=
  (r.batch.isSome != (r.state == .settled || r.state == .retired)) ||
    (queue.contains r.id && (r.state != .settled || r.batch != some r.id)) ||
    (r.state == .settled && !r.batch.any queue.contains)

def included (v row : Value) : Bool :=
  !((row.field "state").sameText "recorded" && (v.field "retirement_reason").isNull)

def listed (v : Value) : List Int :=
  (((v.field "requests").items.filter (included v)).map fun r => (key r).number)

def selected (rows : List Stored) (n : Nat) : List Int :=
  ((rows.filter (fun r => r.batch == some n)).map fun r => (r.id : Int))

-- "extra" leaves additional reasons for rejection unconstrained, e.g.
-- SQL row decoding failures, serialization exceptions and I/O errors.
def body (d : Disk) (extra : Bool) (n : Nat) : Option Value :=
  if d.rows.any (linkError d.queue) then none else
  match parse (d.payload n) with
  | none => none
  | some v => if listed v {op} selected d.rows n || !extra then none else some v

-- Input is a reconstructed SQL request, after _request and insertion of
-- the retirement_reason column. encode is sorted-key JSON serialization.
structure Metadata where
  record : Stored → Value
  archive : Nat → Option Value
  encode : Value → String

def reasonOK (reason : Value) : Bool :=
  reason.isNull || reason.sameText "verified_checkpoint" || reason.sameText "abandoned_run"

def archiveOK (m : Metadata) (v : Value) (n : Nat) : Bool :=
  let reason := v.field "retirement_reason"
  reasonOK reason && (v.field "checkpoint_recovery").isFlag (reason.sameText "verified_checkpoint") &&
    (reason.isNull || (parse (m.archive n)).any fun a => m.encode a == m.encode v)

def permitted (v row : Value) : Bool :=
  if included v row then
    (row.field "state").sameText "submitting" || (row.field "state").sameText "unknown"
  else (key row).number == (key v).number

def projectRow (v row : Value) : Value :=
  let reason := v.field "retirement_reason"
  let retired := !reason.isNull && (key row).number != (key v).number
  let fields := match row with
    | .object fs => fs.filter fun pair => pair.1 != "state" && pair.1 != "retirement_reason"
    | _ => []
  .object (("state",.text (if retired then "retired" else "settled")) ::
    ("retirement_reason",if retired then reason else .null) :: fields)

def expectedBatch (v : Value) : List Value :=
  ((v.field "requests").items.filter (included v)).map (projectRow v)

def actualBatch (m : Metadata) (d : Disk) (n : Nat) : List Value :=
  (d.rows.filter (fun r => r.batch == some n)).map m.record

def metaOK (m : Metadata) (d : Disk) (n : Nat) (v : Value) : Bool :=
  archiveOK m v n && (v.field "requests").items.all (permitted v) &&
    (actualBatch m d n).all (fun r => reasonOK (r.field "retirement_reason")) &&
    m.encode (.array (expectedBatch v)) == m.encode (.array (actualBatch m d n))

def checked (m : Metadata) (d : Disk) (extra : Bool) (n : Nat) : Option Value :=
  (body d extra n).filter (metaOK m d n)
"""


def extract():
    return (
        "-- Generated by storage.py\nimport Keywords\nnamespace Runtime.Journal\n"
        "open Runtime.Data Runtime.Ingress\n"
        + ingress()
        + controller()
        + batch()
        + "\nend Runtime.Journal\n"
    )


def mutations(work, lean, guarded):
    reject_mutations(
        work,
        lean,
        "Journal",
        "Guarded",
        guarded,
        [
            (
                "| some v => v :: forward rest",
                "| some v => forward rest",
                "forwardExact",
            ),
            ("s == .submitting", "s == .retired", "resetExact"),
            ("r.id == n", "r.id != n", "migrationExact"),
            ("r.epoch ≥ d.epoch", "r.epoch > d.epoch", "claimExact"),
            ("s.owner == some who", "s.owner != some who", "lockedExact"),
            ("queue.contains r.id", "false", "linkExact"),
            ("!r.batch.any queue.contains", "r.batch.any queue.contains", "linkExact"),
            ("listed v != selected", "listed v == selected", "bodyExact"),
            (
                'reason.sameText "abandoned_run"',
                'reason.sameText "forbidden"',
                "reasonAllowed",
            ),
            ("m.encode a == m.encode v", "m.encode a != m.encode v", "archiveExact"),
            ("if included v row then", "if !included v row then", "rowPermitted"),
            (
                'if retired then "retired" else "settled"',
                'if retired then "settled" else "retired"',
                "rowProjection",
            ),
            (
                "== m.encode (.array (actualBatch",
                "!= m.encode (.array (actualBatch",
                "metadataExact",
            ),
        ],
    )
