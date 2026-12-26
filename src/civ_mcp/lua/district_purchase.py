import re

from civ_mcp._runtime_helpers import is_int
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row, purchase_balance_matches


def valid(city, name, x, y, currency):
    return (all(is_int(i, 0, 0xFFFFFFFF) for i in (city, x, y)) and isinstance(name, str)
            and re.fullmatch(r"DISTRICT_[A-Z0-9_]+", name) is not None and currency in ("YIELD_GOLD", "YIELD_FAITH"))


_CONTEXT = W_CORE + '''
local function subject(cityId,name,x,y,currency)
 local r=wScope(nil,{city=cityId,name=name,x=x,y=y,currency=currency})
 local city=wCity(r.owner,r.city)
 local row,yr=GameInfo.Districts[name],GameInfo.Yields[currency]
 assert(row and row.DistrictType==name,"DISTRICT_UNAVAILABLE")
 assert(yr and yr.YieldType==currency,"CURRENCY_UNAVAILABLE")
 r.cx,r.cy=wInt(city:GetX(),0),wInt(city:GetY(),0)
 r.hash,r.index,r.yieldIndex=wInt(row.Hash),wInt(row.Index,0),wInt(yr.Index,0)
 local p=Map.GetPlot(x,y)
 assert(p and p:GetX()==x and p:GetY()==y,"INVALID_PLOT")
 r.plot=wInt(p:GetIndex(),0)
 return r,city,p,row
end
local function check(r)
 local now,city,p,row=subject(r.city,r.name,r.x,r.y,r.currency)
 for _,k in ipairs({"cx","cy","hash","index","yieldIndex","plot"}) do
  assert(r[k]==now[k],"DISTRICT_TARGET_CHANGED")
 end
 assert(sameScope(r),"SCOPE_CHANGED")
 return city,p,row
end
local function owned(r,p)
 if p:GetOwner()~=r.owner then return false end
 local c=Cities.GetPlotPurchaseCity(p)
 return c~=nil and c:GetID()==r.city and c:GetOwner()==r.owner and c:GetX()==r.cx and c:GetY()==r.cy
end
local function districtAt(r,city)
 local hit,unfinished=nil,0
 for _,d in city:GetDistricts():Members() do
  local matches=wInt(d:GetType(),0)==r.index
  if matches and not wBool(d:IsComplete()) then unfinished=unfinished+1 end
  if wInt(d:GetX(),0)==r.x and wInt(d:GetY(),0)==r.y then
   local parent=d:GetCity()
   assert(not hit and d:GetOwner()==r.owner and parent and parent:GetOwner()==r.owner
    and parent:GetID()==r.city,"DISTRICT_AMBIGUOUS")
   hit=d
  end
 end
 return hit,unfinished
end
local function funds(r)
 local player=Players[r.owner]
 if r.currency=="YIELD_FAITH" then
  local religion=player:GetReligion()
  return wNum(religion:GetFaithBalance(),"BALANCE_UNKNOWN"),religion
 end
 local treasury=player:GetTreasury()
 return wNum(treasury:GetGoldBalance(),"BALANCE_UNKNOWN"),treasury
end
'''

