import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row, purchase_balance_matches
from civ_mcp.lua.purchase_facts import LUA_PURCHASE_FACTS


_CONTEXT = W_CORE + LUA_PURCHASE_FACTS + '''
local number=wNum
local function balanceFor(owner,currency)
 if currency=="YIELD_FAITH" then return number(Players[owner]:GetReligion():GetFaithBalance()) end
 return number(Players[owner]:GetTreasury():GetGoldBalance())
end
local function sameCity(city,r)
 return city and city:GetID()==r.city and city:GetOwner()==r.owner
  and city:GetX()==r.x and city:GetY()==r.y
end
local function checkItem(r)
 local item=(r.kind=="UNIT" and GameInfo.Units or GameInfo.Buildings)[r.name]
 local field=r.kind=="UNIT" and "UnitType" or "BuildingType"
 assert(item and item[field]==r.name and item.Index==r.itemIndex and item.Hash==r.itemHash,"ITEM_CHANGED")
 return item
end
'''


_PREFLIGHT = LUA_GAME_TERMINAL + '''
local function roster(owner)
 local ids={}
 for _,unit in Players[owner]:GetUnits():Members() do
  local id=wInt(unit:GetID(),0)
  assert(id<=4294967295 and unit:GetOwner()==owner and not ids[id],"INVALID_UNIT_ROSTER")
  ids[id]=true
 end
 return ids
end
local function checkPayment(r,params)
 local c,y=CityCommandTypes,GameInfo.Yields[r.currency]
 assert(c.PURCHASE==r.command and type(CityManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 assert(y and y.YieldType==r.currency and y.Index==r.yieldIndex,"CURRENCY_CHANGED")
 local expected={}
 local function field(key,value)
  assert((scopeInteger(key) or (type(key)=="string" and key~="")) and expected[key]==nil
   and params[key]==value,"PURCHASE_PARAMETER_CHANGED")
  expected[key]=value
 end
 field(c.PARAM_YIELD_TYPE,r.yieldIndex)
 if r.kind=="UNIT" then
  assert(MilitaryFormationTypes.STANDARD_MILITARY_FORMATION==r.formation
   and MilitaryFormationTypes.STANDARD_FORMATION==r.expected,"FORMATION_CHANGED")
  field(c.PARAM_UNIT_TYPE,r.itemHash)
  field(c.PARAM_MILITARY_FORMATION_TYPE,r.formation)
 else field(c.PARAM_BUILDING_TYPE,r.itemHash) end
 for key in pairs(params) do assert(expected[key]~=nil,"UNEXPECTED_PURCHASE_PARAMETER") end
end
local function checkTarget(r)
 local city=wCity(r.owner,r.city)
 assert(sameCity(city,r),"CITY_ID_CHANGED")
 return city,checkItem(r)
end
local function checkControl(r)
 assert(GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true,"LOCAL_TURN_REQUIRED")
 assert(not gameTerminal(r.owner) and UI.IsGameCoreBusy()==false and sameScope(r),"PURCHASE_SCOPE_CHANGED")
end
'''


def build_purchase_item(city_id: int, item_type: str, item_name: str, yield_type: str, token: str) -> str:
    return emit(f'''
local token,kind,name,currency={j(token)},{j(item_type)},{j(item_name)},{j(yield_type)}
local ok,r,targetCity=pcall(function()
 local owner=Game.GetLocalPlayer()
 local record=wScope(owner,{{token=token,kind=kind,name=name,currency=currency,city={city_id}}})
 assert(__civmcpItemPurchase==nil or type(__civmcpItemPurchase)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 checkControl(record)
 local city=wCity(owner,{city_id})
 local item=(kind=="UNIT" and GameInfo.Units or GameInfo.Buildings)[name]
 assert(item,"ITEM_UNAVAILABLE")
 record.x,record.y=wInt(city:GetX(),0),wInt(city:GetY(),0)
 record.itemIndex,record.itemHash=wInt(item.Index,0),wInt(item.Hash)
 record.command,record.yieldIndex=wInt(CityCommandTypes.PURCHASE),wInt(GameInfo.Yields[currency].Index,0)
 checkItem(record)
 if kind=="UNIT" then
  record.formation=wInt(MilitaryFormationTypes.STANDARD_MILITARY_FORMATION,0)
  record.expected=wInt(MilitaryFormationTypes.STANDARD_FORMATION,0)
 else
  local known,present=pcall(function() return city:GetBuildings():HasBuilding(item.Index) end)
  if not known or type(present)~="boolean" then return nil,"BUILDING_PRESENCE_UNAVAILABLE" end
  if present then return nil,"BUILDING_ALREADY_PRESENT" end
 end
 local quote=purchaseFacts(city,kind,item,currency,false)
 if quote.can_purchase~=true then
  local tag=quote.reason or "CANNOT_PURCHASE"
  local detail=table.concat(quote.reasons,"; "):gsub("[\\r\\n]+"," ")
  return nil,tag..": "..currency.." "..name..(detail~=tag and (" / "..detail) or "")
 end
 checkPayment(record,quote.params)
 -- Bracket the last authorization with the same roster. A unit that
 -- appeared during the check must not count as a product of this purchase.
 if kind=="UNIT" then record.before=roster(owner) end
 city,item=checkTarget(record)
 local final=purchaseFacts(city,kind,item,currency,false)
 assert(final.can_purchase==true and final.cost==quote.cost and final.balance==quote.balance,"PURCHASE_QUOTE_CHANGED")
 assert(final.cost==0 or final.balance-final.cost<final.balance,"UNOBSERVABLE_DEBIT")
 record.cost,record.balance,record.params=final.cost,final.balance,final.params
 if record.before then
  local current=roster(owner)
  for id in pairs(record.before) do assert(current[id],"UNIT_ROSTER_CHANGED");current[id]=nil end
  assert(next(current)==nil,"UNIT_ROSTER_CHANGED")
  assert(balanceFor(owner,currency)==record.balance,"PURCHASE_QUOTE_CHANGED")
 end
 checkPayment(record,record.params)
 city=checkTarget(record)
 checkControl(record)
 return record,city
end)
if ok and not r then
 print("ERR:ITEM_PURCHASE_REFUSED|"..targetCity);print("{SENTINEL}");return
end
if not ok then
 print("ERR:ITEM_PURCHASE_REFUSED|"..tostring(r));print("{SENTINEL}");return
end
if not (__civmcpItemPurchase and __civmcpItemPurchase.token==token) then
 __civmcpItemPurchase=r
 r.entered=true
 local result=CityManager.RequestCommand(targetCity,r.command,r.params)
 r.returned=result==nil or result==true
end
print("OK:ITEM_PURCHASE_REQUESTED|"..name)
''', _CONTEXT, _PREFLIGHT)


