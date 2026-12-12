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
 local city=wCity(owner,{city_id})
 local plot=Map.GetPlot({x},{y})
 assert(plot and plot:GetX()=={x} and plot:GetY()=={y} and plot:GetOwner()==-1,"PLOT_UNAVAILABLE_OR_OWNED")
 local targets=CityManager.GetCommandTargets(city,CityCommandTypes.PURCHASE,{{[CityCommandTypes.PARAM_PLOT_PURCHASE]=1}})
 local indices=targets and targets[CityCommandResults.PLOTS]
 assert(type(indices)=="table","PURCHASABLE_PLOTS_UNAVAILABLE")
 local eligible=false
 for _,index in pairs(indices) do if index==plot:GetIndex() then eligible=true end end
 assert(eligible,"PLOT_NOT_PURCHASABLE")
 local params={{[CityCommandTypes.PARAM_PLOT_PURCHASE]=1,[CityCommandTypes.PARAM_X]={x},[CityCommandTypes.PARAM_Y]={y}}}
 assert(CityManager.CanStartCommand(city,CityCommandTypes.PURCHASE,params)==true,"CANNOT_PURCHASE")
 local cost,balance,allowed=tilePurchaseQuote(city,owner,plot)
 assert(cost~=nil and balance~=nil and cost>=0 and balance>=cost,"INSUFFICIENT_GOLD_OR_COST_UNAVAILABLE")
 assert(allowed==true,"CANNOT_PURCHASE")
 assert(type(CityManager.RequestCommand)=="function" and CityCommandTypes.PURCHASE~=nil
  and CityCommandTypes.PARAM_X~=nil and CityCommandTypes.PARAM_Y~=nil,"COMMAND_UNAVAILABLE")
 record.cityX,record.cityY,record.index=number(city:GetX()),number(city:GetY()),number(plot:GetIndex())
 record.cost,record.balance,record.params=cost,balance,params
 assert(sameScope(record),"SCOPE_CHANGED")
 return record,city
end)
if not ok then
 print("ERR:TILE_PURCHASE_REFUSED|"..tostring(r));print("{SENTINEL}");return
end
if not (__civmcpTilePurchase and __civmcpTilePurchase.token==token) then
 __civmcpTilePurchase=r
 r.entered=true
 r.returned=CityManager.RequestCommand(targetCity,CityCommandTypes.PURCHASE,r.params)~=false
end
print("OK:TILE_PURCHASE_REQUESTED|city:{city_id}|({x},{y})")
''', _CONTEXT)


def build_tile_purchase_query(city_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpTilePurchase
local reason="RECEIPT_MISSING_OR_MISMATCHED"
local ok,balance=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.city=={city_id} and r.x=={x} and r.y=={y})
 reason="SCOPE_CHANGED";assert(sameScope(r))
 reason="REQUEST_NOT_RETURNED";assert(r.entered==true and r.returned==true)
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false)
 reason="CITY_CHANGED"
 local city=wCity(r.owner,r.city)
 assert(city:GetX()==r.cityX and city:GetY()==r.cityY)
 reason="PLOT_OWNERSHIP_UNCONFIRMED"
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot and plot:GetIndex()==r.index and plot:GetOwner()==r.owner)
 local purchaseCity=Cities.GetPlotPurchaseCity(plot)
 assert(purchaseCity and purchaseCity:GetID()==r.city and purchaseCity:GetOwner()==r.owner
  and purchaseCity:GetX()==r.cityX and purchaseCity:GetY()==r.cityY)
 reason="GOLD_DELTA_UNCONFIRMED"
 local balance=number(Players[r.owner]:GetTreasury():GetGoldBalance())
 assert(balance==r.balance-r.cost)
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
    row = one_row(lines, ("TILE_PURCHASE_CONFIRMED|", "TILE_PURCHASE_OBSERVED|"), 7)
    if row is None:
        return None
    if row[:5] != ["TILE_PURCHASE_CONFIRMED", token, str(city_id), str(x), str(y)]:
        return None
    if not purchase_balance_matches(row[5], row[6], "gold"):
        return None
    return f"TILE_PURCHASED|({x},{y})|city:{city_id}|{row[5]}|{row[6]}"
