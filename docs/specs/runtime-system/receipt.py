"""Extract typed Python receipt guards, the ordered loop and the MCP ACK boundary."""

import ast
import json

from effects import match, method
from guards import translate


def exits(branch):
    assert isinstance(branch, ast.If) and not branch.orelse
    match(branch.body, "return False")
    return branch.test


def read_guard():
    match(
        method("_runtime_helpers.py", "is_int").body,
        """
return type(value) is int and (lo is None or value >= lo) and (hi is None or value <= hi)
""",
    )
    match(
        method("_runtime_helpers.py", "loads_strict").body,
        r"""
def pairs(items):
    out = {}
    for k, v in items:
        if k in out: raise ValueError(f"Duplicate key: {k}")
        out[k] = v
    return out
def reject(tok): raise ValueError(f"Non-JSON number: {tok}")
def number(tok):
    if not math.isfinite(val := float(tok)): raise ValueError(f"Non-finite JSON number: {tok}")
    return val
try:
    if not isinstance(value, str):
        raise ValueError("Expected a JSON text frame")
    decoded = json.loads(value, object_pairs_hook=pairs, parse_constant=reject, parse_float=number)
    # json.loads accepts isolated UTF-16 surrogates. Such values cannot
    # be sent as UTF-8 or stored in a SQLite TEXT column.
    if "\\u" in value or not value.isascii():
        dumps_json(decoded, compact=True).encode("utf-8")
    return decoded
except RecursionError as exc:
    raise ValueError("JSON nesting exceeds the interpreter limit") from exc
""",
    )
    fn = method("runtime_journal.py", "valid_delivery")
    assert not fn.decorator_list
    header, get_rows, shape, initial, loop, final = fn.body
    match([get_rows, initial], "rows = receipt.get('requests')\nprevious = 0")
    assert isinstance(loop, ast.For) and not loop.orelse and not loop.type_comment
    assert (ast.unparse(loop.target), ast.unparse(loop.iter)) == ("row", "rows")
    test, advance = loop.body
    match([advance], "previous = row['journal_id']")
    guard = translate(
        exits(header),
        {
            "isinstance(receipt, dict)": "v.isObject",
            "is_int(receipt.get('journal_id'), 1, 2 ** 63 - 1)": "bounded (key v)",
        },
    )
    rows = translate(
        exits(shape),
        {
            "isinstance(rows, list)": "rs.isArray",
            "rows": "(!rs.items.isEmpty)",
            "isinstance(receipt.get('result'), str)": '(v.field "result").isText',
        },
    )
    row = translate(
        exits(test),
        {
            "isinstance(row, dict)": "x.isObject",
            "is_int(row.get('journal_id'), previous + 1)": "atLeast (key x) (prev + 1)",
            "is_int(row.get('journal_id'), previous)": "atLeast (key x) prev",
        },
    )
    assert isinstance(final, ast.Return)
    done = translate(
        final.value,
        {
            "previous == receipt['journal_id']": "(last == (key v).number)",
            "isinstance(receipt.get('tool'), str)": '(v.field "tool").isText',
        },
    )
    return f"""
def key (v : Value) := v.field "journal_id"
def atLeast (v : Value) (lo : Int) := v.isInt && decide (lo ≤ v.number)
def bounded (v : Value) := atLeast v 1 && decide (v.number ≤ 2^63-1)

def scan (prev : Int) : List Value → Option Int
  | [] => some prev
  | x :: xs =>
    if {row} then none else scan (key x).number xs

def valid (v : Value) : Bool :=
  if {guard} then false else
  let rs := v.field "requests"
  if {rows} then false else
  match scan 0 rs.items with
  | none => false
  | some last => {done}

def read (id : Nat) : Option Value → Bool
  | none => false
  | some v => valid v && (key v).number == (id : Int)
"""


