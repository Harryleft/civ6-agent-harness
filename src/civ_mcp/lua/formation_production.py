"""Direct city training and purchase of land or naval formations."""

import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, SENTINEL
from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._witness import W_CORE, emit, j, one_row, purchase_balance_matches
from civ_mcp.lua.purchase_facts import LUA_PURCHASE_FACTS


def valid_item(city_id, unit_type):
    return (type(city_id) is int and 0 <= city_id <= 0xFFFFFFFF and isinstance(unit_type, str)
            and re.fullmatch(r"UNIT_[A-Z0-9_]+", unit_type) is not None)


# ProductionPanel sends *_MILITARY_FORMATION, whereas CitySupport and
# UnitFlagManager identify queue heads and map units with *_FORMATION.
_SUBJECT = W_CORE + r'''
local function subject(cityId,name)
 local r=wScope(nil,{city=cityId,name=name})
 local city=wCity(r.owner,cityId)
 local item=GameInfo.Units[name]
 assert(item and item.UnitType==name,"UNIT_UNAVAILABLE")
 r.hash,r.index,r.domain=wInt(item.Hash),wInt(item.Index,0),item.Domain
 r.x,r.y=wInt(city:GetX(),0),wInt(city:GetY(),0)
 assert(r.domain=="DOMAIN_LAND" or r.domain=="DOMAIN_SEA","INVALID_FORMATION_DOMAIN")
 return r,city,item
end
local function checkSubject(r)
 local current,city,item=subject(r.city,r.name)
 for _,key in ipairs({"x","y","index","hash","domain"}) do
  assert(current[key]==r[key],"CITY_OR_UNIT_CHANGED")
 end
 assert(sameScope(r),"SCOPE_CHANGED")
 return city,item
end
local function labels(r)
 if r.domain=="DOMAIN_SEA" then return {"fleet","armada"} end
 return {"corps","army"}
end
local function levels(r,form)
 local names=labels(r)
 assert(form==names[1] or form==names[2],"WRONG_FORMATION_DOMAIN")
 local tier=form==names[1] and "CORPS" or "ARMY"
 local m=MilitaryFormationTypes
 local level=wInt(m[tier.."_MILITARY_FORMATION"],0,"FORMATION_UNAVAILABLE")
 assert(level~=m.STANDARD_MILITARY_FORMATION,"INVALID_FORMATION")
 return tier,level,wInt(m[tier.."_FORMATION"],0,"FORMATION_READBACK_UNAVAILABLE")
end
local function queued(city,r,expected)
 local bq=city:GetBuildQueue()
 if wInt(bq:GetSize(),0)==0 then return false end
 local hash=wInt(bq:GetCurrentProductionTypeHash())
 assert(hash~=0,"QUEUE_HEAD_UNKNOWN")
 if hash~=r.hash then return false end
 local head=bq:GetAt(0)
 local modifier=wInt(bq:GetCurrentProductionTypeModifier(),0)
 assert(head and head.Directive~=nil and head.Directive==CityProductionDirectives.TRAIN and head.UnitType==r.index
  and head.MilitaryFormationType==modifier,"QUEUE_HEAD_INCONSISTENT")
 return modifier==expected
end
local function tail(city)
 local bq,items=city:GetBuildQueue(),{}
 for i=1,wInt(bq:GetSize(),0)-1 do
  local row=bq:GetAt(i)
  local location=row.Location or {}
  items[i]=table.concat({wInt(row.Directive),tostring(row.UnitType),tostring(row.MilitaryFormationType),
   tostring(row.BuildingType),tostring(row.DistrictType),tostring(row.ProjectType),tostring(location.x),tostring(location.y)},":")
 end
 return table.concat(items,"|")
end
'''