_FACTS = _CONTEXT + LUA_GAME_TERMINAL + '''
local function control(r)
 assert(not gameTerminal(r.owner) and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true
  and UI.IsGameCoreBusy()==false and sameScope(r),"CITY_CONTROL_UNAVAILABLE")
end
local function params(r,placed)
 local c,o,p=CityCommandTypes,CityOperationTypes,{}
 local function field(k,v)
  assert((scopeInteger(k) or (type(k)=="string" and k~="")) and p[k]==nil,"INVALID_PURCHASE_PARAMETERS")
  p[k]=v
 end
 field(c.PARAM_YIELD_TYPE,r.yieldIndex)
 field(o.PARAM_DISTRICT_TYPE,r.hash)
 if not placed then field(o.PARAM_X,r.x);field(o.PARAM_Y,r.y) end
 return p
end
local function sameParams(a,b)
 for k,v in pairs(a) do assert(b[k]==v,"PURCHASE_PARAMETERS_CHANGED") end
 for k,v in pairs(b) do assert(a[k]==v,"PURCHASE_PARAMETERS_CHANGED") end
end
local function site(r,city,p,row)
 if not owned(r,p) then return nil,"PLOT_NOT_ASSIGNED_TO_CITY" end
 if row.RequiresPlacement~=true and row.RequiresPlacement~=1 then return nil,"PLACEMENT_REQUIRED" end
 local placed=wBool(city:GetBuildQueue():HasBeenPlaced(r.hash),"PLACEMENT_UNKNOWN")
 local d,unfinished=districtAt(r,city)
 if placed then
  if not d or d:GetType()~=r.index or p:GetDistrictType()~=r.index then return nil,"PLACED_ELSEWHERE" end
  if d:IsComplete()~=false then return nil,"ALREADY_COMPLETE" end
  if unfinished~=1 then return nil,"DISTRICT_AMBIGUOUS" end
  return wInt(d:GetID(),0)
 end
 if d or p:GetDistrictType()~=-1 or unfinished~=0 then return nil,"DISTRICT_CONFLICT" end
 local o=CityOperationTypes
 local targets=CityManager.GetOperationTargets(city,o.BUILD,{[o.PARAM_DISTRICT_TYPE]=r.hash})
 local plots=targets[CityOperationResults.PLOTS]
 assert(type(plots)=="table","PLACEMENT_TARGETS_UNKNOWN")
 for _,id in ipairs(plots) do if id==r.plot then return false end end
 return nil,"NOT_A_PLACEMENT_TARGET"
end
local function reasons(q,results)
 local rs=type(results)=="table" and CityCommandResults and results[CityCommandResults.FAILURE_REASONS]
 if type(rs)=="table" then for _,k in ipairs(rs) do
  local ok,s=pcall(function() return Locale.Lookup(k) end)
  q.reasons[#q.reasons+1]=tostring(ok and s or k)
 end end
end
local function quote(r,q)
 local city,p,row=check(r)
 local c=CityCommandTypes
 local function deny(why,res)
  q.can_purchase=false;q.reason=why;reasons(q,res)
 end
 q.prereq_tech,q.prereq_civic=row.PrereqTech,row.PrereqCivic
 if row.PrereqTech then
  pcall(function() q.has_tech=wBool(Players[r.owner]:GetTechs():HasTech(GameInfo.Technologies[row.PrereqTech].Index)) end)
 end
 if row.PrereqCivic then
  pcall(function() q.has_civic=wBool(Players[r.owner]:GetCulture():HasCivic(GameInfo.Civics[row.PrereqCivic].Index)) end)
 end
 r.command=wInt(c.PURCHASE)
 local menu={[c.PARAM_DISTRICT_TYPE]=r.hash,[c.PARAM_YIELD_TYPE]=r.yieldIndex}
 assert(c.PARAM_DISTRICT_TYPE~=c.PARAM_YIELD_TYPE,"INVALID_PURCHASE_PARAMETERS")
 local balance,wallet=funds(r)
 q.balance=balance
 q.visible=wBool(CityManager.CanStartCommand(city,r.command,true,menu,false),"VISIBILITY_UNKNOWN")
 local can,res=CityManager.CanStartCommand(city,r.command,false,menu,true)
 q.native_allowed=wBool(can,"ELIGIBILITY_UNKNOWN")
 local priced,cost=pcall(function()return wNonneg(city:GetGold():GetPurchaseCost(r.yieldIndex,r.hash)) end)
 if priced then q.cost=cost end
 local existing,why=site(r,city,p,row)
 q.placement_allowed,q.placement_reason=existing~=nil,why
 if existing then q.unfinished_district_id=existing end
 if not q.visible then return deny("NOT_OFFERED",res) end
 if not can then return deny("NATIVE_PURCHASE_REFUSED",res) end
 assert(priced,"PRICE_UNKNOWN")
 q.affordable=wBool(wallet:CanAfford(r.city,r.hash),"AFFORDABILITY_UNKNOWN")
 if not q.affordable or balance<q.cost then return deny("INSUFFICIENT_BALANCE") end
 if why then return deny(why) end
 local args=params(r,existing)
 local allowed,result=CityManager.CanStartCommand(city,r.command,args,true)
 q.target_allowed=wBool(allowed,"TARGET_PERMISSION_UNKNOWN")
 if not allowed then return deny("TARGET_REFUSED",result) end
 sameParams(args,params(r,existing))
 q.can_purchase=true
 return args
end
'''


def _subject(city, name, x, y, currency):
    if not valid(city, name, x, y, currency):
        raise ValueError("Expected city ID, DISTRICT_* type, nonnegative x/y and YIELD_GOLD or YIELD_FAITH")
    return f"subject({city},{j(name)},{x},{y},{j(currency)})"


def options(*args):
    return emit(f"local r={_subject(*args)}\n" + '''
control(r)
local q={schema_version=1,status="ready",city_id=r.city,district_type=r.name,player_id=r.owner,turn=r.turn,
 x=r.x,y=r.y,plot_index=r.plot,yield_type=r.currency,reasons=A()}
local ok,err=pcall(quote,r,q)
if not ok then q.status="partial";q.can_purchase=NULL;q.reason=tostring(err) end
check(r);control(r)
print("DISTRICT_QUOTE|"..encode(q))
''', _FACTS, LUA_JSON)