def wire_guard():
    # An accepted success is read only from structuredContent.outcome.
    # Bind the specific code that builds the outcome and serializes the data.
    result = method("results.py", "query_result")
    match(
        result.body,
        """
status = payload.get("status", "observed")
code = ("QUERY_UNCONFIRMED" if status == "unknown" else "TOOL_REPORTED_ERROR") if status in {"unknown","error"} and payload.get("error") else None
return ResultText(dumps_json(payload),kind="query",status=status,code=code,data=payload)
""",
    )
    match(
        method("results.py", "__new__").body,
        """
value = super().__new__(cls, message)
value.outcome = {"version": 1, "kind": kind, "status": status, "code": code, "data": data or {}}
return value
""",
    )
    match(
        method("results.py", "wire").body,
        """
result = await fn(*args, **kwargs)
receipt_id = getattr(result, "runtime_receipt", None)
if not isinstance(result, ResultText) and receipt_id is None:
    return result
from mcp.types import CallToolResult, TextContent
data = {"result": str(result)}
if isinstance(result, ResultText): data["outcome"] = result.outcome
if receipt_id is not None: data["runtime_receipt"] = receipt_id
return CallToolResult(content=[TextContent(type="text", text=str(result))], structuredContent=data)
""",
    )
    match(
        method("server.py", "_journal_error").body,
        """
return ResultText(f"ERR:OUTCOME_UNKNOWN|{message}", kind="action", status="not_submitted" if submitted is False else "unknown",
                  code="OUTCOME_UNKNOWN",data={"submitted":submitted,"blocked_by":"runtime_journal","next_command":"pending"})
""",
    )
    ack = method("server.py", "ack_runtime_result")
    assert (
        ast.unparse(ack.args.args[1].annotation)
        == "Annotated[int, Field(strict=True, gt=0, le=2 ** 63 - 1)]"
    )
    assert [ast.unparse(d) for d in ack.decorator_list] == [
        "result_tool(mcp, annotations=tool_annotations('ack_runtime_result'))"
    ]
    # semantics.acknowledgement checks the transaction and both _journal_error returns.
    success = ack.body[1].body[0].body[0].body[1].body[0]
    match(
        [success],
        "return query_result({'status': 'observed', 'acknowledged': receipt_id})",
    )
    state = json.dumps(ast.literal_eval(success.value.args[0].values[0]))
    kind = json.dumps(ast.literal_eval(result.body[-1].value.keywords[0].value))
    sc, getval, schema, missing = method("results.py", "explicit_outcome").body
    match(
        [sc, getval, missing],
        """
sc = result.get("structuredContent")
val = sc.get("outcome") if isinstance(sc,dict) else None
return None
""",
    )
    match(schema.body, "return val")
    assert not schema.orelse
    fmt = translate(
        schema.test,
        {
            "isinstance(val, dict)": "v.isObject",
            "type(val.get('version')) is int": '(v.field "version").isInt',
            "val['version'] == 1": '((v.field "version").number == 1)',
            "val.get('kind') in ('query', 'action', 'protocol')": '(["query","action","protocol"].any (v.field "kind").sameText)',
            "isinstance(val.get('status'), str)": '(v.field "status").isText',
            "isinstance(val.get('data'), dict)": '(v.field "data").isObject',
            "'code' in val": 'v.has "code"',
            "val['code'] is None": '(v.field "code").isNull',
            "isinstance(val['code'], str)": '(v.field "code").isText',
        },
    )
    hint, rpc, take, refuse = method(
        "devtools/debug.py", "acknowledge_runtime_result"
    ).body
    match(
        [hint, rpc, take],
        """
hint = "Run pending to inspect the retained receipt before any new write."
try:
    result = await self.client.call_tool("ack_runtime_result", {"receipt_id": receipt_id})
except Exception as exc:
    raise CommandError("RUNTIME_ACK_FAILED", "The Runtime delivery acknowledgement was interrupted",hint=hint) from exc
outcome = explicit_outcome(result.model_dump(mode="json"))
""",
    )
    assert not refuse.orelse
    match(
        refuse.body,
        """raise CommandError("RUNTIME_ACK_FAILED", "Runtime did not acknowledge the exact stored result", hint=hint)""",
    )
    reject = translate(
        refuse.test,
        {
            "result.isError": "failed",
            "outcome": "(explicit v)",
            "outcome['kind'] != 'query'": '(!(v.field "kind").sameText "query")',
            "outcome['status'] != 'observed'": '(!(v.field "status").sameText "observed")',
            "outcome['code'] is not None": '(!(v.field "code").isNull)',
            "is_int(outcome['data'].get('acknowledged'), 1)": "(atLeast reported 1)",
            "outcome['data']['acknowledged'] != receipt_id": "(reported.number != (id : Int))",
        },
    )
    return f"""
def explicit (v : Value) : Bool := {fmt}

def accepts (id : Nat) (failed : Bool) (v : Value) : Bool :=
  let reported := (v.field "data").field "acknowledged"
  !{reject}

-- The wire result text is not consulted by acknowledge_runtime_result.
def success (id : Nat) : Value :=
  .object [("version",.integer 1),("kind",.text {kind}),("status",.text {state}),("code",.null),
    ("data",.object [("status",.text {state}), ("acknowledged",.integer id)])]

def refusal : Value :=
  .object [("version",.integer 1),("kind",.text "action"),("status",.text "not_submitted"),
    ("code",.text "OUTCOME_UNKNOWN"),("data",.object [("submitted",.flag false),
      ("blocked_by",.text "runtime_journal"),("next_command",.text "pending")])]
"""