_FACTS = _SUBJECT + LUA_PURCHASE_FACTS + LUA_GAME_TERMINAL + r'''
local function control(r)
 assert(sameScope(r) and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true
  and not gameTerminal(r.owner) and UI.IsGameCoreBusy()==false,"CITY_CONTROL_UNAVAILABLE")
end
local function material(r,city,item,level)
 local key=item.StrategicResource
 if not GameInfo.Units_XP2 or not key or key=="" then return end
 local resource=GameInfo.Resources[key]
 assert(resource.ResourceType==key,"RESOURCE_CHANGED")
 local amount=wInt(city:GetBuildQueue():GetUnitResourceCost(r.index,level),0,"RESOURCE_COST_UNKNOWN")
 local stock=wInt(Players[r.owner]:GetResources():GetResourceAmount(resource.Index),0,"RESOURCE_STOCK_UNKNOWN")
 return key,amount,stock
end
local function quote(r,city,item,form,method)
 local tier,level,expected=levels(r,form)
 local q={level=level,expected=expected}
 local function denied(reason) q.allowed=false;q.reason=reason;return q end
 local flag=CityOperationResults["CAN_TRAIN_"..tier]
 assert(flag~=nil,"OFFER_UNAVAILABLE")
 local function offered(allowed,results)
  wBool(allowed,"OFFER_UNAVAILABLE")
  if results==nil then return false end
  assert(type(results)=="table","OFFER_UNAVAILABLE")
  if results[flag]==nil then return false end
  return wBool(results[flag],"OFFER_UNAVAILABLE")
 end
 if method=="production" then
  local bq=city:GetBuildQueue()
  if queued(city,r,expected) then return denied("ALREADY_QUEUED") end
  local params={UnitType=r.hash,MilitaryFormationType=wInt(MilitaryFormationTypes.STANDARD_MILITARY_FORMATION,0)}
  if item.MustPurchase==true or item.MustPurchase==1 or not wBool(bq:CanProduce(params,true),"VISIBILITY_UNKNOWN") then
   return denied("TRAINING_NOT_OFFERED")
  end
  if not offered(bq:CanProduce(params,false,true)) then return denied("FORMATION_NOT_OFFERED") end
  params.MilitaryFormationType=level
  local eligible=wBool(bq:CanProduce(params,false,true),"TRAINING_UNKNOWN")
  local op=CityOperationTypes
  q.command=wInt(op.BUILD)
  q.params={[op.PARAM_UNIT_TYPE]=r.hash,[op.MILITARY_FORMATION_TYPE]=level,
            [op.PARAM_INSERT_MODE]=op.VALUE_REPLACE_AT,[op.PARAM_QUEUE_DESTINATION_LOCATION]=0}
  assert(op.VALUE_REPLACE_AT~=nil and op.VALUE_REPLACE_AT~=op.VALUE_EXCLUSIVE,"INSERT_MODE_UNAVAILABLE")
  q.allowed=eligible and wBool(CityManager.CanStartOperation(city,q.command,q.params,true),"BUILD_UNKNOWN")
  assert(q.params[op.PARAM_UNIT_TYPE]==r.hash and q.params[op.MILITARY_FORMATION_TYPE]==level
   and q.params[op.PARAM_INSERT_MODE]==op.VALUE_REPLACE_AT and q.params[op.PARAM_QUEUE_DESTINATION_LOCATION]==0,
   "BUILD_PARAMETERS_CHANGED")
  if tier=="CORPS" then q.cost=wNonneg(bq:GetUnitCorpsCost(r.index))
  else q.cost=wNonneg(bq:GetUnitArmyCost(r.index)) end
  local turns=bq:GetTurnsLeft(r.hash,level)
  if scopeIndex(turns) then q.turns=turns end
 else
  local currency=method=="gold" and "YIELD_GOLD" or "YIELD_FAITH"
  local y=GameInfo.Yields[currency]
  assert(y.YieldType==currency and scopeIndex(y.Index),"CURRENCY_UNAVAILABLE")
  local cmd=CityCommandTypes
  q.command=wInt(cmd.PURCHASE)
  local base={[cmd.PARAM_UNIT_TYPE]=r.hash,[cmd.PARAM_YIELD_TYPE]=y.Index}
  if not wBool(CityManager.CanStartCommand(city,q.command,true,base,false),"VISIBILITY_UNKNOWN") then
   return denied("PURCHASE_NOT_OFFERED")
  end
  if not offered(CityManager.CanStartCommand(city,q.command,false,base,true)) then return denied("FORMATION_NOT_OFFERED") end
  local p=purchaseFacts(city,"UNIT",item,currency,false,nil,level)
  q.params,q.cost,q.balance,q.reason=p.params,p.cost,p.balance,p.reason
  q.allowed=wBool(p.can_purchase,"PURCHASE_UNKNOWN")
  assert(q.params[cmd.PARAM_UNIT_TYPE]==r.hash and q.params[cmd.PARAM_MILITARY_FORMATION_TYPE]==level
   and q.params[cmd.PARAM_YIELD_TYPE]==y.Index,"PURCHASE_PARAMETERS_CHANGED")
 end
 if not q.allowed and not q.reason then q.reason="NATIVE_REFUSAL" end
 q.resource,q.amount,q.stock=material(r,city,item,level)
 if q.amount and q.amount>q.stock then return denied("INSUFFICIENT_RESOURCE") end
 return q
end
'''


