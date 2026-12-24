"""Translate the two government readback branches. Replay from MCP to the durable receipt."""
import ast
from contextlib import closing
import re
from unittest.mock import patch

from civ_mcp import server
from civ_mcp.lua import choices
from civ_mcp.runtime_journal import RuntimeJournal
from effects import match as check_ast, method, reject_mutations
from guards import translate


def preflight():
    from civ_mcp.lua.government_conditions import LUA_GOVERNMENT_CONDITIONS
    # With readBool, missing/mistyped/throwing reads abort pcall. A false
    # first operand also refuses the operation without forcing its thunk.
    assert " ".join(LUA_GOVERNMENT_CONDITIONS.split()) == (
        'local function governmentBool(v) if type(v)=="function" then v=v() end;if type(v)=="boolean" then return v end end '
        'local function governmentAnd(a,b) a=governmentBool(a);if a==false then return false end '
        'b=governmentBool(b);if b==false then return false end if a==true and b==true then return true end end '
        'local function governmentNot(v) v=governmentBool(v);if v~=nil then return not v end end '
        'local function governmentTurnAllowed(a,s) return governmentAnd(a,s) end '
        'local function governmentFreeChangeWindow(cur,cc) if type(cur)~="number" or cur~=math.floor(cur) then return nil end '
        'return cur==-1 or governmentBool(cc) end local function governmentNewChangeAllowed(can,made,win) '
        'return governmentAnd(can,function() return governmentAnd(governmentNot(made),win) end) end')
    submit, _ = choices._government()
    assert submit.startswith(LUA_GOVERNMENT_CONDITIONS)
    assert " ".join(submit.removeprefix(LUA_GOVERNMENT_CONDITIONS).split()) == (
        'local culture=Players[r.owner]:GetCulture() local row=GameInfo.Governments[r.target];'
        'assert(row and row.GovernmentType==r.target,"GOVERNMENT_NOT_FOUND") '
        'r.index=integer(row.Index);r.hash=integer(row.Hash) assert(r.index>=0,"GOVERNMENT_NOT_FOUND") '
        'local current=readInt(function() return culture:GetCurrentGovernment() end) r.noop=current==r.index '
        'assert(type(culture.SetGovernmentChangeConsidered)=="function" and type(culture.GovernmentChangeConsidered)=="function","GOVERNMENT_CONSIDERATION_UNAVAILABLE") '
        'readBool(function() return culture:GovernmentChangeConsidered() end) '
        'assert(governmentTurnAllowed(readBool(function() return Players[r.owner]:IsTurnActive() end), '
        'function() return readBool(function() return Game.IsAllowStrategicCommands(r.owner) end) end),"CANNOT_CHANGE_GOVERNMENT") '
        'if not r.noop then assert(readBool(function() return culture:IsGovernmentUnlocked(r.hash) end),"GOVERNMENT_LOCKED") '
        'assert(governmentNewChangeAllowed(readBool(function() return culture:CanChangeGovernmentAtAll() end), '
        'function() return readBool(function() return culture:GovernmentChangeMade() end) end, '
        'function() return governmentFreeChangeWindow(current, function() return readBool(function() return culture:CivicCompletedThisTurn() end) end) end),"CANNOT_CHANGE_GOVERNMENT") '
        'assert(not readBool(function() return culture:IsInAnarchy() end),"ANARCHY_ALREADY_ACTIVE") '
        'r.anarchyTurns=readInt(function() return culture:GetAnarchyTurns(r.index) end) assert(r.anarchyTurns>=0,"ANARCHY_DURATION_UNAVAILABLE") '
        'r.turn=readInt(function() return Game.GetCurrentGameTurn() end) assert(r.turn>=0 and r.anarchyTurns<=9007199254740991-r.turn,"ANARCHY_INTERVAL_UNAVAILABLE") if r.anarchyTurns>0 then r.previousAnarchyEnd=readInt(function() return culture:GetAnarchyEndTurn() end) end '
        'assert(type(culture.RequestChangeGovernment)=="function","OPERATION_UNAVAILABLE") end')
    return """
-- The subtraction bounds the sum before Lua's binary64 addition.
-- A missing, throwing or non-integral native read maps to none.
structure Setup where
  busy : Option Bool
  named : Option String
  index : Option Int
  hash : Option Int
  current : Option Int
  canAcknowledge : Bool
  considered : Option Bool
  active : Option Bool
  strategic : Option Bool
  unlocked : Option Bool
  canChange : Option Bool
  made : Option Bool
  civic : Option Bool
  anarchy : Option Bool
  duration : Option Int
  turn : Option Int
  previousEnd : Option Int
  canRequest : Bool

def preflight (s : Setup) (target : String) : Option (Int × Int × Bool) := do
  guard (s.busy == some false && s.named == some target)
  let idx ← s.index
  let hash ← s.hash
  guard (0 ≤ idx)
  let cur ← s.current
  guard (s.canAcknowledge && s.considered.isSome && s.active == some true && s.strategic == some true)
  if cur != idx then
    guard (s.unlocked == some true && s.canChange == some true && s.made == some false &&
      (cur == -1 || s.civic == some true) && s.anarchy == some false)
    let turns ← s.duration
    let turn ← s.turn
    guard (decide (0 ≤ turns) && decide (0 ≤ turn) && decide (turns ≤ 9007199254740991 - turn) && (turns == 0 || s.previousEnd.isSome) && s.canRequest)
  return (idx,hash,cur == idx)

inductive Effect where
  | change (hash : Int)
  | consider
  deriving DecidableEq

-- Entering a native call is distinct from its return. A failed
-- RequestChangeGovernment cannot be followed by a consideration call.
def effects (s : Setup) (target : String) (sameToken returned : Bool) : List Effect :=
  match preflight s target with
  | none => []
  | some (_,hash,noop) =>
    if sameToken then [] else
    (if noop then [] else [.change hash]) ++
      (if noop || returned then [.consider] else [])
"""


