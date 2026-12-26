"""Builder and Military Engineer construction. Commands target the current site, not a city project."""
import re

from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


BUILDER_FIELD = '''
local function builderFieldTarget(owner,unit,plot,action)
 assert(GameInfo.Units[unit:GetType()].UnitType=="UNIT_BUILDER","NOT_A_BUILDER")
 assert(unit:GetBuildCharges()>0 and unit:GetMovesRemaining()>0,"NO_CHARGES_OR_MOVES")
 if action=="HARVEST_RESOURCE" then
  local index=plot:GetResourceType()
  assert(index>=0 and Players[owner]:GetResources():IsResourceVisible(index)==true,"RESOURCE_NOT_VISIBLE")
  local name=GameInfo.Resources[index].ResourceType
  assert(name:match("^RESOURCE_[A-Z0-9_]+$"),"RESOURCE_UNKNOWN")
  return index,-1,name
 end
 local forest=GameInfo.Features.FEATURE_FOREST.Index
 assert(type(forest)=="number" and forest>=0 and plot:GetFeatureType()==-1,"SITE_NOT_EMPTY")
 return -1,forest,"FEATURE_FOREST"
end
'''


# Read the active rules, including replacement districts, instead of inferring the
# target or amount from a localized tooltip. A completed item may leave the queue.
ENGINEER_SITE = '''
local function engineerSite(owner,x,y,wonder)
 local plot=Map.GetPlot(x,y)
 assert(plot and plot:GetOwner()==owner and plot:GetX()==x and plot:GetY()==y,"SITE_CHANGED")
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city and city:GetOwner()==owner,"CITY_CHANGED")
 if wonder then
  local index=plot:GetWonderType()
  assert(type(index)=="number" and index>=0,"WONDER_SITE_UNKNOWN")
  return city,plot,table.concat({plot:GetIndex(),city:GetID(),index},",")
 end
 local district
 for _,d in city:GetDistricts():Members() do
  if d:GetX()==x and d:GetY()==y then assert(not district);district=d end
 end
 assert(district and district:GetOwner()==owner and district:GetType()==plot:GetDistrictType(),"DISTRICT_CHANGED")
 assert(district:IsPillaged()==false,"DISTRICT_DAMAGED_OR_UNKNOWN")
 return city,district,table.concat({plot:GetIndex(),city:GetID(),district:GetID(),district:GetType()},",")
end
local function engineerProgress(q,building,i)
 if building then return q:GetBuildingProgress(i),q:GetBuildingCost(i) end
 return q:GetDistrictProgress(i),q:GetDistrictCost(i)
end
local function builderTrait(owner,wonder)
 local cfg=PlayerConfigurations[owner]
 if wonder then
  local leader=cfg:GetLeaderTypeName()
  for row in GameInfo.LeaderTraits() do
   if row.LeaderType==leader and row.TraitType=="FIRST_EMPEROR_TRAIT" then return true end
  end
 else
  local civ=cfg:GetCivilizationTypeName()
  for row in GameInfo.CivilizationTraits() do
   if row.CivilizationType==civ and row.TraitType=="TRAIT_CIVILIZATION_LEGEND_FIVE_SUNS" then return true end
  end
 end
 return false
end
local function engineerTarget(u,owner,action)
 local actor=GameInfo.Units[u:GetType()].UnitType
 local wonder=action=="WONDER_PRODUCTION"
 local building=action=="BUILDING_PRODUCTION" or wonder
 if actor=="UNIT_BUILDER" then
  assert(action~="BUILDING_PRODUCTION" and builderTrait(owner,wonder),"BUILDER_TRAIT_UNAVAILABLE")
 else
  assert(actor=="UNIT_MILITARY_ENGINEER" and not wonder,"UNSUPPORTED_ACTOR")
 end
 local command=GameInfo.UnitCommands["UNITCOMMAND_"..action]
 assert(command and type(command.Hash)=="number","COMMAND_UNAVAILABLE")
 assert(UnitManager.CanStartCommand(u,command.Hash,false,true)==true,"CANNOT_ACCELERATE")
 local x,y=u:GetX(),u:GetY()
 local city,d,site=engineerSite(owner,x,y,wonder)
 local q=city:GetBuildQueue()
 local hash=q:GetCurrentProductionTypeHash()
 local item
 if building then item=GameInfo.Buildings[hash] else item=GameInfo.Districts[hash] end
 assert(item and item.Hash==hash and type(item.Index)=="number","NO_MATCHING_PRODUCTION")
 if wonder then
  assert((item.IsWonder==true or item.IsWonder==1) and item.Index==d:GetWonderType()
    and d:IsWonderComplete()==false,"WONDER_SITE_MISMATCH")
 elseif building then
  assert(item.PrereqDistrict==GameInfo.Districts[d:GetType()].DistrictType and d:IsComplete()==true
    and city:GetBuildings():HasBuilding(item.Index)==false,"BUILDING_SITE_MISMATCH")
 else
  assert(item.Index==d:GetType() and d:IsComplete()==false,"DISTRICT_SITE_MISMATCH")
 end
 local field=building and "BuildingType" or "DistrictType"
 -- Builder production derives from traits. Engineer production instead
 -- requires an explicit item link in the active expansion rules.
 if actor=="UNIT_MILITARY_ENGINEER" then
  local rules
  if building then rules=GameInfo.Building_BuildChargeProductions else rules=GameInfo.District_BuildChargeProductions end
  local supported=false
  for link in rules() do
   if link.UnitType==actor and link[field]==item[field]
      and type(link.PercentProductionPerCharge)=="number" and link.PercentProductionPerCharge>0 then supported=true;break end
  end
  assert(supported,"UNSUPPORTED_PRODUCTION")
 end
 local progress,cost=engineerProgress(q,building,item.Index)
 assert(type(progress)=="number" and type(cost)=="number" and progress>=0 and cost>progress and cost<math.huge,"PROGRESS_UNKNOWN")
 return {actor=actor,action=action,wonder=wonder,x=x,y=y,site=site,city=city:GetID(),building=building,item=item.Index,name=item[field],
         hash=hash,command=command.Hash,progress=progress,cost=cost}
end
'''


