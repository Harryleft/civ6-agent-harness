import re

from civ_mcp.lua._witness import SENTINEL, W_CORE, W_NUM_RE, W_PRESSURES, emit, finite_num, j, one_row
from civ_mcp.lua.comandante import LUA_COMANDANTE
from civ_mcp.lua.admiral import LUA_ADMIRAL_RETIREMENT
from civ_mcp.lua.great_engineer import LUA_ENGINEER_WITNESS, engineer_observation
from civ_mcp.lua.great_general import LUA_GENERAL_FORMATION, LUA_GENERAL_WORK, formation_receipt
from civ_mcp.lua.great_person_rewards import LUA_GRANTS, grant_note
from civ_mcp.lua.great_scientist import SCIENTIST_CHANGES, SCIENTIST_RESEARCH, research_note
from civ_mcp.lua.great_works import LUA_GREAT_WORK, LUA_WRITER_PREVIEW, writer_preview_note


_CONTEXT = W_CORE + W_PRESSURES + '''
local function count(v) return wInt(v,0,"COUNT_UNAVAILABLE") end
local function effectUnit(owner,id) return wUnit(owner,id,"UNIT_ID_CHANGED",true) end
-- These player totals may also change for unrelated reasons. Keep each
-- observation optional and separate from the activation witness.
local function merchantTotals(owner)
 local function read(fn)
  local ok,value=pcall(fn)
  if ok and type(value)=="number" and math.abs(value)<math.huge then return string.format("%.17g",value) end
  return "unknown"
 end
 local player=Players[owner]
 return {
  read(function() return count(player:GetTrade():GetOutgoingRouteCapacity()) end),
  read(function() return player:GetCulture():GetExtraTradeRouteTourismModifier() end),
  read(function() return player:GetTreasury():GetGoldBalance() end)
 }
end
local function pressure(city,religion)
 local values,followers=wPressures(city,religion)
 return values[religion] or 0,followers
end
local function cityAt(x,y)
 local city=CityManager.GetCityAt(x,y)
 if city then assert(city:GetX()==x and city:GetY()==y,"CITY_POSITION_CHANGED") end
 return city
end
local function spreadTargetArraySize(plots,modifiers,reason)
 assert(type(plots)=="table" and type(modifiers)=="table",reason)
 local function arraySize(values)
  local n=0
  for key in pairs(values) do
   assert(scopeIndex(key) and key>0,reason)
   n=n+1
  end
  for i=1,n do assert(rawget(values,i)~=nil,reason) end
  return n
 end
 local n=arraySize(plots)
 assert(n==arraySize(modifiers),reason)
 for i=1,n do
  assert(scopeIndex(rawget(plots,i)) and scopeInteger(rawget(modifiers,i)),reason)
 end
 return n
end
local function spreadTarget(unit,operation)
 local target=cityAt(unit:GetX(),unit:GetY())
 if target then return target end
 local readable,results=pcall(function()return UnitManager.GetOperationTargets(unit,operation)end)
 assert(readable and type(results)=="table" and UnitOperationResults,"TARGET_UNAVAILABLE")
 local plots,modifiers=results[UnitOperationResults.PLOTS],results[UnitOperationResults.MODIFIERS]
 local n=spreadTargetArraySize(plots,modifiers,"TARGET_UNAVAILABLE")
 for i=1,n do
  if rawget(modifiers,i)==UnitOperationResults.MODIFIER_IS_TARGET then
   local plot=Map.GetPlotByIndex(rawget(plots,i))
   assert(plot,"TARGET_UNAVAILABLE")
   local city=cityAt(plot:GetX(),plot:GetY())
   if city then assert(target==nil,"AMBIGUOUS_CITY_TARGET");target=city end
  end
 end
 assert(target,"TARGET_UNAVAILABLE")
 return target
end
local function condemnTarget(owner,x,y)
 assert(PlayersVisibility[owner]:IsVisible(x,y)==true,"TARGET_NOT_VISIBLE")
 assert(scopeInteger(MapLayers.ANY),"TARGET_LAYER_UNAVAILABLE")
 local units=Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY)
 assert(type(units)=="table","TARGET_UNAVAILABLE")
 local target
 for _,unit in ipairs(units) do
  local other=unit:GetOwner()
  assert(scopePlayer(other),"TARGET_OWNER_UNAVAILABLE")
  if other~=owner then
   local entry=GameInfo.Units[unit:GetType()]
   assert(entry,"TARGET_TYPE_UNAVAILABLE")
   assert(type(entry.TrackReligion)=="boolean","TARGET_TYPE_UNAVAILABLE")
   if entry.TrackReligion==true then
    -- Tracking religion does not make a Warrior Monk a condemnable unit.
    assert(type(entry.ReligiousStrength)=="number" and entry.ReligiousStrength>=0
     and entry.ReligiousStrength<math.huge,"TARGET_TYPE_UNAVAILABLE")
    if entry.ReligiousStrength>0 then
     assert(target==nil,"AMBIGUOUS_RELIGIOUS_TARGET")
     target={owner=other,id=count(unit:GetID()),unitType=count(unit:GetType()),religion=count(unit:GetReligionType()),
      x=unit:GetX(),y=unit:GetY()}
     assert(target.religion>0 and target.x==x and target.y==y,"TARGET_IDENTITY_UNAVAILABLE")
    end
   end
  end
 end
 assert(target,"NO_RELIGIOUS_TARGET")
 return target
end
local function effectReligion(v) return scopeInteger(v) and v>=-1 end
local function sameEffectEntity(r,unit,before)
 local checks={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},
  {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
 if before.unitType~=nil then table.insert(checks,{"GetType","unitType",scopeIndex}) end
 if before.religion~=nil then table.insert(checks,{"GetReligionType","religion",effectReligion}) end
 return wEntity(r,unit,before,checks)
end
local function inquisitionFacts(r)
 local known=true
 local function read(getter)
  local ok,value=pcall(getter)
  if not ok then known=false end
  return ok,value
 end
 local nativeOK,native=read(function() return UnitManager.GetUnit(r.owner,r.id%65536) end)
 local ownedOK,owned=read(function() return Players[r.owner]:GetUnits():FindID(r.id) end)
 local function inspect(unit)
  if unit then
   local ok,matching=pcall(sameEffectEntity,r,unit,r)
   if not ok or not matching then known=false end
  end
 end
 inspect(native);inspect(owned)
 local religionOK,religion=read(function() return Players[r.owner]:GetReligion() end)
 if religionOK and religion then
  local createdOK,created=read(function() return religion:GetReligionTypeCreated() end)
  if not createdOK or not scopeInteger(created) or created< -1 then known=false
  elseif created~=r.created then r.invalid=true end
 else known=false end
 return known and nativeOK and ownedOK and not r.invalid,native,owned
end
''' + LUA_GREAT_WORK

