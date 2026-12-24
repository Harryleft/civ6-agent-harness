"""Extract shared player-choice receipt and domain-specific confirmation guards."""
import ast
import re

from civ_mcp.lua import choices
from effects import method, match, reject_mutations
from guards import translate


def common():
    match(method("lua/choices.py", "_target_literal").body, r"""
if isinstance(target, str):
    if re.search(r"[|\x00-\x1f\x85\u2028\u2029]", target):
        raise ValueError("Unrepresentable player choice identifier")
elif type(target) is not int or not 0 <= target < 10**14:
    raise ValueError("Unrepresentable dedication index")
return json.dumps(target, ensure_ascii=False)
""")
    match(method("game_state.py", "_player_choice").body, '''
def prepare(scope, token):
    plan = _plan(
        operation, ("player", scope.owner), lq.build_player_choice_confirmation(operation, target, token),
        lambda rows, _: lq.parse_player_choice_confirmation(rows, operation, target, token),
        tag="CHOICE", tool="set_research" if operation == "set_civic" else operation,
        entrypoint=operation, intent=(target,), details={"target": target},
        guidance=f"Repeat {operation} with the original target to confirm only. ",
    )
    submit = lq.build_player_choice(operation, target, token, scope_guard=scope.guard(""))
    return plan, submit

return await self._submit_witness(operation, None, setup=prepare, intent=(target,))
''')
    for op, arg in (("change_government", "government_type"), ("set_civic", "civic_name"),
                    ("set_research", "tech_name"), ("choose_dedication", "dedication_index")):
        f = method("game_state.py", op)
        match(f.body, f'return await self._player_choice("{op}", {arg})')
    match(method("server.py", "set_research").body, '''
gs = _get_game(ctx)
params = {"tech_or_civic": tech_or_civic, "category": category}
return await _logged(ctx, "set_research", params,
        lambda: gs.set_civic(tech_or_civic) if category.lower() == "civic" else gs.set_research(tech_or_civic),
        validation_error=_validation_msg("set_research", params, "Error: "))
''')
    match(method("lua/choices.py", "parse_player_choice_confirmation").body[:6], '''
row = one_row(lines, "CHOICE_CONFIRMED|", 6, forbidden=("CHOICE_OBSERVED|", "ERR:", "Error:"))
request = one_row(lines, "CHOICE_REQUEST|", 4)
if not row or row[1:4] != [token, operation, str(target)] or not request or request[1] != token: return None
label, detail = row[4:]
if request[2] not in ("true", "false"): return None
noop = request[2] == "true"
''')
    gates = set()
    for op, target in (("change_government", "GOVERNMENT_TEST"), ("set_civic", "CIVIC_TEST"),
                       ("set_research", "TECH_TEST"), ("choose_dedication", 71)):
        submit, read = choices._parts(op)
        src = choices.build_player_choice_confirmation(op, target, "abcd")
        head, sep, tail = src.partition(read)
        assert sep and src.startswith(choices._CONTEXT)
        header = " ".join(head.removeprefix(choices._CONTEXT).split())
        header = header.replace(f'"{op}"', 'operation').replace(choices._target_literal(target), "target")
        assert " ".join(tail.split()).startswith('end) if ok then print("CHOICE_REQUEST|"..r.token.."|"..tostring(r.noop).."|"..tostring(r.name or r.target)) print("CHOICE_CONFIRMED|"..r.token.."|"..r.operation.."|"..tostring(r.target).."|"..label.."|"..detail) else print("CHOICE_OBSERVED|abcd|"..tostring(label)) end ')
        gates.add(header)
        _, sep, body = choices.build_player_choice(op, target, "abcd").partition(submit)
        assert sep
        call = 'r.accepted=Players[r.owner]:GetCulture():RequestChangeGovernment(r.hash)' if op == 'change_government' else 'UI.RequestPlayerOperation(r.owner,r.op,r.params)'
        ack = 'r.considerationEntered=true; Players[r.owner]:GetCulture():SetGovernmentChangeConsidered(true); r.considerationReturned=true ' if op == 'change_government' else ''
        assert " ".join(body.split()).split('if not (__civmcpPlayerChoice',1)[1].split('print("OK:',1)[0] == (
            ' and __civmcpPlayerChoice.token==token) then __civmcpPlayerChoice=r if not r.noop then r.entered=true '
            + call + ' r.returned=true end ' + ack + 'end ')
    (header,) = gates
    before, after = header.split('assert((r.noop')
    assert before == ('local r=__civmcpPlayerChoice local ok,label,detail=pcall(function() '
        'assert(type(r)=="table" and r.token=="abcd" and r.operation==operation and r.target==target,"RECEIPT_MISSING_OR_MISMATCHED") '
        'assert(r.owner==Game.GetLocalPlayer(),"CHOICE_OWNER_CHANGED") ')
    guard, busy = after.split(',"REQUEST_NOT_RETURNED") ')
    assert busy == 'assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")'
    return translate(ast.parse('(r.noop' + guard, mode="eval").body, {
        "r.noop == true": "r.noop", "r.noop == false": "(!r.noop)",
        "r.entered": "r.entered", "r.returned": "r.returned",
        "r.entered == true": "r.entered", "r.returned == true": "r.returned",
    })