def options(city_id, unit_type):
    if not valid_item(city_id, unit_type):
        raise ValueError("Expected full city ID and UNIT_* type")
    return emit(f'local r,city,item=subject({city_id},{j(unit_type)})\n' + r'''
control(r)
local view={schema_version=1,city_id=r.city,unit_type=r.name,player_id=r.owner,turn=r.turn,status="ready",options={}}
for _,form in ipairs(labels(r)) do
 local methods={}
 for _,method in ipairs({"production","gold","faith"}) do
  local ok,q=pcall(quote,r,city,item,form,method)
  if ok then
   methods[method]={allowed=q.allowed,cost=q.cost,turns=q.turns,balance=q.balance,reason=q.reason,
    strategic_resource=q.resource,resource_cost=q.amount,available=q.stock}
  else
   methods[method]={allowed=NULL,reason="QUOTE_UNAVAILABLE"};view.status="partial"
  end
 end
 view.options[form]=methods
end
checkSubject(r)
control(r)
print("FORMATION_OPTIONS|"..encode(view))
''', _FACTS, LUA_JSON)


def parse_options(rows, city_id, unit_type):
    view = decode_frame(rows, "FORMATION_OPTIONS")
    if (not isinstance(view, dict) or view.get("city_id") != city_id or view.get("unit_type") != unit_type
            or view.get("status") not in ("ready", "partial") or not isinstance(view.get("options"), dict)
            or set(view["options"]) not in ({"corps", "army"}, {"fleet", "armada"})):
        raise ValueError("Mismatched formation report")
    for methods in view["options"].values():
        if not isinstance(methods, dict) or set(methods) != {"production", "gold", "faith"}:
            raise ValueError("Incomplete formation report")
        for q in methods.values():
            if not isinstance(q, dict) or "allowed" not in q or type(q["allowed"]) not in (bool, type(None)):
                raise ValueError("Missing formation eligibility")
    return view


def _args(city_id, unit_type, formation, method, token):
    return f'local cityId,name,form,method,token={city_id},{j(unit_type)},{j(formation)},{j(method)},{j(token)}\n'


def submit(city_id, unit_type, formation, method, token):
    return emit(_args(city_id, unit_type, formation, method, token) + r'''
local function roster(r)
 local ids={}
 for _,u in Players[r.owner]:GetUnits():Members() do
  local id=wInt(u:GetID(),0)
  assert(id<=4294967295 and not ids[id] and u:GetOwner()==r.owner,"ROSTER_UNKNOWN")
  ids[id]=true
 end
 return ids
end
local function same(a,b)
 for k,v in pairs(a)do assert(b[k]==v,"PRECONDITION_CHANGED") end
 for k,v in pairs(b)do assert(a[k]==v,"PRECONDITION_CHANGED") end
end
local ok,r,city,request=pcall(function()
 local r,city,item=subject(cityId,name)
 control(r)
 r.token,r.form,r.method=token,form,method
 local request
 if method=="production" then request=CityManager.RequestOperation;r.tail=tail(city)
 else request=CityManager.RequestCommand end
 assert(type(request)=="function","REQUEST_UNAVAILABLE")
 local q=quote(r,city,item,form,method)
 assert(q.allowed,q.reason)
 if method~="production" then
  assert(q.cost==0 or q.balance-q.cost<q.balance,"UNOBSERVABLE_DEBIT")
  r.before=roster(r)
 end
 city,item=checkSubject(r)
 local last=quote(r,city,item,form,method)
 assert(last.allowed,last.reason)
 for _,k in ipairs({"command","cost","balance","level","expected","resource","amount","stock"}) do
  assert(q[k]==last[k],"QUOTE_CHANGED")
 end
 same(q.params,last.params)
 if r.before then same(r.before,roster(r))
 else
  assert(not queued(city,r,q.expected),"ALREADY_QUEUED")
  assert(tail(city)==r.tail,"QUEUE_CHANGED")
 end
 r.quote=last
 city=checkSubject(r)
 control(r)
 return r,city,request
end)
if not ok then print("ERR:FORMATION_ORDER_REFUSED|"..tostring(r));print("''' + SENTINEL + r'''");return end
__civmcpFormationOrder=r
r.entered=true
local result=request(city,r.quote.command,r.quote.params)
r.returned=result==true or result==nil
print("OK:FORMATION_ORDER_REQUESTED|"..token)
''', _FACTS)