_GP_CONTEXT = LUA_GRANTS + LUA_GENERAL_WORK + LUA_GENERAL_FORMATION + LUA_ENGINEER_WITNESS + LUA_ADMIRAL_RETIREMENT


_SPREAD_TARGET_CONTEXT = '''
local function boundSpreadTarget(unit,operation,x,y)
 assert(Map and type(Map.GetPlot)=="function" and type(Map.GetAdjacentPlot)=="function","TARGET_AREA_UNAVAILABLE")
 local ux,uy=unit:GetX(),unit:GetY()
 local plots={Map.GetPlot(ux,uy)}
 assert(plots[1],"TARGET_AREA_UNAVAILABLE")
 assert(plots[1]:GetX()==ux and plots[1]:GetY()==uy,"TARGET_AREA_UNAVAILABLE")
 for direction=0,5 do
  local readable,plot=pcall(Map.GetAdjacentPlot,ux,uy,direction)
  assert(readable and plot,"TARGET_AREA_UNAVAILABLE")
  table.insert(plots,plot)
 end
 local seen,inArea={},false
 for _,plot in ipairs(plots) do
  local px,py,index=plot:GetX(),plot:GetY(),plot:GetIndex()
  assert(scopeIndex(px) and scopeIndex(py) and scopeIndex(index),"TARGET_AREA_UNAVAILABLE")
  if seen[index] then assert(seen[index].x==px and seen[index].y==py,"TARGET_AREA_UNAVAILABLE")
  else seen[index]={x=px,y=py} end
  if px==x and py==y then inArea=true end
 end
 assert(inArea,"TARGET_OUTSIDE_LOCAL_SCOPE")
 local owner=unit:GetOwner()
 local vis=PlayersVisibility and PlayersVisibility[owner]
 assert(vis and type(vis.IsVisible)=="function","TARGET_AREA_NOT_OBSERVABLE")
 local target
 for index,position in pairs(seen) do
  assert(vis:IsVisible(index)==true,"TARGET_AREA_NOT_OBSERVABLE")
  local city=cityAt(position.x,position.y)
  if city then
   assert(target==nil,"AMBIGUOUS_CITY_TARGET")
   target=city
  end
 end
 assert(target,"TARGET_UNAVAILABLE")
 assert(target:GetX()==x and target:GetY()==y,"TARGET_MISMATCH")
 local readable,results=pcall(function() return UnitManager.GetOperationTargets(unit,operation) end)
 if readable and type(results)=="table" and UnitOperationResults then
  local nativePlots,nativeModifiers=results[UnitOperationResults.PLOTS],results[UnitOperationResults.MODIFIERS]
  if nativePlots~=nil or nativeModifiers~=nil then
   local n=spreadTargetArraySize(nativePlots,nativeModifiers,"TARGET_NATIVE_CONFLICT")
   local matches=0
   for i=1,n do
    if rawget(nativeModifiers,i)==UnitOperationResults.MODIFIER_IS_TARGET then
     local plot=Map.GetPlotByIndex(rawget(nativePlots,i))
     assert(plot and plot:GetX()==x and plot:GetY()==y,"TARGET_NATIVE_CONFLICT")
     local city=cityAt(x,y)
     assert(city and city:GetID()==target:GetID() and city:GetOwner()==target:GetOwner(),"TARGET_NATIVE_CONFLICT")
     matches=matches+1
    end
   end
   assert(matches==1,"TARGET_NATIVE_CONFLICT")
  end
 end
 return target
end
local function spreadTargetRefusal(value)
 local descriptions={
  TARGET_UNAVAILABLE="No current city or usable native city target was observed",
  TARGET_AREA_UNAVAILABLE="Current/adjacent map scope is incomplete or unavailable",
  TARGET_AREA_NOT_OBSERVABLE="Every current/adjacent plot must be currently visible",
  TARGET_OUTSIDE_LOCAL_SCOPE="Expected city is outside the current/adjacent area",
  TARGET_MISMATCH="The unique local city does not match the expected coordinates",
  TARGET_NATIVE_CONFLICT="Native target data is incomplete, ambiguous or conflicts with the expected city",
  AMBIGUOUS_CITY_TARGET="More than one city target is possible; no automatic selection is made"}
 local code=tostring(value):match("([A-Z_]+)$")
 if descriptions[code] then return code.."|"..descriptions[code].."; no spread submitted.",true end
 return tostring(value),false
end
'''