def confirmation():
    import re

    from civ_mcp._runtime_helpers import HEX32_RE

    assert HEX32_RE.pattern == "[0-9a-f]{32}" and HEX32_RE.flags == re.UNICODE
    match(
        method("_runtime_helpers.py", "is_hex32").body,
        "return isinstance(value, str) and bool(HEX32_RE.fullmatch(value))",
    )
    facts, started = method("results.py", "government_started").body
    match([facts], "data = outcome.get('data')")
    assert isinstance(started, ast.Return)
    phase = translate(started.value, {
        "outcome.get('kind') == 'action'": '((v.field "kind").sameText "action")',
        "outcome.get('status') == 'started'": '((v.field "status").sameText "started")',
        "outcome.get('code') is None": '(v.field "code").isNull',
        "isinstance(data, dict)": "d.isObject",
        "data.get('action') == 'change_government'": '((d.field "action").sameText "change_government")',
        "data.get('submitted') is True": '(d.field "submitted").isFlag true',
        "isinstance(data.get('target'), str)": '(d.field "target").isText',
        "is_int(data.get('anarchy_until'), 1)": '(atLeast (d.field "anarchy_until") 1)',
        "is_int(data.get('remaining'), 1)": '(atLeast (d.field "remaining") 1)',
    })
    guard, assignment, result = method(
        "devtools/debug.py", "_matches_action_confirmation"
    ).body
    match([assignment], "facts = receipt.get('data')")
    reject = translate(
        exits(guard),
        {
            "isinstance(request_id, str)": "true",  # action : String
            "request_id": "(!action.isEmpty)",
            "isinstance(receipt, dict)": "v.isObject",
        },
    )
    assert isinstance(result, ast.Return)
    ok = translate(
        result.value,
        {
            "receipt.get('kind') == 'action'": '((v.field "kind").sameText "action")',
            "receipt.get('status') == 'confirmed'": '((v.field "status").sameText "confirmed")',
            "isinstance(facts, dict)": "d.isObject",
            "government_started(receipt)": "(governmentStarted v)",
            "facts.get('request_id') == request_id": '((d.field "request_id").sameText action)',
            "facts.get('submitted') is True": '((d.field "submitted").isFlag true)',
            "facts.get('submitted') is False": '((d.field "submitted").isFlag false)',
            "facts.get('noop') is True": '((d.field "noop").isFlag true)',
        },
    )
    return f"""
def hexDigit (c : Char) := ('0' ≤ c && c ≤ '9') || ('a' ≤ c && c ≤ 'f')
def hex32 (s : String) := s.toList.length == 32 && s.toList.all hexDigit

def governmentStarted (v : Value) :=
  let d := v.field "data"
  {phase}

def confirmed (action : String) (v : Value) :=
  let d := v.field "data"
  if {reject} then false else {ok}

def memoryValid (action : String) (v : Value) :=
  hex32 action && confirmed action v && explicit v && (v.field "code").isNull
"""