TILE_PERMISSION = '''
local function buildsAdjacent(improvement)
 local expansion=GameInfo.Improvements_XP2 and GameInfo.Improvements_XP2[improvement.ImprovementType]
 return expansion~=nil and expansion.BuildOnAdjacentPlot==true
end
local function canStart(unit,op,params,adjacent)
 if params==nil then return UnitManager.CanStartOperation(unit,op,nil,false,OperationResultsTypes.NO_TARGETS) end
 if adjacent then return UnitManager.CanStartOperation(unit,op,nil,params) end
 return UnitManager.CanStartOperation(unit,op,nil,params,true)
end
'''


CONSTRUCTION_ADVICE = BUILDER_FIELD + ENGINEER_SITE + TILE_PERMISSION + '''
local function improvementAllowed(unit,info,x,y,adjacent)
 local op=UnitOperationTypes
 local hash=adjacent and GameInfo.UnitOperations.UNITOPERATION_BUILD_IMPROVEMENT_ADJACENT.Hash or op.BUILD_IMPROVEMENT
 return canStart(unit,hash,{[op.PARAM_X]=x,[op.PARAM_Y]=y,[op.PARAM_IMPROVEMENT_TYPE]=info.Hash},adjacent)
end
local function constructionOptions(unit,owner,actor,charges,add)
 local x,y=unit:GetX(),unit:GetY()
 local builder=actor=="UNIT_BUILDER"
 if not builder then pcall(function()
  local op=GameInfo.UnitOperations["UNITOPERATION_BUILD_ROUTE"]
  local params={[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}
  if op and UnitManager.CanStartOperation(unit,op.Hash,nil,params)==true then add("BUILD_ROUTE") end
 end) end
 if charges==nil then return end
 local operations=builder and {"REPAIR_ROUTE","CLEAR_CONTAMINATION","HARVEST_RESOURCE","PLANT_FOREST"}
                          or {"REPAIR_ROUTE","CLEAR_CONTAMINATION"}
 for _,kind in ipairs(operations) do
  pcall(function()
   local op=GameInfo.UnitOperations["UNITOPERATION_"..kind]
   if not op or UnitManager.CanStartOperation(unit,op.Hash,nil,false,OperationResultsTypes.NO_TARGETS)~=true then return end
   local plot=Map.GetPlot(x,y)
   if kind=="REPAIR_ROUTE" then
    if plot:GetRouteType()>=0 and plot:IsRoutePillaged()==true then add(kind) end
   elseif kind=="CLEAR_CONTAMINATION" then
    if charges>0 and Game.GetFalloutManager():GetFalloutTurnsRemaining(plot:GetIndex())>0 then add(kind) end
   else
    local _,_,name=builderFieldTarget(owner,unit,plot,kind)
    add(kind,name)
   end
  end)
 end
 if charges>0 then
  for _,kind in ipairs({"DISTRICT_PRODUCTION",builder and "WONDER_PRODUCTION" or "BUILDING_PRODUCTION"}) do
   local ok,site=pcall(engineerTarget,unit,owner,kind)
   if ok then add(kind,site.name,site.city) end
  end
 end
end
'''