def branches():
    _, source = choices._government()
    assert choices._parts("change_government")[1] == source
    assert source in choices.build_player_choice_confirmation("change_government", "GOVERNMENT_OLIGARCHY", "abc")
    raw = " ".join(source.split())
    pattern = (
        r'local culture=Players\[r.owner\]:GetCulture\(\) local row=GameInfo.Governments\[r.target\] '
        r'assert\((.*?),"GOVERNMENT_CHANGED_MAPPING"\) local function confirmConsideration\(fact\) '
        r'assert\((.*?),fact\.\."_CONSIDERATION_NOT_RETURNED"\) '
        r'local ok,considered=pcall\(function\(\) return culture:GovernmentChangeConsidered\(\) end\) '
        r'assert\((.*?),fact\.\."_CONSIDERATION_UNCONFIRMED"\) end '
        r'if (.*?) then local label=r.noop and "GOVERNMENT_UNCHANGED" or "GOVERNMENT_CHANGED" '
        r'confirmConsideration\(label\) return label,r.target end '
        r'if (.*?) then local ending=integer\(culture:GetAnarchyEndTurn\(\)\) '
        r'assert\((.*?),"ANARCHY_INTERVAL_UNCONFIRMED"\) confirmConsideration\("GOVERNMENT_CHANGE_STARTED"\) '
        r'return "GOVERNMENT_CHANGE_STARTED","target:"\.\.r.target\.\.",anarchy_until:"\.\.string\.format\("%\.0f",ending\)\.\.",remaining:"\.\.string\.format\("%\.0f",r.anarchyTurns\) '
        r'end error\("GOVERNMENT_UNCONFIRMED"\)'
    )
    match = re.fullmatch(pattern.replace("r.", r"r\."), raw)
    if match is None:
        raise ValueError("Unsupported government confirmation")
    atoms = {
        "row": "x.found",
        "row.GovernmentType == r.target": "(x.name == x.request)",
        "row.Index == r.index": "(x.index == x.target)",
        "row.Hash == r.hash": "(x.hash == x.submittedHash)",
        "r.index >= 0": "decide (0 ≤ x.target)",
        "r.considerationEntered == true": "x.entered",
        "r.considerationReturned == true": "x.returned",
        "ok": "x.ok",
        "considered == true": "x.considered",
        "current == r.index": "(x.current == x.target)",
        "anarchy == false": "(x.first == some false)",
        "r.noop": "x.noop",
        "r.accepted == true": "x.accepted",
        "r.anarchyTurns > 0": "decide (0 < x.duration)",
        "anarchy == true": "(x.second == some true)",
        "made == true": "x.made",
        "ending == r.turn + r.anarchyTurns": "(x.ending == x.turn + x.duration)",
        "ending > r.turn": "decide (x.ending > x.turn)",
        "ending != r.previousAnarchyEnd": "(x.ending != x.prior)",
    }
    for clause in match.groups():
        text = clause.replace("~=", "!=").replace("culture:GetCurrentGovernment()", "current")
        text = text.replace("culture:IsInAnarchy()", "anarchy").replace("culture:GovernmentChangeMade()", "made")
        yield translate(ast.parse(text, mode="eval").body, atoms)


