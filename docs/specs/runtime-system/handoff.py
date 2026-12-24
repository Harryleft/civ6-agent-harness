"""Source checks and expression translation for submitted hotseat handoffs."""

import ast

from effects import SRC, match, method, reject_mutations
from guards import translate


def extract():
    path = "../../scripts/hotseat_agent.py"
    fn = method(path, "owns_handoff")
    match(
        fn.body[:-1],
        """
journal = getattr(app,'journal',None)
owner = getattr(app.game,'hotseat_handoff_journal_id',None)
if journal is None or owner is None: return False
""",
    )
    ret = fn.body[-1]
    assert isinstance(ret, ast.Return)
    (check,) = [n for n in ast.walk(ret) if isinstance(n, ast.GeneratorExp)]
    (gen,) = check.generators
    assert (
        ast.unparse(gen.target) == "r"
        and ast.unparse(gen.iter) == "journal.requests()"
        and not gen.ifs
        and not gen.is_async
    )
    row = translate(
        check.elt,
        {
            "r['journal_id'] == owner": "r.id == owner",
            "r['tool'] == name": "r.tool == name",
            "r['session_id'] == app.session_id": "r.session == app",
            "r['controller_epoch'] == journal.epoch": "r.epoch == epoch",
        },
    )
    expr = translate(
        ret.value,
        {
            "name in {'begin_hotseat_turn', 'end_hotseat_turn'}": '(name == "begin_hotseat_turn" || name == "end_hotseat_turn")',
            "is_int(pending.get('epoch'), 1)": '(atLeast (p.field "epoch") 1)',
            "pending['epoch'] == journal.epoch": '((p.field "epoch").number == (epoch : Int))',
            "is_int(pending.get('journal_id'), 1)": "(atLeast (key p) 1)",
            "pending['journal_id'] == owner": "((key p).number == (owner : Int))",
            "is_int(pending.get('seat'), 0, 1)": '(atLeast (p.field "seat") 0 && decide ((p.field "seat").number ≤ 1))',
            "pending['seat'] == seat": '((p.field "seat").number == (seat : Int))',
            "pending.get('tool') == name": '(p.field "tool").sameText name',
            "pending.get('session') == session_id": '(p.field "session").sameText session',
            "pending.get('phase') == 'submitted'": '(p.field "phase").sameText "submitted"',
            "any(" + ast.unparse(check) + ")": f"(rows.any fun r => {row})",
        },
    )
    match(
        method(path, "read_pending").body,
        """
pending=loads_strict(pending_path().read_text(encoding='utf-8'))
if not isinstance(pending,dict): raise ValueError("Expected a shared request")
return pending
""",
    )
    (dispatch,) = [
        n
        for n in ast.walk(method(path, "guarded_logged"))
        if isinstance(n, ast.If)
        and ast.unparse(n.test)
        == "tool_name in {'begin_hotseat_turn', 'end_hotseat_turn'}"
    ]
    assert not dispatch.orelse
    match(
        dispatch.body[:-1],
        """
handoff=read_pending() if pending_path().exists() else {}
observing_handoff=owns_handoff(app,tool_name,handoff)
live=getattr(app.game,'hotseat_handoff_journal_id',None) is not None
""",
    )
    stop = dispatch.body[-1]
    assert not stop.orelse
    match(
        stop.body,
        '''return "ERR:OUTCOME_UNKNOWN|The original handoff has no matching live controller."''',
    )
    refused = translate(
        stop.test,
        {
            "live": "live",
            "getattr(app, 'journal', None) is not None": "journal",
            "handoff.get('phase') == 'submitted'": "submitted",
            "observing_handoff": "observing",
        },
    )
    match(
        method(path, "submit_handoff").body,
        """
if getattr(game,'hotseat_handoff_journal_id',None) is not None:
    raise ValueError("Cannot submit over an unconfirmed handoff")
owner=enter_submission(external=True)
if owner is not None:
    game.hotseat_handoff_journal_id=owner
    pending.update(journal_id=owner,epoch=game.conn.controller_epoch)
pending['phase']='submitted'
write_pending(pending)
""",
    )
    for name in ("begin_hotseat_turn", "end_hotseat_turn"):
        action = method(path, name).body[1]
        assert isinstance(action, ast.AsyncFunctionDef)
        match(
            action.body[:5],
            """
begin_preparation()
game=server._get_game(ctx)
conn=game.conn
pending=read_pending()
observe_submission(getattr(game,'hotseat_handoff_journal_id',None))
""",
        )
        branch = action.body[5]
        assert (
            isinstance(branch, ast.If)
            and not branch.orelse
            and ast.unparse(branch.test) == "pending['phase'] == 'registered'"
        )
        match(branch.body[-2:-1], "submit_handoff(game,pending)")
        (send,) = [
            n
            for n in ast.walk(action)
            if isinstance(n, ast.Call)
            and ast.unparse(n.func)
            in {"conn.execute_in_named_state", "conn.execute_write"}
            and ("OnOk()" in ast.unparse(n) or "UI.RequestAction(" in ast.unparse(n))
        ]
        assert branch.body[-1].value.value is send
    fields = method("snapshot.py", "pending_facts").body[0].value
    keys = [ast.literal_eval(k) for k in fields.keys]
    assert (
        keys.count("handoff") == 1
        and ast.unparse(fields.values[keys.index("handoff")])
        == "getattr(game, 'handoff_pending', False)"
    )
    tree = ast.parse((SRC / "game_state.py").read_text())
    (prop,) = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "handoff_pending"
    ]
    match(
        [prop],
        "handoff_pending=property(lambda self: self.hotseat_handoff_journal_id is not None)",
    )
    match(
        method("game_state.py", "pending_recovery_facts").body[1:2],
        """
if self.hotseat_handoff_journal_id is not None:
    details["handoff"]={"journal_id": self.hotseat_handoff_journal_id}
""",
    )
    match(
        method("snapshot.py", "pending_requests").body,
        """
details=getattr(game,"pending_recovery_facts",None)
details=details if isinstance(details,dict) else {}
return [{"owner":owner,"status":"pending","message":message,"submitted":None,
         "next_command":command,**details.get(owner,{})}
        for owner,(message,command) in _PENDING_GUIDANCE.items() if facts.get(owner)]
""",
    )
    (table,) = [
        n
        for n in ast.parse((SRC / "snapshot.py").read_text()).body
        if isinstance(n, ast.Assign)
        and ast.unparse(n.targets[0]) == "_PENDING_GUIDANCE"
    ]
    assert ast.literal_eval(table.value)["handoff"][1] == "pending"
    # Journal keys are unique. The action-only token guard cannot skip a
    # handoff. status_reads.py also checks and translates the other arms.
    setup, enrich = method("server.py", "_enrich_pending").body
    match([setup], 'by_id = {r["journal_id"]: r for r in records}')
    assert (ast.unparse(enrich.target), ast.unparse(enrich.iter)) == ("owner", "owners")
    assert not enrich.orelse and len(enrich.body) == 5
    assert ast.unparse(enrich.body[2].test) == "owner['owner'] == 'action'" and not enrich.body[2].orelse
    match(
        enrich.body[:2] + enrich.body[3:],
        """
row = by_id.get(owner.get("journal_id"))
if row is None or row["session_id"] != session or row["controller_epoch"] != epoch: continue
owner["state"]=row["state"]
if owner["owner"]=="handoff":
    if row["tool"]=="begin_hotseat_turn": owner["next_command"]="hotseat begin"
    if row["tool"]=="end_hotseat_turn": owner["next_command"]="hotseat end"
""",
    )
    return f"""-- Generated by handoff.py
import Units
import Composition
namespace Runtime.Seat
open Runtime.Data

structure Record where
  id : Nat
  tool : String
  session : String
  epoch : Nat

-- Positive request and epoch are the live controller values. The shared
-- file and the active journal have distinct session namespaces.
def matchesOwner (name session app : String) (seat epoch owner : Nat)
    (p : Value) (rows : List Record) : Bool :=
  {expr}

def refuse (live journal submitted observing : Bool) : Bool := {refused}

-- A possible send requires the registered branch to reach submit_handoff
-- and all intervening operations (including write_pending) to succeed.
def maySend (registered live ok : Bool) := registered && !live && ok

def hasPending (owner : Option Nat) (others : List Bool) :=
  Admission.pythonHasPending (owner.isSome :: others)

def guidance (id epoch : Nat) (app : String) (rows : List Record) : String :=
  match rows.find? (fun r => r.id == id) with
  | some r =>
    if r.session == app && r.epoch == epoch then
      if r.tool == "begin_hotseat_turn" then "hotseat begin"
      else if r.tool == "end_hotseat_turn" then "hotseat end" else "pending"
    else "pending"
  | none => "pending"
end Runtime.Seat
"""


def mutations(work, lean, code):
    reject_mutations(
        work,
        lean,
        "Seat",
        "Handoff",
        code,
        [
            ('then "hotseat begin"', 'then "hotseat end"', "guideExact"),
            ("r.tool == name", "r.tool != name", "ownerExact"),
            ("live || (journal", "live && (journal", "liveRequiresEvidence"),
            ("registered && !live", "registered || !live", "neverResubmit"),
            ("owner.isSome :: others", "false :: others", "handoffVisible"),
        ],
    )
