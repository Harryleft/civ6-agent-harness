"""Heathen Conversion spends a religious charge on adjacent barbarians."""
import re

from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


_CONTEXT = W_CORE + '''
local actorSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},
 {"GetType","kind",scopeIndex},{"GetReligionType","religion",scopeIndex},
 {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function actor(r)
 local unit=UnitManager.GetUnit(r.owner,r.id%65536)
 local owned=Players[r.owner]:GetUnits():FindID(r.id)
 if unit then assert(wEntity(r,unit,r,actorSpec),"APOSTLE_CHANGED") end
 if owned then assert(wEntity(r,owned,r,actorSpec),"APOSTLE_CHANGED") end
 if unit==nil and owned==nil then
  assert(r.removed and r.charges==1,"REMOVAL_UNCONFIRMED")
  return nil,0
 end
 assert(unit and owned and not r.removed,"APOSTLE_PRESENCE_UNCERTAIN")
 local charges=wInt(unit:GetSpreadCharges(),0)
 assert(charges==owned:GetSpreadCharges() and charges>0,"CHARGES_UNCERTAIN")
 return unit,charges
end
local function signature(u)
 return wInt(u:GetX(),0)..","..wInt(u:GetY(),0)..":"..wInt(u:GetType(),0)
end
-- Bind only targets actually seen by the local player. The operation has
-- no target parameter, so selection cannot be narrowed to a single tile.
local function targets(r)
 local vis=PlayersVisibility[r.owner]
 local seen,visible,friendly={},{},{}
 for d=0,5 do
  local plot=Map.GetAdjacentPlot(r.x,r.y,d)
  if plot then
   local x,y=wInt(plot:GetX(),0),wInt(plot:GetY(),0)
   local key=x..","..y
   if not seen[key] and wBool(vis:IsVisible(x,y)) then
    seen[key]=true
    local units=Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY)
    assert(type(units)=="table","UNITS_UNKNOWN")
    for _,u in pairs(units) do
     if wBool(vis:IsUnitVisible(u)) then
      local owner=u:GetOwner();assert(scopePlayer(owner),"OWNER_UNKNOWN")
      if owner==r.owner then
       assert(u:GetX()==x and u:GetY()==y,"OWN_UNIT_MOVED")
       friendly[wInt(u:GetID(),0)]=signature(u)
      elseif wBool(Players[owner]:IsBarbarian()) then
       local id=owner..":"..wInt(u:GetID(),0)
       assert(not visible[id] and u:GetX()==x and u:GetY()==y,"TARGET_CHANGED")
       visible[id]=signature(u)
      end
     end
    end
   end
  end
 end
 return visible,friendly
end
'''


