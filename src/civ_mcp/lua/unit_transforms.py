import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, native_integer
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row
from civ_mcp.lua.unit_names import LUA_NAME_TRANSFER, name_transfer

_CTX = W_CORE + '\nlocal number,unitFor=wNum,wUnit\n'


def build_upgrade(unit_id: int, token: str) -> str:
    return emit(f'''
local token={j(token)}
local function roster(owner)
 local owned={{}}
 for _,o in Players[owner]:GetUnits():Members() do
  local id=o:GetID()
  assert(scopeIndex(id) and o:GetOwner()==owner and not owned[id],"OWNED_IDS_UNAVAILABLE")
  owned[id]=true
 end
 return owned
end
local function quote(owner,unit)
 local command=wInt(UnitCommandTypes.UPGRADE)
 local allowed,results=UnitManager.CanStartCommand(unit,command,false,true)
 assert(type(allowed)=="boolean","UPGRADE_ELIGIBILITY_UNKNOWN")
 assert(allowed==true,"CANNOT_UPGRADE")
 local target,before=wInt(results[UnitCommandResults.UNIT_TYPE],0),wInt(unit:GetType(),0)
 local info=GameInfo.Units[target]
 assert(info and target~=before and (info.Index==nil or info.Index==target)
   and type(info.UnitType)=="string" and info.UnitType:match("^UNIT_[A-Z0-9_]+$")
   and info.UnitType~=GameInfo.Units[before].UnitType,"UPGRADE_TARGET_UNAVAILABLE")
 local cost,balance=wInt(unit:GetUpgradeCost(),0),number(Players[owner]:GetTreasury():GetGoldBalance())
 assert(balance>=cost,"INSUFFICIENT_GOLD")
 local resource,resourceCost,stock=-1,0,0
 if GameInfo.Units_XP2~=nil then
  resource,resourceCost=unit:GetUpgradeResourceCost();resource=wInt(resource,-1)
  if resource>=0 then
   resourceCost=wInt(resourceCost,0);stock=wInt(Players[owner]:GetResources():GetResourceAmount(resource),0)
   assert(stock>=resourceCost,"INSUFFICIENT_RESOURCE")
  else resourceCost=0 end
 end
 return {{command=command,before=before,target=target,targetName=info.UnitType,cost=cost,balance=balance,
  resource=resource,resourceCost=resourceCost,stock=stock}}
end
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local r=wScope(owner,{{token=token,requested={unit_id},handlers={{}}}})
 local unit=unitFor(owner,r.requested)
 r.id,r.x,r.y=wInt(unit:GetID(),0),wInt(unit:GetX(),0),wInt(unit:GetY(),0)
 for k,v in pairs(quote(owner,unit)) do r[k]=v end
 r.owned=roster(owner)
 assert(r.owned[r.id] and sameScope(r),"UPGRADE_SOURCE_UNAVAILABLE")
 return r
end)
if not ok then print("ERR:UNIT_UPGRADE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpUpgrade);__civmcpUpgrade=r
local armed,source=pcall(function()
 local function bind(name,observe)
  wCheckEv({{name}})
  r.handlers[name]=function(owner,id,a,b,c)
   if __civmcpUpgrade~=r or r.entered~=true or owner~=r.owner then return end
   if not pcall(function() if not sameScope(r) then r.uncertain=true elseif not r.chainInvalid and not r.uncertain then observe(id,a,b,c) end end) then r.uncertain=true end
  end;assert(Events[name].Add(r.handlers[name])~=false,"OBSERVER_UNAVAILABLE")
 end
 bind("UnitCommandStarted",function(id,cmd,a,b) if id==r.id then if cmd==r.command and a==0 and b==0 then if r.stage==nil then r.stage="STARTED" end else r.chainInvalid=true end end end)
 bind("UnitRemovedFromMap",function(id) if id==r.id then if r.stage=="STARTED" then r.stage="REMOVED" else r.chainInvalid=true end elseif id==r.newID then r.chainInvalid=true end end)
 bind("UnitAddedToMap",function(id,x,y)
  if r.stage~="REMOVED" and r.stage~="ADDED" and r.stage~="UPGRADED" then return end
  if not scopeIndex(id) or not scopeIndex(x) or not scopeIndex(y) then r.uncertain=true;return end
  if id==r.id then r.chainInvalid=true;return end;if x~=r.x or y~=r.y then return end
  if r.stage~="REMOVED" or r.owned[id] then r.chainInvalid=true;return end;r.newID,r.stage=id,"ADDED"
 end)
 bind("UnitUpgraded",function(id,target)
  if id~=r.id and r.owned[id] then return end
  if r.stage=="ADDED" and id==r.newID and target==r.target then r.stage="UPGRADED" else r.chainInvalid=true end
 end)
 -- Installing observers and enumerating units call back into the engine.
 -- A different quote or roster invalidates both the price and replacement proof.
 r.beforeName=nameSnapshot(unitFor(r.owner,r.id,nil,true))
 local owned=roster(r.owner)
 for id in pairs(owned) do assert(r.owned[id],"ROSTER_CHANGED") end
 for id in pairs(r.owned) do assert(owned[id],"ROSTER_CHANGED") end
 local unit=unitFor(r.owner,r.id,nil,true)
 for k,v in pairs(quote(r.owner,unit)) do assert(r[k]==v,"UPGRADE_QUOTE_CHANGED") end
 assert(unit:GetID()==r.id and unit:GetOwner()==r.owner and unit:GetX()==r.x and unit:GetY()==r.y,"UPGRADE_SOURCE_CHANGED")
 -- Observer registration and quote getters can outlive the local permission.
 -- Recheck immediately before entry, even when native CanStartCommand stayed true.
 assert(type(UnitManager.RequestCommand)=="function" and not gameTerminal(r.owner)
  and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true
  and UI.IsGameCoreBusy()==false and sameScope(r),"UPGRADE_CONTEXT_CHANGED")
 return unit
end)
if not armed then
 wRetire(r);__civmcpUpgrade=nil
 print("ERR:UNIT_UPGRADE_REFUSED|"..tostring(source));print("{SENTINEL}");return
end
r.entered=true
local result=UnitManager.RequestCommand(source,r.command,{{}})
-- A rejected or unreadable return cannot certify this request, even if later state matches.
r.returned=result==nil or result==true
print("OK:UNIT_UPGRADE_REQUESTED|"..r.id)''', _CTX, LUA_GAME_TERMINAL, LUA_NAME_TRANSFER)


