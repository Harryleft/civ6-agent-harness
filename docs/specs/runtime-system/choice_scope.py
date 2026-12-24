"""Check the shared choice envelope in actions.py and specialize both scope reads."""
import ast
from effects import method, match, reject_mutations
from civ_mcp.actions import _ActionScope, _scope_probe, _PLAYER_CHOICES
from civ_mcp.lua import choices


def extract():
    assert _PLAYER_CHOICES == {"change_government", "set_research", "set_civic", "choose_dedication"}
    match(method("server.py", "_client_request_id").body, """
value = getattr(getattr(ctx.request_context, "meta", None), "civ6/requestId", None)
return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) else None
""")
    match(method("lua/_helpers.py", "native_integer").body, """
if not re.fullmatch(r"-?[0-9]+", value):
    raise ValueError("invalid native integer")
number = int(value)
if (minimum is not None and number < minimum) or (maximum is not None and number > maximum):
    raise ValueError("native integer outside valid range")
return number
""")
    match(method("lua/_helpers.py", "native_civilization").body, """
if not re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", civilization):
    raise ValueError("invalid native civilization")
return civilization.removeprefix("CIVILIZATION_").lower()
""")
    match(method("lua/_helpers.py", "native_game_identity").body, """
number = native_integer(seed)
try:
    if float(number) != number:
        raise ValueError("world seed would round in Lua")
except OverflowError as exc:
    raise ValueError("world seed exceeds Lua numeric range") from exc
return native_civilization(civilization), number
""")
    match(method("actions.py", "from_fields").body, """
_, seed_value = native_game_identity(civilization, seed)
return cls(civilization, seed_value, native_integer(turn, minimum=0, maximum=2**53 - 1), native_integer(owner, minimum=0, maximum=63))
""")
    match(method("actions.py", "prepare_scope").body[0].body, """
lines = await self.conn.execute_write(_scope_probe("ACTION_SCOPE") + f'print("{lq.SENTINEL}")')
rows = [row.split("|") for row in lines if row.startswith("ACTION_SCOPE|")]
if len(rows) != 1 or len(rows[0]) != 5: raise ValueError("missing or ambiguous native scope")
scope = _ActionScope.from_fields(*rows[0][1:])
if known_identity is not None and scope.identity != known_identity: raise ValueError("world changed; read the current game before acting")
return scope
""")
    match(method("actions.py", "_identity_rows").body, """
return [line.split("|") for line in lines if line.startswith(prefix)]
""")
    match(method("actions.py", "observe_scope_rows").body, """
complete = len(rows) == 1
for row in rows:
    if len(row) != 5 or not self.observe_scope(*row[1:]): complete = False
return complete
""")
    match(method("actions.py", "observe_scope").body, """
p, known = self.pending, True
ident = p.identity if p else None
for val, parse, exp in (
    (civilization, native_civilization, ident[0] if ident else None), (seed, native_integer, ident[1] if ident else None),
    (turn, lambda v: native_integer(v, minimum=0), p.turn if p else None), (owner, lambda v: native_integer(v, minimum=0, maximum=63), p.owner if p else None),
):
    if val is None: continue
    try: obs = parse(val)
    except ValueError: known = False
    else:
        if ident is not None and exp is not None and obs != exp: p.invalidate_scope()
return known
""")
    match(method("actions.py", "_confirmed_action").body, """
if pending.evidence is not None and pending.evidence.invalidates_scope is not None and pending.evidence.invalidates_scope(pending.observed):
    pending.invalidate_scope()
if pending.identity is not None:
    complete = self.observe_scope_rows(_identity_rows(pending.observed))
    if pending.kind in _PLAYER_CHOICES:
        after = self.observe_scope_rows(_identity_rows(pending.observed, "CHOICE_IDENTITY|"))
        complete = complete and after
    pending.scope_confirmable = complete and not pending.details.get("scope_invalid", False)
    if not pending.scope_confirmable: return None
return pending.evidence.confirm(pending.observed, pending.success) if pending.evidence is not None else None
""")
    confirm = method("actions.py", "_confirm")
    match(confirm.body[1:4], """
probe = _scope_probe("ACTION_IDENTITY", bound_owner=pending.owner) if pending.identity is not None else ""
query = probe + pending.query
if probe and pending.kind in _PLAYER_CHOICES:
    query += _scope_probe("CHOICE_IDENTITY", bound_owner=pending.owner)
""")
    loop, = (node for node in ast.walk(confirm) if isinstance(node, ast.While))
    assert ast.unparse(loop.test) == "True"
    read = loop.body[2]
    assert isinstance(read, ast.With)
    match(read.body[:3], """
ret, rows = await fetch(pending.context, query)
if ret is not None: return ret
pending.observed = rows
""")
    assert ast.unparse(read.body[-1]) == "confirmed = self._confirmed_action(pending)"
    scope = _ActionScope("CIVILIZATION_TEST", 101, 5, 3)
    for op in _PLAYER_CHOICES:
        code = choices.build_player_choice(op, 7 if op == "choose_dedication" else "TEST",
                                           "abcd", scope_guard=scope.guard(""))
        assert code.index('if not ok then print("ERR:CHOICE_REFUSED|') < code.index(scope.guard("")) < code.index("__civmcpPlayerChoice=r")
    assert _scope_probe("ACTION_IDENTITY", bound_owner=3).replace("ACTION_IDENTITY|", "CHOICE_IDENTITY|") == _scope_probe("CHOICE_IDENTITY", bound_owner=3)
    return """-- Generated by choice_scope.py
import ChoiceOutput
namespace Runtime.ChoiceScope

-- A missing field failed native_integer or native_civilization. None as
-- an entire row means a wrong column count: that row is not inspected.
structure World where
  civ : String
  seed : Int
  turn : Nat
  owner : Nat
  deriving DecidableEq

structure Probe where
  civ : Option String
  seed : Option Int
  turn : Option Nat
  owner : Option Nat

def compareField [BEq α] (v : Option α) (expected : α) (state : Bool × Bool) :=
  match v with
  | none => (false,state.2)
  | some x => if x != expected then (state.1,true) else state

def observe (w : World) (r : Probe) (s : Bool × Bool) :=
  compareField r.owner w.owner (compareField r.turn w.turn
    (compareField r.seed w.seed (compareField r.civ w.civ s)))

def scan (w : World) (xs : List (Option Probe)) (initial : Bool × Bool) :=
  xs.foldl (fun state row => match row with
    | none => (false,state.2)
    | some p => observe w p state) initial

def readScope (w : World) (xs : List (Option Probe)) (bad : Bool) :=
  scan w xs (xs.length == 1,bad)

def bracket (w : World) (lo hi : List (Option Probe)) (bad : Bool) :=
  let a := readScope w lo bad
  let b := readScope w hi a.2
  (a.1 && b.1 && !b.2,b.2)

end Runtime.ChoiceScope
"""


def mutations(work, lean, code):
    reject_mutations(work, lean, "ScopeTrace", "Probes", code, [
        ("a.1 && b.1 && !b.2", "a.1 && !b.2", "scopeWindow"),
        ("readScope w hi a.2", "readScope w hi bad", "scopeWindow"),
        ("if x != expected", "if x == expected", "scopeFields"),
    ])
