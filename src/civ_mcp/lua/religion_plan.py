import re

from civ_mcp.lua._local_operation import observe_local, submit_local
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.results import ResultText

BELIEF_FACTS = '''
local function integer(v) return wInt(v,nil,"FACT_UNAVAILABLE") end
local function available(b,r) local gr=Game.GetReligion();assert(gr:IsInSomePantheon(b)==false and gr:IsInSomeReligion(b)==false and gr:IsTooManyForReligion(b,r)==false,"BELIEF_UNAVAILABLE") end
local function beliefSet(owner,religion)
 local entry,records=nil,Game.GetReligion():GetReligions();assert(type(records)=="table","RELIGIONS_UNAVAILABLE")
 for _,rec in pairs(records) do if rec.Religion==religion then assert(entry==nil and rec.Founder==owner,"RELIGION_IDENTITY_CHANGED");entry=rec end end
 assert(entry and type(entry.Beliefs)=="table","RELIGION_UNCONFIRMED")
 local set={};for _,id in pairs(entry.Beliefs) do integer(id);assert(id>=0 and not set[id],"BELIEF_SET_UNAVAILABLE");set[id]=true end;return set
end
local function beliefCount(set)
 local n=0
 for _ in pairs(set) do n=n+1 end
 return n
end
local function beliefSlots(owner,religion)
 local pr=Players[owner]:GetReligion()
 assert(religion>0 and pr:GetReligionTypeCreated()==religion,"OWN_RELIGION_REQUIRED")
 local earned=integer(pr:GetNumBeliefsEarned())
 local equipped=beliefSet(owner,religion)
 local n=beliefCount(equipped)
 assert(n>=2 and n<=earned and earned<=4,"BELIEF_SLOTS_UNAVAILABLE")
 return earned-n,earned,equipped
end
local function exactSet(a,e) for id in pairs(a) do assert(e[id],"UNEXPECTED_BELIEF") end;for id in pairs(e) do assert(a[id],"BELIEF_UNCONFIRMED") end end
local function parameters()
 assert(type(UI.RequestPlayerOperation)=="function" and PlayerOperations.PARAM_INSERT_MODE~=nil and PlayerOperations.VALUE_EXCLUSIVE~=nil,"OPERATION_UNAVAILABLE")
 return {[PlayerOperations.PARAM_INSERT_MODE]=PlayerOperations.VALUE_EXCLUSIVE}
end
'''


_FACTS = W_CORE + BELIEF_FACTS