def recovery():
    path = "devtools/debug.py"
    gate, fields, rows, owner, outcome, query, nested, compare = method(
        path, "_matches_query_delivery"
    ).body
    match(
        [fields, rows, outcome, nested, compare],
        """
action_id, number = unknown["action_request_id"], unknown.get("journal_id")
rows = [row for row in stored["requests"] if row.get("action_request_id") == action_id]
outcome = explicit_outcome({"structuredContent": stored})
nested = outcome["data"].get("action_confirmation")
return dumps_json(nested, sort_keys=True) == dumps_json(confirmation, sort_keys=True)
""",
    )
    valid = translate(
        exits(gate),
        {
            "valid_delivery(stored)": "(valid v)",
            "stored['tool'] != unknown['tool']": '(!(v.field "tool").sameText q.tool)',
            "stored.get('checkpoint_recovery') is not False": '(!(v.field "checkpoint_recovery").isFlag false)',
            "stored.get('retirement_reason') is not None": '(!(v.field "retirement_reason").isNull)',
        },
    )
    bound = translate(
        exits(owner),
        {
            "is_int(number, 1)": "(atLeast q.number 1)",
            "len(rows) != 1": "(rows.length != 1)",
            "rows[0]['journal_id'] != number": "((key row).number != q.number.number)",
            "rows[0].get('session_id') != session_id": '(!(row.field "session_id").sameText q.session)',
        },
    )
    result = translate(
        exits(query),
        {
            "outcome": "(explicit outcome)",
            "outcome['kind'] != 'query'": '(!(outcome.field "kind").sameText "query")',
        },
    )
    # Memory evidence is a separate input here. It must be present on the
    # path which invokes this function. Reject reordered writes or awaits.
    match(
        method(path, "_recover_query").body,
        """
unknown, confirmation = self.transport_unknown, runtime.get("last_action_confirmation")
action_id = unknown.get("action_request_id")
if (not is_hex32(action_id) or not _matches_action_confirmation(confirmation, action_id)
        or explicit_outcome({"structuredContent": {"outcome": confirmation}}) is None
        or confirmation["code"] is not None):
    return None, None
proof = {"lost_query": unknown, "action_confirmation": confirmation}
recovery = runtime.get("crash_recovery")
if recovery is not None:
    stored = recovery.get("receipt")
    if (recovery["status"] != "settled" or unknown["tool"] not in {"get_units", "get_cities"}
            or not _matches_query_delivery(stored, unknown, runtime["session_id"], confirmation)):
        return None, None
    proof["runtime_receipt"] = stored
elif unknown.get("journal_id") is not None:
    if self.saved_query_delivery is None: return None, None
    proof = self.saved_query_delivery
if (error := self._record_receipt("transport-recovered", proof)) is not None:
    return None, error
if recovery is not None:
    self.saved_query_delivery = proof
    await self.acknowledge_runtime_result(stored["journal_id"])
self._clear_transport_unknown()
return proof, None
""",
    )
    return f"""
structure Query where
  session : String
  tool : String
  action : String
  number : Value
  memory : Value

def originals (q : Query) (v : Value) :=
  (v.field "requests").items.filter (fun r => (r.field "action_request_id").sameText q.action)

-- The text encoder is kept explicit. We do not assume that it is injective.
def matchesQuery (encode : Value → String) (q : Query) (v : Value) :=
  let rows := originals q v
  let row := rows.headD .null
  let outcome := v.field "outcome"
  if {valid} then false else
  if {bound} then false else
  if {result} then false else
    encode ((outcome.field "data").field "action_confirmation") == encode q.memory

inductive Event where
  | save | remember | send (id : Int) | clear
  deriving DecidableEq

-- Actions completed by the settled branch. The other branches make no ACK
-- call. Saving the proof precedes even a failed attempt at the network.
def recover (encode : Value → String) (q : Query) (v : Value)
    (settled saved returned : Bool) : List Event :=
  if !(memoryValid q.action q.memory) || !settled || !(q.tool == "get_units" || q.tool == "get_cities") ||
      !matchesQuery encode q v then [] else
  if !saved then [] else
  [.save,.remember,.send (key v).number] ++ (if returned then [.clear] else [])
"""