def build_unit_effect(kind: str, unit_id: int, token: str, *, core_religion: int | None = None, core_followers: tuple | None = None, target: tuple | None = None) -> str:
    follower_lua = "nil" if core_followers is None else "{" + ",".join(map(str, core_followers)) + "}"
    target_lua = "nil" if target is None else "{" + f"x={target[0]},y={target[1]}" + "}"
    return emit(f'''
local ok,r=pcall(function()
 assert(__civmcpUnitEffect==nil or type(__civmcpUnitEffect)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local r=wScope(owner,{{token={j(token)},kind={j(kind)},id={unit_id},handlers={{}}}})
 local unit=effectUnit(owner,{unit_id})
 r.unitType,r.x,r.y=unit:GetType(),unit:GetX(),unit:GetY()
 if r.kind=="launch_inquisition" then
  r.mode="inquisition"
  assert(scopeIndex(r.unitType) and scopeIndex(r.x) and scopeIndex(r.y),"UNIT_IDENTITY_UNAVAILABLE")
  local info=GameInfo.Units[r.unitType]
  assert(info and info.UnitType=="UNIT_APOSTLE" and info.LaunchInquisition==true,"NOT_AN_ELIGIBLE_APOSTLE")
  r.religion=count(unit:GetReligionType())
  r.charges=count(unit:GetSpreadCharges());assert(r.charges>0,"NO_CHARGES")
  local religion=Players[owner]:GetReligion()
  r.created={core_religion if core_religion is not None else 'nil'}
  assert(scopeIndex(r.created) and r.created>0 and r.religion==r.created
   and religion:GetReligionTypeCreated()==r.created,"OWN_FOUNDED_RELIGION_REQUIRED")
  local op=GameInfo.UnitOperations["UNITOPERATION_LAUNCH_INQUISITION"]
  assert(op and op.OperationType=="UNITOPERATION_LAUNCH_INQUISITION"
   and scopeInteger(op.Hash),"OPERATION_UNAVAILABLE")
  r.operation=op.Hash;r.params={{}}
 elseif r.kind=="condemn_heretic" then
  r.mode="condemn"
  assert(scopeIndex(r.unitType) and scopeIndex(r.x) and scopeIndex(r.y),"UNIT_IDENTITY_UNAVAILABLE")
  r.target=condemnTarget(owner,r.x,r.y)
  local command=GameInfo.UnitCommands["UNITCOMMAND_CONDEMN_HERETIC"]
  assert(command and command.CommandType=="UNITCOMMAND_CONDEMN_HERETIC"
   and scopeInteger(command.Hash) and scopeIndex(command.Index)
   and type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
  assert(UnitManager.CanStartCommand(unit,command.Hash,false,true)==true,"CANNOT_CONDEMN")
  local current=condemnTarget(owner,r.x,r.y)
  for key,value in pairs(r.target) do assert(current[key]==value,"TARGET_CHANGED") end
  assert(unit:GetID()==r.id and unit:GetOwner()==r.owner and unit:GetType()==r.unitType
   and unit:GetX()==r.x and unit:GetY()==r.y,"UNIT_ID_CHANGED")
  r.command=command.Hash
 elseif r.kind=="spread_religion" then
  assert(scopeIndex(r.unitType) and scopeIndex(r.x) and scopeIndex(r.y),"UNIT_IDENTITY_UNAVAILABLE")
  r.mode="spread";r.religion=count(unit:GetReligionType());r.charges=count(unit:GetSpreadCharges())
  assert(r.religion>0 and r.charges>0,"NO_RELIGION_OR_CHARGES")
  local op=GameInfo.UnitOperations["UNITOPERATION_SPREAD_RELIGION"]
  assert(op and type(op.Hash)=="number" and op.InterfaceMode==nil,"OPERATION_UNAVAILABLE")
  r.operation=op.Hash
  r.expectedTarget={target_lua}
  local city
  if r.expectedTarget then city=boundSpreadTarget(unit,r.operation,r.expectedTarget.x,r.expectedTarget.y)
  else city=spreadTarget(unit,r.operation) end
  r.city={{id=count(city:GetID()),owner=count(city:GetOwner()),x=city:GetX(),y=city:GetY()}}
  r.pressure=pressure(city,r.religion)
   r.coreFollowers={follower_lua}
   if r.coreFollowers then
    local f=r.coreFollowers
    assert(r.city.owner==owner and r.city.id==f[1] and r.city.x==f[2] and r.city.y==f[3]
     and r.religion==f[4] and r.x==f[6] and r.y==f[7],"CORE_CITY_OR_RELIGION_CHANGED")
   end
  r.params=nil
 else
  local gp=unit:GetGreatPerson()
  r.individual=count(gp:GetIndividual());r.class=count(gp:GetClass())
  -- Cultural creation uses work evidence; ActionCharges is not a creation count.
  local unitType=GameInfo.Units[r.unitType].UnitType
  local workClass,works=culturalUnits[unitType],nil
  if unitType=="UNIT_GREAT_GENERAL" and GameInfo.GreatPersonIndividuals then
   works=generalWorks(GameInfo.GreatPersonIndividuals[r.individual])
   if works then workClass="GREAT_PERSON_CLASS_GENERAL" end
  end
  if not workClass then r.charges=count(gp:GetActionCharges()) end
  r.mode="great_person"
  if GameInfo.Units[r.unitType].UnitType=="UNIT_GREAT_PROPHET" then
   r.mode="prophet"
   local religion=Players[owner]:GetReligion()
   r.beliefs=count(religion:GetNumBeliefsEarned())
   r.created=religion:GetReligionTypeCreated()
   assert(type(r.created)=="number" and r.created<0,"FOUNDING_NOT_AVAILABLE")
   local op=GameInfo.UnitOperations["UNITOPERATION_FOUND_RELIGION"]
   assert(op and scopeInteger(op.Hash) and op.InterfaceMode==nil,"OPERATION_UNAVAILABLE")
   r.operation=op.Hash
  else
   if workClass then
    r.mode="great_work";prepareGreatWork(r,workClass,works)
   else assert(r.charges>0,"NO_CHARGES") end
   local command=GameInfo.UnitCommands["UNITCOMMAND_ACTIVATE_GREAT_PERSON"]
   assert(command and type(command.Hash)=="number" and type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
   assert(UnitManager.CanStartCommand(unit,command.Hash,false,true)==true,"CANNOT_ACTIVATE")
   r.command=command.Hash
  end
 end
 r.event="UnitGreatPersonActivated"
 if r.mode=="condemn" then r.event="UnitCommandStarted" end
 if r.operation then
  r.event="UnitOperationStarted"
  assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
  if r.mode=="inquisition" then
   assert(UnitManager.CanStartOperation(unit,r.operation,nil,r.params)==true,"CANNOT_LAUNCH_INQUISITION")
  else
   -- UnitPanel checks both spreading and founding as untargeted operations.
   assert(OperationResultsTypes and scopeInteger(OperationResultsTypes.NO_TARGETS),"OPERATION_RESULTS_UNAVAILABLE")
   assert(unit:GetMovesRemaining()>0 and UnitManager.CanStartOperation(unit,r.operation,nil,false,OperationResultsTypes.NO_TARGETS)==true,"CANNOT_OPERATE")
  end
 end
 local eventNames={{r.event,"UnitRemovedFromMap"}}
 if r.mode=="great_work" then table.insert(eventNames,"GreatWorkCreated") end
 wCheckEv(eventNames,"OBSERVER_UNAVAILABLE")
 return r
end)
if not ok then
 local refusal=tostring(r)
 if {j(kind)}=="spread_religion" then refusal=spreadTargetRefusal(r) end
 print("ERR:UNIT_EFFECT_REFUSED|"..refusal);print("{SENTINEL}");return
end
wRetire(__civmcpUnitEffect)
__civmcpUnitEffect=r
if r.mode=="condemn" then
 r.handlers.UnitCommandStarted=function(owner,id,command)
  if not wEvent(r,__civmcpUnitEffect,owner,id) then return end
  if command==r.command then r.started=true else r.invalid=true end
 end
elseif r.mode=="great_person" or r.mode=="great_work" then
 r.handlers.UnitGreatPersonActivated=function(owner,id,class,individual)
  if class==r.class and individual==r.individual
   and wEvent(r,__civmcpUnitEffect,owner,id) then r.activated=true end
 end
else
 r.handlers.UnitOperationStarted=function(owner,id,operation)
  if operation==r.operation and wEvent(r,__civmcpUnitEffect,owner,id) then r.started=true end
 end
end
if r.mode=="great_work" then
 r.handlers.GreatWorkCreated=function(owner,creator,x,y,building,index)
  if not wEvent(r,__civmcpUnitEffect,owner,creator) then return end
  local prior=r.createdWork
  if prior and (prior.x~=x or prior.y~=y or prior.building~=building or prior.index~=index) then r.invalid=true end
  r.createdWork={{x=x,y=y,building=building,index=index}}
 end
end
r.handlers.UnitRemovedFromMap=function(owner,id)
 local target=r.mode=="condemn" and r.target or r
 if __civmcpUnitEffect==r and r.entered and owner==target.owner and id==target.id and sameScope(r) then r.removed=true end
end
if r.mode=="great_person" and GameInfo.Units[r.unitType].UnitType=="UNIT_COMANDANTE_GENERAL" then
 observeComandanteDamage(r)
end
local armed=wArm(r)
if not armed then wRetire(r);print("ERR:UNIT_EFFECT_REFUSED|OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
local resolvedUnit
if r.mode=="condemn" or r.mode=="spread" or r.mode=="inquisition" or r.mode=="great_work" or r.mode=="great_person" or r.mode=="prophet" then
 local entryOK,actor=pcall(function()
  if r.mode=="inquisition" then
   local known,current,owned=inquisitionFacts(r)
   assert(known and current and owned)
   assert(UnitManager.CanStartOperation(current,r.operation,nil,r.params)==true,"CANNOT_LAUNCH_INQUISITION")
   -- The policy slot is context only. Its presence cannot prove the actual
   -- charge cost or substitute for the GameCore launch flag.
   local readable,slotted=pcall(function()
    local policy=count(GameInfo.Policies.POLICY_INQUISITION.Index)
    local culture=Players[r.owner]:GetCulture()
    for i=0,count(culture:GetNumPolicySlots())-1 do
     if wInt(culture:GetSlotPolicy(i),-1)==policy then return true end
    end
    return false
   end)
   r.policy=readable and tostring(slotted) or "unknown"
   known,current,owned=inquisitionFacts(r)
   local scopeKnown=sameScope(r)
   assert(known and current and owned and scopeKnown)
   assert(current:GetSpreadCharges()==r.charges and owned:GetSpreadCharges()==r.charges,"CHARGES_CHANGED_OR_UNKNOWN")
   return current
  end
  local actor=effectUnit(r.owner,r.id)
  assert(sameEffectEntity(r,actor,r))
  if r.mode=="great_work" then
   local gp=actor:GetGreatPerson()
   assert(gp:GetIndividual()==r.individual and gp:GetClass()==r.class,"GREAT_WORK_ACTOR_CHANGED")
   local allowed,results=UnitManager.CanStartCommand(actor,r.command,false,true)
   assert(allowed==true,"CANNOT_ACTIVATE")
   if r.writerInstances then
    local known,preview=pcall(writerEvidence,r.owner,actor,r.individual,r.writerInstances,results)
    if known and preview then r.writerPreview=table.concat(preview,",") end
    actor=effectUnit(r.owner,r.id)
    gp=actor:GetGreatPerson()
    assert(sameEffectEntity(r,actor,r) and gp:GetIndividual()==r.individual and gp:GetClass()==r.class,"GREAT_WORK_ACTOR_CHANGED")
   end
  elseif r.mode=="great_person" then
   if GameInfo.Units[r.unitType].UnitType=="UNIT_COMANDANTE_GENERAL" then prepareComandante(r)
   else
    if GameInfo.Units[r.unitType].UnitType=="UNIT_GREAT_ADMIRAL" then
     local known,ship=pcall(shipBeforeRetirement,r)
     if known then r.admiralShip=ship end
    end
    if GameInfo.Units[r.unitType].UnitType=="UNIT_GREAT_MERCHANT" then r.merchantBefore=merchantTotals(r.owner) end
    r.scientist=GameInfo.Units[r.unitType].UnitType=="UNIT_GREAT_SCIENTIST"
    local readable,grants=pcall(grantBaseline,r)
    if readable then r.grants=grants end
    r.observeResearch=r.scientist or (r.grants and r.grants.tech)
    if r.observeResearch then
     local known,before=pcall(scientistResearch,r.owner)
     if known then r.research=before end
    end
   end
   -- Observer registration and permission reads can outlive the initial facts.
   -- Bind the submitted command to the same individual and unspent charges.
   if GameInfo.Units[r.unitType].UnitType=="UNIT_GREAT_GENERAL" then
    local known,target=pcall(generalFormationTarget,r)
    if known then r.generalTarget=target end
   end
   assert(UnitManager.CanStartCommand(actor,r.command,false,true)==true,"CANNOT_ACTIVATE")
   -- Missing production data must not prevent a legal activation.
   pcall(prepareEngineer,r)
   actor=effectUnit(r.owner,r.id)
   assert(sameEffectEntity(r,actor,r))
   local gp=actor:GetGreatPerson()
   assert(gp:GetIndividual()==r.individual and gp:GetClass()==r.class
    and count(gp:GetActionCharges())==r.charges,"GREAT_PERSON_ACTOR_CHANGED")
   assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
  end
  if r.mode=="prophet" then
   -- Founding uses the current plot, including native alternatives to a Holy Site.
   -- Recheck after observers are installed; the preflight actor may have changed.
   assert(UnitManager.CanStartOperation(actor,r.operation,nil,false,OperationResultsTypes.NO_TARGETS)==true,"CANNOT_OPERATE")
   actor=effectUnit(r.owner,r.id)
   assert(actor:GetMovesRemaining()>0 and UI.IsGameCoreBusy()==false,"CANNOT_OPERATE")
   local gp=actor:GetGreatPerson()
   assert(sameEffectEntity(r,actor,r) and gp:GetIndividual()==r.individual
    and gp:GetClass()==r.class and gp:GetActionCharges()==r.charges,"PROPHET_IDENTITY_CHANGED")
   local religion=Players[r.owner]:GetReligion()
   assert(religion:GetReligionTypeCreated()==r.created and religion:GetNumBeliefsEarned()==r.beliefs,"FOUNDING_STATE_CHANGED")
  end
  if r.mode=="spread" then
   local city=CityManager.GetCityAt(r.city.x,r.city.y)
   assert(city and sameEffectEntity(r,city,r.city))
   if r.expectedTarget then
    local target=boundSpreadTarget(actor,r.operation,r.expectedTarget.x,r.expectedTarget.y)
    assert(sameEffectEntity(r,target,r.city))
   end
   -- Eligibility and charges can change while the receipt observers are armed.
   -- Bind the submitted action to the same spread baseline used for confirmation.
   assert(UnitManager.CanStartOperation(actor,r.operation,nil,false,OperationResultsTypes.NO_TARGETS)==true,"CANNOT_OPERATE")
   assert(count(actor:GetSpreadCharges())==r.charges,"SPREAD_CHARGES_CHANGED")
   assert(actor:GetMovesRemaining()>0 and UI.IsGameCoreBusy()==false,"CANNOT_OPERATE")
   local baseline,followers=pressure(city,r.religion)
   assert(sameEffectEntity(r,actor,r) and sameEffectEntity(r,city,r.city) and baseline==r.pressure)
   r.followers=followers
  end
  assert(sameScope(r))
  return actor
 end)
 if not entryOK then
  local refusal="IDENTITY_OR_SCOPE_CHANGED_OR_UNAVAILABLE"
  if r.mode=="spread" then
   local detail,known=spreadTargetRefusal(actor)
   refusal=known and detail or (refusal.."; no action submitted.")
  end
  wRetire(r);print("ERR:UNIT_EFFECT_REFUSED|"..refusal);print("{SENTINEL}");return
 end
 resolvedUnit=actor
end
r.entered=true
if r.command then
 if UnitManager.RequestCommand(resolvedUnit or effectUnit(r.owner,r.id),r.command)==false then
  print("ERR:OUTCOME_UNKNOWN|Unit command returned false");print("{SENTINEL}");return
 end
elseif r.mode=="spread" or r.mode=="prophet" then
 if UnitManager.RequestOperation(resolvedUnit,r.operation)==false then
  print("ERR:OUTCOME_UNKNOWN|Unit operation returned false");print("{SENTINEL}");return
 end
else UnitManager.RequestOperation(resolvedUnit or effectUnit(r.owner,r.id),r.operation,r.params) end
r.returned=true
print("OK:UNIT_EFFECT_REQUESTED|"..r.kind.."|unit:{unit_id}")
''', _CONTEXT, _SPREAD_TARGET_CONTEXT if kind == 'spread_religion' else '',
        LUA_COMANDANTE + _GP_CONTEXT + SCIENTIST_RESEARCH + LUA_WRITER_PREVIEW if kind == 'activate_great_person' else '')