def check_choice_wire():
    # These branches precede the operation-specific tests in every choice.
    # Keep the one_row semantics and the flag interpretation bound to source.
    parser = method("lua/choices.py", "parse_player_choice_confirmation")
    check_ast(parser.body[:6], """
row = one_row(lines, "CHOICE_CONFIRMED|", 6, forbidden=("CHOICE_OBSERVED|", "ERR:", "Error:"))
request = one_row(lines, "CHOICE_REQUEST|", 4)
if not row or row[1:4] != [token, operation, str(target)] or not request or request[1] != token:
    return None
label, detail = row[4:]
if request[2] not in ("true", "false"):
    return None
noop = request[2] == "true"
""")
    chain, _ = parser.body[6:]
    assert ast.unparse(chain.test) == "operation == 'choose_dedication'"
    mismatch, = chain.orelse
    assert ast.unparse(mismatch.test) == "request[3] != target"
    check_ast(mismatch.body, "return None")
    research, = mismatch.orelse
    assert ast.unparse(research.test) == "operation in ('set_research', 'set_civic')"
    gov, = research.orelse
    assert ast.unparse(gov.test) == "operation == 'change_government'"
    check_ast(gov.body[0].body, '''
interval = re.fullmatch(rf"target:{re.escape(str(target))},anarchy_until:([1-9][0-9]*),remaining:([1-9][0-9]*)", detail)
if not interval:
    return None
return ResultText(f"{label}|{detail}", kind="action", status="started",
                  data={"target": target, "anarchy_until": int(interval[1]), "remaining": int(interval[2])})
''')
    check_ast(gov.body[2:], '''
return ResultText(f"{label}|{detail}", kind="action", status="confirmed", data={"target": target})
''')
    check_ast(method("lua/_witness.py", "one_row").body, '''
if any(line.startswith(("ERR:", "MAYBE:", "Error:", *forbidden)) for line in lines):
    return None
rows = [line.split("|") for line in lines if line.startswith(prefix)]
if len(rows) != 1:
    return None
row = rows[0]
if length is not None and (len(row) != length if isinstance(length, int) else len(row) not in length):
    return None
return row
''')
    emitted = choices.build_player_choice_confirmation("change_government", "PROBE", "token")
    assert emitted.count('''if ok then
 print("CHOICE_REQUEST|"..r.token.."|"..tostring(r.noop).."|"..tostring(r.name or r.target))
 print("CHOICE_CONFIRMED|"..r.token.."|"..r.operation.."|"..tostring(r.target).."|"..label.."|"..detail)
else print("CHOICE_OBSERVED|token|"..tostring(label)) end''') == 1


def statuses():
    check_choice_wire()
    # Follow both ResultText constructors through the lifecycle wrapper. Reject
    # unrecognised branches rather than classifying a new label as effective.
    (gov,) = [n for n in ast.walk(method("lua/choices.py", "parse_player_choice_confirmation"))
              if isinstance(n, ast.If) and ast.unparse(n.test) == "operation == 'change_government'"]
    test, effective, done = gov.body
    check_ast(gov.orelse, "return None")
    assert ast.unparse(test.test) == "label == 'GOVERNMENT_CHANGE_STARTED' and (not noop)" and not test.orelse
    check_ast([effective], """
if detail != target or label != ("GOVERNMENT_UNCHANGED" if noop else "GOVERNMENT_CHANGED"):
    return None
""")
    (wrapper,) = [n for n in ast.walk(method("actions.py", "_confirm"))
                  if isinstance(n, ast.If) and ast.unparse(n.test) == "confirmed is not None"]
    check_ast(wrapper.body[-6:], """
status = 'confirmed'
if pending.kind == 'change_government':
    if not isinstance(confirmed, ResultText): return self.unknown()
    status = confirmed.outcome['status']
    data.update(confirmed.outcome['data'])
pending.confirmed = confirmed = ResultText(confirmed, kind="action", status=status, data=data)
if self.pending is pending: self.last_confirmation = confirmed
self._retire(pending, complete=pending.evidence is not None and pending.evidence.completes_journal_request)
return confirmed
""")
    for ret in (test.body[-1], done):
        assert isinstance(ret, ast.Return) and isinstance(ret.value, ast.Call)
        assert ast.unparse(ret.value.func) == "ResultText"
        values = {kw.arg: kw.value for kw in ret.value.keywords}
        assert ast.literal_eval(values["kind"]) == "action"
        status = ast.literal_eval(values["status"])
        assert re.fullmatch("[a-z]+", status)
        yield status


