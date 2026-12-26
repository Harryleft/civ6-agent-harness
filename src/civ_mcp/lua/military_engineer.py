"""Military Engineer construction. Commands target the current site, not a city project."""
import re

from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


# Read the active rules, including replacement districts, instead of inferring the
# target or amount from a localized tooltip. A completed item may leave the queue.
ENGINEER_SITE = '''
local function engineerSite(owner,x,y)
 local plot=Map.GetPlot(x,y)
 assert(plot and plot:GetOwner()==owner and plot:GetX()==x and plot:GetY()==y,"SITE_CHANGED")
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city and city:GetOwner()==owner,"CITY_CHANGED")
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
local function engineerTarget(u,owner,building)
 local command=GameInfo.UnitCommands[building and "UNITCOMMAND_BUILDING_PRODUCTION" or "UNITCOMMAND_DISTRICT_PRODUCTION"]
 assert(command and type(command.Hash)=="number","COMMAND_UNAVAILABLE")
 assert(UnitManager.CanStartCommand(u,command.Hash,false,true)==true,"CANNOT_ACCELERATE")
 local x,y=u:GetX(),u:GetY()
 local city,d,site=engineerSite(owner,x,y)
 local q=city:GetBuildQueue()
 local hash=q:GetCurrentProductionTypeHash()
 local item
 if building then item=GameInfo.Buildings[hash] else item=GameInfo.Districts[hash] end
 assert(item and item.Hash==hash and type(item.Index)=="number","NO_MATCHING_PRODUCTION")
 if building then
  assert(item.PrereqDistrict==GameInfo.Districts[d:GetType()].DistrictType and d:IsComplete()==true
    and city:GetBuildings():HasBuilding(item.Index)==false,"BUILDING_SITE_MISMATCH")
 else
  assert(item.Index==d:GetType() and d:IsComplete()==false,"DISTRICT_SITE_MISMATCH")
 end
 local field=building and "BuildingType" or "DistrictType"
 local rules
 if building then rules=GameInfo.Building_BuildChargeProductions else rules=GameInfo.District_BuildChargeProductions end
 local supported=false
 for link in rules() do
  if link.UnitType=="UNIT_MILITARY_ENGINEER" and link[field]==item[field]
     and type(link.PercentProductionPerCharge)=="number" and link.PercentProductionPerCharge>0 then supported=true;break end
 end
 assert(supported,"UNSUPPORTED_PRODUCTION")
 local progress,cost=engineerProgress(q,building,item.Index)
 assert(type(progress)=="number" and type(cost)=="number" and progress>=0 and cost>progress and cost<math.huge,"PROGRESS_UNKNOWN")
 return {x=x,y=y,site=site,city=city:GetID(),building=building,item=item.Index,name=item[field],
         hash=hash,command=command.Hash,progress=progress,cost=cost}
end
'''


def build_submit(unit_id: int, action: str, token: str) -> str:
    return emit(f'''
local owner=Game.GetLocalPlayer()
local ok,r,u=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local unit=wUnit(owner,{unit_id},"UNIT_ID_CHANGED",true)
 assert(GameInfo.Units[unit:GetType()].UnitType=="UNIT_MILITARY_ENGINEER","NOT_MILITARY_ENGINEER")
 local charges=wInt(unit:GetBuildCharges(),1,"NO_BUILD_CHARGES")
 assert(unit:GetMovesRemaining()>0,"NO_MOVES")
 local target=engineerTarget(unit,owner,{str(action == 'building_production').lower()})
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
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.building=={str(action == 'building_production').lower()})
 assert(sameScope(r) and r.entered and r.returned and r.started and r.spent and not r.invalid)
 assert(UI.IsGameCoreBusy()==false)
 local unit=UnitManager.GetUnit(r.owner,r.id%65536)
 if unit then
  assert(not r.removed and unit:GetID()==r.id and unit:GetOwner()==r.owner)
  assert(GameInfo.Units[unit:GetType()].UnitType=="UNIT_MILITARY_ENGINEER")
  assert(unit:GetX()==r.x and unit:GetY()==r.y and unit:GetBuildCharges()==r.charges-1)
 else
  assert(r.charges==1 and r.removed and Players[r.owner]:GetUnits():FindID(r.id)==nil)
 end
 local city,d,site=engineerSite(r.owner,r.x,r.y)
 assert(site==r.site)
 local complete
 if r.building then complete=city:GetBuildings():HasBuilding(r.item) else complete=d:IsComplete() end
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
    prefix = "BUILDING" if action == "building_production" else "DISTRICT"
    if not re.fullmatch(prefix + r"_[A-Z0-9_]+", name) or not city.isdecimal() or not re.fullmatch(r"[1-9][0-9]{0,9}", charges):
        return None
    if not re.fullmatch(r"completed|progress:[0-9]+(?:\.[0-9]+)?->[0-9]+(?:\.[0-9]+)?", effect):
        return None
    return f"ACCELERATED|unit:{unit_id}|city:{city}|{name}|charges:{charges}->{int(charges)-1}|{effect}"