def write_guard():
    # The continuation after matching can reject for any reason (including
    # missing arguments). No property of the normalizer or outcome is assumed.
    path = "devtools/debug.py"
    match(
        method("runtime_journal.py", "valid_confirmations").body,
        """
ids = row.get("confirmation_client_request_ids", [])
return (isinstance(ids, list) and all(is_hex32(token) for token in ids)
        and len(set(ids)) == len(ids) and row.get("client_request_id") not in ids)
""",
    )
    match(
        method(path, "_owns_client_request").body,
        """
confs = row.get("confirmation_client_request_ids", [])
return row.get("client_request_id") == token or (isinstance(confs, list) and token in confs)
""",
    )
    (
        token,
        gate,
        rows,
        owners,
        select,
        exact,
        take,
        normalize,
        stored,
        check,
        repeat,
        equality,
        *_,
    ) = method(path, "_matches_write_delivery").body
    match(
        [token, rows, owners, select, take, normalize, stored, repeat, equality],
        """
token = unknown.get("client_request_id")
rows = receipt["requests"]
if not all(valid_confirmations(row) for row in rows): return False
originals = [r for r in rows if _owns_client_request(r, token)]
orig = originals[0]
try:
    route, args = _journal_intent(unknown["tool"], unknown["arguments"], schema)
except (AttributeError, KeyError, TypeError, ValueError):
    return False
stored = orig.get("arguments")
if token != orig.get("client_request_id"):
    if route not in {"purchase_item", "purchase_tile"}: return False
    if route == "purchase_item":
        args, stored = ({k: v.upper() if isinstance(v, str) else v for k, v in a.items()} for a in (args, stored))
if dumps_json(args, sort_keys=True) != dumps_json(stored, sort_keys=True): return False
""",
    )
    invalid = translate(
        exits(gate),
        {"is_hex32(token)": "(hex32 w.token)", "valid_delivery(receipt)": "(valid v)"},
    )
    mismatch = translate(
        exits(exact),
        {
            "len(originals) != 1": "(found.length != 1)",
            "originals[0].get('session_id') != session_id": '(!(row.field "session_id").sameText w.session)',
        },
    )
    wrong = translate(
        exits(check),
        {
            "route != orig.get('tool')": '(!(row.field "tool").sameText w.route)',
            "isinstance(stored, dict)": '(row.field "arguments").isObject',
        },
    )
    settled = method(path, "recover_write_delivery").body[2]
    assert ast.unparse(settled.test) == "recovery and recovery['status'] == 'settled'"
    match(
        settled.body,
        """
receipt = recovery.get("receipt")
abandonment = self.transport_unknown.get("abandonment")
original = abandonment or self.transport_unknown
if not _matches_write_delivery(receipt, original, runtime["session_id"], self.tools[original["tool"]].inputSchema): return None
proof = {"lost_write": dict(self.transport_unknown), "runtime_receipt": receipt}
if abandonment and receipt["outcome"]["status"] == "not_submitted":
    proof["restart_refused"] = True
if self._record_receipt("transport-recovered", proof) is not None: raise CommandError("EVIDENCE_UNAVAILABLE", "Could not save the original write result. Run pending.")
self.saved_write_delivery = proof
await self.acknowledge_runtime_result(receipt["journal_id"])
""",
    )
    return f"""
-- Only strings survive is_hex32. Set cardinality equal to list length
-- means Nodup for those strings. Absence defaults to [], explicit null fails.
def stringKey : Value → Option String
  | .text s => some s
  | _ => none

def tokens (r : Value) : Value :=
  if r.has "confirmation_client_request_ids" then r.field "confirmation_client_request_ids"
  else .array []

def safeOwners (r : Value) :=
  let ids := tokens r
  let ks := ids.items.map stringKey
  ids.isArray && ks.all (fun k => k.any hex32) && decide ks.Nodup &&
    !ks.contains (stringKey (r.field "client_request_id"))

def owns (r : Value) (token : String) :=
  (r.field "client_request_id").sameText token ||
  ((tokens r).isArray && (tokens r).items.any (fun v => v.sameText token))

structure Write where
  token : String
  session : String
  route : String
  arguments : Value

-- encode takes the purchase case-normalization flag. Its output is opaque.
def writeOwners (w : Write) (v : Value) :=
  (v.field "requests").items.filter (fun r => owns r w.token)

def writeCheck (encode : Bool → Value → String) (w : Write) (v : Value) :=
  let found := writeOwners w v
  let row := found.headD .null
  if {invalid} then false else
  if !(v.field "requests").items.all safeOwners then false else
  if {mismatch} then false else
  if {wrong} then false else
  let again := !(row.field "client_request_id").sameText w.token
  if again && !(w.route == "purchase_item" || w.route == "purchase_tile") then false else
  let upper := again && w.route == "purchase_item"
  encode upper w.arguments == encode upper (row.field "arguments")

def writeRecovery (encode : Bool → Value → String) (w : Write) (v : Value)
    (suffix saved : Bool) : List Event :=
  if !(writeCheck encode w v) || !suffix || !saved then [] else
  [.save,.remember,.send (key v).number]
"""


