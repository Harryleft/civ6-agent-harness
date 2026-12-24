import json
import re

from civ_mcp.results import ResultText
from civ_mcp.lua._witness import confirmed_effect, one_row
from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua.government_conditions import LUA_GOVERNMENT_CONDITIONS


_CONTEXT = LUA_DENSE_LEN + '''
local function integer(value)
 assert(type(value)=="number" and value==value and math.abs(value)<math.huge and value==math.floor(value),"ELIGIBILITY_UNKNOWN")
 return value
end
local function readBool(fn)
 local ok,value=pcall(fn);assert(ok and type(value)=="boolean","ELIGIBILITY_UNKNOWN");return value
end
local function readInt(fn)
 local ok,value=pcall(fn);assert(ok,"ELIGIBILITY_UNKNOWN");return integer(value)
end
local function eraIndex(value)
 integer(value);assert(value>=0 and GameInfo.Eras[value]~=nil,"ERA_UNAVAILABLE");return value
end
local function includes(values,target)
 assert(_denseLen(values),"CHOICES_UNAVAILABLE")
 local seen={}
 for _,value in ipairs(values) do
  assert(integer(value)>=0 and not seen[value],"INVALID_DEDICATION_LIST")
  seen[value]=true
 end
 return seen[target]==true
end
'''


def _research(operation: str) -> tuple[str, str]:
    tech = operation == 'set_research'
    table, getter, has, current, can, op, param = (
        ('Technologies', 'GetTechs', 'HasTech', 'GetResearchingTech', 'CanResearch', 'RESEARCH', 'PARAM_TECH_TYPE')
        if tech else ('Civics', 'GetCulture', 'HasCivic', 'GetProgressingCivic', 'CanProgress', 'PROGRESS_CIVIC', 'PARAM_CIVIC_TYPE')
    )
    type_field = 'TechnologyType' if tech else 'CivicType'
    prepare = f'''
 local row=GameInfo.{table}[r.target];assert(row and row.{type_field}==r.target,"TARGET_NOT_FOUND")
 r.index=integer(row.Index);r.hash=integer(row.Hash)
 assert(r.index>=0,"TARGET_NOT_FOUND")
 local domain=Players[r.owner]:{getter}()
 assert(row.Repeatable==true or not readBool(function() return domain:{has}(r.index) end),"ALREADY_COMPLETED")
 local current=readInt(function() return domain:{current}() end);assert(current>=-1,"ELIGIBILITY_UNKNOWN")
 r.noop=current==r.index
 if not r.noop then
  assert(readBool(function() return domain:{can}(r.index) end),"NOT_ELIGIBLE")
  r.op=PlayerOperations.{op}
  assert(r.op~=nil and PlayerOperations.VALUE_EXCLUSIVE~=nil and type(UI.RequestPlayerOperation)=="function","OPERATION_UNAVAILABLE")
  r.params={{[PlayerOperations.{param}]=r.hash,[PlayerOperations.PARAM_INSERT_MODE]=PlayerOperations.VALUE_EXCLUSIVE}}
 end
'''
    confirm = f'''
 local row=GameInfo.{table}[r.target]
 assert(row and row.{type_field}==r.target and row.Index==r.index and row.Hash==r.hash and r.index>=0,"TARGET_IDENTITY_CHANGED")
 assert(Players[r.owner]:{getter}():{current}()==r.index,"TARGET_UNCONFIRMED")
 return r.noop and "ALREADY_SELECTED" or "{'RESEARCHING' if tech else 'PROGRESSING'}",r.target
'''
    return prepare, confirm


