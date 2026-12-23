from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row, purchase_balance_matches
from civ_mcp.lua.tile_facts import LUA_TILE_PURCHASE_FACTS


_CONTEXT = W_CORE + LUA_TILE_PURCHASE_FACTS + '''
local number=wNum
'''


def build_purchase_tile(city_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local token={j(token)}
local ok,r,targetCity=pcall(function()
 local owner=Game.GetLocalPlayer()
 local record=wScope(owner,{{token=token,city={city_id},x={x},y={y}}})
 assert(__civmcpTilePurchase==nil or type(__civmcpTilePurchase)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local c=CityCommandTypes
 local operation,flag,xkey,ykey=c.PURCHASE,c.PARAM_PLOT_PURCHASE,c.PARAM_X,c.PARAM_Y
 local params={{[flag]=1,[xkey]={x},[ykey]={y}}}
 assert(c.PARAM_X~=c.PARAM_Y and c.PARAM_X~=c.PARAM_PLOT_PURCHASE and c.PARAM_Y~=c.PARAM_PLOT_PURCHASE,
  "AMBIGUOUS_PURCHASE_PARAMETERS")
 assert(type(CityManager.RequestCommand)=="function" and scopeInteger(operation),"COMMAND_UNAVAILABLE")
 local function target()
  local city=wCity(owner,{city_id})
  local targets=CityManager.GetCommandTargets(city,c.PURCHASE,{{[c.PARAM_PLOT_PURCHASE]=1}})
  local indices=targets and targets[CityCommandResults.PLOTS]
  assert(_denseLen(indices),"PURCHASABLE_PLOTS_UNAVAILABLE")
  local seen={{}}
  for _,id in ipairs(indices) do
   assert(scopeIndex(id) and not seen[id],"AMBIGUOUS_PURCHASE_TARGETS")
   seen[id]=true
  end
  local plot=Map.GetPlot({x},{y})
  assert(plot and plot:GetX()=={x} and plot:GetY()=={y},"PLOT_UNAVAILABLE")
  local ownedBy=plot:GetOwner()
  assert(ownedBy==-1 or scopePlayer(ownedBy),"PLOT_UNAVAILABLE")
  assert(ownedBy==-1,"PLOT_ALREADY_OWNED")
  local index=plot:GetIndex()
  assert(seen[index],"PLOT_NOT_PURCHASABLE")
  local indexed=Map.GetPlotByIndex(index)
  assert(indexed and indexed:GetIndex()==index and indexed:GetX()=={x} and indexed:GetY()=={y}
   and indexed:GetOwner()==-1,"PLOT_IDENTITY_CHANGED")
  return city,plot
 end
 local city,plot=target()
 record.cityX,record.cityY,record.index=wInt(city:GetX(),0),wInt(city:GetY(),0),plot:GetIndex()
 local cost,balance,allowed=tilePurchaseQuote(city,owner,plot)
 assert(cost~=nil,"COST_UNAVAILABLE")
 assert(balance~=nil,"BALANCE_UNAVAILABLE")
 assert(balance>=cost,"INSUFFICIENT_GOLD")
 assert(cost==0 or balance-cost<balance,"UNOBSERVABLE_DEBIT")
 assert(allowed==true and CityManager.CanStartCommand(city,c.PURCHASE,params)==true,"CANNOT_PURCHASE")
 -- Eligibility checks can change the quote or replace the city in the same slot.
 city,plot=target()
 assert(city:GetX()==record.cityX and city:GetY()==record.cityY and plot:GetIndex()==record.index,"TARGET_CHANGED")
 assert(city:GetGold():GetPlotPurchaseCost({x},{y})==cost and Players[owner]:GetTreasury():GetGoldBalance()==balance,
  "PURCHASE_QUOTE_CHANGED")
 -- CanStartCommand receives a mutable parameter table. Only dispatch a
 -- fresh copy of the reviewed command, never the callback's table.
 local keys=0
 for _ in pairs(params) do keys=keys+1 end
 assert(keys==3 and params[flag]==1 and params[xkey]=={x} and params[ykey]=={y},"PURCHASE_PARAMETERS_CHANGED")
 assert(CityCommandTypes.PURCHASE==operation and CityCommandTypes.PARAM_PLOT_PURCHASE==flag
  and CityCommandTypes.PARAM_X==xkey and CityCommandTypes.PARAM_Y==ykey,"PURCHASE_COMMAND_CHANGED")
 record.cost,record.balance,record.operation=cost,balance,operation
 record.params={{[flag]=1,[xkey]={x},[ykey]={y}}}
 assert(tilePurchaseWindow(owner),"INACTIVE_TURN")
 assert(not gameTerminal(owner) and UI.IsGameCoreBusy()==false and sameScope(record),"PURCHASE_SCOPE_CHANGED")
 return record,city
end)
if not ok then
 print("ERR:TILE_PURCHASE_REFUSED|"..tostring(r));print("{SENTINEL}");return
end
if not (__civmcpTilePurchase and __civmcpTilePurchase.token==token) then
 __civmcpTilePurchase=r
 r.entered=true
 local result=CityManager.RequestCommand(targetCity,r.operation,r.params)
 r.returned=result==nil or result==true
end
print("OK:TILE_PURCHASE_REQUESTED|city:{city_id}|({x},{y})")
''', _CONTEXT, LUA_DENSE_LEN, LUA_GAME_TERMINAL)


def build_tile_purchase_query(city_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpTilePurchase
local reason="RECEIPT_MISSING_OR_MISMATCHED"
local ok,balance=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.city=={city_id} and r.x=={x} and r.y=={y})
 reason="SCOPE_CHANGED";assert(sameScope(r))
 reason="REQUEST_NOT_RETURNED";assert(r.entered==true and r.returned==true)
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false)
 local function verifyOwnership()
  reason="CITY_CHANGED"
  local city=wCity(r.owner,r.city)
  assert(city:GetX()==r.cityX and city:GetY()==r.cityY)
  reason="PLOT_OWNERSHIP_UNCONFIRMED"
  local function owned(plot)
   return plot and plot:GetIndex()==r.index and plot:GetOwner()==r.owner and plot:GetX()==r.x and plot:GetY()==r.y
  end
  local plot=Map.GetPlot(r.x,r.y)
  assert(owned(plot) and owned(Map.GetPlotByIndex(r.index)))
  local purchaseCity=Cities.GetPlotPurchaseCity(plot)
  assert(purchaseCity and purchaseCity:GetID()==r.city and purchaseCity:GetOwner()==r.owner
   and purchaseCity:GetX()==r.cityX and purchaseCity:GetY()==r.cityY)
 end
 verifyOwnership()
 reason="GOLD_DELTA_UNCONFIRMED"
 local balance=number(Players[r.owner]:GetTreasury():GetGoldBalance())
 assert(balance==r.balance-r.cost and (r.cost==0 or balance<r.balance))
 verifyOwnership()
 reason="RECEIPT_CHANGED"
 assert(__civmcpTilePurchase==r and r.token=={j(token)} and r.city=={city_id} and r.x=={x} and r.y=={y})
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false)
 return balance
end)
if type(r)=="table" and r.token=={j(token)} and not sameScope(r) then
 ok=false;reason="SCOPE_CHANGED"
end
if ok then
 print("TILE_PURCHASE_CONFIRMED|"..r.token.."|"..r.city.."|"..r.x.."|"..r.y.."|cost:"..string.format("%.17g",r.cost).."|gold:"..string.format("%.17g",r.balance).."->"..string.format("%.17g",balance))
else print("TILE_PURCHASE_OBSERVED|{token}|"..reason) end
''', _CONTEXT)


def parse_tile_purchase_confirmation(lines: list[str], token: str, city_id: int, x: int, y: int) -> str | None:
    row = one_row(lines, ("TILE_PURCHASE_CONFIRMED|", "TILE_PURCHASE_OBSERVED|"), 7, forbidden=("ERR:", "MAYBE:"))
    if row is None:
        return None
    if row[:5] != ["TILE_PURCHASE_CONFIRMED", token, str(city_id), str(x), str(y)]:
        return None
    if not purchase_balance_matches(row[5], row[6], "gold"):
        return None
    return f"TILE_PURCHASED|({x},{y})|city:{city_id}|{row[5]}|{row[6]}"
