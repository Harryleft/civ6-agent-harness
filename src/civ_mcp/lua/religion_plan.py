from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.results import ResultText

_FACTS = W_CORE + '''
local function integer(v) return wInt(v,nil,"FACT_UNAVAILABLE") end
local function available(b,r) local gr=Game.GetReligion();assert(gr:IsInSomePantheon(b)==false and gr:IsInSomeReligion(b)==false and gr:IsTooManyForReligion(b,r)==false,"BELIEF_UNAVAILABLE") end
local function beliefSet(owner,religion)
 local entry,records=nil,Game.GetReligion():GetReligions();assert(type(records)=="table","RELIGIONS_UNAVAILABLE")
 for _,rec in pairs(records) do if rec.Religion==religion then assert(entry==nil and rec.Founder==owner,"RELIGION_IDENTITY_CHANGED");entry=rec end end
 assert(entry and type(entry.Beliefs)=="table","RELIGION_UNCONFIRMED")
 local set={};for _,id in pairs(entry.Beliefs) do integer(id);assert(id>=0 and not set[id],"BELIEF_SET_UNAVAILABLE");set[id]=true end;return set
end
local function exactSet(a,e) for id in pairs(a) do assert(e[id],"UNEXPECTED_BELIEF") end;for id in pairs(e) do assert(a[id],"BELIEF_UNCONFIRMED") end end
local function parameters()
 assert(type(UI.RequestPlayerOperation)=="function" and PlayerOperations.PARAM_INSERT_MODE~=nil and PlayerOperations.VALUE_EXCLUSIVE~=nil,"OPERATION_UNAVAILABLE")
 return {[PlayerOperations.PARAM_INSERT_MODE]=PlayerOperations.VALUE_EXCLUSIVE}
end
'''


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


def build_religion_plan(religion_type: str, follower_belief: str, founder_belief: str, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(__civmcpReligionPlan==nil or type(__civmcpReligionPlan)=="table","RECEIPT_STORAGE_UNAVAILABLE");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local pr,gr=Players[owner]:GetReligion(),Game.GetReligion()
 local current,pantheon,earned=integer(pr:GetReligionTypeCreated()),integer(pr:GetPantheon()),integer(pr:GetNumBeliefsEarned())
 local rel,follower,founder=GameInfo.Religions[{j(religion_type)}],GameInfo.Beliefs[{j(follower_belief)}],GameInfo.Beliefs[{j(founder_belief)}]
 assert(rel and rel.Pantheon==false and rel.RequiresCustomName~=true,"INVALID_RELIGION")
 assert(follower and follower.BeliefClassType=="BELIEF_CLASS_FOLLOWER","INVALID_FOLLOWER_BELIEF")
 assert(founder and founder.BeliefClassType=="BELIEF_CLASS_FOUNDER","INVALID_FOUNDER_BELIEF");assert(follower.Index~=founder.Index,"DUPLICATE_BELIEF")
 local r=wScope(owner,{{token={j(token)},kind="found_religion",religion=integer(rel.Index),religionType={j(religion_type)},
  followerType={j(follower_belief)},founderType={j(founder_belief)},pantheon=pantheon,earned=earned,baseline={{}},confirmed=0}})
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
elseif ok then print("RELIGION_PLAN_CONFIRMED|"..r.token.."|"..r.kind.."|"..r.religionType.."|"..r.followerType.."|"..r.founderType.."|"..status)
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
    if expected is not None and (not row or tuple(row[3:-1]) != expected):
        return None
    if not row or row[1:3] != [token, kind] or row[-1] not in {"CONFIRMED", "UNCHANGED"}:
        return None
    suffix = "UNCHANGED" if row[-1] == "UNCHANGED" else "FOUNDED"
    if kind == "choose_pantheon" and len(row) == 5:
        message = f"PANTHEON_{suffix}|{row[3]}"
    elif kind == "found_religion" and len(row) == 7:
        message = f"RELIGION_{suffix}|{row[3]}|{row[4]}|{row[5]}"
    else:
        return None
    return ResultText(message, kind="action", status="confirmed", data={"submitted": False, "noop": True}) if suffix == "UNCHANGED" else message