def build_submit(unit_id: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 local owner=Game.GetLocalPlayer()
 local u=wUnit(owner,{unit_id},"APOSTLE_ID_CHANGED",true)
 local r=wScope(owner,{{id={unit_id},token={j(token)},handlers={{}},owned={{}},
  x=wInt(u:GetX(),0),y=wInt(u:GetY(),0),kind=wInt(u:GetType(),0),
  religion=wInt(u:GetReligionType(),1),charges=wInt(u:GetSpreadCharges(),1)}})
 assert(GameInfo.Units[r.kind].UnitType=="UNIT_APOSTLE","APOSTLE_REQUIRED")
 local op=GameInfo.UnitOperations.UNITOPERATION_CONVERT_BARBARIANS
 assert(op and op.OperationType=="UNITOPERATION_CONVERT_BARBARIANS" and op.InterfaceMode==nil
  and type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 r.operation=wInt(op.Hash)
 local promo=GameInfo.UnitPromotions.PROMOTION_HEATHEN_CONVERSION
 assert(promo and promo.UnitPromotionType=="PROMOTION_HEATHEN_CONVERSION","PROMOTION_UNAVAILABLE")
 r.promotion=wInt(promo.Index,0)
 assert(u:GetExperience():HasPromotion(r.promotion)==true,"HEATHEN_CONVERSION_REQUIRED")
 r.targets=targets(r);assert(next(r.targets),"NO_VISIBLE_ADJACENT_BARBARIANS")
 wCheckEv({{"UnitOperationStarted","UnitRemovedFromMap"}})
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_UNKNOWN")
 return r
end)
if not ok then print("ERR:CONVERT_BARBARIANS_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpConversion);__civmcpConversion=r
r.handlers.UnitOperationStarted=function(owner,id,op)
 if wEvent(r,__civmcpConversion,owner,id) then
  if op==r.operation then r.started=true else r.invalid=true end
 end
end
r.handlers.UnitRemovedFromMap=function(owner,id)
 if wEvent(r,__civmcpConversion,owner,id) then r.removed=true end
end
local ready,unit=pcall(function()
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 local u=actor(r)
 assert(UnitManager.CanStartOperation(u,r.operation,nil,false,wInt(OperationResultsTypes.NO_TARGETS))==true,
  "CANNOT_CONVERT_BARBARIANS")
 local current=targets(r)
 for id,s in pairs(r.targets) do assert(current[id]==s,"TARGET_CHANGED") end
 for id in pairs(current) do assert(r.targets[id],"TARGET_CHANGED") end
 for _,v in Players[r.owner]:GetUnits():Members() do r.owned[wInt(v:GetID(),0)]=true end
 local final,charges=actor(r)
 assert(charges==r.charges and final:GetExperience():HasPromotion(r.promotion)==true,"APOSTLE_CHANGED")
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"SCOPE_OR_CORE_UNKNOWN")
 return final
end)
if not ready then
 wRetire(r);print("ERR:CONVERT_BARBARIANS_REFUSED|"..tostring(unit));print("{SENTINEL}");return
end
r.entered=true
local result=UnitManager.RequestOperation(unit,r.operation)
r.returned=result==nil or result==true
print("OK:CONVERT_BARBARIANS_REQUESTED|"..r.id)''', _CONTEXT)


def build_query(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpConversion
local ok,remaining,newIDs=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.id=={unit_id},"RECEIPT_UNKNOWN")
 assert(sameScope(r),"SCOPE_CHANGED")
 local _,charges=actor(r)
 assert(r.entered and r.returned and r.started and UI.IsGameCoreBusy()==false,"OPERATION_UNCONFIRMED")
 assert(charges==r.charges-1,"CHARGE_UNCONFIRMED")
 -- Ownership transfer can change native IDs. Match every observed target
 -- by position and type, excluding units we already owned before submission.
 local visible,friendly=targets(r)
 local needed,ids={{}},{{}}
 for old,s in pairs(r.targets) do
  assert(not visible[old],"BARBARIAN_STILL_PRESENT")
  needed[s]=(needed[s] or 0)+1
 end
 for _,v in Players[r.owner]:GetUnits():Members() do
  local id=wInt(v:GetID(),0)
  if not r.owned[id] then
   local s=signature(v)
   if needed[s] then
    assert(v:GetOwner()==r.owner and friendly[id]==s and needed[s]>0,"AMBIGUOUS_TRANSFER")
    needed[s]=needed[s]-1;ids[#ids+1]=id
   end
  end
 end
 for _,n in pairs(needed) do assert(n==0,"TRANSFER_UNCONFIRMED") end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_UNKNOWN")
 table.sort(ids);return charges,table.concat(ids,",")
end)
if ok then
 wRetire(r);print("CONVERT_BARBARIANS_CONFIRMED|"..r.token.."|"..r.id.."|"..remaining.."|"..newIDs)
else print("CONVERT_BARBARIANS_OBSERVED|{token}|"..tostring(remaining)) end''', _CONTEXT)


def parse_confirmation(lines: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(lines, "CONVERT_BARBARIANS_CONFIRMED|", 5, forbidden=("CONVERT_BARBARIANS_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)] or not re.fullmatch("[0-9]+", row[3]):
        return None
    ids = row[4].split(",")
    if (len(set(ids)) != len(ids) or str(unit_id) in ids
            or not all(re.fullmatch("0|[1-9][0-9]*", value) for value in ids)):
        return None
    return (f"BARBARIANS_CONVERTED|unit:{unit_id}|charges_remaining:{row[3]}|new_unit_ids:{row[4]}"
            "|Matched visible adjacent barbarians only.")