async def replay(path):
    from test_player_choices import ChoiceConn, GameState, GOV, make_ctx
    tool = server.mcp._tool_manager.get_tool("change_government")
    samples = []
    for index, (current, turns, label) in enumerate([
        (0, 0, "GOVERNMENT_CHANGED"), (2, 0, "GOVERNMENT_UNCHANGED"), (0, 3, "GOVERNMENT_CHANGE_STARTED")
    ]):
        with closing(RuntimeJournal(path / f"government-{index}")) as journal:
            conn = ChoiceConn()
            env = conn.lua.globals()
            env.government, env.anarchyTurns = current, turns
            state = GameState(conn)
            ctx = make_ctx(game=state, journal=journal)
            reply = await tool.run({"government_type": GOV}, context=ctx)
            data = reply.structuredContent
            receipt = journal.delivery()
            assert data["result"].partition("|")[0] == label
            assert receipt["result"] == data["result"] and receipt["outcome"] == data["outcome"]
            assert data["runtime_receipt"] == receipt["journal_id"]
            assert receipt["requests"][0]["arguments"]["government_type"] == GOV
            assert env.considerationCalls == 1 and len(env.submissions) == int(current != 2)
            assert not state.pending_action_blocks_mutations
            target = env.GameInfo.Governments[GOV].Index
            status = data["outcome"]["status"]
            assert (status == "confirmed") == (target == env.government and env.anarchy is False)
            assert status == ("started" if turns else "confirmed")
            assert data["outcome"]["data"]["target"] == GOV
            samples.append((target, env.government, label, status))
            assert journal.acknowledge(receipt["journal_id"])
            assert journal.delivery() is None and not journal.requests()
    assert samples[0][0] == samples[0][1] and samples[1][0] == samples[1][1]
    assert samples[2][0] != samples[2][1]
    print("Government MCP/SQLite current/target/status:", [(c, t, s) for t, c, _, s in samples])
    return samples


async def late_change(path):
    """An observation can precede reply delivery. Do not assume engine quiescence."""
    from test_player_choices import ChoiceConn, GameState, GOV, make_ctx

    class Delayed(ChoiceConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if any(line.startswith("CHOICE_CONFIRMED|") for line in rows):
                self.read = self.lua.globals().government
                self.lua.globals().government = self.after
            return rows

    tool = server.mcp._tool_manager.get_tool("change_government")
    results = []
    for after in (2, 0):
        conn = Delayed()
        conn.after = after
        with closing(RuntimeJournal(path / f"later-{after}")) as journal:
            ctx = make_ctx(game=GameState(conn), journal=journal)
            payload = (await tool.run({"government_type": GOV}, context=ctx)).structuredContent
            saved = journal.delivery()
            assert saved["outcome"] == payload["outcome"] and saved["result"] == payload["result"]
            assert conn.read == 2 and conn.lua.globals().government == after
            outcome = payload["outcome"]
            assert outcome["status"] == "confirmed" and outcome["data"]["target"] == GOV
            # Different invocations have different correlation ids.
            results.append((payload["result"], outcome["status"], conn.read, after))
            assert journal.acknowledge(saved["journal_id"])
    assert results[0][:3] == results[1][:3] and results[0][3] != results[1][3]
    print("Government observation/return boundary:", results)


async def extract(work):
    mapping, entered, observed, effective, started, interval = branches()
    transition, final = statuses()
    with patch.object(server.log, "disabled", True):
        samples = await replay(work)
        await late_change(work)
    rows = ", ".join(f'({t}, {c}, "{s}", "{status}")' for t, c, s, status in samples)
    return f"""-- Generated by choice_effects.py. The two IsInAnarchy reads may differ.
import Project
namespace Runtime.Government

{preflight()}
structure Facts where
  found : Bool
  name : String
  request : String
  index : Int
  hash : Int
  submittedHash : Int
  current : Int
  target : Int
  first : Option Bool
  second : Option Bool
  noop : Bool
  accepted : Bool
  made : Bool
  turn : Int
  duration : Int
  ending : Int
  prior : Int
  entered : Bool
  returned : Bool
  ok : Bool
  considered : Bool

def acknowledged (x : Facts) := {entered} && {observed}

def readback (x : Facts) : Option String :=
  if !{mapping} then none
  else if {effective} then
    if acknowledged x then some (if x.noop then "GOVERNMENT_UNCHANGED" else "GOVERNMENT_CHANGED") else none
  else if {started} && {interval} && acknowledged x then
    some "GOVERNMENT_CHANGE_STARTED"
  else none

def status (label : String) :=
  if label == "GOVERNMENT_CHANGE_STARTED" then "{transition}" else "{final}"

-- Wire and SQLite agreed before acknowledgement.
def observed : List (Int × Int × String × String) := [{rows}]

end Runtime.Government
"""


def mutations(work, lean, generated):
    reject_mutations(work, lean, "Government", "ChoiceReads", generated, [
        ("cur == -1 ||", "true ||", "governmentPreflight"),
        ("if sameToken then []", "if false then []", "nativeEffects"),
        ('then "started"', 'then "confirmed"', "confirmedEffective"),
        ("(x.name == x.request)", "true", "effectiveExact"),
        ("(x.current == x.target)", "true", "effectiveExact"),
        ("(x.ending != x.prior)", "true", "startedExact"),
    ])