def build_upgrade_query(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpUpgrade
local ok,id,details,after=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.requested=={unit_id})
 assert(sameScope(r) and r.entered==true and r.returned==true and UI.IsGameCoreBusy()==false)
 local original,id,details=UnitManager.GetUnit(r.owner,r.id%65536),r.id,"type:"..r.before.."->"..r.target
 local replaced=not (original and original:GetID()==r.id)
 if replaced then
  assert(r.stage=="UPGRADED" and not r.chainInvalid and not r.uncertain)
  assert(scopeIndex(r.newID) and r.newID~=r.id and r.owned[r.id] and not r.owned[r.newID])
  id=r.newID;details=details..",old_unit:"..r.id..",replacement:confirmed"
 end
 local function resultUnit()
  local unit=unitFor(r.owner,id,nil,true)
  assert(unit:GetType()==r.target and unit:GetX()==r.x and unit:GetY()==r.y)
  return unit
 end
 local after=nameSnapshot(resultUnit())
 assert(number(Players[r.owner]:GetTreasury():GetGoldBalance())==r.balance-r.cost)
 if r.resource>=0 then
  local stock=wInt(Players[r.owner]:GetResources():GetResourceAmount(r.resource),0)
  if replaced then details=details..",resource_quote:"..r.resourceCost..",resource_net_change:"..(stock-r.stock)
  else assert(stock==r.stock-r.resourceCost) end
 end
 resultUnit()
 if replaced then
  local old=UnitManager.GetUnit(r.owner,r.id%65536)
  assert((not old or old:GetID()~=r.id) and r.stage=="UPGRADED" and not r.chainInvalid and not r.uncertain)
 end
 assert(UI.IsGameCoreBusy()==false and sameScope(r))
 return id,details,after