def _government() -> tuple[str, str]:
    return LUA_GOVERNMENT_CONDITIONS + '''
 local culture=Players[r.owner]:GetCulture()
 local row=GameInfo.Governments[r.target];assert(row and row.GovernmentType==r.target,"GOVERNMENT_NOT_FOUND")
 r.index=integer(row.Index);r.hash=integer(row.Hash)
 assert(r.index>=0,"GOVERNMENT_NOT_FOUND")
 local current=readInt(function() return culture:GetCurrentGovernment() end)
 r.noop=current==r.index
 assert(type(culture.SetGovernmentChangeConsidered)=="function"
  and type(culture.GovernmentChangeConsidered)=="function","GOVERNMENT_CONSIDERATION_UNAVAILABLE")
 readBool(function() return culture:GovernmentChangeConsidered() end)
 assert(governmentTurnAllowed(readBool(function() return Players[r.owner]:IsTurnActive() end),
  function() return readBool(function() return Game.IsAllowStrategicCommands(r.owner) end) end),"CANNOT_CHANGE_GOVERNMENT")
 if not r.noop then
  assert(readBool(function() return culture:IsGovernmentUnlocked(r.hash) end),"GOVERNMENT_LOCKED")
  assert(governmentNewChangeAllowed(readBool(function() return culture:CanChangeGovernmentAtAll() end),
   function() return readBool(function() return culture:GovernmentChangeMade() end) end,
   function() return governmentFreeChangeWindow(current,
    function() return readBool(function() return culture:CivicCompletedThisTurn() end) end) end),"CANNOT_CHANGE_GOVERNMENT")
  assert(not readBool(function() return culture:IsInAnarchy() end),"ANARCHY_ALREADY_ACTIVE")
  r.anarchyTurns=readInt(function() return culture:GetAnarchyTurns(r.index) end)
  assert(r.anarchyTurns>=0,"ANARCHY_DURATION_UNAVAILABLE")
  r.turn=readInt(function() return Game.GetCurrentGameTurn() end)
  assert(r.turn>=0 and r.anarchyTurns<=9007199254740991-r.turn,"ANARCHY_INTERVAL_UNAVAILABLE")
  if r.anarchyTurns>0 then r.previousAnarchyEnd=readInt(function() return culture:GetAnarchyEndTurn() end) end
  assert(type(culture.RequestChangeGovernment)=="function","OPERATION_UNAVAILABLE")
 end
''', '''
 local culture=Players[r.owner]:GetCulture()
 local row=GameInfo.Governments[r.target]
 assert(row and row.GovernmentType==r.target and row.Index==r.index and row.Hash==r.hash and r.index>=0,"GOVERNMENT_CHANGED_MAPPING")
 local function confirmConsideration(fact)
  assert(r.considerationEntered==true and r.considerationReturned==true,fact.."_CONSIDERATION_NOT_RETURNED")
  local ok,considered=pcall(function() return culture:GovernmentChangeConsidered() end)
  assert(ok and considered==true,fact.."_CONSIDERATION_UNCONFIRMED")
 end
 if culture:GetCurrentGovernment()==r.index and culture:IsInAnarchy()==false then
  local label=r.noop and "GOVERNMENT_UNCHANGED" or "GOVERNMENT_CHANGED"
  confirmConsideration(label)
  return label,r.target
 end
 if not r.noop and r.accepted==true and r.anarchyTurns>0 and culture:IsInAnarchy()==true
  and culture:GovernmentChangeMade()==true then
  local ending=integer(culture:GetAnarchyEndTurn())
  assert(ending==r.turn+r.anarchyTurns and ending>r.turn and ending~=r.previousAnarchyEnd,"ANARCHY_INTERVAL_UNCONFIRMED")
  confirmConsideration("GOVERNMENT_CHANGE_STARTED")
  return "GOVERNMENT_CHANGE_STARTED","target:"..r.target..",anarchy_until:"..string.format("%.0f",ending)..",remaining:"..string.format("%.0f",r.anarchyTurns)
 end
 error("GOVERNMENT_UNCONFIRMED")
'''


def _parts(operation: str) -> tuple[str, str]:
    if operation == 'change_government':
        return _government()
    if operation == 'choose_dedication':
        return '''
 local eras=Game.GetEras()
 r.index=integer(r.target)
 local row=GameInfo.CommemorationTypes[r.index];assert(row and row.Index==r.index,"DEDICATION_NOT_FOUND")
 r.name=row.CommemorationType
 r.era=eraIndex(eras:GetCurrentEra())
 r.noop=includes(eras:GetPlayerActiveCommemorations(r.owner),r.index)
 if not r.noop then
  r.allowed=integer(eras:GetPlayerNumAllowedCommemorations(r.owner))
  assert(r.allowed>0,"NO_DEDICATION_NEEDED")
  assert(includes(eras:GetPlayerCommemorateChoices(r.owner),r.index),"DEDICATION_NOT_AVAILABLE")
  r.op=PlayerOperations.COMMEMORATE
  assert(r.op~=nil and type(UI.RequestPlayerOperation)=="function","OPERATION_UNAVAILABLE")
  r.params={[PlayerOperations.PARAM_COMMEMORATION_TYPE]=r.index}
 end
''', '''
 local eras=Game.GetEras()
 local era=eraIndex(eras:GetCurrentEra())
 if era~=r.era then r.invalid=true end
 assert(not r.invalid,"ERA_CHANGED")
 local row=GameInfo.CommemorationTypes[r.target]
 assert(r.index==r.target and row and row.Index==r.target and row.CommemorationType==r.name,"DEDICATION_IDENTITY_CHANGED")
 assert(includes(eras:GetPlayerActiveCommemorations(r.owner),r.index),"DEDICATION_UNCONFIRMED")
 if not r.noop then
  assert(integer(eras:GetPlayerNumAllowedCommemorations(r.owner))==r.allowed-1,"DEDICATION_SLOT_UNCONFIRMED")
 end
 return r.noop and "DEDICATION_UNCHANGED" or "DEDICATION_CHOSEN",r.name
'''
    return _research(operation)