def build_pantheon_plan(belief_type: str, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(__civmcpReligionPlan==nil or type(__civmcpReligionPlan)=="table","RECEIPT_STORAGE_UNAVAILABLE");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local rel=Players[owner]:GetReligion();local belief=GameInfo.Beliefs[{j(belief_type)}]
 assert(belief and belief.BeliefClassType=="BELIEF_CLASS_PANTHEON","INVALID_PANTHEON_BELIEF")
 local current=integer(rel:GetPantheon());local noop,params=current==belief.Index,nil
 if not noop then
  assert(current<0,"ALREADY_HAS_PANTHEON");assert(rel:CanCreatePantheon()==true,"CANNOT_CREATE_PANTHEON")
  available(belief.Index,integer(rel:GetReligionTypeCreated()));params=parameters();params[PlayerOperations.PARAM_BELIEF_TYPE]=integer(belief.Hash)
  assert(PlayerOperations.FOUND_PANTHEON~=nil,"OPERATION_UNAVAILABLE")
 end
 return wScope(owner,{{token={j(token)},kind="choose_pantheon",belief=integer(belief.Index),beliefType={j(belief_type)},params=params,noop=noop}})
end)
if not ok then print("ERR:RELIGION_PLAN_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpReligionPlan=r
if not r.noop then r.entered=true;UI.RequestPlayerOperation(r.owner,PlayerOperations.FOUND_PANTHEON,r.params);r.returned=true end
print("OK:RELIGION_PLAN_REQUESTED|"..r.token)''', _FACTS)


def build_religion_plan(religion_type: str, follower_belief: str, founder_belief: str, token: str, *, custom_name: str | None = None) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(__civmcpReligionPlan==nil or type(__civmcpReligionPlan)=="table","RECEIPT_STORAGE_UNAVAILABLE");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local pr,gr=Players[owner]:GetReligion(),Game.GetReligion()
 local current,pantheon,earned=integer(pr:GetReligionTypeCreated()),integer(pr:GetPantheon()),integer(pr:GetNumBeliefsEarned())
 local rel,follower,founder=GameInfo.Religions[{j(religion_type)}],GameInfo.Beliefs[{j(follower_belief)}],GameInfo.Beliefs[{j(founder_belief)}]
 assert(rel and rel.Pantheon==false and type(rel.RequiresCustomName)=="boolean","INVALID_RELIGION")
 local requestedName={j(custom_name, ensure_ascii=False) if custom_name is not None else 'nil'}
 local name=requestedName
 if rel.RequiresCustomName then
  if current<0 then
   local rename=GameCapabilities.HasCapability("CAPABILITY_RENAME")
   if rename==true then
    assert(name and Locale.ToUpper(name)~=Locale.ToUpper(Locale.Lookup("LOC_UI_RELIGION_CHOOSE_RELIGION_NAME")),"CUSTOM_NAME_REQUIRED")
   else
    assert(rename==false and not name,"RENAME_UNAVAILABLE")
    name=Locale.Lookup(rel.Name)
   end
   assert(type(name)=="string" and name~="" and type(gr.GetName)=="function"
    and PlayerOperations.PARAM_RELIGION_CUSTOM_NAME~=nil,"CUSTOM_NAME_UNAVAILABLE")
  elseif name then assert(gr:GetName(current)==name,"RELIGION_NAME_MISMATCH") end
 else assert(not name,"UNEXPECTED_CUSTOM_NAME") end
 assert(follower and follower.BeliefClassType=="BELIEF_CLASS_FOLLOWER","INVALID_FOLLOWER_BELIEF")
 -- Keep the public founder_belief argument. ReligionScreen allows any unused
 -- non-pantheon class after the mandatory follower belief.
 local secondClass=founder and founder.BeliefClassType
 assert(secondClass=="BELIEF_CLASS_FOUNDER" or secondClass=="BELIEF_CLASS_WORSHIP"
  or secondClass=="BELIEF_CLASS_ENHANCER","INVALID_SECOND_BELIEF")
 assert(follower.Index~=founder.Index,"DUPLICATE_BELIEF")
 local r=wScope(owner,{{token={j(token)},kind="found_religion",religion=integer(rel.Index),religionType={j(religion_type)},
  followerType={j(follower_belief)},founderType={j(founder_belief)},pantheon=pantheon,earned=earned,name=name,requestedName=requestedName,baseline={{}},confirmed=0}})
 if current>=0 then
  assert(current==r.religion,"RELIGION_ALREADY_CREATED");r.baseline=beliefSet(owner,current)
  assert(r.baseline[follower.Index] and r.baseline[founder.Index],"RELIGION_ALREADY_CREATED_WITH_OTHER_BELIEFS");r.noop=true;return r
 end
 assert(pantheon>=0 and earned>=2,"FOUNDING_NOT_READY");assert(gr:HasBeenFounded(rel.Index)==false,"RELIGION_UNAVAILABLE")
 local records=gr:GetReligions();assert(type(records)=="table","RELIGIONS_UNAVAILABLE")
 for _,entry in pairs(records) do assert(entry.Religion~=rel.Index and entry.Founder~=owner,"RELIGION_BASELINE_CHANGED") end
 available(follower.Index,current);available(founder.Index,current)
 assert(PlayerOperations.FOUND_RELIGION~=nil and PlayerOperations.ADD_BELIEF~=nil,"OPERATION_UNAVAILABLE")
 local p1,p2,p3=parameters(),parameters(),parameters();p1[PlayerOperations.PARAM_RELIGION_TYPE]=integer(rel.Hash)
 if name then p1[PlayerOperations.PARAM_RELIGION_CUSTOM_NAME]=name end
 p2[PlayerOperations.PARAM_BELIEF_TYPE],p3[PlayerOperations.PARAM_BELIEF_TYPE]=integer(follower.Hash),integer(founder.Hash)
 r.phases={{{{op=PlayerOperations.FOUND_RELIGION,params=p1}},{{op=PlayerOperations.ADD_BELIEF,params=p2,belief=integer(follower.Index)}},{{op=PlayerOperations.ADD_BELIEF,params=p3,belief=integer(founder.Index)}}}}
 return r
end)
if not ok then print("ERR:RELIGION_PLAN_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpReligionPlan=r
if not r.noop then local ph=r.phases[1];ph.entered=true;UI.RequestPlayerOperation(r.owner,ph.op,ph.params);ph.returned=true end
print("OK:RELIGION_PLAN_REQUESTED|"..r.token)''', _FACTS)