def extract():
    return (
        "-- Generated by receipt.py\nimport PythonData\nimport Effects\nnamespace Runtime.Data\n"
        + read_guard()
        + wire_guard()
        + confirmation()
        + recovery()
        + write_guard()
        + "\nend Runtime.Data\n"
    )


def mutations(work, lean, decoded):
    from effects import reject_mutations

    reject_mutations(
        work,
        lean,
        "Receipt",
        "Decoded",
        decoded,
        [
            ("v.number ≤ 2^63-1", "v.number ≤ 2^63", "boundedExact"),
            ("atLeast (key x) (prev + 1)", "atLeast (key x) prev", "scanExact"),
            (
                "(key v).number == (id : Int)",
                "(key v).number != (id : Int)",
                "readExact",
            ),
            (
                "reported.number != (id : Int)",
                "reported.number == (id : Int)",
                "ackWireExact",
            ),
            ('("kind",.text "query")', '("kind",.text "action")', "successExact"),
            (
                '((d.field "noop").isFlag true)',
                '((d.field "noop").isFlag false)',
                "confirmationExact",
            ),
            ('(atLeast (d.field "remaining") 1)', 'true', 'validTransition'),
            ("!ks.contains", "ks.contains", "safeOwnersExact"),
            ("found.length != 1", "found.length == 0", "writeOwnerExact"),
            ("!suffix || !saved", "!suffix || saved", "writeSendExact"),
            ("rows.length != 1", "rows.length == 0", "queryBindingExact"),
            (
                "[.save,.remember,.send (key v).number] ++",
                "[.send (key v).number,.remember,.save] ++",
                "evidenceBeforeAck",
            ),
        ],
    )
