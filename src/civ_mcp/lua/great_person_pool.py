from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row

_CTX = W_CORE + LUA_DENSE_LEN + '''
local function timeline(gp)
 local entries=gp:GetTimeline();assert(_denseLen(entries)~=nil,"TIMELINE_INCOMPLETE");return entries
end
local function amount(v) return wNonneg(v,"RESOURCE_UNAVAILABLE") end
local function balance(o,c,cls) return c=="GP_POINTS" and amount(Players[o]:GetGreatPeoplePoints():GetPointsTotal(cls)) or c=="YIELD_GOLD" and amount(Players[o]:GetTreasury():GetGoldBalance()) or amount(Players[o]:GetReligion():GetFaithBalance()) end
local function ownedUnits(o) local r={};for _,u in Players[o]:GetUnits():Members() do local id=u:GetID();assert(scopeIndex(id) and u:GetOwner()==o,"UNIT_ID_UNAVAILABLE");r[id]=u end;return r end
'''


def build_great_person_pool_action(kind: str, individual: int, currency: str, token: str) -> str:
    return emit(f'''
local token,kind,currency={j(token)},{j(kind)},{j(currency)}
local ok,r=pcall(function()
 assert(__civmcpGPPool==nil or type(__civmcpGPPool)=="table","RECEIPT_STORAGE_UNAVAILABLE");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner,gp,entry=Game.GetLocalPlayer(),Game.GetGreatPeople(),nil
 for _,e in ipairs(timeline(gp)) do if e.Individual=={individual} then assert(entry==nil,"AMBIGUOUS_CANDIDATE");entry=e end end
 assert(entry,"CANDIDATE_UNAVAILABLE");local class=entry.Class;assert(scopeIndex(class),"CLASS_UNAVAILABLE")
 local params,cost,op={{[PlayerOperations.PARAM_GREAT_PERSON_INDIVIDUAL_TYPE]={individual}}},nil,nil
 if kind=="recruit_great_person" then assert(gp:CanRecruitPerson(owner,{individual})==true,"CANNOT_RECRUIT");cost=amount(entry.Cost);op=PlayerOperations.RECRUIT_GREAT_PERSON
 elseif kind=="reject_great_person" then assert(gp:CanRejectPerson(owner,{individual})==true,"CANNOT_REJECT");cost=amount(gp:GetRejectCost(owner,{individual}));op=PlayerOperations.REJECT_GREAT_PERSON
 else
  local yield;if currency=="YIELD_GOLD" then yield=YieldTypes.GOLD else yield=YieldTypes.FAITH end;assert(yield~=nil,"CURRENCY_UNAVAILABLE")
  assert(gp:CanPatronizePerson(owner,{individual},yield)==true,"CANNOT_PATRONIZE");cost=amount(gp:GetPatronizeCost(owner,{individual},yield))
  params[PlayerOperations.PARAM_YIELD_TYPE]=yield;op=PlayerOperations.PATRONIZE_GREAT_PERSON
 end
 local before=balance(owner,currency,class);assert(before>=cost,"INSUFFICIENT_RESOURCE")
 assert(op~=nil and type(UI.RequestPlayerOperation)=="function","OPERATION_UNAVAILABLE")
 local ids={{}};for id,_ in pairs(ownedUnits(owner)) do ids[id]=true end
 return wScope(owner,{{token=token,kind=kind,individual={individual},currency=currency,class=class,cost=cost,before=before,
  ids=ids,params=params,operation=op,name=Locale.Lookup(GameInfo.GreatPersonIndividuals[{individual}].Name)}})
end)
if not ok then print("ERR:GP_POOL_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if not (__civmcpGPPool and __civmcpGPPool.token==token) then __civmcpGPPool=r;r.entered=true;UI.RequestPlayerOperation(r.owner,r.operation,r.params);r.returned=true end
print("OK:GP_POOL_REQUESTED|"..kind.."|individual:{individual}")''', _CTX)


