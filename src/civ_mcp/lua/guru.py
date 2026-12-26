"""One native Guru operation, confirmed by charge use and local HP changes."""
import re

from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row

LUA_GURU_ELIGIBILITY = '''
local function guruOperation()
 local op=GameInfo.UnitOperations["UNITOPERATION_RELIGIOUS_HEAL"]
 assert(op and op.OperationType=="UNITOPERATION_RELIGIOUS_HEAL" and op.InterfaceMode==nil
  and type(op.Hash)=="number" and op.Hash%1==0,"OPERATION_UNAVAILABLE")
 return op.Hash
end
local function canHeal(u,op)
 return UnitManager.CanStartOperation(u,op,nil,false,OperationResultsTypes.NO_TARGETS)
end
'''

_CTX = W_CORE + LUA_GURU_ELIGIBILITY + '''
local spec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","unitType",scopeIndex},
 {"GetReligionType","religion",scopeIndex},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function key(owner,id) return owner..":"..id end
local function actor(r)
 local native=UnitManager.GetUnit(r.owner,r.id%65536)
 local owned=Players[r.owner]:GetUnits():FindID(r.id)
 if native then assert(wEntity(r,native,r,spec),"GURU_CHANGED") end
 if owned then assert(wEntity(r,owned,r,spec),"GURU_CHANGED") end
 assert(sameScope(r),"SCOPE_CHANGED")
 return native,owned
end
local function capture(u)
 local b={id=u:GetID(),owner=u:GetOwner(),unitType=u:GetType(),religion=u:GetReligionType(),x=u:GetX(),y=u:GetY()}
 for _,f in ipairs(spec) do assert(f[3](b[f[2]]),"IDENTITY_UNKNOWN") end
 b.max=wInt(u:GetMaxDamage(),1,"HEALTH_UNKNOWN")
 b.damage=wInt(u:GetDamage(),0,"HEALTH_UNKNOWN")
 assert(b.damage<b.max,"HEALTH_UNKNOWN")
 return b
end
local function friendly(r,u)
 if u:GetOwner()==r.owner then return true end
 local vis=PlayersVisibility[r.owner]
 if vis:IsUnitVisible(u)~=true then return false end
 -- A shared religion or peace alone does not establish friendly ownership.
 local team=Players[r.owner]:GetTeam()
 return scopeIndex(team) and Players[u:GetOwner()]:GetTeam()==team
end
local function neighbors(r)
 local result={}
 local vis=PlayersVisibility[r.owner]
 for direction=0,5 do
  local p=Map.GetAdjacentPlot(r.x,r.y,direction)
  if p then
   local x,y=p:GetX(),p:GetY()
   assert(scopeIndex(x) and scopeIndex(y),"PLOT_UNKNOWN")
   if vis:IsVisible(x,y)==true then
    local units=Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY)
    assert(type(units)=="table","UNITS_UNKNOWN")
    for _,u in pairs(units) do
     if friendly(r,u) then
      local info=GameInfo.Units[u:GetType()]
      assert(info and type(info.TrackReligion)=="boolean","UNIT_TYPE_UNKNOWN")
      -- Warrior Monks track religion but are military units.
      if info.TrackReligion and wNonneg(info.ReligiousStrength,"STRENGTH_UNKNOWN")>0 then
       local b=capture(u)
       assert(b.x==x and b.y==y,"NEIGHBOR_MOVED")
       local k=key(b.owner,b.id);assert(not result[k],"AMBIGUOUS_NEIGHBOR")
       result[k]=b
      end
     end
    end
   end
  end
 end
 return result
end
local function checkIdentity(r,b,a)
 assert(a,"NEIGHBOR_MISSING")
 for _,f in ipairs(spec) do
  if b[f[2]]~=a[f[2]] then r.invalid=true;error("UNIT_CHANGED") end
 end
 assert(b.max==a.max,"MAX_HEALTH_CHANGED")
end
'''