def research(op):
    submit, read = (" ".join(t.split()) for t in choices._parts(op))
    src = re.fullmatch(r'local row=GameInfo\.(\w+)\[r.target\];assert\(row and row\.(\w+)==r.target,"TARGET_NOT_FOUND"\) '
        r'r.index=integer\(row.Index\);r.hash=integer\(row.Hash\) assert\(r.index>=0,"TARGET_NOT_FOUND"\) '
        r'local domain=Players\[r.owner\]:(\w+)\(\) assert\(row.Repeatable==true or not readBool\(function\(\) return domain:(\w+)\(r.index\) end\),"ALREADY_COMPLETED"\) '
        r'local current=readInt\(function\(\) return domain:(\w+)\(\) end\);assert\(current>=-1,"ELIGIBILITY_UNKNOWN"\) r.noop=current==r.index '
        r'if not r.noop then assert\(readBool\(function\(\) return domain:(\w+)\(r.index\) end\),"NOT_ELIGIBLE"\) '
        r'r.op=PlayerOperations\.(\w+) assert\(r.op~=nil and PlayerOperations.VALUE_EXCLUSIVE~=nil and type\(UI.RequestPlayerOperation\)=="function","OPERATION_UNAVAILABLE"\) '
        r'r.params=\{\[PlayerOperations\.(\w+)\]=r.hash,\[PlayerOperations.PARAM_INSERT_MODE\]=PlayerOperations.VALUE_EXCLUSIVE\} end', submit)
    assert src
    table, field, getter, completed, current, can, send, param = src.groups()
    match_read = re.fullmatch(r'local row=GameInfo\.(\w+)\[r.target\] assert\(row and row\.(\w+)==r.target and row.Index==r.index and row.Hash==r.hash and r.index>=0,"TARGET_IDENTITY_CHANGED"\) '
         r'assert\(Players\[r.owner\]:(\w+)\(\):(\w+)\(\)==r.index,"TARGET_UNCONFIRMED"\) return r.noop and "ALREADY_SELECTED" or "(\w+)",r.target',read)
    assert match_read and match_read.groups()[:4] == (table, field, getter, current)
    assert (table, field, getter, completed, current, can) == (
        ("Technologies","TechnologyType","GetTechs","HasTech","GetResearchingTech","CanResearch")
        if op == "set_research" else ("Civics","CivicType","GetCulture","HasCivic","GetProgressingCivic","CanProgress"))
    return f'⟨"{send}", "{param}", "{match_read[5]}"⟩'