end)
if ok then wRetire(r);print("UNIT_TRANSFORM_CONFIRMED|{token}|{unit_id}|UPGRADED|"..id.."|"..details)
 if type(r.beforeName)=="string" then print("UNIT_NAME_TRANSFER|"..r.token.."|"..r.beforeName.."|"..after) end
else print("UNIT_TRANSFORM_OBSERVED|{token}|UNKNOWN") end''', _CTX, LUA_NAME_TRANSFER)


def parse_confirmation(lines: list[str], token: str, unit_id: int, result: str,
                       promotion: str | None = None) -> str | None:
    row = one_row(lines, 'UNIT_TRANSFORM_CONFIRMED|', 6, forbidden=('UNIT_TRANSFORM_OBSERVED|', 'ERR:'))
    if not row or row[1:4] != [token, str(unit_id), result]:
        return None
    detail = row[5]
    try:
        reported = source = native_integer(row[4], minimum=0)
        if result == "PROMOTED":
            match = re.fullmatch(r"([^,]+),damage:([^,]+),moves:([^,]+),stored_promotions:(unknown|[0-9]+)", detail)
            if not match or match[1] != promotion or any(finite_num(v, minimum=0) is None for v in match.group(2, 3)):
                return None
        elif result == "UPGRADED":
            match = re.fullmatch(r"type:([0-9]+)->([0-9]+)(?:,old_unit:([0-9]+),replacement:confirmed"
                                 r"(?:,resource_quote:([^,]+),resource_net_change:([^,]+))?)?", detail)
            if not match or native_integer(match[1]) == native_integer(match[2]):
                return None
            if match[3] is not None:
                source = native_integer(match[3])
                if source == reported:
                    return None
            if match[4] is not None:
                native_integer(match[4], minimum=0)
                native_integer(match[5])
        elif result != "DELETED" or detail != "removal:confirmed":
            return None
    except ValueError:
        return None
    # Short requests identify a slot. A full request also binds its generation.
    if (source % 65536 if unit_id < 65536 else source) != unit_id:
        return None
    message = f'{result}|unit:{reported}|{detail}'
    if result == "UPGRADED":
        return name_transfer(message, lines, token, (source,), reported)
    return message + ('|Use dismiss_popup if a stale promotion notification remains.' if result == 'PROMOTED' else '')


def build_delete(unit_id: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local unit=unitFor(owner,{unit_id})
 assert(UnitManager.CanStartCommand(unit,UnitCommandTypes.DELETE,false,true)==true,"CANNOT_DELETE")
 assert(type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 wCheckEv({{"UnitRemovedFromMap"}},"REMOVAL_OBSERVER_UNAVAILABLE")
 return wScope(owner,{{token={j(token)},id=unit:GetID(),requested={unit_id},handlers={{}}}})
end)
if not ok then print("ERR:UNIT_DELETE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpDelete);__civmcpDelete=r
r.handlers.UnitRemovedFromMap=function(owner,id) if wEvent(r,__civmcpDelete,owner,id) then r.removed=true end end
if not wArm(r) then wRetire(r);print("ERR:UNIT_DELETE_REFUSED|REMOVAL_OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
r.entered=true;UnitManager.RequestCommand(unitFor(r.owner,r.id),UnitCommandTypes.DELETE);r.returned=true
print("OK:UNIT_DELETE_REQUESTED|"..r.id)''', _CTX)


