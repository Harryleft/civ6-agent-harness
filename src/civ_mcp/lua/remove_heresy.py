from civ_mcp.lua._witness import SENTINEL, W_CORE, W_PRESSURES, emit, j, one_row

# Keep the read-only defense report and the submitting action on the same native checks.
LUA_PURGE_FACTS = W_PRESSURES + '''
local function purgeOperation()
 local op=GameInfo.UnitOperations["UNITOPERATION_REMOVE_HERESY"];assert(op and op.OperationType=="UNITOPERATION_REMOVE_HERESY" and scopeInteger(op.Hash),"OPERATION_UNAVAILABLE")
 return op.Hash
end
local function purgePermission(unit,operation)
 local mode=OperationResultsTypes.NO_TARGETS
 assert(scopeInteger(mode),"REMOVE_HERESY_PERMISSION_UNKNOWN")
 return UnitManager.CanStartOperation(unit,operation,nil,false,mode)
end
local function hasForeignPressure(pressures,religion)
 assert(scopeIndex(religion) and religion>0,"RELIGION_UNKNOWN")
 for rel,p in pairs(pressures) do if rel>=0 and rel~=religion and p>0 then return true end end
 return false
end
local function cityTarget(unit,operation,owner)
 local x,y=unit:GetX(),unit:GetY();assert(scopeIndex(x) and scopeIndex(y),"UNIT_POSITION_UNAVAILABLE")
 local center,centerID=CityManager.GetCityAt(x,y),nil
 if center then assert(center:GetOwner()==owner,"OWNED_CITY_REQUIRED");assert(center:GetX()==x and center:GetY()==y,"CITY_POSITION_CHANGED");centerID=center:GetID();assert(scopeIndex(centerID),"CITY_IDENTITY_UNAVAILABLE") end
 local function confirmCenter() if center then local cur=CityManager.GetCityAt(x,y);assert(cur and cur:GetID()==centerID and cur:GetOwner()==owner and cur:GetX()==x and cur:GetY()==y,"CITY_TARGET_CHANGED") end end
 local pk,mk,tm=UnitOperationResults.PLOTS,UnitOperationResults.MODIFIERS,UnitOperationResults.MODIFIER_IS_TARGET
 assert(scopeInteger(pk) and scopeInteger(mk) and scopeInteger(tm) and pk~=mk and pk~=tm and mk~=tm,"NATIVE_TARGET_KEYS_UNAVAILABLE")
 for _,name in ipairs({"ADDITIONAL_DESCRIPTION","FAILURE_REASONS"}) do local k=UnitOperationResults[name];assert(k==nil or (scopeInteger(k) and k~=pk and k~=mk and k~=tm),"NATIVE_TARGET_KEYS_UNAVAILABLE") end
 local results=UnitManager.GetOperationTargets(unit,operation);assert(type(results)=="table","NATIVE_TARGET_UNCONFIRMED")
 local plots,modifiers=results[pk],results[mk]
 if plots==nil and modifiers==nil then assert(center,"NATIVE_TARGET_UNCONFIRMED");confirmCenter();return center end
 assert(type(plots)=="table" and type(modifiers)=="table","NATIVE_TARGET_UNCONFIRMED")
 for i,plot in pairs(plots) do assert(scopeIndex(i) and scopeIndex(plot) and modifiers[i]~=nil,"NATIVE_TARGET_UNCONFIRMED") end
 local target
 for i,mod in pairs(modifiers) do
  assert(scopeIndex(i) and scopeInteger(mod) and plots[i]~=nil,"NATIVE_TARGET_UNCONFIRMED")
  if mod==tm then
   local plot=Map.GetPlotByIndex(plots[i]);assert(plot,"NATIVE_TARGET_UNCONFIRMED");local px,py=plot:GetX(),plot:GetY();assert(scopeIndex(px) and scopeIndex(py),"NATIVE_TARGET_UNCONFIRMED")
   local city=CityManager.GetCityAt(px,py);assert(city,"NATIVE_TARGET_UNCONFIRMED");assert(city:GetOwner()==owner,"OWNED_CITY_REQUIRED");assert(target==nil,"AMBIGUOUS_CITY_TARGET")
   assert(scopeIndex(city:GetID()) and city:GetX()==px and city:GetY()==py,"CITY_POSITION_CHANGED");if center then assert(city:GetID()==centerID and px==x and py==y,"CITY_TARGET_CHANGED") end
   target=city
  end
 end
 assert(target,"NATIVE_TARGET_UNCONFIRMED");confirmCenter();return target
end
'''