def dedication():
    _, read = choices._parts("choose_dedication")
    src = " ".join(read.split())
    assert src == ('local eras=Game.GetEras() local era=eraIndex(eras:GetCurrentEra()) if era~=r.era then r.invalid=true end '
        'assert(not r.invalid,"ERA_CHANGED") local row=GameInfo.CommemorationTypes[r.target] '
        'assert(r.index==r.target and row and row.Index==r.target and row.CommemorationType==r.name,"DEDICATION_IDENTITY_CHANGED") '
        'assert(includes(eras:GetPlayerActiveCommemorations(r.owner),r.index),"DEDICATION_UNCONFIRMED") if not r.noop then '
        'assert(integer(eras:GetPlayerNumAllowedCommemorations(r.owner))==r.allowed-1,"DEDICATION_SLOT_UNCONFIRMED") end '
        'return r.noop and "DEDICATION_UNCHANGED" or "DEDICATION_CHOSEN",r.name')
    assert " ".join(choices._CONTEXT.split()).endswith(
        'local function includes(values,target) assert(_denseLen(values),"CHOICES_UNAVAILABLE") local seen={} for _,value in ipairs(values) do '
        'assert(integer(value)>=0 and not seen[value],"INVALID_DEDICATION_LIST") seen[value]=true end return seen[target]==true end')


def extract():
    dedication()
    return TEMPLATE.replace("@guard@", common()).replace("@tech@", research("set_research")).replace("@civic@", research("set_civic"))


TEMPLATE = """-- Generated by player_choices.py from shared receipt checks and native calls.
import Government
import AckController
namespace Runtime.Choices

structure Ticket where
  token : String
  operation : String
  target : String
  owner : Int
  noop : Bool
  entered : Bool
  returned : Bool

structure Intent where
  token : String
  operation : String
  target : String
  owner : Int

def authentic (i : Intent) (r : Ticket) (busy : Option Bool) :=
  r.token == i.token && r.operation == i.operation && r.target == i.target &&
  r.owner == i.owner && @guard@ && busy == some false

structure Route where
  operation : String
  parameter : String
  result : String
  deriving DecidableEq

def route (civic : Bool) : Route := if civic then @civic@ else @tech@

structure Research where
  civic : Bool
  index : Int
  hash : Int
  current : Int
  repeatable : Bool
  completed : Option Bool
  eligible : Option Bool
  available : Bool
  name : String
  afterName : String
  afterIndex : Int
  afterHash : Int
  after : Int

def prepare (target : String) (x : Research) :=
  x.name == target && decide (0 ≤ x.index) && (x.repeatable || x.completed == some false) &&
  decide (-1 ≤ x.current) && (x.current == x.index || (x.eligible == some true && x.available))

def request (x : Research) (target : String) : Option (String × String × Int) :=
  if prepare target x && x.current != x.index then
    some ((route x.civic).operation,(route x.civic).parameter,x.hash)
  else none

def readResearch (i : Intent) (r : Ticket) (busy : Option Bool) (x : Research) :=
  if authentic i r busy && x.afterName == r.target && x.afterIndex == x.index &&
      x.afterHash == x.hash && decide (0 ≤ x.index) && x.after == x.index then
    some (if r.noop then "ALREADY_SELECTED" else (route x.civic).result)
  else none

-- Active indexes after the native dense-array and integer checks.
def scanActive : List Nat → List Nat → Option (List Nat)
  | seen, [] => some seen
  | seen, v :: vs => if seen.contains v then none else scanActive (v :: seen) vs

structure Dedication where
  era : Nat
  now : Nat
  invalid : Bool
  index : Nat
  target : Nat
  key : Nat
  name : String
  found : String
  active : List Nat
  slots : Int
  left : Int

def readDedication (d : Dedication) (noop : Bool) :=
  if d.invalid || d.now != d.era then none
  else if d.index == d.target && d.key == d.target && d.found == d.name &&
      (scanActive [] d.active).any (·.contains d.index) &&
      (noop || d.left == d.slots - 1) then
    some (if noop then "DEDICATION_UNCHANGED" else "DEDICATION_CHOSEN")
  else none

end Runtime.Choices
"""


def mutations(work, lean, generated):
    reject_mutations(work, lean, "Selections", "PlayerReads", generated, [
        ("r.token == i.token", "true", "authenticExact"),
        ('"PARAM_TECH_TYPE"', '"PARAM_CIVIC_TYPE"', "researchOperation"),
        ("x.afterHash == x.hash", "true", "researchReadback"),
        ("d.left == d.slots - 1", "true", "dedicationReadback"),
    ])