def build_unit_effect_query(kind: str, unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpUnitEffect
local reason="RECEIPT_MISSING_OR_MISMATCHED"
local ok,detail,target=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.kind=={j(kind)} and r.id=={unit_id})
 local scopeKnown=sameScope(r)
 if r.mode=="inquisition" then
  local known,native,owned=inquisitionFacts(r)
  local busyOK,busy=pcall(function() return UI.IsGameCoreBusy() end)
  local finalScope=sameScope(r)
  reason="INGAME_SCOPE_OR_IDENTITY_CHANGED";assert(not r.invalid)
  reason="INGAME_SCOPE_UNKNOWN";assert(scopeKnown and finalScope)
  reason="INGAME_UNIT_OR_RELIGION_UNKNOWN";assert(known)
  reason="CORE_BUSY_OR_UNKNOWN";assert(busyOK and busy==false)
  reason="REQUEST_NOT_RETURNED";assert(r.entered==true and r.returned==true)
  reason="STARTED_EVENT_MISSING";assert(r.started==true)
  local detail,witness="apostle:removed","events+absent"
  if native==nil and owned==nil then
   reason="REMOVED_EVENT_MISSING";assert(r.removed==true)
  else
   -- POLICY_INQUISITION can spend one charge while leaving the apostle alive.
   -- Keep dual identity checks and the GameCore false->true flag proof.
   reason="DUAL_UNIT_CHARGE_UNCONFIRMED"
   assert(native and owned and not r.removed and r.charges>1)
   local remaining=count(native:GetSpreadCharges())
   assert(remaining==r.charges-1 and owned:GetSpreadCharges()==remaining)
   detail="charges:"..r.charges.."->"..remaining;witness="event+"..detail
  end
  print("INQUISITION_INGAME_WITNESS|"..r.token.."|"..r.id.."|"..r.owner.."|"..r.created.."|"..r.civ.."|"..string.format("%.0f",r.seed).."|"..string.format("%.0f",r.turn).."|"..witness)
  return detail,"at:"..r.x..","..r.y..",policy_inquisition_slotted_at_request:"..r.policy
 end
 reason="SCOPE_CHANGED";assert(scopeKnown)
 reason="REQUEST_NOT_RETURNED";assert(r.entered==true and r.returned==true)
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false)
 if r.mode=="condemn" then
  reason="UNIT_ID_CHANGED"
  local actor=UnitManager.GetUnit(r.owner,r.id%65536)
  assert(actor and sameEffectEntity(r,actor,r))
  reason="TARGET_ID_CHANGED"
  local native=UnitManager.GetUnit(r.target.owner,r.target.id%65536)
  local owned=Players[r.target.owner]:GetUnits():FindID(r.target.id)
  if native then assert(sameEffectEntity(r,native,r.target)) end
  if owned then assert(sameEffectEntity(r,owned,r.target)) end
 elseif r.mode=="spread" then
  reason="UNIT_ID_CHANGED"
  local actor=UnitManager.GetUnit(r.owner,r.id%65536)
  if actor then assert(sameEffectEntity(r,actor,r)) end
  reason="CITY_ID_CHANGED"
  local city=CityManager.GetCityAt(r.city.x,r.city.y)
  assert(city and sameEffectEntity(r,city,r.city))
 elseif r.mode=="great_person" or r.mode=="prophet" then
  reason="GREAT_PERSON_ACTOR_UNKNOWN"
  local actor=UnitManager.GetUnit(r.owner,r.id%65536)
  if actor then
   assert(sameEffectEntity(r,actor,r))
   local gp=actor:GetGreatPerson()
   local individualKnown=wField(r,function() return gp:GetIndividual() end,scopeIndex,r.individual)
   local classKnown=wField(r,function() return gp:GetClass() end,scopeIndex,r.class)
   assert(individualKnown and classKnown and not r.invalid)
  end
 elseif r.mode=="great_work" then
  reason="GREAT_WORK_ACTOR_UNKNOWN";observeGreatWorkActor(r)
  if r.createdWork then reason="GREAT_WORK_CITY_UNKNOWN";observeGreatWorkCity(r) end
 end
 reason="ACTIVATION_NOT_OBSERVED"
 if r.mode=="great_person" or r.mode=="great_work" then assert(r.activated==true) else assert(r.started==true) end
 if r.mode=="great_work" then reason="GREAT_WORK_UNCONFIRMED";return confirmGreatWork(r) end
 reason="UNIT_ID_CHANGED"
 local unit=UnitManager.GetUnit(r.owner,r.id%65536)
 if r.mode=="condemn" then
  assert(unit and unit:GetID()==r.id and unit:GetOwner()==r.owner and unit:GetType()==r.unitType)
  assert(unit:GetX()==r.x and unit:GetY()==r.y)
  reason="TARGET_REMOVAL_UNCONFIRMED"
  assert(r.removed==true and UnitManager.GetUnit(r.target.owner,r.target.id%65536)==nil
   and Players[r.target.owner]:GetUnits():FindID(r.target.id)==nil)
  reason="SCOPE_CHANGED";assert(sameScope(r))
  return "type:"..r.target.unitType.." religion:"..r.target.religion,"at:"..r.x..","..r.y
 end
 local remaining
 if unit then
  assert(unit:GetID()==r.id and unit:GetOwner()==r.owner and unit:GetType()==r.unitType)
  assert(unit:GetX()==r.x and unit:GetY()==r.y)
  if r.mode=="spread" then
   assert(unit:GetReligionType()==r.religion)
   remaining=count(unit:GetSpreadCharges())
  else
   local gp=unit:GetGreatPerson()
   assert(gp:GetIndividual()==r.individual and gp:GetClass()==r.class)
   remaining=count(gp:GetActionCharges())
  end
  if r.mode~="prophet" then reason="CHARGES_UNCONFIRMED";assert(remaining==r.charges-1) end
 else
  reason="REMOVAL_UNCONFIRMED"
  assert(r.removed==true and Players[r.owner]:GetUnits():FindID(r.id)==nil)
  if r.mode~="prophet" then assert(r.charges==1) end
  remaining=0
 end
 if r.comandante then
  reason="COMANDANTE_REMOVAL_UNCONFIRMED";assert(unit==nil)
  reason="COMANDANTE_REWARD_UNCONFIRMED";return confirmComandante(r)
 end
 if r.mode=="great_person" then
  local site="at:"..r.x..","..r.y
  if r.merchantBefore then
   local after=merchantTotals(r.owner)
   reason="SCOPE_CHANGED";assert(sameScope(r) and UI.IsGameCoreBusy()==false)
   print("MERCHANT_TOTALS|"..r.token.."|"..r.id.."|"..r.individual.."|"..(unit and "present" or "removed")
    .."|"..table.concat(r.merchantBefore,"|").."|"..table.concat(after,"|"))
  end
  if r.observeResearch then
   local known,changes=pcall(scientistChanges,r)
   reason="SCOPE_CHANGED";assert(sameScope(r))
   print((r.scientist and "SCIENTIST_TECH|" or "GP_TECH|")..r.token.."|"..r.id.."|"..r.individual.."|"..
    (unit==nil and "removed" or "present").."|"..(known and changes or "null"))
  end
  if r.admiralShip and unit==nil then
   local known,change=pcall(shipChange,r)
   if known and change then site=site..change end
   assert(sameScope(r) and UI.IsGameCoreBusy()==false)
  end
  if r.wonderAction then
   local observed,evidence=pcall(engineerResult,r)
   reason="SCOPE_CHANGED";assert(sameScope(r))
   site=site..(observed and evidence or " wonder_effect:unknown")
  end
  if r.generalTarget then
   local known,change=pcall(generalFormationChange,r)
   if known and change then site=site..change end
   reason="SCOPE_CHANGED";assert(sameScope(r))
  end
  if r.grants then
   local known,facts=pcall(grantChanges,r)
   reason="SCOPE_CHANGED";assert(sameScope(r) and UI.IsGameCoreBusy()==false)
   if known and facts then print("GP_GRANTS|"..r.token.."|"..r.id.."|"..r.individual.."|"..facts) end
  end
  return "charges_remaining:"..remaining,site
 end
 if r.mode=="prophet" then
  reason="PROPHET_CONSUMPTION_UNCONFIRMED"
  assert(unit==nil)
  reason="FOUNDING_READINESS_UNCONFIRMED"
  local religion=Players[r.owner]:GetReligion()
  local earned=count(religion:GetNumBeliefsEarned())
  -- ReligionScreen uses possession only before activation. The consumed unit
  -- need not still be held when the earned belief slots become observable.
  assert(earned>=2 and earned>r.beliefs and religion:GetReligionTypeCreated()==r.created)
  assert(sameScope(r))
  return "beliefs_earned:"..r.beliefs.."->"..earned.." prophet:removed","at:"..r.x..","..r.y
 end
 reason="CITY_ID_CHANGED"
 local city=CityManager.GetCityAt(r.city.x,r.city.y)
 assert(city and sameEffectEntity(r,city,r.city))
 reason="PRESSURE_UNCONFIRMED"
 local current,followers=pressure(city,r.religion)
 -- Foreign cities have no owned-city GameCore baseline. Only compare explicit
 -- counts for the bound religion; a missing row is not a zero-follower reading.
 local comparable=r.followers~=nil and followers~=nil
 assert(current>r.pressure or (current==r.pressure and (r.coreFollowers or (comparable and followers>r.followers))))
 if unit then assert(sameEffectEntity(r,unit,r)) end
 assert(sameEffectEntity(r,city,r.city) and sameScope(r))
  if current==r.pressure and r.coreFollowers then
   print("SPREAD_INGAME_WITNESS|"..r.token.."|"..r.id.."|"..r.owner.."|"..r.religion.."|"..r.city.id.."|"..r.civ.."|"..string.format("%.0f",r.seed).."|"..string.format("%.0f",r.turn))
   if unit==nil and r.charges==1 and r.removed==true then
    print("SPREAD_CONSUMED_WITNESS|"..r.token.."|"..r.id.."|"..r.owner.."|"..r.religion.."|"..r.city.id.."|"..r.civ.."|"..string.format("%.0f",r.seed).."|"..string.format("%.0f",r.turn).."|last_charge_removed")
   elseif unit~=nil and remaining>0 then
    print("SPREAD_CHARGE_WITNESS|"..r.token.."|"..r.id.."|"..r.owner.."|"..r.religion.."|"..r.city.id.."|"..r.civ.."|"..string.format("%.0f",r.seed).."|"..string.format("%.0f",r.turn).."|"..r.charges.."|"..remaining)
   end
   return "charges_remaining:"..remaining,"city:"..r.city.owner..":"..r.city.id.." pressure:unchanged"
  end
  local counts=comparable and string.format(" InGame followers:%.0f->%.0f",r.followers,followers) or ""
  return "charges_remaining:"..remaining,"city:"..r.city.owner..":"..r.city.id..string.format(" pressure:%.17g->%.17g",r.pressure,current)..counts