_CTX = W_CORE + LUA_PURGE_FACTS + '''
local baseSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local relSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex},{"GetType","unitType",scopeIndex},{"GetReligionType","religion",scopeIndex}}
local function entity(r,v,b,rel) return wEntity(r,v,b,rel and relSpec or baseSpec) end
local function facts(r)
 local known=true;local function read(fn) local ok,v=pcall(fn);if not ok then known=false end;return ok,v end
 local nOK,native=read(function() return UnitManager.GetUnit(r.owner,r.id%65536) end);local oOK,owned=read(function() return Players[r.owner]:GetUnits():FindID(r.id) end)
 for _,u in pairs({native=native,owned=owned}) do if not entity(r,u,r,true) then known=false end end
 local cOK,city=read(function() return CityManager.GetCityAt(r.city.x,r.city.y) end)
 if city then if not entity(r,city,r.city,false) then known=false end else known=false;if cOK then r.invalid=true end end
 return known and nOK and oOK and cOK and sameScope(r) and not r.invalid,native,owned,city
end
'''


def build_remove_heresy(unit_id: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(__civmcpRemoveHeresy==nil or type(__civmcpRemoveHeresy)=="table","RECEIPT_STORAGE_UNAVAILABLE");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local unit=wUnit(owner,{unit_id},"ORIGINAL_UNIT_REQUIRED",true)
 local r=wScope(owner,{{token={j(token)},id={unit_id},unitType=unit:GetType(),religion=unit:GetReligionType(),x=unit:GetX(),y=unit:GetY(),charges=unit:GetSpreadCharges(),handlers={{}}}})
 assert(scopeIndex(r.unitType) and scopeIndex(r.religion) and r.religion>0 and scopeIndex(r.x) and scopeIndex(r.y) and scopeIndex(r.charges) and r.charges>0,"UNIT_IDENTITY_OR_CHARGES_UNAVAILABLE")
 -- Indonesia_KhmerScenario assigns CLASS_INQUISITOR to its Priest.
 local kind=GameInfo.Units[r.unitType].UnitType
 assert(kind=="UNIT_INQUISITOR" or kind=="UNIT_PRIEST","INQUISITOR_REQUIRED")
 r.operation=purgeOperation();assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 local city=cityTarget(unit,r.operation,owner);r.city={{id=city:GetID(),owner=city:GetOwner(),x=city:GetX(),y=city:GetY()}}
 assert(scopeIndex(r.city.id) and r.city.owner==owner and scopeIndex(r.city.x) and scopeIndex(r.city.y),"CITY_IDENTITY_UNAVAILABLE")
 r.pressures=wPressures(city)
 assert(hasForeignPressure(r.pressures,r.religion),"NO_FOREIGN_PRESSURE");wCheckEv({{"UnitOperationStarted","UnitRemovedFromMap"}});assert(sameScope(r),"SCOPE_UNAVAILABLE");return r
end)
if not ok then print("ERR:REMOVE_HERESY_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpRemoveHeresy);__civmcpRemoveHeresy=r
r.handlers.UnitOperationStarted=function(owner,id,operation)
 if __civmcpRemoveHeresy==r and r.entered and owner==r.owner and id==r.id then local known=sameScope(r);if operation~=r.operation then r.invalid=true elseif known then r.started=true end end
end
r.handlers.UnitRemovedFromMap=function(owner,id) if wEvent(r,__civmcpRemoveHeresy,owner,id) then r.removed=true end end
local armed=wArm(r)
local ready,actor=pcall(function()
 assert(armed,"OBSERVER_UNAVAILABLE");local known,unit,owned,city=facts(r);assert(known and unit and owned,"IDENTITY_OR_SCOPE_UNKNOWN_OR_CHANGED")
 local ok,allowed=pcall(purgePermission,unit,r.operation)
 assert(ok and type(allowed)=="boolean","REMOVE_HERESY_PERMISSION_UNKNOWN")
 assert(allowed,"CANNOT_REMOVE_HERESY")
 assert(entity(r,cityTarget(unit,r.operation,r.owner),r.city,false),"CITY_TARGET_CHANGED")
 local current=wPressures(city)
 for rel,v in pairs(r.pressures) do assert(current[rel]==v,"PRESSURE_BASELINE_CHANGED") end
 for rel,v in pairs(current) do assert(r.pressures[rel]==v,"PRESSURE_BASELINE_CHANGED") end
 known,unit,owned,city=facts(r);assert(known and unit and owned and unit:GetSpreadCharges()==r.charges,"IDENTITY_OR_SCOPE_UNKNOWN_OR_CHANGED")
 known,unit,owned,city=facts(r);assert(known and unit and owned,"IDENTITY_OR_SCOPE_UNKNOWN_OR_CHANGED");assert(sameScope(r),"SCOPE_UNKNOWN_OR_CHANGED");return unit
end)
if not ready then wRetire(r);print("ERR:REMOVE_HERESY_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
r.entered=true;UnitManager.RequestOperation(actor,r.operation);r.returned=true;print("OK:REMOVE_HERESY_REQUESTED|unit:{unit_id}")''', _CTX)


def build_remove_heresy_query(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpRemoveHeresy
local ok,detail=pcall(function()
 assert(type(r)=="table" and r.id=={unit_id} and r.token=={j(token)},"RECEIPT_MISSING_OR_MISMATCHED");local known,native,owned,city=facts(r)
 local effectOK,effect=pcall(function()
  assert(known,"IDENTITY_OR_SCOPE_UNKNOWN_OR_CHANGED");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
  assert(r.entered==true and r.returned==true,"REQUEST_NOT_RETURNED");assert(r.started==true,"ORIGINAL_STARTED_EVENT_MISSING")
  local remaining
  if r.charges==1 then
   assert(native==nil and owned==nil and r.removed==true,"FINAL_CONSUMPTION_UNCONFIRMED")
   remaining=0
  else
   assert(native and owned and not r.removed,"SURVIVING_INQUISITOR_UNCONFIRMED")
   remaining=native:GetSpreadCharges()
   assert(scopeIndex(remaining) and remaining==r.charges-1 and owned:GetSpreadCharges()==remaining,"ONE_CHARGE_UNCONFIRMED")
  end
  local current,changed,parts=wPressures(city),false,{{}}
  for rel,v in pairs(r.pressures) do if rel>=0 and rel~=r.religion then
   local after=current[rel] or 0;assert(after<=v,"FOREIGN_PRESSURE_INCREASED");if after<v then changed=true end;table.insert(parts,rel..":"..v.."->"..after)
  end end
  for rel,v in pairs(current) do if rel>=0 and rel~=r.religion then assert(v<=(r.pressures[rel] or 0),"UNBOUND_FOREIGN_PRESSURE_INCREASED") end end
  assert(changed,"FOREIGN_PRESSURE_DECREASE_UNCONFIRMED");table.sort(parts)
  return "religion:"..r.religion.."|charges_remaining:"..remaining.."|city:"..r.city.owner..":"..r.city.id.."|foreign_pressure:"..table.concat(parts,",")
 end)
 assert(facts(r),"IDENTITY_OR_SCOPE_UNKNOWN_OR_CHANGED");assert(effectOK,effect);return effect
end)
if ok then print("REMOVE_HERESY_CONFIRMED|"..r.token.."|"..r.id.."|"..detail) else print("REMOVE_HERESY_OBSERVED|{token}|"..tostring(detail)) end''', _CTX)


def parse_remove_heresy_confirmation(lines: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(lines, "REMOVE_HERESY_CONFIRMED|", 7, forbidden=("REMOVE_HERESY_OBSERVED|",))
    if row is not None and row[1:3] == [token, str(unit_id)]:
        return f"HERESY_REMOVED|unit:{unit_id}|" + "|".join(row[3:]) + "|Foreign accumulated pressure decreased; conversion not inferred."
    return None