def build_delete_query(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpDelete
local ok=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.requested=={unit_id} and sameScope(r) and r.entered==true and r.returned==true and r.removed==true and UI.IsGameCoreBusy()==false)
 local unit=UnitManager.GetUnit(r.owner,r.id%65536);assert(unit==nil or unit:GetID()~=r.id)
end)
if ok then wRetire(r);print("UNIT_TRANSFORM_CONFIRMED|{token}|{unit_id}|DELETED|"..r.id.."|removal:confirmed")
else print("UNIT_TRANSFORM_OBSERVED|{token}|UNKNOWN") end''', _CTX)


_PROMOTION = _CTX + '''
local function promotionActor(r)
 local unit=unitFor(r.owner,r.id,"UNIT_ID_CHANGED",true)
 assert(unit:GetType()==r.unitType and unit:GetX()==r.x and unit:GetY()==r.y,"PROMOTION_ACTOR_CHANGED")
 local byName,byIndex=GameInfo.UnitPromotions[r.promotion],GameInfo.UnitPromotions[r.index]
 assert(byName and byName.Index==r.index and byName.UnitPromotionType==r.promotion
  and byIndex and byIndex.Index==r.index and byIndex.UnitPromotionType==r.promotion,"PROMOTION_UNAVAILABLE")
 return unit
end
'''


def build_promote(unit_id: int, promotion: str, token: str) -> str:
    return emit(f'''
local function eligible(unit,index)
 local allowed,results=UnitManager.CanStartCommand(unit,UnitCommandTypes.PROMOTE,false,true)
 assert(allowed==true,"CANNOT_PROMOTE");assert(type(results)=="table","PROMOTION_OPTIONS_UNAVAILABLE")
 local options=results[UnitCommandResults.PROMOTIONS];assert(type(options)=="table","PROMOTION_OPTIONS_UNAVAILABLE")
 local seen={{}}
 for _,o in pairs(options) do
  local row=scopeIndex(o) and GameInfo.UnitPromotions[o]
  assert(row and row.Index==o and type(row.UnitPromotionType)=="string" and row.UnitPromotionType~=""
   and not seen[o],"PROMOTION_OPTION_UNREADABLE")
  seen[o]=true
 end
 assert(seen[index],"PROMOTION_NOT_ELIGIBLE");assert(unit:GetExperience():HasPromotion(index)==false,"ALREADY_HAS_PROMOTION_OR_UNKNOWN")
end
local ok,r,unit,parameters=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 assert(type(UnitManager.RequestCommand)=="function" and scopeInteger(UnitCommandTypes.PROMOTE) and scopeInteger(UnitCommandTypes.PARAM_PROMOTION_TYPE) and UnitCommandResults.PROMOTIONS~=nil,"PROMOTION_COMMAND_UNAVAILABLE")
 local owner=Game.GetLocalPlayer();local unit=unitFor(owner,{unit_id});assert(scopeIndex(unit:GetID()) and unit:GetX()~=-9999,"UNIT_CONSUMED_OR_UNKNOWN")
 local promo=GameInfo.UnitPromotions[{j(promotion)}];assert(promo and scopeIndex(promo.Index),"PROMOTION_UNAVAILABLE")
 assert(unit:GetExperience():HasPromotion(promo.Index)==false,"ALREADY_HAS_PROMOTION_OR_UNKNOWN")
 local receipt=wScope(owner,{{token={j(token)},id=unit:GetID(),requested={unit_id},promotion={j(promotion)},index=promo.Index,
  x=wInt(unit:GetX(),0),y=wInt(unit:GetY(),0),unitType=wInt(unit:GetType(),0),
  command=UnitCommandTypes.PROMOTE,key=UnitCommandTypes.PARAM_PROMOTION_TYPE}})
 for i=1,2 do
  eligible(promotionActor(receipt),receipt.index)
  assert(sameScope(receipt),"PROMOTION_SCOPE_CHANGED")
 end
 unit=promotionActor(receipt)
 assert(UnitCommandTypes.PROMOTE==receipt.command and UnitCommandTypes.PARAM_PROMOTION_TYPE==receipt.key
  and type(UnitManager.RequestCommand)=="function","PROMOTION_COMMAND_CHANGED")
 assert(not gameTerminal(owner) and GameConfiguration.IsPaused()==false and Players[owner]:IsTurnActive()==true
  and UI.IsGameCoreBusy()==false and sameScope(receipt),"PROMOTION_SCOPE_CHANGED")
 return receipt,unit,{{[receipt.key]=receipt.index}}