def build_heal(unit_id: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local u=wUnit(owner,{unit_id},"ORIGINAL_GURU_REQUIRED",true)
 local r=wScope(owner,capture(u))
 r.token={j(token)};r.handlers={{}}
 local info=GameInfo.Units[r.unitType]
 assert(info.UnitType=="UNIT_GURU" and info.TrackReligion==true and r.religion>0,"RELIGIOUS_GURU_REQUIRED")
 r.charges=wInt(u:GetReligiousHealCharges(),1,"HEAL_CHARGES_UNAVAILABLE")
 assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 r.operation=guruOperation()
 r.neighbors=neighbors(r)
 local injured=r.damage>0
 for _,b in pairs(r.neighbors) do if b.damage>0 then injured=true end end
 assert(injured,"NO_OBSERVABLE_INJURY")
 wCheckEv({{"UnitOperationStarted","UnitRemovedFromMap","UnitDamageChanged"}})
 assert(sameScope(r),"SCOPE_UNKNOWN")
 return r
end)
if not ok then print("ERR:GURU_HEAL_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpGuru);__civmcpGuru=r
r.handlers.UnitOperationStarted=function(owner,id,op)
 if not wEvent(r,__civmcpGuru,owner,id) then return end
 if op~=r.operation or r.started then r.invalid=true;return end
 local known,native,owned=pcall(actor,r)
 if known and ((native and owned) or (r.removed and not native and not owned)) then r.started=true end
end
r.handlers.UnitRemovedFromMap=function(owner,id)
 if wEvent(r,__civmcpGuru,owner,id) then r.removed=true end
end
r.handlers.UnitDamageChanged=function(owner,id,damage,old)
 -- The final charge may remove the Guru before any HP readback is possible.
 if wEvent(r,__civmcpGuru,owner,id) and not r.removed and old==r.damage
  and scopeIndex(damage) and damage<old then r.selfDamage=damage end
end
local armed=wArm(r)
local ready,u=pcall(function()
 assert(armed,"OBSERVER_UNAVAILABLE")
 local native,owned=actor(r);assert(native and owned,"GURU_MISSING")
 assert(canHeal(native,r.operation)==true,"CANNOT_RELIGIOUS_HEAL")
 local now=neighbors(r)
 for k,b in pairs(r.neighbors) do
  checkIdentity(r,b,now[k]);assert(now[k].damage==b.damage,"HP_BASELINE_CHANGED")
 end
 for k in pairs(now) do assert(r.neighbors[k],"NEIGHBOR_CHANGED") end
 native,owned=actor(r);assert(native and owned,"GURU_MISSING")
 assert(native:GetDamage()==r.damage and native:GetMaxDamage()==r.max and native:GetReligiousHealCharges()==r.charges
  and owned:GetReligiousHealCharges()==r.charges,"GURU_BASELINE_CHANGED")
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"SCOPE_CHANGED")
 return native
end)
if not ready then wRetire(r);print("ERR:GURU_HEAL_REFUSED|"..tostring(u));print("{SENTINEL}");return end
r.entered=true
UnitManager.RequestOperation(u,r.operation)
r.returned=true
print("OK:GURU_HEAL_REQUESTED|unit:{unit_id}")''', _CTX)


def build_heal_query(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpGuru
local ok,detail=pcall(function()
 assert(type(r)=="table" and r.id=={unit_id} and r.token=={j(token)},"RECEIPT_MISMATCH")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_UNKNOWN")
 assert(r.entered and r.returned and r.started,"START_UNCONFIRMED")
 local native,owned=actor(r)
 local remaining=r.charges-1
 local parts={{}}
 local function record(b,damage)
  assert(damage<=b.damage,"DAMAGE_INCREASED")
  if damage<b.damage then
   table.insert(parts,key(b.owner,b.id)..":religion:"..b.religion..":"..(b.max-b.damage).."->"..(b.max-damage))
  end
 end
 if native and owned then
  assert(not r.removed and native:GetReligiousHealCharges()==remaining and owned:GetReligiousHealCharges()==remaining,"CHARGE_UNCONFIRMED")
  local a=capture(native);checkIdentity(r,r,a)
  assert(owned:GetDamage()==a.damage and owned:GetMaxDamage()==a.max,"HEALTH_CONFLICT")
  record(r,a.damage)
 else
  assert(native==nil and owned==nil and remaining==0 and r.removed,"REMOVAL_UNCONFIRMED")
  if r.selfDamage then record(r,r.selfDamage) end
 end
 local now=neighbors(r)
 for k,b in pairs(r.neighbors) do
  checkIdentity(r,b,now[k]);record(b,now[k].damage)
 end
 assert(#parts>0,"HP_GAIN_UNCONFIRMED")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_UNKNOWN")
 table.sort(parts)
 return "religion:"..r.religion.."|charges_remaining:"..remaining.."|consumed:"..tostring(native==nil)
  .."|observed_hp_gains:"..table.concat(parts,",")
end)
if ok then wRetire(r);print("GURU_HEAL_CONFIRMED|{token}|{unit_id}|"..detail)
else print("GURU_HEAL_OBSERVED|{token}|"..tostring(detail)) end''', _CTX)


def parse_heal(lines: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(lines, "GURU_HEAL_CONFIRMED|", 7, forbidden=("GURU_HEAL_OBSERVED|",))
    if (not row or row[1:3] != [token, str(unit_id)]
            or not re.fullmatch(r"religion:[1-9][0-9]*", row[3])
            or not re.fullmatch(r"charges_remaining:[0-9]+", row[4])
            or row[5] not in {"consumed:true", "consumed:false"}
            or row[5] == "consumed:true" and row[4] != "charges_remaining:0"
            or not row[6].startswith("observed_hp_gains:")):
        return None
    seen = set()
    for gain in row[6].removeprefix("observed_hp_gains:").split(","):
        match = re.fullmatch(r"([0-9]+):([0-9]+):religion:[0-9]+:([0-9]+)->([0-9]+)", gain)
        if not match:
            return None
        owner, uid, before, after = map(int, match.groups())
        if owner > 63 or uid > 0xFFFFFFFF or after <= before or (owner, uid) in seen:
            return None
        seen.add((owner, uid))
    return f"RELIGIOUS_HEALED|unit:{unit_id}|" + "|".join(row[3:]) + "|Observed self and visible adjacent team HP gains only."