def build_great_person_pool_query(kind: str, individual: int, currency: str, token: str) -> str:
    return emit(f'''
local r=__civmcpGPPool;local reason="RECEIPT_MISSING_OR_MISMATCHED"
local ok,unitID,pointsNetChange=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.kind=={j(kind)} and r.individual=={individual} and r.currency=={j(currency)})
 reason="SCOPE_CHANGED";assert(sameScope(r));reason="REQUEST_NOT_RETURNED";assert(r.entered==true and r.returned==true)
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false);reason="RESOURCE_UNCONFIRMED"
 local after=balance(r.owner,r.currency,r.class);local exactCost=math.abs(after-(r.before-r.cost))<0.01
 local entries
 local function advancedClass()
  local cls=GameInfo.GreatPersonClasses and GameInfo.GreatPersonClasses[r.class];if not cls or type(cls.GreatPersonClassType)~="string" or #cls.GreatPersonClassType==0 then return false end
  local c,cand=0,nil;for _,e in ipairs(entries) do if e.Class==r.class then c=c+1;cand=e end end
  if c~=1 then return false end
  if cand.Individual==nil then return cand.Cost==2147483647 end
  if not scopeIndex(cand.Individual) or cand.Individual==r.individual then return false end;local ind=GameInfo.GreatPersonIndividuals[cand.Individual]
  return ind~=nil and ind.GreatPersonClassType==cls.GreatPersonClassType and type(cand.Cost)=="number" and cand.Cost>=0 and cand.Cost<math.huge
 end
 if not exactCost then
  entries=timeline(Game.GetGreatPeople())
  local cls=GameInfo.GreatPersonClasses and GameInfo.GreatPersonClasses[r.class]
  assert(r.kind=="recruit_great_person" and r.currency=="GP_POINTS" and cls and type(cls.GreatPersonClassType)=="string" and #cls.GreatPersonClassType>0)
  if not (cls.GreatPersonClassType=="GREAT_PERSON_CLASS_PROPHET" and cls.MaxPlayerInstances==1 and after==r.before) then assert(after<=r.before and advancedClass()) end
 end
 reason="NEW_INDIVIDUAL_UNIT_UNCONFIRMED";local found=nil
 for id,u in pairs(ownedUnits(r.owner)) do if not r.ids[id] then local gp=u:GetGreatPerson();if gp and gp:GetIndividual()==r.individual then assert(found==nil);found=id end end end
 if r.kind=="reject_great_person" then
  reason="ORIGINAL_REJECTION_UNCONFIRMED";local gp=Game.GetGreatPeople()
  assert(found==nil and gp:CanRejectPerson(r.owner,r.individual)==false and gp:CanRecruitPerson(r.owner,r.individual)==false)
  if r.cost==0 then
   -- A rival taking the candidate also disables both actions, with no local point change.
   local offered=0
   for _,e in ipairs(timeline(gp)) do
    if e.Individual==r.individual then
     assert(e.Class==r.class and (e.Claimant==nil or e.Claimant==-1 or e.Claimant==r.owner));offered=offered+1
    end
   end
   assert(offered==1)
  end
  return -1
 end
 assert(found~=nil)
 if not exactCost then
  reason="ORIGINAL_POOL_UNCONFIRMED";local gp=Game.GetGreatPeople();assert(gp:CanRecruitPerson(r.owner,r.individual)==false)
  for _,e in ipairs(entries) do assert(e.Individual~=r.individual) end;return found,after-r.before
 end;return found
end)
if ok then print("GP_POOL_CONFIRMED|"..r.token.."|"..r.kind.."|"..r.individual.."|"..r.currency.."|"..r.name.."|"..string.format("%.17g",r.cost).."|unit:"..unitID..(pointsNetChange~=nil and "|points_net_change:"..pointsNetChange or ""))
else print("GP_POOL_OBSERVED|{token}|"..reason) end''', _CTX)


def parse_great_person_pool_confirmation(lines: list[str], token: str, kind: str, individual: int, currency: str) -> str | None:
    row = one_row(lines, "GP_POOL_CONFIRMED|", (8, 9), forbidden=("GP_POOL_OBSERVED|",))
    if not row or row[1:5] != [token, kind, str(individual), currency]:
        return None
    if len(row) == 9:
        if kind != "recruit_great_person" or currency != "GP_POINTS" or not row[8].startswith("points_net_change:"):
            return None
        net_text = row[8].removeprefix("points_net_change:")
        return None if finite_num(net_text, maximum=0) is None else f"RECRUITED|{row[5]}|individual:{individual}|gp_points_quote:{row[6]}|gp_points_net_change:{net_text}|{row[7]}"
    if kind == "reject_great_person":
        return f"REJECTED|{row[5]}|individual:{individual}|gp_points_cost:{row[6]}"
    if kind == "recruit_great_person":
        return f"RECRUITED|{row[5]}|individual:{individual}|gp_points_cost:{row[6]}|{row[7]}"
    return f"PATRONIZED|{row[5]}|individual:{individual}|cost:{row[6]} {currency.removeprefix('YIELD_').lower()}|{row[7]}"