def _target_literal(target: str | int) -> str:
    # Lua 5.1 removes the backslash from JSON Unicode escapes. Pass UTF-8
    # verbatim and reject values that the pipe-delimited readback cannot echo.
    if isinstance(target, str):
        if re.search(r"[|\x00-\x1f\x85\u2028\u2029]", target):
            raise ValueError("Unrepresentable player choice identifier")
    elif type(target) is not int or not 0 <= target < 10**14:
        # Native Lua tostring uses 14 significant digits before switching to e notation.
        raise ValueError("Unrepresentable dedication index")
    return json.dumps(target, ensure_ascii=False)


def build_player_choice(operation: str, target: str | int, token: str, *, scope_guard: str = "") -> str:
    prepare, _ = _parts(operation)
    submit = ('r.accepted=Players[r.owner]:GetCulture():RequestChangeGovernment(r.hash)'
              if operation == 'change_government' else 'UI.RequestPlayerOperation(r.owner,r.op,r.params)')
    acknowledge = ('r.considerationEntered=true; Players[r.owner]:GetCulture():SetGovernmentChangeConsidered(true); r.considerationReturned=true'
                   if operation == 'change_government' else '')
    return _CONTEXT + f'''
local token={json.dumps(token)}
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r={{token=token,operation={json.dumps(operation)},target={_target_literal(target)},owner=Game.GetLocalPlayer()}}
 {prepare}
 return r
end)
if not ok then print("ERR:CHOICE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
{scope_guard}
if not (__civmcpPlayerChoice and __civmcpPlayerChoice.token==token) then
 __civmcpPlayerChoice=r
 if not r.noop then
  r.entered=true
  {submit}
  r.returned=true
 end
 {acknowledge}
end
print("OK:CHOICE_REQUESTED|"..r.operation.."|"..tostring(r.target))
print("{SENTINEL}")
'''


def build_player_choice_confirmation(operation: str, target: str | int, token: str) -> str:
    _, confirm = _parts(operation)
    return _CONTEXT + f'''
local r=__civmcpPlayerChoice
local ok,label,detail=pcall(function()
 assert(type(r)=="table" and r.token=={json.dumps(token)} and r.operation=={json.dumps(operation)}
  and r.target=={_target_literal(target)},"RECEIPT_MISSING_OR_MISMATCHED")
 assert(r.owner==Game.GetLocalPlayer(),"CHOICE_OWNER_CHANGED")
 assert((r.noop==true and not r.entered and not r.returned) or
  (r.noop==false and r.entered==true and r.returned==true),"REQUEST_NOT_RETURNED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 {confirm}
end)
if ok then
 print("CHOICE_REQUEST|"..r.token.."|"..tostring(r.noop).."|"..tostring(r.name or r.target))
 print("CHOICE_CONFIRMED|"..r.token.."|"..r.operation.."|"..tostring(r.target).."|"..label.."|"..detail)
else print("CHOICE_OBSERVED|{token}|"..tostring(label)) end
print("{SENTINEL}")
'''


def parse_player_choice_confirmation(lines: list[str], operation: str, target: str | int, token: str) -> str | None:
    row = one_row(lines, "CHOICE_CONFIRMED|", 6, forbidden=("CHOICE_OBSERVED|", "ERR:", "Error:"))
    request = one_row(lines, "CHOICE_REQUEST|", 4)
    if not row or row[1:4] != [token, operation, str(target)] or not request or request[1] != token:
        return None
    label, detail = row[4:]
    if request[2] not in ("true", "false"):
        return None
    noop = request[2] == "true"
    if operation == "choose_dedication":
        if (label != ("DEDICATION_UNCHANGED" if noop else "DEDICATION_CHOSEN")
                or detail != request[3] or not re.fullmatch(r"COMMEMORATION_[A-Z0-9_]+", detail)):
            return None
    elif request[3] != target:
        return None
    elif operation in ("set_research", "set_civic"):
        expected = "RESEARCHING" if operation == "set_research" else "PROGRESSING"
        if detail != target or label != ("ALREADY_SELECTED" if noop else expected):
            return None
    elif operation == "change_government":
        if label == "GOVERNMENT_CHANGE_STARTED" and not noop:
            interval = re.fullmatch(rf"target:{re.escape(str(target))},anarchy_until:([1-9][0-9]*),remaining:([1-9][0-9]*)", detail)
            if not interval:
                return None
            return ResultText(f"{label}|{detail}", kind="action", status="started",
                              data={"target": target, "anarchy_until": int(interval[1]), "remaining": int(interval[2])})
        if detail != target or label != ("GOVERNMENT_UNCHANGED" if noop else "GOVERNMENT_CHANGED"):
            return None
        # Even retaining the current government sends a consideration acknowledgement.
        return ResultText(f"{label}|{detail}", kind="action", status="confirmed", data={"target": target})
    else:
        return None
    return confirmed_effect(f'{label}|{detail}', noop=noop)