def parse_options(rows, city, name, x, y, currency):
    q = decode_frame(rows, "DISTRICT_QUOTE")
    expected = dict(schema_version=1, city_id=city, district_type=name, x=x, y=y, yield_type=currency)
    if (not isinstance(q, dict) or any(type(q.get(k)) is not type(v) or q[k] != v for k, v in expected.items())
            or q.get("status") not in ("ready", "partial") or not isinstance(q.get("reasons"), list)
            or not is_int(q.get("player_id"), 0, 63) or not is_int(q.get("plot_index"), 0) or not is_int(q.get("turn"), 0)):
        raise ValueError("Mismatched district quote")
    if q.get("can_purchase") is True:
        if (q["status"] != "ready" or any(q.get(k) is not True for k in
                ("placement_allowed", "visible", "native_allowed", "affordable", "target_allowed"))
                or any(type(q.get(k)) not in (int, float) for k in ("cost", "balance")) or not 0 <= q["cost"] <= q["balance"]):
            raise ValueError("Inconsistent district quote")
    else:
        expected_permission = False if q["status"] == "ready" else None
        if not isinstance(q.get("reason"), str) or "can_purchase" not in q or q["can_purchase"] is not expected_permission:
            raise ValueError("Missing district purchase permission")
    return q


def submit(city, name, x, y, currency, token):
    return emit(f'''
local token={j(token)}
local ok,r,target=pcall(function()
 local r={_subject(city, name, x, y, currency)}
 control(r)
 local a,b={{reasons={{}}}},{{reasons={{}}}}
 local first=quote(r,a)
 assert(first,a.reason)
 local command=r.command
 local final=quote(r,b)
 assert(final and command==r.command and a.cost==b.cost and a.balance==b.balance
  and a.unfinished_district_id==b.unfinished_district_id,"PURCHASE_QUOTE_CHANGED")
 sameParams(first,final)
 local city,p,row=check(r)
 local existing=site(r,city,p,row)
 assert(existing~=nil and (existing or nil)==b.unfinished_district_id,"DISTRICT_CHANGED")
 assert(city:GetGold():GetPurchaseCost(r.yieldIndex,r.hash)==b.cost and funds(r)==b.balance,"PURCHASE_QUOTE_CHANGED")
 assert(b.cost==0 or b.balance-b.cost<b.balance,"UNOBSERVABLE_DEBIT")
 sameParams(final,params(r,existing))
 assert(type(CityManager.RequestCommand)=="function" and CityCommandTypes.PURCHASE==command,"COMMAND_UNAVAILABLE")
 r.before,r.cost,r.balance,r.params,r.token=existing,b.cost,b.balance,final,token
 control(r)
 return r,city
end)
if not ok then print("ERR:DISTRICT_PURCHASE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if not (__civmcpDistrictPurchase and __civmcpDistrictPurchase.token==token) then
 __civmcpDistrictPurchase=r
 r.entered=true
 local result=CityManager.RequestCommand(target,r.command,r.params)
 r.returned=result==nil or result==true
end
print("OK:DISTRICT_PURCHASE_REQUESTED|"..r.name)
''', _FACTS)


def confirmation(city, name, x, y, currency, token):
    return emit(f'''
local r=__civmcpDistrictPurchase
local function receipt()
 assert(type(r)=="table" and __civmcpDistrictPurchase==r and r.token=={j(token)}
  and r.city=={city} and r.name=={j(name)} and r.x=={x} and r.y=={y} and r.currency=={j(currency)}
  and r.entered==true and r.returned==true and sameScope(r) and UI.IsGameCoreBusy()==false,"RECEIPT_UNKNOWN")
end
local function product()
 local city,p=check(r)
 local d=districtAt(r,city)
 assert(owned(r,p) and p:GetDistrictType()==r.index and d and d:GetType()==r.index and d:IsComplete()==true,"PRODUCT_UNKNOWN")
 local id=wInt(d:GetID(),0)
 assert(id<=4294967295 and (r.before==false or r.before==id),"PRODUCT_CHANGED")
 return id
end
local ok,id,after=pcall(function()
 receipt()
 local id=product()
 local balance=funds(r)
 assert(balance==r.balance-r.cost and (r.cost==0 or balance<r.balance),"DEBIT_UNKNOWN")
 assert(product()==id and funds(r)==balance,"EFFECT_CHANGED")
 receipt()
 return id,balance
end)
if ok then
 print("DISTRICT_PURCHASE_CONFIRMED|"..r.token.."|"..r.city.."|"..r.name.."|"..r.x..","..r.y.."|"..r.currency
  .."|district:"..id..string.format("|cost:%.17g|balance:%.17g->%.17g",r.cost,r.balance,after))
else print("DISTRICT_PURCHASE_OBSERVED|{token}|"..tostring(id)) end
''', _CONTEXT)


def confirm(rows, city, name, x, y, currency, token):
    row = one_row(rows, ("DISTRICT_PURCHASE_CONFIRMED|", "DISTRICT_PURCHASE_OBSERVED|"), 9)
    if not row or row[:6] != ["DISTRICT_PURCHASE_CONFIRMED", token, str(city), name, f"{x},{y}", currency]:
        return None
    product = re.fullmatch(r"district:(0|[1-9][0-9]{0,9})", row[6])
    if not product or int(product[1]) > 0xFFFFFFFF or not purchase_balance_matches(row[7], row[8], "balance"):
        return None
    return f"PURCHASED|{name}|city:{city}|target:{x},{y}|{currency}|{row[6]}|{row[7]}|{row[8]}"
