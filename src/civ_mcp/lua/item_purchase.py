import re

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
'''


def build_purchase_item(city_id: int, item_type: str, item_name: str, yield_type: str, token: str) -> str:
    return emit(f'''
local token,kind,name,currency={j(token)},{j(item_type)},{j(item_name)},{j(yield_type)}
local ok,r,targetCity=pcall(function()
 local owner=Game.GetLocalPlayer()
 local record=wScope(owner,{{token=token,kind=kind,name=name,currency=currency,city={city_id}}})
 assert(__civmcpItemPurchase==nil or type(__civmcpItemPurchase)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local city=wCity(owner,{city_id})
 local item=(kind=="UNIT" and GameInfo.Units or GameInfo.Buildings)[name]
 assert(item,"ITEM_UNAVAILABLE")
 local before={{}}
 if kind=="UNIT" then
  for _,unit in Players[owner]:GetUnits():Members() do before[number(unit:GetID())]=true end
 else
  assert(city:GetBuildings():HasBuilding(item.Index)==false,"BUILDING_ALREADY_PRESENT_OR_UNKNOWN")
 end
 local quote=purchaseFacts(city,kind,item,currency,false)
 assert(quote.can_purchase==true,"CANNOT_PURCHASE: "..table.concat(quote.reasons,"; "))
 local cost,balance,params=quote.cost,quote.balance,quote.params
 assert(type(CityManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 record.itemIndex,record.itemHash,record.x,record.y=number(item.Index),number(item.Hash),number(city:GetX()),number(city:GetY())
 record.before,record.cost,record.balance,record.params=before,cost,balance,params
 assert(sameScope(record),"SCOPE_CHANGED")
 return record,city
end)
if not ok then
 print("ERR:ITEM_PURCHASE_REFUSED|"..tostring(r));print("{SENTINEL}");return
end
if not (__civmcpItemPurchase and __civmcpItemPurchase.token==token) then
 __civmcpItemPurchase=r
 r.entered=true
 r.returned=CityManager.RequestCommand(targetCity,CityCommandTypes.PURCHASE,r.params)~=false
end
print("OK:ITEM_PURCHASE_REQUESTED|"..name)
''', _CONTEXT)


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
 local item=(r.kind=="UNIT" and GameInfo.Units or GameInfo.Buildings)[r.name]
 assert(item and item.Index==r.itemIndex and item.Hash==r.itemHash)
 reason="PRODUCT_UNCONFIRMED"
 local product
 if r.kind=="UNIT" then
  local matches={{}}
  for _,unit in Players[r.owner]:GetUnits():Members() do
   local id=number(unit:GetID())
   if not r.before[id] and unit:GetOwner()==r.owner and unit:GetType()==r.itemIndex then
    local plot=Map.GetPlot(unit:GetX(),unit:GetY())
    if plot and sameCity(Cities.GetPlotPurchaseCity(plot),r) then table.insert(matches,id) end
   end
  end
  assert(#matches>0);table.sort(matches);product="unit:"..table.concat(matches,",")
 else
  assert(city:GetBuildings():HasBuilding(r.itemIndex)==true)
  product="building:"..r.itemIndex
 end
 reason="BALANCE_DELTA_UNCONFIRMED"
 local balance=balanceFor(r.owner,r.currency);assert(balance==r.balance-r.cost)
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
    row = one_row(lines, ("ITEM_PURCHASE_CONFIRMED|", "ITEM_PURCHASE_OBSERVED|"), 8)
    if not row or row[:5] != ["ITEM_PURCHASE_CONFIRMED", token, str(city_id), item_name, yield_type]:
        return None
    product_pattern = {"UNIT": r"unit:([0-9]+(?:,[0-9]+)*)", "BUILDING": r"building:([0-9]+)"}.get(item_type)
    product = re.fullmatch(product_pattern, row[5]) if product_pattern else None
    if not product or not purchase_balance_matches(row[6], row[7], "balance"):
        return None
    ids = product[1].split(",")
    if len(set(ids)) != len(ids) or any(i != "0" and i.startswith("0") for i in ids):
        return None
    return f"PURCHASED|{item_name}|city:{city_id}|{yield_type}|{row[5]}|{row[6]}|{row[7]}"