end)
if ok then
 if r.mode~="condemn" and r.mode~="spread" and r.mode~="inquisition" then wRetire(r) end
 local subject=r.mode=="condemn" and (r.target.owner..":"..r.target.id) or (r.individual or r.religion)
 print("UNIT_EFFECT_CONFIRMED|"..r.token.."|"..r.kind.."|"..r.id.."|"..r.mode.."|"..subject
  .."|"..detail.."|"..target)
else print("UNIT_EFFECT_OBSERVED|{token}|"..reason) end
''', _CONTEXT, LUA_COMANDANTE + _GP_CONTEXT + SCIENTIST_CHANGES if kind == 'activate_great_person' else '')


def parse_unit_effect_confirmation(lines: list[str], kind: str, unit_id: int, token: str) -> str | None:
    row = one_row(lines, "UNIT_EFFECT_CONFIRMED|", 8, forbidden=("UNIT_EFFECT_OBSERVED|", "ERR:", "MAYBE:"))
    if row is not None:
        if row[1:4] == [token, kind, str(unit_id)]:
            if row[4] == "inquisition" and kind == "launch_inquisition":
                if any(line.startswith(('INQUISITION_CORE_OBSERVED|','UNIT_EFFECT_OBSERVED|')) for line in lines):
                    return None
                native = [line.split('|') for line in lines if line.startswith('INQUISITION_INGAME_WITNESS|')]
                core = [line.split('|') for line in lines if line.startswith('INQUISITION_CORE_CONFIRMED|')]
                if not (len(native) == len(core) == 1 and len(native[0]) == len(core[0]) == 9
                        and native[0][1:8] == core[0][1:8]
                        and native[0][1:3] == [token, str(unit_id)] and native[0][4] == row[5]
                        and core[0][8] == 'false->true'):
                    return None
                if row[6] == 'apostle:removed' and native[0][8] == 'events+absent':
                    effect = "Apostle consumption confirmed."
                else:
                    charges = re.fullmatch(r"charges:([0-9]+)->([0-9]+)", row[6])
                    if (not charges or int(charges[1]) <= 1 or int(charges[2]) != int(charges[1]) - 1
                            or native[0][8] != 'event+' + row[6]):
                        return None
                    effect = f"{row[6]}|Apostle retained; one charge spent."
                return f"INQUISITION_LAUNCHED|unit:{unit_id}|religion:{row[5]}|launched:false->true|{row[7]}|{effect}"
            if row[4] == "condemn" and kind == "condemn_heretic":
                return f"HERETIC_CONDEMNED|unit:{unit_id}|target:{row[5]}|{row[6]}|{row[7]}|Target removal confirmed; rewards not measured."
            if row[4] == "spread" and kind == "spread_religion":
                if not re.fullmatch(r"charges_remaining:[0-9]+", row[6]):
                    return None
                if "pressure:unchanged" in row[7]:
                    native = [line.split('|') for line in lines if line.startswith('SPREAD_INGAME_WITNESS|')]
                    core = [line.split('|') for line in lines if line.startswith(('SPREAD_CORE_CONFIRMED|', 'SPREAD_CORE_UNCHANGED|'))]
                    if not (len(native) == len(core) == 1 and len(native[0]) == 9
                            and ((core[0][0] == 'SPREAD_CORE_CONFIRMED' and len(core[0]) == 11)
                                 or (core[0][0] == 'SPREAD_CORE_UNCHANGED' and len(core[0]) in (12, 13)))
                            and native[0][1:] == core[0][1:9] and native[0][1:3] == [token, str(unit_id)]
                            and core[0][4] == row[5] and core[0][9].isdigit() and core[0][10].isdigit()
                            and row[7] == f"city:{core[0][3]}:{core[0][5]} pressure:unchanged"
                            and not any(line.startswith(('SPREAD_CORE_OBSERVED|', 'UNIT_EFFECT_OBSERVED|')) for line in lines)):
                        return None
                    before, after = int(core[0][9]), int(core[0][10])
                    if core[0][0] == 'SPREAD_CORE_CONFIRMED' and after > before:
                        return (f"RELIGION_SPREAD|unit:{unit_id}|religion:{row[5]}|{row[6]}|{row[7]}"
                                f"|GameCore followers:{before}->{after}; UI pressure unchanged.")
                    consumed = [line.split('|') for line in lines if line.startswith('SPREAD_CONSUMED_WITNESS|')]
                    if (core[0][0] == 'SPREAD_CORE_UNCHANGED' and after == before
                            and len(core[0]) == 12
                            and core[0][11] in ('unit_state:absent', 'unit_state:delayed_death')
                            and row[6] == 'charges_remaining:0' and len(consumed) == 1
                            and len(consumed[0]) == 10 and consumed[0][1:9] == native[0][1:]
                            and consumed[0][9] == 'last_charge_removed'):
                        return (f"RELIGION_SPREAD_EXECUTED|unit:{unit_id}|religion:{row[5]}|{row[6]}|{row[7]}"
                                f"|GameCore followers:{before}->{after}; last charge and unit consumption confirmed; GameCore {core[0][11]}; pressure effect unmeasured.")
                    charge = [line.split('|') for line in lines if line.startswith('SPREAD_CHARGE_WITNESS|')]
                    if (core[0][0] == 'SPREAD_CORE_UNCHANGED' and after == before
                            and len(core[0]) == 13 and core[0][11] == 'unit_state:active'
                            and len(charge) == 1 and len(charge[0]) == 11
                            and charge[0][1:9] == native[0][1:]
                            and charge[0][9].isdigit() and charge[0][10].isdigit()
                            and int(charge[0][9]) == int(charge[0][10]) + 1
                            and int(charge[0][10]) > 0
                            and row[6] == core[0][12] == f'charges_remaining:{charge[0][10]}'):
                        return (f"RELIGION_SPREAD_EXECUTED|unit:{unit_id}|religion:{row[5]}|{row[6]}|{row[7]}"
                                f"|GameCore followers:{before}->{after}; spread charge:{charge[0][9]}->{charge[0][10]}; GameCore {core[0][12]}; pressure effect unmeasured.")
                    return None
                change = re.fullmatch(
                    rf"city:[0-9]+:[0-9]+ pressure:({W_NUM_RE})->({W_NUM_RE})"
                    r"(?: InGame followers:([0-9]+)->([0-9]+))?", row[7])
                if not change:
                    return None
                before, after = (finite_num(v, minimum=0) for v in change.groups()[:2])
                if before is None or after is None or after < before:
                    return None
                effect = "Pressure increase confirmed."
                if after == before:
                    if change[3] is None or int(change[4]) <= int(change[3]):
                        return None
                    effect = "InGame follower increase confirmed. UI pressure unchanged."
                return f"RELIGION_SPREAD|unit:{unit_id}|religion:{row[5]}|{row[6]}|{row[7]}|{effect}"
            if row[4] == "prophet" and kind == "activate_great_person":
                change = re.fullmatch(r"beliefs_earned:([0-9]+)->([0-9]+) prophet:removed", row[6])
                if (not change or int(change[2]) < 2 or int(change[2]) <= int(change[1])
                        or not re.fullmatch(r"at:[0-9]+,[0-9]+", row[7])):
                    return None
                return f"RELIGION_FOUNDING_READY|unit:{unit_id}|individual:{row[5]}|{row[6]}|{row[7]}|Prophet consumption confirmed. Choose religion and beliefs separately."
            if row[4] == "great_person" and kind == "activate_great_person":
                if "comandante_retired:" in row[6]:
                    if (not re.fullmatch(r"charges_remaining:0 comandante_retired:[A-Z_]+ observed:.+", row[6])
                            or not row[5].isdecimal() or not re.fullmatch(r"at:[0-9]+,[0-9]+", row[7])):
                        return None
                    return f"GP_ACTIVATED|unit:{unit_id}|individual:{row[5]}|{row[6]}|{row[7]}|Retirement confirmed. Only observed changes listed."
                if not re.fullmatch(r"[0-9]+", row[5]) or not re.fullmatch(r"charges_remaining:[0-9]+", row[6]):
                    return None
                grants = grant_note(lines, token, unit_id, row[5])
                tech = one_row(lines, "GP_TECH|", 6)
                if (tech and tech[1:4] == [token, str(unit_id), row[5]]
                        and (tech[4] == "present" or tech[4] == "removed" and row[6] == "charges_remaining:0")):
                    grants += f"|{research_note(tech[5])}"
                activated = f"GP_ACTIVATED|unit:{unit_id}|individual:{row[5]}|{row[6]}|{row[7]}"
                if re.fullmatch(r"at:[0-9]+,[0-9]+", row[7]):
                    totals = one_row(lines, "MERCHANT_TOTALS|", 11)
                    if (totals and totals[1:4] == [token, str(unit_id), row[5]]
                            and (totals[4] == "present" or totals[4] == "removed" and row[6] == "charges_remaining:0")
                            and all(v == "unknown" or re.fullmatch(W_NUM_RE, v) and finite_num(v) is not None for v in totals[5:])):
                        return (f"{activated}|merchant:{totals[4]}|route_capacity:{totals[5]}->{totals[8]}"
                                f"|extra_trade_tourism_pct:{totals[6]}->{totals[9]}|gold_balance:{totals[7]}->{totals[10]}"
                                f"|Observed player totals, attribution unverified.{grants}")
                    science = one_row(lines, "SCIENTIST_TECH|", 6)
                    if (science and science[1:4] == [token, str(unit_id), row[5]]
                            and (science[4] == "present" or (science[4] == "removed" and row[6] == "charges_remaining:0"))):
                        return f"{activated}|Activation confirmed|scientist:{science[4]}|{research_note(science[5])}{grants}"
                    summary = "Activation confirmed." if grants else "Activation confirmed; rewards not measured."
                elif re.fullmatch(r"at:[0-9]+,[0-9]+ wonder_effect:unknown", row[7]):
                    summary = "Activation confirmed; rewards not measured."
                elif " ship:" in row[7]:
                    location = re.fullmatch(
                        r"at:[0-9]+,[0-9]+ ship:([0-9]+) (?:formation:standard->(?:fleet|armada)|xp:([0-9]+)->([0-9]+))",
                        row[7],
                    )
                    if (not location or row[6] != "charges_remaining:0" or int(location[1]) == unit_id
                            or location[2] and int(location[3]) <= int(location[2])):
                        return None
                    summary = "Retirement and ship change observed. Reward attribution unverified."
                elif not (summary := formation_receipt(row[7], unit_id) or engineer_observation(row[7])):
                    return None
                return f"{activated}|{summary}{grants}"
            if row[4] == "great_work" and kind == "activate_great_person":
                work = re.fullmatch(r"work:([A-Za-z0-9_]+) index:([0-9]+)", row[6])
                if (not re.fullmatch(r"[0-9]+", row[5]) or not work
                        or not re.fullmatch(r"city:[0-9]+ building:[0-9]+ slot:[0-9]+ unit_state:(present|removed)", row[7])):
                    return None
                preview = writer_preview_note(lines, token, unit_id, row[5], work[1], work[2])
                return f"GREAT_WORK_CREATED|unit:{unit_id}|individual:{row[5]}|{row[6]}|{row[7]}{preview}|Creation confirmed; yields not measured."
    return None
