import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._query_lib import LUA_TRADE_PATH, LUA_TRADER_ROUTES
from civ_mcp.lua.trade_origins import LUA_TRANSFER
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, fmt_num, j, one_row

_CTX = W_CORE + LUA_GAME_TERMINAL + LUA_TRADER_ROUTES + LUA_TRANSFER + LUA_TRADE_PATH + '''
local function integer(v) return wInt(v,0,"IDENTITY_OR_COUNT_UNAVAILABLE") end
-- Transfer is also available to non-traders. Recheck the hero class on
-- readback, leaving current city-target eligibility to CanStartOperation.
local transferPeople={UNIT_GREAT_ADMIRAL=true,UNIT_COMANDANTE_GENERAL=true}
local function actionUnitType(row,kind,u)
 if not row then return false end
 if row.MakeTradeRoute==true then return true end
 if kind~="teleport" then return false end
 if row.UnitType and row.UnitType:match("^UNIT_HERO_") then
  local hero=GameInfo.HeroClasses[integer(u:GetHeroClassType())]
  return hero and hero.UnitType==row.UnitType
 end
 return transferPeople[row.UnitType]
end
local function traderFor(owner,id,kind) local u=wUnit(owner,id,"TRADER_ID_CHANGED",true);assert(actionUnitType(GameInfo.Units[u:GetType()],kind,u),"NOT_A_TRADER");return u end
local function cityAt(x,y) local c=CityManager.GetCityAt(x,y);assert(c and c:GetX()==x and c:GetY()==y,"CITY_UNAVAILABLE");return {id=integer(c:GetID()),owner=integer(c:GetOwner()),x=x,y=y} end
local function sameCity(c) local now=cityAt(c.x,c.y);return now.id==c.id and now.owner==c.owner end
local function traderIdentity(u,kind)
 assert(u,"SELECTED_TRADER_UNAVAILABLE")
 local s={owner=integer(u:GetOwner()),id=integer(u:GetID()),unitType=integer(u:GetType()),x=integer(u:GetX()),y=integer(u:GetY())}
 assert(scopePlayer(s.owner),"SELECTED_OWNER_UNAVAILABLE");local row=GameInfo.Units[s.unitType];assert(actionUnitType(row,kind,u),"SELECTED_NOT_A_TRADER")
 if transferPeople[row.UnitType] then
  local gp=u:GetGreatPerson();s.individual=integer(gp:GetIndividual());s.class=integer(gp:GetClass())
 end
 return s
end
local function selectedTrader(u,kind)
 local s=traderIdentity(u,kind);s.moves,s.activity=u:GetMovesRemaining(),UnitManager.GetActivityType(u)
 assert(type(s.moves)=="number" and s.moves>0 and s.moves<math.huge and scopeInteger(ActivityTypes.ACTIVITY_AWAKE) and s.activity==ActivityTypes.ACTIVITY_AWAKE,"SELECTED_TRADER_NOT_READY")
 return s
end
local function eqMap(a,b,err) for k,v in pairs(a) do assert(b[k]==v,err) end end
local function anotherTraderOwnsChooser(r)
 local s=selectedTrader(UI.GetHeadSelectedUnit(),r.kind);assert(s.owner==r.owner and s.id~=r.unit,"CHOOSER_NOT_ANOTHER_OWNED_TRADER")
 eqMap(s,selectedTrader(UnitManager.GetUnit(s.owner,s.id%65536),r.kind),"SELECTED_TRADER_INCONSISTENT")
 eqMap(s,selectedTrader(Players[s.owner]:GetUnits():FindID(s.id),r.kind),"SELECTED_TRADER_INCONSISTENT")
 assert(cityAt(s.x,s.y).owner==r.owner,"SELECTED_TRADER_CITY_NOT_OWNED")
 for _,rt in ipairs(routesFor(r.owner)) do assert(rt.TraderUnitID~=s.id,"SELECTED_TRADER_HAS_ROUTE") end
 eqMap(s,selectedTrader(UI.GetHeadSelectedUnit(),r.kind),"SELECTION_CHANGED");assert(UI.GetInterfaceMode()==r.chooser,"CHOOSER_CHANGED");return true
end
local function currentChooserOwner(r)
 local sel=traderIdentity(UI.GetHeadSelectedUnit(),r.kind)
 if sel.owner==r.owner and sel.id==r.unit then
  assert(sel.unitType==r.unitType and sel.individual==r.individual and sel.class==r.class,"ORIGINAL_SELECTED_TYPE_CHANGED")
  eqMap(sel,traderIdentity(UnitManager.GetUnit(r.owner,r.unit%65536),r.kind),"ORIGINAL_SELECTION_INCONSISTENT")
  eqMap(sel,traderIdentity(Players[r.owner]:GetUnits():FindID(r.unit),r.kind),"ORIGINAL_SELECTION_INCONSISTENT")
  eqMap(sel,traderIdentity(UI.GetHeadSelectedUnit(),r.kind),"ORIGINAL_SELECTION_INCONSISTENT")
  return "original"
 end
 assert(anotherTraderOwnsChooser(r));return "other"
end
local function originalRouteEntities(r)
 local known=true
 local uSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","unitType",scopeIndex}}
 local cSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
 local function obs(read,b,spec) local ok,e=pcall(read);if not ok or not e then known=false;return nil end;if not wEntity(r,e,b,spec) then known=false end;return e end
 local unit=obs(function() return UnitManager.GetUnit(r.owner,r.unit%65536) end,{id=r.unit,owner=r.owner,unitType=r.unitType},uSpec)
 for _,c in ipairs({r.origin,r.destination}) do obs(function() return CityManager.GetCityAt(c.x,c.y) end,c,cSpec) end
 assert(known and not r.invalid,"ORIGINAL_IDENTITY_CHANGED_OR_UNAVAILABLE")
 assert(actionUnitType(GameInfo.Units[r.unitType],r.kind,unit),"NOT_A_TRADER")
 if r.individual~=nil then
  local gp=unit:GetGreatPerson();assert(integer(gp:GetIndividual())==r.individual and integer(gp:GetClass())==r.class,"GREAT_PERSON_ID_CHANGED")
 end
 return unit
end
'''