_OBSERVE = _FACTS + '''
local function observe(r,token)
 assert(type(r)=="table" and r.token==token,"RECEIPT_UNAVAILABLE");assert(sameScope(r),"SCOPE_CHANGED");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local pr=Players[r.owner]:GetReligion()
 if r.kind=="choose_pantheon" then assert(r.noop or r.entered==true and r.returned==true,"REQUEST_NOT_RETURNED");assert(pr:GetPantheon()==r.belief,"PANTHEON_UNCONFIRMED");return r.noop and "UNCHANGED" or "CONFIRMED" end
 assert(pr:GetPantheon()==r.pantheon,"PANTHEON_CHANGED")
 if r.name then
  assert(pr:GetReligionTypeCreated()==r.religion and Game.GetReligion():GetName(r.religion)==r.name,"RELIGION_NAME_UNCONFIRMED")
 end
 if r.noop then assert(pr:GetReligionTypeCreated()==r.religion,"RELIGION_CHANGED");exactSet(beliefSet(r.owner,r.religion),r.baseline);return "UNCHANGED" end
 assert(r.phases[1].entered==true and r.phases[1].returned==true,"FOUNDING_REQUEST_NOT_RETURNED");assert(pr:GetReligionTypeCreated()==r.religion,"RELIGION_UNCONFIRMED")
 local actual,expected=beliefSet(r.owner,r.religion),{};for id in pairs(r.baseline) do expected[id]=true end;r.confirmed=1
 for i=2,3 do
  local ph=r.phases[i]
  if ph.entered then assert(ph.returned==true,"BELIEF_REQUEST_NOT_RETURNED:"..i);assert(actual[ph.belief],"BELIEF_UNCONFIRMED:"..i);expected[ph.belief]=true;r.confirmed=i
  else
   exactSet(actual,expected);assert(integer(pr:GetNumBeliefsEarned())>=2,"EARNED_BELIEFS_UNAVAILABLE");available(ph.belief,r.religion)
   assert(type(UI.RequestPlayerOperation)=="function" and PlayerOperations.ADD_BELIEF==ph.op,"OPERATION_UNAVAILABLE");return "READY",i
  end
 end
 exactSet(actual,expected);return "CONFIRMED"
end
'''


def build_religion_confirmation(token: str) -> str:
    return emit(f'''
local r=__civmcpReligionPlan;local ok,status,nextPhase=pcall(observe,r,{j(token)})
if type(r)=="table" and r.token=={j(token)} and r.phases then
 local parts={{}};for i,ph in ipairs(r.phases) do table.insert(parts,i..":"..tostring(ph.entered==true).."/"..tostring(ph.returned==true)) end
 print("RELIGION_PROGRESS|"..r.token.."|confirmed:"..r.confirmed.."/3|entered/returned:"..table.concat(parts,","))
end
if ok and status=="READY" then print("RELIGION_PLAN_READY|"..r.token.."|"..nextPhase)
elseif ok and r.kind=="choose_pantheon" then print("RELIGION_PLAN_CONFIRMED|"..r.token.."|"..r.kind.."|"..r.beliefType.."|"..status)
elseif ok then
 -- Preserve UTF-8 and separator characters in the existing pipe-delimited receipt.
 local suffix=""
 if r.requestedName then suffix="|"..r.requestedName:gsub(".",function(c) return string.format("%02x",string.byte(c)) end) end
 print("RELIGION_PLAN_CONFIRMED|"..r.token.."|"..r.kind.."|"..r.religionType.."|"..r.followerType.."|"..r.founderType..suffix.."|"..status)
else print("RELIGION_PLAN_OBSERVED|{token}|"..tostring(status)) end''', _OBSERVE)