def confirmation(city_id, unit_type, formation, method, token):
    return emit(_args(city_id, unit_type, formation, method, token) + r'''
local r=__civmcpFormationOrder
local function product(r)
 local found
 for _,u in Players[r.owner]:GetUnits():Members() do
  local id=wInt(u:GetID(),0)
  if not r.before[id] and u:GetOwner()==r.owner and u:GetType()==r.index
     and u:GetMilitaryFormation()==r.quote.expected then
   local plot=Map.GetPlot(u:GetX(),u:GetY())
   local city=plot and Cities.GetPlotPurchaseCity(plot)
   if city and city:GetOwner()==r.owner and city:GetID()==r.city and city:GetX()==r.x and city:GetY()==r.y then
    assert(not found and id<=4294967295);found=id
   end
  end
 end
 assert(found);return found
end
local ok,evidence=pcall(function()
 assert(r and r.entered and r.returned and r.token==token and r.city==cityId and r.name==name
  and r.form==form and r.method==method and UI.IsGameCoreBusy()==false)
 local city,item=checkSubject(r)
 local _,level,expected=levels(r,form)
 local q=r.quote
 assert(q.level==level and q.expected==expected)
 local proof
 if method=="production" then
  assert(queued(city,r,q.expected) and tail(city)==r.tail)
  proof="queue_head"
  city=checkSubject(r)
  assert(queued(city,r,q.expected) and tail(city)==r.tail)
 else
  local id=product(r)
  local p=Players[r.owner]
  local balance
  if method=="gold" then balance=p:GetTreasury():GetGoldBalance()
  else balance=p:GetReligion():GetFaithBalance() end
  assert(wNum(balance)==q.balance-q.cost)
  if q.resource then
   local idx=GameInfo.Resources[q.resource].Index
   assert(p:GetResources():GetResourceAmount(idx)==q.stock-q.amount)
  end
  checkSubject(r)
  assert(product(r)==id)
  proof="unit:"..id..string.format("|cost:%.17g|balance:%.17g->%.17g",q.cost,q.balance,balance)
 end
 assert(__civmcpFormationOrder==r and UI.IsGameCoreBusy()==false and sameScope(r))
 return proof
end)
if ok then print(table.concat({"FORMATION_ORDER_CONFIRMED",token,cityId,name,form,method,evidence},"|"))
else print("FORMATION_ORDER_OBSERVED|"..token.."|UNKNOWN") end
''', _SUBJECT)


def confirm(rows, city_id, unit_type, formation, method, token):
    production = method == "production"
    row = one_row(rows, "FORMATION_ORDER_CONFIRMED|", 7 if production else 9,
                  forbidden=("FORMATION_ORDER_OBSERVED|",))
    if not row or row[1:6] != [token, str(city_id), unit_type, formation, method]:
        return None
    if production:
        if row[6] != "queue_head":
            return None
        label = "FORMATION_QUEUED"
    else:
        unit = re.fullmatch(r"unit:(0|[1-9][0-9]{0,9})", row[6])
        if not unit or int(unit[1]) > 0xFFFFFFFF or not purchase_balance_matches(row[7], row[8], "balance"):
            return None
        label = "FORMATION_PURCHASED"
    return "|".join([label, f"city:{city_id}", *row[3:]])