def build_trader_action(kind: str, unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local token,kind={j(token)},{j(kind)}
local ok,r=pcall(function()
 assert(__civmcpTraderAction==nil or type(__civmcpTraderAction)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local scope=wScope(owner)
 local unit=traderFor(owner,{unit_id},kind);local initial=traderIdentity(unit,kind)
 -- An active trader can be between cities. Check its assignment before looking up the origin.
 assert(not traderOnRoute(owner,initial.id),"TRADER_ALREADY_HAS_ROUTE")
 local origin,destination=cityAt(initial.x,initial.y),cityAt({x},{y})
 assert(origin.owner==owner,"ORIGIN_NOT_OWNED");assert(origin.owner~=destination.owner or origin.id~=destination.id,"ALREADY_AT_DESTINATION")
 local function checkRequest()
  assert(not gameTerminal(owner),"GAME_OVER")
  assert(GameConfiguration.IsPaused()==false and Players[owner]:IsTurnActive()==true,"INACTIVE_TURN")
  local current=traderFor(owner,{unit_id},kind)
  eqMap(initial,traderIdentity(current,kind),"TRADER_CHANGED")
  assert(sameCity(origin) and sameCity(destination),"CITY_CHANGED")
  if kind=="trade_route" then
   local trade=Players[owner]:GetTrade()
   assert(wNum(current:GetMovesRemaining())>0,"NO_MOVES")
   assert(integer(trade:GetNumOutgoingRoutes())<integer(trade:GetOutgoingRouteCapacity()),"CAPACITY_FULL")
   assert(scopePlayer(destination.owner) and Players[destination.owner]:IsAlive()==true,"TRADE_PARTNER_UNAVAILABLE")
   assert(destination.owner==owner or Players[owner]:GetDiplomacy():HasMet(destination.owner)==true,"TRADE_PARTNER_UNKNOWN")
   assert(PlayersVisibility[owner]:IsRevealed(destination.x,destination.y)==true,"DESTINATION_UNREVEALED")
   local op=UnitOperationTypes.MAKE_TRADE_ROUTE
   assert(scopeInteger(op) and op==GameInfo.UnitOperations["UNITOPERATION_MAKE_TRADE_ROUTE"].Hash,"OPERATION_UNAVAILABLE")
   return op,tradeParams({x},{y},origin.x,origin.y)
  end
  assert(destination.owner==owner,"DESTINATION_NOT_OWNED")
  return transferOperation({x},{y})
 end
 local operation,params=checkRequest()
 assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 local function checkOperation()
  local actor=traderFor(owner,initial.id,kind)
  assert(UnitManager.CanStartOperation(actor,operation,nil,params)==true,"CANNOT_START_OPERATION")
  if kind=="trade_route" then
   local tm=Game.GetTradeManager()
   assert(tradeRoutePermission(tm,actor,owner,origin.id,destination.owner,destination.id),"REPEAT_ROUTE_UNAVAILABLE")
   assert(tradePath(tm,owner,origin.id,origin.x,origin.y,destination.owner,destination.id,destination.x,destination.y),"TRADE_PATH_UNAVAILABLE")
  end
 end
 checkOperation()
 local chooser=InterfaceModeTypes and InterfaceModeTypes[kind=="trade_route" and "MAKE_TRADE_ROUTE" or "TELEPORT_TO_CITY"]
 local selection=InterfaceModeTypes and InterfaceModeTypes.SELECTION
 assert(scopeInteger(chooser) and scopeInteger(selection) and chooser~=selection,"INTERFACE_MODE_UNAVAILABLE")
 assert(type(UI.GetInterfaceMode)=="function" and type(UI.SetInterfaceMode)=="function","INTERFACE_API_UNAVAILABLE")
 assert(scopeInteger(UI.GetInterfaceMode()),"INTERFACE_MODE_UNKNOWN")
 -- Native eligibility and path lookups can outlive the reviewed state.
 checkOperation()
 assert(not traderOnRoute(owner,initial.id),"TRADER_ALREADY_HAS_ROUTE")
 local current,verified=checkRequest()
 assert(operation==current,"OPERATION_CHANGED")
 eqMap(verified,params,"PARAMETERS_CHANGED");eqMap(params,verified,"PARAMETERS_CHANGED")
 assert(UI.IsGameCoreBusy()==false and sameScope(scope),"SCOPE_CHANGED_OR_BUSY")
 scope.token,scope.kind,scope.unit,scope.unitType=token,kind,{unit_id},initial.unitType
 scope.chooser,scope.selection,scope.origin,scope.destination=chooser,selection,origin,destination
 scope.individual,scope.class=initial.individual,initial.class
 scope.params,scope.operation=verified,operation
 return scope
end)
if not ok then print("ERR:TRADER_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if not (__civmcpTraderAction and __civmcpTraderAction.token==token) then
 __civmcpTraderAction=r;r.entered=true
 local response=UnitManager.RequestOperation(traderFor(r.owner,r.unit,r.kind),r.operation,r.params)
 r.returned=response==nil or response==true
 if not r.returned then print("MAYBE:TRADER_RESPONSE_UNCONFIRMED");print("{SENTINEL}");return end
 r.cleanupOK,r.cleanupError=pcall(function()
  assert(sameScope(r),"SCOPE_CHANGED");local mode=UI.GetInterfaceMode();assert(scopeInteger(mode),"INTERFACE_MODE_UNKNOWN")
  if mode==r.chooser then
   local known,owner=pcall(currentChooserOwner,r);local cm=UI.GetInterfaceMode()
   assert(sameScope(r),"SCOPE_CHANGED");assert(scopeInteger(cm),"INTERFACE_MODE_UNKNOWN")
   if cm~=r.chooser then return end;assert(known,"CHOOSER_OWNER_UNKNOWN");if owner=="other" then return end;assert(owner=="original","CHOOSER_OWNER_UNKNOWN")
   UI.SetInterfaceMode(r.selection);assert(UI.GetInterfaceMode()==r.selection,"INTERFACE_TRANSITION_UNCONFIRMED")
  end
 end)
end
print("OK:TRADER_REQUESTED|"..kind.."|unit:{unit_id}")''', _CTX)


def build_trader_action_query(kind: str, unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpTraderAction;local reason="RECEIPT_MISSING_OR_MISMATCHED"
local function verifyEffect()
 reason="TRADER_CHANGED";local unit=originalRouteEntities(r)
 reason="ROUTE_UNCONFIRMED";local routes=routesFor(r.owner);local matches=0
 for _,rt in ipairs(routes) do
  if rt.TraderUnitID==r.unit then
   assert(r.kind=="trade_route" and rt.OriginCityPlayer==r.origin.owner and rt.OriginCityID==r.origin.id and rt.DestinationCityPlayer==r.destination.owner and rt.DestinationCityID==r.destination.id)
   matches=matches+1
  end
 end
 if r.kind=="trade_route" then assert(matches==1)
 else reason="TRANSFER_UNCONFIRMED";assert(matches==0 and unit:GetX()==r.destination.x and unit:GetY()==r.destination.y) end
 reason=(r.kind=="trade_route" and "ROUTE_ESTABLISHED" or "TRANSFER_ESTABLISHED").."_INTERFACE_CLEANUP_UNCONFIRMED"
 local mode=UI.GetInterfaceMode();assert(scopeInteger(mode))
 if mode==r.chooser then assert(anotherTraderOwnsChooser(r)) end
 return unit,#routes
end
local function verifyReceipt()
 reason="RECEIPT_MISSING_OR_MISMATCHED"
 assert(type(r)=="table" and __civmcpTraderAction==r and r.token=={j(token)} and r.kind=={j(kind)} and r.unit=={unit_id} and r.destination.x=={x} and r.destination.y=={y})
 reason="REQUEST_NOT_RETURNED";assert(r.entered==true and r.returned==true)
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false)
 reason="SCOPE_CHANGED";assert(sameScope(r))
end
local ok,active,capacity,moves=pcall(function()
 verifyReceipt()
 local unit=verifyEffect()
 local trade=Players[r.owner]:GetTrade()
 local active,capacity=integer(trade:GetNumOutgoingRoutes()),integer(trade:GetOutgoingRouteCapacity())
 local known,val=pcall(function() local v=unit:GetMovesRemaining();assert(unit:GetID()==r.unit and unit:GetOwner()==r.owner and unit:GetType()==r.unitType);return wNonneg(v) end)
 -- Counts, movement and chooser reads can dispatch callbacks. Rebind the
 -- effect and original receipt before publishing success.
 local current,total=verifyEffect()
 reason="ROUTE_COUNT_CHANGED";assert(active==total)
 originalRouteEntities(r)
 verifyReceipt()
 return active,capacity,known and string.format("%.17g",val) or "?"
end)
if ok then
 print("TRADER_CONFIRMED|"..r.token.."|"..r.kind.."|"..r.unit.."|"..r.origin.owner..":"..r.origin.id.."->"..r.destination.owner..":"..r.destination.id.."|at:{x},{y}|routes:"..active.."/"..capacity)
 print("TRADER_POST_MOVES|"..r.token.."|"..r.kind.."|"..r.unit.."|moves:"..moves)
else print("TRADER_OBSERVED|{token}|"..reason) end''', _CTX)


def parse_trader_confirmation(lines: list[str], token: str, kind: str, unit_id: int, x: int, y: int, *, owner_id: int | None = None) -> str | None:
    row = one_row(lines, "TRADER_CONFIRMED|", 7, forbidden=("TRADER_OBSERVED|", "ERR:", "MAYBE:"))
    if not row or row[1:4] != [token, kind, str(unit_id)]:
        return None
    if kind not in {"trade_route", "teleport"} or row[5] != f"at:{x},{y}":
        return None
    owner = r"(0|[1-9][0-9]?)"
    number = r"(0|[1-9][0-9]*)"
    endpoints = re.fullmatch(rf"{owner}:{number}->{owner}:{number}", row[4])
    counts = re.fullmatch(rf"routes:{number}/{number}", row[6])
    if not endpoints or not counts:
        return None
    source_owner, source_city, dest_owner, dest_city = endpoints.groups()
    if max(int(source_owner), int(dest_owner)) > 63 or (source_owner, source_city) == (dest_owner, dest_city):
        return None
    if owner_id is not None and int(source_owner) != owner_id:
        return None
    if any(len(v) > 10 or int(v) > 0xFFFFFFFF for v in (source_city, dest_city, *counts.groups())):
        return None
    if kind == "teleport" and source_owner != dest_owner:
        return None
    if kind == "trade_route" and counts[1] == "0":
        return None
    moves = "unknown"
    post = one_row(lines, "TRADER_POST_MOVES", 5)
    if post and post[0] == "TRADER_POST_MOVES" and post[1:4] == [token, kind, str(unit_id)] and post[4].startswith("moves:"):
        if (val := finite_num(post[4][6:], minimum=0)) is not None:
            moves = fmt_num(val)
    suffix = f"|moves_remaining:{moves}"
    if kind == "trade_route":
        return f"TRADE_ROUTE_STARTED|unit:{unit_id}|{row[4]}|{row[6]}|Route established; future yields not yet earned.{suffix}|route_eligibility:confirmed_at_submission"
    return f"TELEPORTED|unit:{unit_id}|{row[4]}|{row[5]}|Unit relocated; no trade route started.{suffix}|route_eligibility:unchecked"