def build_religion_continuation(token: str) -> str:
    return emit(f'''
local r=__civmcpReligionPlan;local ok,status,nextPhase=pcall(observe,r,{j(token)})
if ok and status=="READY" then local ph=r.phases[nextPhase];ph.entered=true;UI.RequestPlayerOperation(r.owner,ph.op,ph.params);ph.returned=true;print("OK:RELIGION_PLAN_CONTINUED|"..r.token.."|"..nextPhase)
else print("RELIGION_PLAN_OBSERVED|{token}|"..tostring(status)) end''', _OBSERVE)


def religion_plan_ready(lines: list[str], token: str) -> bool:
    return one_row(lines, "RELIGION_PLAN_READY|", forbidden=("RELIGION_PLAN_CONFIRMED|", "RELIGION_PLAN_OBSERVED|")) in (["RELIGION_PLAN_READY", token, "2"], ["RELIGION_PLAN_READY", token, "3"])


def parse_religion_confirmation(lines: list[str], kind: str, token: str, *, expected: tuple[str, ...] | None = None) -> str | None:
    row = one_row(lines, "RELIGION_PLAN_CONFIRMED|", forbidden=("RELIGION_PLAN_READY|", "RELIGION_PLAN_OBSERVED|"))
    if kind == "found_religion" and expected is not None and len(expected) == 4:
        expected = (*expected[:3], expected[3].encode("utf-8").hex())
    if expected is not None and (not row or tuple(row[3:-1]) != expected):
        return None
    if not row or row[1:3] != [token, kind] or row[-1] not in {"CONFIRMED", "UNCHANGED"}:
        return None
    suffix = "UNCHANGED" if row[-1] == "UNCHANGED" else "FOUNDED"
    if kind == "choose_pantheon" and len(row) == 5:
        message = f"PANTHEON_{suffix}|{row[3]}"
    elif kind == "found_religion" and (len(row) == 7 or (len(row) == 8 and expected is not None)):
        message = f"RELIGION_{suffix}|{row[3]}|{row[4]}|{row[5]}"
    else:
        return None
    return ResultText(message, kind="action", status="confirmed", data={"submitted": False, "noop": True}) if suffix == "UNCHANGED" else message


def build_evangelize(unit_id: int, token: str) -> str:
    return submit_local(unit_id, token, tag="EVANGELIZE", kind="UNIT_APOSTLE",
                        operation="UNITOPERATION_EVANGELIZE_BELIEF", context=BELIEF_FACTS + '''
local function baseline(r,unit)
 local row=GameInfo.Units[r.unitType]
 assert(row.EvangelizeBelief==true,"EVANGELIZE_UNAVAILABLE")
 r.charges=wInt(unit:GetSpreadCharges(),3,"INSUFFICIENT_SPREAD_CHARGES")
 r.religion=wInt(unit:GetReligionType(),1)
 local slots,earned,equipped=beliefSlots(r.owner,r.religion)
 assert(earned<4,"NO_MORE_BELIEFS")
 r.earned,r.equipped=earned,equipped
end
local function recheck(r,unit,owned)
 local _,earned,equipped=beliefSlots(r.owner,r.religion)
 assert(earned==r.earned,"BELIEFS_CHANGED")
 exactSet(equipped,r.equipped)
 for _,actor in ipairs({unit,owned}) do
  assert(actor:GetSpreadCharges()==r.charges and actor:GetReligionType()==r.religion,"APOSTLE_CHANGED")
 end
end
''')


def build_evangelize_query(unit_id: int, token: str) -> str:
    return observe_local(unit_id, token, tag="EVANGELIZE", context=BELIEF_FACTS + '''
local function effect(r,unit,owned)
 assert(r.removed and unit==nil and owned==nil,"CONSUMPTION_UNCONFIRMED")
 local slots,earned,equipped=beliefSlots(r.owner,r.religion)
 assert(earned==r.earned+1,"BELIEF_EARNED_UNCONFIRMED")
 exactSet(equipped,r.equipped)
 return "religion:"..r.religion.."|earned:"..r.earned.."->"..earned.."|unspent:"..slots.."|consumed:true"
end
''')