end)
if not ok then print("ERR:UNIT_PROMOTION_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpPromotion=r;r.entered=true
local result=UnitManager.RequestCommand(unit,r.command,parameters)
r.returned=result==nil or result==true
print("OK:UNIT_PROMOTION_REQUESTED|"..r.id)''', _PROMOTION, LUA_GAME_TERMINAL)


def build_promote_query(unit_id: int, promotion: str, token: str) -> str:
    return emit(f'''
local r=__civmcpPromotion
local ok,details=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.requested=={unit_id} and r.promotion=={j(promotion)})
 assert(sameScope(r) and r.entered==true and r.returned==true and UI.IsGameCoreBusy()==false)
 local unit=promotionActor(r);local exp=unit:GetExperience();assert(exp:HasPromotion(r.index)==true)
 local damage,moves=number(unit:GetDamage()),number(unit:GetMovesRemaining());assert(damage>=0 and moves>=0)
 local sOK,stored=pcall(function() return exp:GetStoredPromotions() end);if not sOK or not scopeIndex(stored) then stored="unknown" end
 assert(promotionActor(r):GetExperience():HasPromotion(r.index)==true and UI.IsGameCoreBusy()==false and sameScope(r))
 return r.promotion..",damage:"..damage..",moves:"..moves..",stored_promotions:"..stored
end)
if ok then print("UNIT_TRANSFORM_CONFIRMED|{token}|{unit_id}|PROMOTED|"..r.id.."|"..details)
else print("UNIT_TRANSFORM_OBSERVED|{token}|UNKNOWN") end''', _PROMOTION)


def build_stale_promotion_cleanup() -> str:
    return '''do
 local owner,candidates=Game.GetLocalPlayer(),{}
 local listed=pcall(function()
  local list=NotificationManager.GetList(owner);assert(type(list)=="table")
  for _,id in ipairs(list) do
   local e=NotificationManager.Find(owner,id)
   if e and not e:IsDismissed() and ((EndTurnBlockingTypes.ENDTURN_BLOCKING_UNIT_PROMOTION~=nil and e:GetEndTurnBlocking()==EndTurnBlockingTypes.ENDTURN_BLOCKING_UNIT_PROMOTION) or e:GetTypeName()=="NOTIFICATION_UNIT_PROMOTION_AVAILABLE") then table.insert(candidates,id) end
  end
 end)
 if listed and #candidates>0 then
  local known,stale=pcall(function()
   for _,u in Players[owner]:GetUnits():Members() do
    assert(u:GetOwner()==owner and u:GetX()~=-9999 and UnitCommandTypes.PROMOTE~=nil)
    local al=UnitManager.CanStartCommand(u,UnitCommandTypes.PROMOTE,false,true);assert(type(al)=="boolean");if al then return false end
   end;return true
  end)
  if known and stale then for _,id in ipairs(candidates) do pcall(function() local e=NotificationManager.Find(owner,id);if e and not e:IsDismissed() then NotificationManager.Dismiss(owner,id) end end) end end
  local allClosed=true
  for _,id in ipairs(candidates) do local ok,cl=pcall(function() local e=NotificationManager.Find(owner,id);return e==nil or e:IsDismissed()==true end);if not ok or not cl then allClosed=false end end
  print((allClosed and "DISMISSED" or "PENDING").."|UnitPromotion")
 end
end'''