def build_submit(unit_id: int, action: str, token: str) -> str:
    return emit(f'''
local owner=Game.GetLocalPlayer()
local ok,r,u=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local unit=wUnit(owner,{unit_id},"UNIT_ID_CHANGED",true)
 local charges=wInt(unit:GetBuildCharges(),1,"NO_BUILD_CHARGES")
 assert(unit:GetMovesRemaining()>0,"NO_MOVES")
 local target=engineerTarget(unit,owner,{j(action.upper())})
 assert(type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 wCheckEv({{"UnitCommandStarted","UnitChargesChanged","UnitRemovedFromMap"}})
 target.id=unit:GetID();target.charges=charges;target.token={j(token)};target.handlers={{}}
 return wScope(owner,target),unit
end)
if not ok then print("ERR:ENGINEER_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpEngineer)
__civmcpEngineer=r
local function matches(o,id) return wEvent(r,__civmcpEngineer,o,id) end
r.handlers.UnitCommandStarted=function(o,id,h)
 if matches(o,id) then
  if r.started or h~=r.command then r.invalid=true else r.started=true end
 end
end
-- Native counters may count spent charges upwards. Confirm the magnitude
-- against remaining charges or the last-charge removal, as for project contributions.
r.handlers.UnitChargesChanged=function(o,id,after,before)
 if matches(o,id) then
  if r.spent or not scopeIndex(after) or not scopeIndex(before) or math.abs(after-before)~=1 then r.invalid=true
  elseif r.actor=="UNIT_BUILDER" and (before~=r.charges or after~=r.charges-1) then r.invalid=true
  else r.spent=true end
 end
end
r.handlers.UnitRemovedFromMap=function(o,id) if matches(o,id) then r.removed=true end end
if not wArm(r) then wRetire(r);print("ERR:ENGINEER_REFUSED|OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
r.entered=true
r.returned=UnitManager.RequestCommand(u,r.command)~=false
print("OK:ENGINEER_REQUESTED|"..r.id)
''', W_CORE, ENGINEER_SITE)


def build_query(unit_id: int, action: str, token: str) -> str:
    return emit(f'''
local r=__civmcpEngineer
local ok,effect=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.action=={j(action.upper())})
 assert(sameScope(r) and r.entered and r.returned and r.started and r.spent and not r.invalid)
 assert(UI.IsGameCoreBusy()==false)
 local unit=UnitManager.GetUnit(r.owner,r.id%65536)
 if unit then
  assert(not r.removed and unit:GetID()==r.id and unit:GetOwner()==r.owner)
  assert(GameInfo.Units[unit:GetType()].UnitType==r.actor)
  assert(unit:GetX()==r.x and unit:GetY()==r.y and unit:GetBuildCharges()==r.charges-1)
 else
  assert(r.charges==1 and r.removed and Players[r.owner]:GetUnits():FindID(r.id)==nil)
 end
 local city,d,site=engineerSite(r.owner,r.x,r.y,r.wonder)
 assert(site==r.site)
 local complete
 if r.wonder then complete=d:IsWonderComplete()
 elseif r.building then complete=city:GetBuildings():HasBuilding(r.item) else complete=d:IsComplete() end
 if complete==true then return "completed" end
 local q=city:GetBuildQueue()
 assert(complete==false and q:GetCurrentProductionTypeHash()==r.hash)
 local progress,cost=engineerProgress(q,r.building,r.item)
 assert(cost==r.cost and progress>r.progress and progress<=cost)
 return "progress:"..r.progress.."->"..progress
end)
if ok then
 wRetire(r)
 print("ENGINEER_CONFIRMED|"..r.token.."|"..r.id.."|"..r.city.."|"..r.name.."|"..r.charges.."|"..effect)
else print("ENGINEER_OBSERVED|{token}|UNKNOWN") end
''', W_CORE, ENGINEER_SITE)


def confirm(rows: list[str], unit_id: int, action: str, token: str) -> str | None:
    row = one_row(rows, "ENGINEER_CONFIRMED|", 7, forbidden=("ENGINEER_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)]:
        return None
    city, name, charges, effect = row[3:]
    prefix = "DISTRICT" if action == "district_production" else "BUILDING"
    if not re.fullmatch(prefix + r"_[A-Z0-9_]+", name) or not city.isdecimal() or not re.fullmatch(r"[1-9][0-9]{0,9}", charges):
        return None
    if not re.fullmatch(r"completed|progress:[0-9]+(?:\.[0-9]+)?->[0-9]+(?:\.[0-9]+)?", effect):
        return None
    return f"ACCELERATED|unit:{unit_id}|city:{city}|{name}|charges:{charges}->{int(charges)-1}|{effect}"