def parse_evangelize(lines: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(lines, "EVANGELIZE_CONFIRMED|", 7, forbidden=("EVANGELIZE_OBSERVED|",))
    if row and row[1:3] == [token, str(unit_id)]:
        detail = "|".join(row[3:])
        if re.fullmatch(r"religion:[1-9][0-9]*\|earned:(?:2->3|3->4)\|unspent:[12]\|consumed:true", detail):
            return f"BELIEF_EARNED|unit:{unit_id}|{detail}|Use religion beliefs before religion add-belief."
    return None


def build_add_belief(belief_type: str, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r=wScope(nil,{{token={j(token)},beliefType={j(belief_type)}}})
 local pr=Players[r.owner]:GetReligion()
 r.religion=wInt(pr:GetReligionTypeCreated(),1)
 local slots,earned,equipped=beliefSlots(r.owner,r.religion)
 local b=GameInfo.Beliefs[r.beliefType]
 assert(b and b.BeliefType==r.beliefType and type(b.BeliefClassType)=="string"
        and b.BeliefClassType~="BELIEF_CLASS_PANTHEON","INVALID_BELIEF")
 r.belief=wInt(b.Index,0)
 r.noop=equipped[r.belief]==true
 if not r.noop then
  assert(slots>0,"NO_UNSPENT_BELIEF")
  available(r.belief,r.religion)
  r.params=parameters()
  assert(PlayerOperations.ADD_BELIEF~=nil and PlayerOperations.PARAM_BELIEF_TYPE~=PlayerOperations.PARAM_INSERT_MODE,"OPERATION_UNAVAILABLE")
  r.params[PlayerOperations.PARAM_BELIEF_TYPE]=integer(b.Hash)
 end
 local _,current,actual=beliefSlots(r.owner,r.religion)
 assert(current==earned,"EARNED_CHANGED")
 exactSet(actual,equipped)
 equipped[r.belief]=true
 r.expected,r.earned=equipped,earned
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"SCOPE_CHANGED")
 return r
end)
if not ok then print("ERR:ADD_BELIEF_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpAddBelief=r
if not r.noop then
 r.entered=true
 UI.RequestPlayerOperation(r.owner,PlayerOperations.ADD_BELIEF,r.params)
 r.returned=true
end
print("OK:ADD_BELIEF_REQUESTED|"..r.token)''', _FACTS)


def build_add_belief_query(token: str) -> str:
    return emit(f'''
local r=__civmcpAddBelief
local ok,detail=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and sameScope(r),"RECEIPT_UNAVAILABLE")
 assert(r.noop or r.entered and r.returned,"REQUEST_NOT_RETURNED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local slots,earned,actual=beliefSlots(r.owner,r.religion)
 assert(r.earned==earned and GameInfo.Beliefs[r.beliefType].Index==r.belief,"BELIEF_CHANGED")
 exactSet(actual,r.expected)
 assert(sameScope(r),"SCOPE_CHANGED")
 return r.beliefType.."|"..r.religion.."|"..slots.."|"..(r.noop and "UNCHANGED" or "ADDED")
end)
if ok then print("ADD_BELIEF_CONFIRMED|"..r.token.."|"..detail)
else print("ADD_BELIEF_OBSERVED|{token}|"..tostring(detail)) end''', _FACTS)


def parse_add_belief(lines: list[str], belief_type: str, token: str) -> str | None:
    row = one_row(lines, "ADD_BELIEF_CONFIRMED|", 6, forbidden=("ADD_BELIEF_OBSERVED|",))
    if (not row or row[1:3] != [token, belief_type] or row[5] not in {"ADDED", "UNCHANGED"}
            or not re.fullmatch("[1-9][0-9]*", row[3]) or row[4] not in {"0", "1", "2"}):
        return None
    message = f"BELIEF_{row[5]}|religion:{row[3]}|belief:{belief_type}|unspent:{row[4]}"
    if row[5] == "UNCHANGED":
        return ResultText(message, kind="action", status="confirmed", data={"submitted": False, "noop": True})
    return message