def build_item_purchase_query(city_id: int, item_type: str, item_name: str, yield_type: str, token: str) -> str:
    return emit(f'''
local r=__civmcpItemPurchase
local reason="RECEIPT_MISSING_OR_MISMATCHED"
local ok,product,balance=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.city=={city_id}
  and r.kind=={j(item_type)} and r.name=={j(item_name)} and r.currency=={j(yield_type)})
 reason="SCOPE_CHANGED";assert(sameScope(r))
 reason="REQUEST_NOT_RETURNED";assert(r.entered==true and r.returned==true)
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false)
 reason="CITY_CHANGED";local city=wCity(r.owner,r.city);assert(sameCity(city,r))
 reason="ITEM_CHANGED"
 checkItem(r)
 reason="PRODUCT_UNCONFIRMED"
 local function productAt(city)
  if r.kind=="UNIT" then
   local matches={{}}
   for _,unit in Players[r.owner]:GetUnits():Members() do
    local id=wInt(unit:GetID(),0)
    assert(id<=4294967295)
    if not r.before[id] and unit:GetOwner()==r.owner and unit:GetType()==r.itemIndex then
     local plot=Map.GetPlot(unit:GetX(),unit:GetY())
     if plot and sameCity(Cities.GetPlotPurchaseCity(plot),r)
        and MilitaryFormationTypes.STANDARD_FORMATION==r.expected and wInt(unit:GetMilitaryFormation(),0)==r.expected then
      table.insert(matches,id)
     end
    end
   end
   assert(#matches>0);table.sort(matches);return "unit:"..table.concat(matches,",")
  else
   assert(city:GetBuildings():HasBuilding(r.itemIndex)==true)
   return "building:"..r.itemIndex
  end
 end
 local product=productAt(city)
 reason="BALANCE_DELTA_UNCONFIRMED"
 local balance=balanceFor(r.owner,r.currency);assert(balance==r.balance-r.cost and (r.cost==0 or balance<r.balance))
 reason="CITY_CHANGED";city=wCity(r.owner,r.city);assert(sameCity(city,r))
 reason="ITEM_CHANGED";checkItem(r)
 reason="PRODUCT_CHANGED";assert(productAt(city)==product)
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false)
 reason="RECEIPT_CHANGED"
 assert(__civmcpItemPurchase==r and r.token=={j(token)} and r.entered==true and r.returned==true
  and r.city=={city_id} and r.kind=={j(item_type)} and r.name=={j(item_name)} and r.currency=={j(yield_type)})
 return product,balance
end)
if type(r)=="table" and r.token=={j(token)} and not sameScope(r) then
 ok=false;reason="SCOPE_CHANGED"
end
if ok then
 print("ITEM_PURCHASE_CONFIRMED|"..r.token.."|"..r.city.."|"..r.name.."|"..r.currency.."|"..product..string.format("|cost:%.17g|balance:%.17g->%.17g",r.cost,r.balance,balance))
else print("ITEM_PURCHASE_OBSERVED|{token}|"..reason) end
''', _CONTEXT)


def parse_item_purchase_confirmation(lines: list[str], token: str, city_id: int, item_type: str, item_name: str, yield_type: str) -> str | None:
    row = one_row(lines, ("ITEM_PURCHASE_CONFIRMED|", "ITEM_PURCHASE_OBSERVED|"), 8, forbidden=("ERR:", "MAYBE:"))
    if not row or row[:5] != ["ITEM_PURCHASE_CONFIRMED", token, str(city_id), item_name, yield_type]:
        return None
    product_pattern = {"UNIT": r"unit:([0-9]+(?:,[0-9]+)*)", "BUILDING": r"building:([0-9]+)"}.get(item_type)
    product = re.fullmatch(product_pattern, row[5]) if product_pattern else None
    if not product or not purchase_balance_matches(row[6], row[7], "balance"):
        return None
    ids = product[1].split(",")
    if len(set(ids)) != len(ids) or any(i != "0" and i.startswith("0") for i in ids):
        return None
    if item_type == "UNIT" and any(len(i) > 10 or int(i) > 4294967295 for i in ids):
        return None
    return f"PURCHASED|{item_name}|city:{city_id}|{yield_type}|{row[5]}|{row[6]}|{row[7]}"
