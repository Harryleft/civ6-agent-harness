from __future__ import annotations

from collections import Counter
import json
import math
import re
from urllib.parse import unquote

from civ_mcp.lua._helpers import (LUA_GAME_TERMINAL, _ITEM_PARAM_MAP, _ITEM_TABLE_MAP, _LUA_KNOWN_RESOURCE, SENTINEL,
                                  _bail, _bail_lua, _lua_get_city)
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, loads
from civ_mcp.lua._query_lib import (LUA_CITY_CENTER, LUA_COMBAT_TARGET, LUA_CLEAN_BAR, LUA_FINITE_NN, LUA_INT,
                                    LUA_READ_SAFE, end_lua)
from civ_mcp.lua._witness import W_CORE
from civ_mcp.lua.janissary import LUA_JANISSARY_POPULATION, parse_janissary_population
from civ_mcp.lua.models import CityInfo, CityPower, ProductionOption, PurchaseQuote
from civ_mcp.lua.purchase_facts import LUA_PURCHASE_FACTS, LUA_TRADER_CAPACITY
from civ_mcp.lua.resource_facts import LUA_CITY_TERRITORY, LUA_RESOURCE_FACTS, LUA_VISIBLE_HOSTILE, LUA_UNIT_MATERIALS, parse_resource_cost
from civ_mcp.observation import Observation

_LUA_CITY_MAJORITY = r'''
local majorityNames,majorityGameRead,majorityGame={},false,nil
local function majorityName(id)
 if id==nil or id<0 then return nil end; if majorityNames[id]~=nil then return majorityNames[id] or nil end
 local v=nil; pcall(function()
  if not majorityGameRead then majorityGameRead=true; majorityGame=Game.GetReligion() end
  local n=majorityGame:GetName(id); if type(n)=="string" and #n>0 then v=n end
 end); majorityNames[id]=v or false; return v
end
'''


def build_cities_query() -> str:
    return end_lua(LUA_JSON + _LUA_KNOWN_RESOURCE + LUA_VISIBLE_HOSTILE + LUA_RESOURCE_FACTS + LUA_CITY_TERRITORY + LUA_CITY_CENTER + LUA_CLEAN_BAR + LUA_INT + LUA_READ_SAFE + _LUA_CITY_MAJORITY + LUA_TRADER_CAPACITY + r"""
local rows,emit=rowSink(); local me=Game.GetLocalPlayer(); local hashName={}
for _,tbl in ipairs({{GameInfo.Units,"UnitType"},{GameInfo.Buildings,"BuildingType"},{GameInfo.Districts,"DistrictType"},{GameInfo.Projects,"ProjectType"}}) do
 for row in tbl[1]() do hashName[row.Hash]=row[tbl[2]] end
end
local cityCoords,cityCount={},0
for _,c in Players[me]:GetCities():Members() do
 cityCount=cityCount+1; local nm=_cleanBar(Locale.Lookup(c:GetName())); local bq=c:GetBuildQueue()
 local producing,turnsLeft,queueSize="nothing",0,bq:GetSize()
 if queueSize>0 then local h=bq:GetCurrentProductionTypeHash(); producing=(h==0 and "QUEUE_CURRENT_ITEM_UNKNOWN" or (hashName[h] or "UNKNOWN")); turnsLeft=bq:GetTurnsLeft() end
 -- A same-city purchase can leave the queued trader and its old ETA
 -- visible until the next turn, even when all unit slots are occupied.
 if producing=="UNIT_TRADER" and traderCapacity(me).full~=false then turnsLeft=-1 end
 local g=c:GetGrowth(); local amTotal=g:GetAmenities(); local defStr,garHP,garMax,wallHP,wallMax=0,0,0,0,0
 pcall(function() local d=_cityCenter(c); if d then
  defStr=d:GetDefenseStrength() or 0; garMax=d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON) or 0; garHP=garMax-(d:GetDamage(DefenseTypes.DISTRICT_GARRISON) or 0)
  wallMax=d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0; wallHP=wallMax-(d:GetDamage(DefenseTypes.DISTRICT_OUTER) or 0)
 end end)
 local cityTargets,cityTargetsKnown={},(wallMax==0)
 if wallMax>0 then
  local ok=pcall(function()
   local res=CityManager.GetCommandTargets(c,CityCommandTypes.RANGE_ATTACK,{}); assert(type(res)=="table")
   local plots,mods=res[CityCommandResults.PLOTS],res[CityCommandResults.MODIFIERS]; assert(type(plots)=="table" and type(mods)=="table" and #plots==#mods)
   for idx,pIdx in ipairs(plots) do if mods[idx]==CityCommandResults.MODIFIER_IS_TARGET then
    local plot=Map.GetPlotByIndex(pIdx); assert(plot and PlayersVisibility[me]:IsVisible(pIdx)~=nil)
    if PlayersVisibility[me]:IsVisible(pIdx) then
     local tx,ty=plot:GetX(),plot:GetY()
     local allowed=CityManager.CanStartCommand(c,CityCommandTypes.RANGE_ATTACK,{[CityCommandTypes.PARAM_X]=tx,[CityCommandTypes.PARAM_Y]=ty}); assert(type(allowed)=="boolean")
     if allowed then local occupants={}; local units=Map.GetUnitsAt(tx,ty); if units then for other in units:Units() do
      local atWar=Players[me]:GetDiplomacy():IsAtWarWith(other:GetOwner()); assert(type(atWar)=="boolean")
      local vis=PlayersVisibility[me]:IsUnitVisible(other); assert(type(vis)=="boolean","UNIT_VISIBILITY_UNKNOWN")
      if other:GetOwner()~=me and atWar and vis then
       local info=GameInfo.Units[other:GetType()]
       occupants[#occupants+1]=(info and info.UnitType or "UNKNOWN").."@"..tx..","..ty.."("..(other:GetMaxDamage()-other:GetDamage()).."hp)"
      end
     end end
     if #occupants>0 then cityTargets[#cityTargets+1]=table.concat(occupants,", ") end
     end
    end
   end end
  end); cityTargetsKnown=ok; if not ok then cityTargets={} end
 end
 local pillDistricts,distLocs,pillBuildings,allBuildings={},{},{},{}
 local completed,damagedSites,completeKnown,damageKnown={},{},true,true
 for _,d in c:GetDistricts():Members() do
  local dInfo=GameInfo.Districts[d:GetType()]
  if dInfo then
   local location=observed(function()
    local dx,dy=d:GetX(),d:GetY()
    if integer(dx) and integer(dy) and dx>=0 and dy>=0 then return dInfo.DistrictType.."@"..dx..","..dy end
   end)
   if not location then completeKnown=false; damageKnown=false
   elseif dInfo.DistrictType~="DISTRICT_CITY_CENTER" then distLocs[#distLocs+1]=location end
   local complete=observed(function() return d:IsComplete() end)
   local pillaged=observed(function() return d:IsPillaged() end)
   if complete==true then completed[#completed+1]=location
   elseif complete~=false then completeKnown=false end
   if pillaged==true then
    pillDistricts[#pillDistricts+1]=dInfo.DistrictType
    damagedSites[#damagedSites+1]=location
   elseif pillaged~=false then damageKnown=false end
  else completeKnown=false;damageKnown=false end
 end
 local pBuildings=observed(function() return c:GetBuildings() end)
 local inventoryKnown,buildingDamageKnown,built=pBuildings~=nil,true,{}
 for bldg in GameInfo.Buildings() do
  local present=observed(function() return pBuildings:HasBuilding(bldg.Index) end)
  if present==true then
   built[bldg.BuildingType]=true
   allBuildings[#allBuildings+1]=(bldg.BuildingType:gsub("^BUILDING_",""))
   local damaged=observed(function() return pBuildings:IsPillaged(bldg.Index) end)
   if damaged==true then pillBuildings[#pillBuildings+1]=bldg.BuildingType
   elseif damaged~=false then buildingDamageKnown=false end
  elseif present~=false then inventoryKnown=false end
 end
 local unimproved,archaeology,resourceVisibilityKnown,pillImprov,occupied={},{},true,{},{}
 local cx2,cy2=c:GetX(),c:GetY()
 local territory,territoryKnown=cityTerritory(c)
 resourceVisibilityKnown=territoryKnown
 for _,plot in ipairs(territory) do
   local px,py=plot:GetX(),plot:GetY()
   local okD,district=pcall(function() return plot:GetDistrictType() end)
   if (px~=cx2 or py~=cy2) and okD and district==-1 then
    local res=knownResourceIndex(me,plot); if res==nil then resourceVisibilityKnown=false end
    local imp=plot:GetImprovementType()
    if res and res>=0 and imp<0 then local rInfo=GameInfo.Resources[res]; if rInfo then
     local hint=rInfo.ResourceType:gsub("RESOURCE_","").."@"..px..","..py
     if resourceWorkUnit(rInfo)=="UNIT_ARCHAEOLOGIST" then archaeology[#archaeology+1]=hint else unimproved[#unimproved+1]=hint end
    end end
    if imp>=0 and observed(function() return plot:IsImprovementPillaged() end) then
     local iInfo=GameInfo.Improvements[imp]; if iInfo then
      local hint=iInfo.ImprovementType:gsub("IMPROVEMENT_","").."@"..px..","..py
      pillImprov[#pillImprov+1]=hint
      if visibleHostile(me,px,py) then occupied[#occupied+1]=hint end
     end
    end
   end
 end
 cityCoords[#cityCoords+1]={name=nm,x=cx2,y=cy2}
 local cult=observed(function() return c:GetCulturalIdentity() end)
 local loy=observed(function() return cult:GetLoyalty() end)
 local loyMax=observed(function() return cult:GetMaxLoyalty() end)
 local loyPT=observed(function() return cult:GetLoyaltyPerTurn() end)
 local loyFlip=observed(function() return cult:GetTurnsToConversion() end)
 local garrisonUnit,garUnitsAt="",Map.GetUnitsAt(cx2,cy2)
 -- The report has one slot. Keep the land garrison when a ship shares the city.
 if garUnitsAt then for gu in garUnitsAt:Units() do if gu:GetOwner()==me then
  local guInfo=GameInfo.Units[gu:GetType()]
  if guInfo and guInfo.FormationClass=="FORMATION_CLASS_LAND_COMBAT" then garrisonUnit=guInfo.UnitType; break end
  if guInfo and guInfo.FormationClass=="FORMATION_CLASS_NAVAL" then garrisonUnit=guInfo.UnitType end
 end end end
 emit("CITY",c:GetID(),nm,cx2,cy2,c:GetPopulation(),c:GetYield(0),c:GetYield(1),c:GetYield(2),
  c:GetYield(3),c:GetYield(4),c:GetYield(5),g:GetHousing(),amTotal,g:GetTurnsUntilGrowth(),
  producing,turnsLeft,defStr,garHP,garMax,wallHP,wallMax,A(cityTargets),A(pillDistricts),A(distLocs),
  loy,loyMax,loyPT,loyFlip,g:GetFoodSurplus(),g:GetFood(),g:GetGrowthThreshold(),A(pillBuildings),garrisonUnit,observed(function() return g:GetTurnsUntilStarvation() end),
  observed(function() return g:GetOverallGrowthModifier() end))
 if queueSize>1 then emit("CITYQUEUE",c:GetID(),queueSize) end
 emit("CITYATTACKS",c:GetID(),cityTargetsKnown); emit("CITYRESOURCES",c:GetID(),resourceVisibilityKnown)
 -- Project supply may change a turn after a queue edit. Read it independently.
 pcall(function()
  local power=c:GetPower()
  emit("CITYPOWER",c:GetID(),power:GetFreePower(),power:GetTemporaryPower(),power:GetRequiredPower(),
   power:IsFullyPowered(),power:IsFullyPoweredByActiveProject())
 end)
 if #archaeology>0 then emit("CITYSITES",c:GetID(),A(archaeology)) end
 if #unimproved>0 or #pillImprov>0 then emit("CITYTILES",c:GetID(),A(unimproved),A(pillImprov),A(occupied)) end
 if inventoryKnown then emit("CITYBLDG",c:GetID(),A(allBuildings),buildingDamageKnown) end
 if inventoryKnown and producing:sub(1,8)=="PROJECT_" then pcall(function()
  local project=GameInfo.Projects_XP2 and GameInfo.Projects_XP2[producing]
  if not project or not project.CreateBuilding then return end
  local source=nil
  for row in GameInfo.Project_BuildingCosts() do if row.ProjectType==producing then
   if built[row.ConsumedBuildingType] then
    if source then return end
    source=row.ConsumedBuildingType
   end
  end end
  if source then emit("CITYCONVERSION",c:GetID(),producing,source,project.CreateBuilding) end
 end) end
 pcall(function()
  local civ,seed,cityId,cityOwner=PlayerConfigurations[me]:GetCivilizationTypeName(),GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),c:GetID(),c:GetOwner()
  emit("CITYFACTS",cityId,cityOwner,civ,seed,completeKnown and A(completed) or nil,damageKnown and A(damagedSites) or nil)
  local majority=nil; if cityOwner==me then local v=observed(function() return c:GetReligion():GetMajorityReligion() end); if integer(v) and v>=-1 then majority=v end end
  emit("CITYRELIGION",cityId,cityOwner,me,civ,seed,majority,majorityName(majority))
 end)
end
for i=1,#cityCoords do for j=i+1,#cityCoords do
 emit("DIST",cityCoords[i].name,cityCoords[j].name,Map.GetPlotDistance(cityCoords[i].x,cityCoords[i].y,cityCoords[j].x,cityCoords[j].y))
end end
emit("CITY_COUNT",cityCount); print("CITY_JSON|"..encode({schema_version=2,row_count=#rows,rows=rows}))""")


def build_city_attack(city_id: int, target_x: int, target_y: int, *, witness_token: str | None = None) -> str:
    witness = ""
    if witness_token is not None:
        witness = f'''
local prior=__civmcpCityAttack
if prior and not prior.closed then {_bail("ERR:OUTCOME_UNKNOWN|Prior native city attack witness is unresolved; no shot submitted.")} end
if prior and prior.handler then pcall(function() Events.CityCommandStarted.Remove(prior.handler) end) end
local q={{token="{witness_token}",owner=me,cityId=pCity:GetID(),districtOwner=cityCenter:GetOwner(),districtId=cityCenter:GetID(),
 civ=PlayerConfigurations[me]:GetCivilizationTypeName(),seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),turn=Game.GetCurrentGameTurn(),
 command=CityCommandTypes.RANGE_ATTACK,targetX={target_x},targetY={target_y},targetOwner=enemy:GetOwner(),targetId=enemy:GetID(),preHP=eHP,started=false,closed=false}}
__civmcpCityAttack=q
q.handler = function(cityOwnerID, cityID, districtOwnerID, districtID, commandType, iData1)
 pcall(function()
  if __civmcpCityAttack ~= q or q.entered ~= true or q.closed or q.started then return end
  if cityOwnerID ~= q.owner or cityID ~= q.cityId or districtOwnerID ~= q.districtOwner
   or districtID ~= q.districtId or commandType ~= q.command then return end
  if Game.GetLocalPlayer() ~= q.owner or Game.GetCurrentGameTurn() ~= q.turn then return end
  if PlayerConfigurations[q.owner]:GetCivilizationTypeName() ~= q.civ
   or GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") ~= q.seed then return end
  q.started = true
  q.rawCommand, q.rawData = tostring(commandType), tostring(iData1)
  pcall(function() Events.CityCommandStarted.Remove(q.handler) end)
 end)
end
local armed = pcall(function() Events.CityCommandStarted.Add(q.handler) end)
if not armed then
 q.closed=true; pcall(function() Events.CityCommandStarted.Remove(q.handler) end)
 {_bail("ERR:CITY_ATTACK_WITNESS_UNAVAILABLE|Native command witness unavailable; no shot submitted.")}
end'''
    return end_lua(f"""{_lua_get_city(city_id)}
{LUA_CITY_CENTER}
local dist=Map.GetPlotDistance(pCity:GetX(),pCity:GetY(),{target_x},{target_y})
{LUA_COMBAT_TARGET}
local enemy=visibleCombatTarget(me,{target_x},{target_y})
if not enemy then {_bail("ERR:NO_ENEMY|No identifiable hostile unit at target tile")} end
local eInfo=GameInfo.Units[enemy:GetType()]; local eName,eHP=(eInfo and eInfo.UnitType or "UNKNOWN"),enemy:GetMaxDamage()-enemy:GetDamage()
local params={{[CityCommandTypes.PARAM_X]={target_x},[CityCommandTypes.PARAM_Y]={target_y}}}
local cityCenter=_cityCenter(pCity); local wHP=cityCenter and cityCenter:GetMaxDamage(DefenseTypes.DISTRICT_OUTER)
if not wHP or wHP<=0 then {_bail("ERR:NO_WALLS|City has no walls — build Ancient Walls first")} end
if dist>2 then {_bail_lua('"ERR:OUT_OF_RANGE|Target is "..dist.." tiles away (city attack range is 2)"')} end
local vt=CityManager.GetCommandTargets(pCity,CityCommandTypes.RANGE_ATTACK,{{}}); local plots,mods=vt and vt[CityCommandResults.PLOTS],vt and vt[CityCommandResults.MODIFIERS]
if type(plots)~="table" or type(mods)~="table" or #plots~=#mods then {_bail("ERR:TARGETS_UNKNOWN|Native city ranged targets unavailable; no shot submitted")} end
local targetPlotIdx,inTargets={target_y}*Map.GetGridSize()+{target_x},false
for i,idx in ipairs(plots) do if idx==targetPlotIdx and mods[i]==CityCommandResults.MODIFIER_IS_TARGET then inTargets=true end end
if not inTargets then {_bail("ERR:TARGET_NOT_AVAILABLE|Native ranged targets do not allow this tile; cause not reported")} end
if not CityManager.CanStartCommand(pCity,CityCommandTypes.RANGE_ATTACK,params) then {_bail("ERR:CANNOT_ATTACK|City cannot attack this target (unknown reason)")} end
{witness}
{"q.entered=true; q.returned=" if witness_token is not None else ""}CityManager.RequestCommand(pCity,CityCommandTypes.RANGE_ATTACK,params){" ~= false" if witness_token is not None else ""}
{('if not q.returned then ' + _bail("ERR:OUTCOME_UNKNOWN|Native city attack returned false after entry.") + ' end') if witness_token else ""}
print("OK:CITY_RANGE_ATTACK|"..Locale.Lookup(pCity:GetName()).." -> "..eName.."@{target_x},{target_y}|pre_hp:"..eHP.."/"..enemy:GetMaxDamage().."|target_owner:"..enemy:GetOwner().."|target_id:"..enemy:GetID())""")


def build_city_attack_followup(city_id: int, target_x: int, target_y: int, witness_token: str) -> str:
    from civ_mcp.lua.units import build_attack_followup_query
    return f'''{LUA_CITY_CENTER}
pcall(function()
 local q,me=__civmcpCityAttack,Game.GetLocalPlayer()
 if not q or q.token~="{witness_token}" or q.owner~=me or q.turn~=Game.GetCurrentGameTurn()
  or q.civ~=PlayerConfigurations[me]:GetCivilizationTypeName() or q.seed~=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
  or q.command~=CityCommandTypes.RANGE_ATTACK or q.targetX ~= {target_x} or q.targetY ~= {target_y} then return end
 local city=CityManager.GetCity(me,{city_id}%65536); if not city or city:GetID()~=q.cityId or city:GetOwner()~=q.owner then return end
 local center = _cityCenter(city)
 if not center or center:GetID() ~= q.districtId or center:GetOwner() ~= q.districtOwner
  or center:GetCity():GetID() ~= q.cityId then return end
 print("CITY_ATTACK_SOURCE|"..me.."|"..city:GetID().."|"..center:GetOwner().."|"..center:GetID())
 print("CITY_ATTACK_WITNESS|"..q.token.."|"..q.owner.."|"..q.cityId.."|"..q.districtOwner.."|"..q.districtId.."|"..q.civ.."|"..string.format("%.0f",q.seed)
  .."|"..string.format("%.0f",q.turn).."|"..q.targetX.."|"..q.targetY.."|"..q.targetOwner.."|"..q.targetId.."|started:"..tostring(q.started)
  .."|command_matches:"..tostring(q.command==CityCommandTypes.RANGE_ATTACK).."|rawCommand:"..tostring(q.rawCommand).."|rawData:"..tostring(q.rawData))
 if UI.IsGameCoreBusy()~=false then return end
 local changedHP=false
 if not q.started then
  local plot,vis=Map.GetPlot(q.targetX,q.targetY),PlayersVisibility[me]
  if plot and vis and vis:IsVisible(plot:GetIndex()) then
   local t=Players[q.targetOwner] and Players[q.targetOwner]:GetUnits():FindID(q.targetId)
   changedHP=t and vis:IsUnitVisible(t)==true and t:GetID()==q.targetId and t:GetX()==q.targetX and t:GetY()==q.targetY and t:GetMaxDamage()-t:GetDamage()~=q.preHP
  end
 end
 if q.started or changedHP then
  q.closed = true
  pcall(function() Events.CityCommandStarted.Remove(q.handler) end)
 end
end)
''' + build_attack_followup_query(target_x, target_y)


LUA_BUILD_PERMISSION = r'''
local function buildPermission(city,key,hash,x,y)
 local op=CityOperationTypes
 local params={}
 local function add(k,v)
  assert(k~=nil and v~=nil and params[k]==nil)
  params[k]=v
 end
 add(key,hash)
 add(op.PARAM_INSERT_MODE,op.VALUE_EXCLUSIVE)
 if x~=nil or y~=nil then add(op.PARAM_X,x);add(op.PARAM_Y,y) end
 return CityManager.CanStartOperation(city,op.BUILD,params,true)
end
'''


LUA_PRODUCTION_ELIGIBILITY = LUA_BUILD_PERMISSION + r'''
local function productionReasons(details,escape)
 local blocked={}
 if escape and type(details)=="table" and CityOperationResults then
  local reasons=details[CityOperationResults.FAILURE_REASONS]
  if type(reasons)=="table" then for _,reason in ipairs(reasons) do
   if type(reason)=="string" and reason~="" then
    local localized,text=pcall(Locale.Lookup,reason)
    blocked[#blocked+1]=escape(localized and text or reason)
   end
  end end
 end
 return blocked
end
local function productionEligibility(pCity,bq,kind,item,filtered,escape)
 local repair=false
 if kind=="BUILDING" then
  local built=pCity:GetBuildings():HasBuilding(item.Index)
  if type(built)~="boolean" then return "UNKNOWN" end
  if built then
   repair=pCity:GetBuildings():IsPillaged(item.Index)
   if type(repair)~="boolean" then return "UNKNOWN" end
   if not filtered and not repair then return "SKIP" end
  end
 end
 local prodOK,prodVisible=pcall(function() return bq:CanProduce(item.Hash,true) end)
 if not filtered and (not prodOK or type(prodVisible)~="boolean") then return "UNKNOWN" end
 local canProduce,blocked=nil,{}
 if prodOK and type(prodVisible)=="boolean" then canProduce=false
  if (prodVisible or repair) and item.MustPurchase~=1 and item.MustPurchase~=true then
   local key=kind=="UNIT" and CityOperationTypes.PARAM_UNIT_TYPE or CityOperationTypes.PARAM_BUILDING_TYPE
   local ok,val,details=pcall(buildPermission,pCity,key,item.Hash)
   if ok and type(val)=="boolean" then canProduce=val else canProduce=nil end
   if canProduce==false then blocked=productionReasons(details,escape) end
  end
 end
 local capacity
 if item.UnitType=="UNIT_TRADER" then
  capacity=traderCapacity(pCity:GetOwner())
  if capacity.full then canProduce=false
  elseif capacity.full==nil and canProduce==true then canProduce=nil end
 end
 return "OK",canProduce,repair,prodVisible,blocked,capacity
end
'''


def build_city_production_query(city_id: int, item_type: str | None = None, item_name: str | None = None) -> str:
    return end_lua(f"""{_lua_get_city(city_id)}
{LUA_JSON}{LUA_PURCHASE_FACTS}{LUA_PRODUCTION_ELIGIBILITY}{LUA_FINITE_NN}{LUA_INT}
if pCity:GetOwner()~=me then print("ERR:CITY_NOT_OWNED"); print("{SENTINEL}"); return end
local bq,filterKind,filterName,productionReadUnknown=pCity:GetBuildQueue(),{json.dumps(item_type) if item_type else 'nil'},{json.dumps(item_name) if item_name else 'nil'},false
{LUA_UNIT_MATERIALS}{LUA_JANISSARY_POPULATION}
local function productionNumber(fn,isInt) local ok,v=pcall(fn); if ok and finiteNonnegative(v) and (not isInt or integer(v)) then return v end end
local function productionWire(v) return v==nil and 'nil' or string.format('%.17g',v) end
local pPfx,pNam={{UNIT='Unit',BUILDING='Building',DISTRICT='District',PROJECT='Project'}},{{UNIT='UnitType',BUILDING='BuildingType',DISTRICT='DistrictType',PROJECT='ProjectType'}}
local optionCount=0
-- A visible district and even a one-turn quote do not prove that a
-- particular site can be resumed. Probe the same BUILD as the advisor.
local function resumeSite(item)
 local site
 for _,d in pCity:GetDistricts():Members() do
  if d:GetType()==item.Index and d:IsComplete()==false then
   if site then return end
   site=d
  end
 end
 if not site then return end
 local x,y,op=site:GetX(),site:GetY(),CityOperationTypes
 if not integer(x) or not integer(y) or x<0 or y<0 then return end
 local function paused()
  local head=bq:GetCurrentProductionTypeHash()
  return integer(head) and head~=item.Hash and site:GetType()==item.Index
   and site:GetOwner()==me and site:IsComplete()==false and site:IsPillaged()==false
   and site:GetX()==x and site:GetY()==y
 end
 if paused() and buildPermission(pCity,op.PARAM_DISTRICT_TYPE,item.Hash,x,y)==true and paused() then
  return "|RESUME@"..x..","..y
 end
end
local function projectFacts(item)
 local facts=""
 if integer(item.MaxPlayerInstances) and item.MaxPlayerInstances>0 then
  facts="|LIMIT="..item.MaxPlayerInstances
 end
 if GameInfo.Project_ResourceCosts then
  for row in GameInfo.Project_ResourceCosts() do
   if row.ProjectType==item.ProjectType and integer(row.StartProductionCost) and row.StartProductionCost>0 then
    local stock=productionNumber(function() return Players[me]:GetResources():GetResourceAmount(GameInfo.Resources[row.ResourceType].Index) end,true)
    return facts.."|MATERIALS="..row.ResourceType..":"..row.StartProductionCost..":"..(stock or "?")..","
   end
  end
 end
 return facts
end
local function productionRules(kind,item)
 if not filterName and kind~="PROJECT" then return "" end
 local rules={{}}
 local function add(field,id)
  if not id or id=="" then return end
  rules[field]=rules[field] or A()
  table.insert(rules[field],id)
 end
 if filterName then
  add("prerequisites",item.PrereqTech);add("prerequisites",item.PrereqCivic);add("prerequisites",item.PrereqDistrict)
  local function localized(key)
   if not key or key=="" then return end
   local ok,text=pcall(Locale.Lookup,key)
   if ok and type(text)=="string" and text~=key and text~="" then return text end
  end
  rules.name=localized(item.Name)
  rules.description=localized(item.Description)
  if kind=="BUILDING" and GameInfo.BuildingPrereqs then
   for row in GameInfo.BuildingPrereqs() do
    if row.Building==item.BuildingType then add("any_building",row.PrereqBuilding) end
   end
   if GameInfo.MutuallyExclusiveBuildings then
    for row in GameInfo.MutuallyExclusiveBuildings() do
     if row.Building==item.BuildingType then add("excludes",row.MutuallyExclusiveBuilding) end
    end
   end
  elseif kind=="DISTRICT" and GameInfo.MutuallyExclusiveDistricts then
   for row in GameInfo.MutuallyExclusiveDistricts() do
    if row.District==item.DistrictType then add("excludes",row.MutuallyExclusiveDistrict) end
   end
  elseif kind=="PROJECT" then
   add("prerequisites",item.RequiredBuilding)
   local xp=GameInfo.Projects_XP2 and GameInfo.Projects_XP2[item.ProjectType]
   if xp then add("prerequisites",xp.RequiredBuilding) end
   if GameInfo.ProjectPrereqs then
    for row in GameInfo.ProjectPrereqs() do if row.ProjectType==item.ProjectType then add("prerequisites",row.PrereqProjectType) end end
   end
  end
 end
 if kind=="PROJECT" then
  if GameInfo.Project_BuildingCosts then
   for row in GameInfo.Project_BuildingCosts() do
    if row.ProjectType==item.ProjectType then add("consumes_building",row.ConsumedBuildingType) end
   end
  end
  if GameInfo.Project_YieldConversions then
   for row in GameInfo.Project_YieldConversions() do if row.ProjectType==item.ProjectType then
    rules.production_to_yield_percent=rules.production_to_yield_percent or {{}}
    rules.production_to_yield_percent[row.YieldType]=row.PercentOfProductionRate
   end end
  end
 end
 return next(rules) and "|RULES="..purchaseEscape(encode(rules)) or ""
end
local function printProduction(kind,item,canProduce,goldCost,repair,x,y)
 optionCount=optionCount+1
 local pfx,name=pPfx[kind],item[pNam[kind]]
 local cost=productionNumber(function() return bq['Get'..pfx..'Cost'](bq,item.Index) end)
 local progress=productionNumber(function() return bq['Get'..pfx..'Progress'](bq,item.Index) end)
 local turns=canProduce==true and productionNumber(function() return bq:GetTurnsLeft(name) end,true) or nil
 local base=productionNumber(function() return item.Cost end); local suffix=repair and ('|REPAIR'..(x~=nil and ('|'..x..','..y) or '')) or ''
 print(kind..'|'..name..'|'..productionWire(cost)..'|'..productionWire(turns)..'|'..productionWire(goldCost)..suffix)
 local placement=''
 if kind=='UNIT' then
  local model=item.CostProgressionModel
  if model=='COST_PROGRESSION_PREVIOUS_COPIES' or model=='NO_COST_PROGRESSION' or model=='COST_PROGRESSION_GAME_PROGRESS' then
   placement='|'..model
  end
  placement=placement..janissaryPopulation(item)..unitMaterials(item)
 elseif kind=='PROJECT' then
  placement=projectFacts(item)
 elseif kind=='DISTRICT' and not repair and canProduce==true then
  local ok,site=pcall(resumeSite,item)
  if ok and site then placement=site end
 elseif kind=='BUILDING' then
  if item.IsWonder==false or item.IsWonder==0 then placement='|ordinary'
  elseif item.IsWonder==true or item.IsWonder==1 then
   local ok,placed=pcall(function() return bq:HasBeenPlaced(item.Hash) end)
   if ok and type(placed)=='boolean' then placement=placed and '|placed' or '|unplaced' end
  end
 end
 print('PRODUCTION_FACTS|'..kind..'|'..name..'|'..productionWire(base)..'|'..productionWire(progress)..placement..productionRules(kind,item))
end
local function candidate(kind,item)
 local name=kind=="UNIT" and item.UnitType or item.BuildingType
 if filterName and (filterKind~=kind or filterName~=name) then return end
 local state,canProduce,repair,prodVisible,blocked,capacity=productionEligibility(pCity,bq,kind,item,filterName,purchaseEscape)
 if state=="UNKNOWN" or (not filterName and repair and canProduce==nil) then productionReadUnknown=true; return end
 if state=="SKIP" then return end
 local gold,faith=purchaseFacts(pCity,kind,item,"YIELD_GOLD",true,capacity),purchaseFacts(pCity,kind,item,"YIELD_FAITH",true,capacity)
 if not filterName and not repair and prodVisible~=true and gold.visible~=true and faith.visible~=true and gold.can_purchase~=true and faith.can_purchase~=true then return end
 printProduction(kind,item,canProduce,gold.cost or -1,repair); print("PRODUCIBLE|"..kind.."|"..name.."|"..tostring(canProduce)..(#blocked>0 and "|"..table.concat(blocked,";") or ""))
 printPurchase(kind,name,gold); printPurchase(kind,name,faith)
end
local target
if filterName then
 target=({{UNIT=GameInfo.Units,BUILDING=GameInfo.Buildings,DISTRICT=GameInfo.Districts,PROJECT=GameInfo.Projects}})[filterKind][filterName]
 if not target or target[pNam[filterKind]]~=filterName then print("ERR:ITEM_UNAVAILABLE"); print("{SENTINEL}"); return end
 if filterKind=="UNIT" or filterKind=="BUILDING" then candidate(filterKind,target) end
else for u in GameInfo.Units() do candidate("UNIT",u) end; for b in GameInfo.Buildings() do candidate("BUILDING",b) end end
if productionReadUnknown then print("ERR:PRODUCTION_OPTIONS_INCOMPLETE"); print("{SENTINEL}"); return end
if not filterName or filterKind=="DISTRICT" or filterKind=="PROJECT" then
 local function repairFlag(value)
  if type(value)~="boolean" then productionReadUnknown=true; return false end
  return value
 end
 -- CanProduce by hash includes repairs. A unique damaged site cannot
 -- simultaneously be a new build; repeatable districts can have both.
 local uniqueRepair={{}}
 if filterKind~="PROJECT" then
 print("DISTRICTS:")
 for _,d in pCity:GetDistricts():Members() do if (not target or d:GetType()==target.Index) and repairFlag(d:IsPillaged()) then local di=GameInfo.Districts[d:GetType()]
  if not di then productionReadUnknown=true
  elseif di.DistrictType~="DISTRICT_CITY_CENTER" then
   if di.OnePerCity==true or di.OnePerCity==1 then uniqueRepair[di.Hash]=true end
   local x,y=d:GetX(),d:GetY()
   local ok,allowed,details=pcall(buildPermission,pCity,CityOperationTypes.PARAM_DISTRICT_TYPE,di.Hash,x,y)
   if not ok or type(allowed)~="boolean" then productionReadUnknown=true;allowed=nil end
   local blocked=allowed==false and productionReasons(details,purchaseEscape) or {{}}
   printProduction('DISTRICT',di,allowed,-1,true,x,y)
   print("PRODUCIBLE|DISTRICT|"..di.DistrictType.."|"..tostring(allowed)..(#blocked>0 and "|"..table.concat(blocked,";") or ""))
  end
 end end
 end
 local function order(kind,item)
  if kind=="DISTRICT" and uniqueRepair[item.Hash] then return end
  local visible=bq:CanProduce(item.Hash,true)
  if type(visible)~="boolean" then error("Native production visibility unavailable") end
  if not visible and not target then return end
  local allowed,blocked=false,{{}}
  if visible then
   local ok,val=pcall(function() return bq:CanProduce(item.Hash,false,true) end)
   if ok and type(val)=="boolean" then allowed=val else allowed=nil end
  end
  if kind=="PROJECT" then
   local ok,val,details=pcall(buildPermission,pCity,CityOperationTypes.PARAM_PROJECT_TYPE,item.Hash)
   if allowed==true and (not ok or type(val)~="boolean") then allowed=nil
   elseif ok and val==false then allowed=false;blocked=productionReasons(details,purchaseEscape) end
  end
  printProduction(kind,item,allowed,-1)
  print("PRODUCIBLE|"..kind.."|"..item[pNam[kind]].."|"..tostring(allowed)..(#blocked>0 and "|"..table.concat(blocked,";") or ""))
 end
 if target then order(filterKind,target)
 else
  for item in GameInfo.Districts() do order("DISTRICT",item) end
  print("PROJECTS:")
  for item in GameInfo.Projects() do order("PROJECT",item) end
 end
 if productionReadUnknown then print("ERR:PRODUCTION_OPTIONS_INCOMPLETE"); print("{SENTINEL}"); return end
end
print("PRODUCTION_COUNT|"..pCity:GetID().."|"..optionCount)""")


_ORDER_FIELDS = {"UNIT": ("TRAIN", "UnitType"), "BUILDING": ("CONSTRUCT", "BuildingType"),
                 "DISTRICT": ("ZONE", "DistrictType"), "PROJECT": ("PROJECT", "ProjectType")}


_PRODUCTION_SITE = """
local function productionSite(x,y,cityId)
 if not Map or not Map.GetPlot then return true end
 local plot=Map.GetPlot(x,y)
 if not plot or plot:GetX()~=x or plot:GetY()~=y or plot:GetOwner()~=me then return false end
 local city=Cities and Cities.GetPlotPurchaseCity and Cities.GetPlotPurchaseCity(plot)
 if city and (city:GetOwner()~=me or city:GetID()~=cityId) then return false end
 return true,plot,city
end
"""


def build_produce_item(city_id: int, item_type: str, item_name: str, target_x: int | None = None,
                       target_y: int | None = None, *, token: str) -> str:
    itype = item_type.upper()
    table_name, param_key = _ITEM_TABLE_MAP[itype], _ITEM_PARAM_MAP[itype]
    if itype == "DISTRICT" and (target_x is None or target_y is None):
        return end_lua(f'print("ERR:MISSING_COORDS|{item_name} is a district and requires target_x/target_y for placement. Use get_district_advisor(city_id, \'{item_name}\') to find the best tile.")')
    positioned = target_x is not None and target_y is not None
    xy_params = ""
    if positioned:
        xy_params = f"""
local xKey,yKey=CityOperationTypes.PARAM_X,CityOperationTypes.PARAM_Y
if xKey==nil or yKey==nil or xKey==yKey or tParams[xKey]~=nil or tParams[yKey]~=nil then
 {_bail("ERR:PREFLIGHT_UNAVAILABLE|Invalid production coordinate parameters")}
end
tParams[xKey]={target_x}; tParams[yKey]={target_y}"""
    field = _ORDER_FIELDS[itype][1]
    site = ""
    coords = ""
    if positioned:
        coords = f" --x {target_x} --y {target_y}"
        site = f"""{_PRODUCTION_SITE}
local known,validPlot,plot=pcall(productionSite,{target_x},{target_y},{city_id})
if not known then {_bail("ERR:PREFLIGHT_UNAVAILABLE|Cannot check production plot")} end
if not validPlot then {_bail("ERR:INVALID_TARGET|Production plot does not match the requested city or coordinates")} end
if plot and (item.IsWonder==true or item.IsWonder==1) then
 pcall(function() placement.emptySite=plot:GetDistrictType()==-1 end)
end"""
    trader_check = ""
    if item_name == "UNIT_TRADER":
        trader_check = f"""do
 local slots=traderCapacity(me)
 if slots.full==nil then {_bail("ERR:PREFLIGHT_UNAVAILABLE|UNIT_TRADER|not submitted|TRADER_CAPACITY_UNAVAILABLE")} end
 if slots.full then {_bail_lua('"ERR:TRADER_CAP|Cannot build Trader: you have "..slots.count.." Traders but only "..slots.limit.." trade route capacity. Build Markets or Lighthouses to increase capacity."')} end
end"""
    queue_guard = f"""do
 local ok,size=pcall(function() return CityManager.GetCity(me,{city_id}%65536):GetBuildQueue():GetSize() end)
 if not ok or not integer(size) or size<0 then {_bail(f"ERR:PREFLIGHT_UNAVAILABLE|Queue size unknown. Check city queue {city_id}")} end
 if size>1 then
  {_bail(f"ERR:QUEUE_REPLACEMENT_REQUIRED|Exclusive production would clear the remaining orders. Read city queue {city_id} then use city queue-replace {city_id} 1 {item_name}{coords} --expect <revision>")}
 end
end"""
    submit = f"""{site}
{trader_check}
local safe,valid=pcall(function()
 local current=GameInfo.{table_name}["{item_name}"]
 local city=CityManager.GetCity(me,{city_id}%65536)
 for k,v in pairs(approved) do if tParams[k]~=v then return false end end
 for k in pairs(tParams) do if approved[k]==nil then return false end end
 return scoped and city:GetID()=={city_id} and city:GetOwner()==me and pCity:GetID()=={city_id} and pCity:GetOwner()==me
    and current.{field}=="{item_name}" and current.Hash==placement.hash and current.Index==placement.index
    and (not hiddenRepair or isRepair(city,current))
    and CityOperationTypes.BUILD~=nil and CityOperationTypes.BUILD==placement.build
    and tParams[CityOperationTypes.{param_key}]==current.Hash
    and tParams[CityOperationTypes.PARAM_INSERT_MODE]==CityOperationTypes.VALUE_EXCLUSIVE
    and not gameTerminal(me) and GameConfiguration.IsPaused()==false and Players[me]:IsTurnActive()==true
    and UI.IsGameCoreBusy()==false and sameScope(placement)
end)
if not safe or not valid then {_bail("ERR:PREFLIGHT_UNAVAILABLE|City or game status changed before production")} end
{queue_guard}
__civmcpProduction=placement
local sent=CityManager.RequestOperation(pCity, CityOperationTypes.BUILD, tParams)
placement.returned=sent==nil or sent==true
if not placement.returned then {_bail("ERR:OUTCOME_UNKNOWN|Native production return unconfirmed after entry")} end"""
    wonder_chk = ""
    if itype == "BUILDING":
        # Native BuildBuilding omits coordinates for a wonder already placed.
        # CanStartOperation alone also accepts unrelated coordinates in this state.
        wonder_chk = f"""
local positioned={str(positioned).lower()}
if item.IsWonder==true or item.IsWonder==1 then
 local known,placed=pcall(function() return bq:HasBeenPlaced(item.Hash) end)
 if not known or type(placed)~="boolean" then {_bail("ERR:PREFLIGHT_UNAVAILABLE|Wonder placement status unavailable")} end
 if placed and positioned then {_bail("ERR:ALREADY_PLACED|Resume this wonder without coordinates")} end
 if not placed and not positioned then {_bail(f"ERR:MISSING_COORDS|Use get_wonder_advisor to select a new site for {item_name}")} end
elseif positioned then {_bail("ERR:INVALID_TARGET|Only a new wonder needs building coordinates")} end"""
    target_tag = f"target:{target_x},{target_y}|" if target_x is not None and target_y is not None else ""
    return end_lua(f"""{_lua_get_city(city_id)}
if pCity:GetOwner()~=me then {_bail("ERR:CITY_NOT_OWNED")} end
{LUA_INT}
{LUA_GAME_TERMINAL}
{W_CORE}
local placement={{token={json.dumps(token)},returned=false,city={city_id},build=CityOperationTypes.BUILD}}
local scoped=pcall(wScope,me,placement)
local item=GameInfo.{table_name}["{item_name}"]; if item==nil then {_bail(f"ERR:ITEM_NOT_FOUND|{item_name}")} end
if item.{field}~="{item_name}" or not integer(item.Hash) or item.Hash==0 or not integer(item.Index) or item.Index<0 then
 {_bail("ERR:PREFLIGHT_UNAVAILABLE|Invalid production item identity")}
end
{queue_guard}
local bq=pCity:GetBuildQueue()
if CityOperationTypes.VALUE_EXCLUSIVE==nil or CityOperationTypes.PARAM_INSERT_MODE==nil or
   CityOperationTypes.{param_key}==nil or CityOperationTypes.PARAM_INSERT_MODE==CityOperationTypes.{param_key} then
 {_bail("ERR:PREFLIGHT_UNAVAILABLE|Invalid production parameters")}
end
local tParams={{[CityOperationTypes.{param_key}]=item.Hash,[CityOperationTypes.PARAM_INSERT_MODE]=CityOperationTypes.VALUE_EXCLUSIVE}}; {xy_params}
placement.hash=item.Hash;placement.index=item.Index
local approved={{}};for k,v in pairs(tParams) do approved[k]=v end
local function rejectionFacts(results)
 local facts={{}}
 pcall(function()
  for _,r in ipairs(results[CityOperationResults.FAILURE_REASONS]) do
   if type(r)=="string" then facts[#facts+1]="native:"..Locale.Lookup(r):gsub("|","/") end
  end
 end)
 return facts
end
local visible=true
if "{itype}"~="DISTRICT" then
 local ok,value=pcall(function() return bq:CanProduce(item.Hash,true) end)
 if not ok or type(value)~="boolean" then {_bail(f"ERR:PREFLIGHT_UNAVAILABLE|{item_name}|not submitted|native visibility unknown")} end
 visible=value
end
local function isRepair(city,building)
 local buildings=city:GetBuildings()
 return buildings:HasBuilding(building.Index)==true and buildings:IsPillaged(building.Index)==true
end
local hiddenRepair=false
if not visible and "{itype}"=="BUILDING" then
 local known,damaged=pcall(isRepair,pCity,item)
 hiddenRepair=known and damaged
end
if not visible and not hiddenRepair then
 local ok,allowed,results=pcall(CityManager.CanStartOperation,pCity,CityOperationTypes.BUILD,tParams,true)
 local facts=ok and allowed==false and rejectionFacts(results) or {{}}
 if "{itype}"=="BUILDING" then
  local known,built=pcall(function() return pCity:GetBuildings():HasBuilding(item.Index) end)
  if known and built==true then facts[#facts+1]="already built" end
 end
 local reason=#facts>0 and " ("..table.concat(facts,"; ")..")" or ""
 {_bail_lua(f'"ERR:CANNOT_PRODUCE|{item_name} cannot be produced in this city"..reason')}
end
{wonder_chk}
{LUA_TRADER_CAPACITY if trader_check else ""}
{trader_check}
local checkOk,canStart,checkResults=pcall(function() return CityManager.CanStartOperation(pCity,CityOperationTypes.BUILD,tParams,true) end)
if not checkOk or type(canStart)~="boolean" then {_bail(f"ERR:PREFLIGHT_UNAVAILABLE|{item_name}|{target_tag}not submitted|native eligibility unknown")} end
if canStart==false then
 local facts=rejectionFacts(checkResults)
 pcall(function() local x,y=tParams[CityOperationTypes.PARAM_X],tParams[CityOperationTypes.PARAM_Y]; local plot=x~=nil and y~=nil and Map.GetPlot(x,y)
  if plot then facts[#facts+1]="owner:"..tostring(plot:GetOwner())
   for _,spec in ipairs({{{{GameInfo.Terrains,plot:GetTerrainType(),"TerrainType","terrain:"}},{{GameInfo.Features,plot:GetFeatureType(),"FeatureType","feature:"}},{{GameInfo.Districts,plot:GetDistrictType(),"DistrictType","existing_district:"}}}}) do
    local row=spec[1][spec[2]]; if row then facts[#facts+1]=spec[4]..row[spec[3]] end
   end
  end
 end)
 pcall(function() local tech=item.PrereqTech and GameInfo.Technologies[item.PrereqTech]; if tech then facts[#facts+1]="prereq_tech:"..item.PrereqTech.."|has_tech:"..tostring(Players[me]:GetTechs():HasTech(tech.Index)) end end)
 if #facts==0 then facts[1]="native reason unavailable" end
 {_bail_lua(f'"ERR:CANNOT_START|{item_name}|{target_tag}not submitted|"..table.concat(facts,"|")')}
end
{submit}; print("OK:PRODUCING|{item_name}|REQUESTED")""")


def _production_head(kind: str, name: str) -> str:
    directive, field = _ORDER_FIELDS[kind]
    return LUA_INT + f"""
local item=GameInfo.{_ITEM_TABLE_MAP[kind]}[{json.dumps(name)}]
local bq=pCity:GetBuildQueue()
local function productionHead()
 if not item or item.{field}~={json.dumps(name)} or not integer(item.Hash) or item.Hash==0
    or not integer(item.Index) or item.Index<0 then return nil end
 local size=bq:GetSize()
 if not integer(size) or size<1 or bq:GetCurrentProductionTypeHash()~=item.Hash then return nil end
 local head=bq:GetAt(0)
 if not head or head.Directive==nil or head.Directive~=CityProductionDirectives.{directive}
    or head.{field}~=item.Index then return nil end
 return head
end
"""


def _production_receipt(city_id: int, kind: str, name: str, token: str, check: str, *, placed=False) -> str:
    confirmed = "BUILDING_PRODUCTION" if placed else "PRODUCTION"
    pending = "BUILDING_PLACEMENT_UNCONFIRMED" if placed else "PRODUCTION_UNCONFIRMED"
    return end_lua(f"""{_lua_get_city(city_id)}
local request=__civmcpProduction
{W_CORE}
{_production_head(kind, name)}
{_PRODUCTION_SITE if placed or kind == "DISTRICT" else ""}
local function matches(head)
 {check}
end
local function observe()
 if not request or request~=__civmcpProduction or request.token~={json.dumps(token)} or request.returned~=true
    or request.city~={city_id} or pCity:GetID()~=request.city or pCity:GetOwner()~=me then return nil end
 bq=pCity:GetBuildQueue()
 item=GameInfo.{_ITEM_TABLE_MAP[kind]}[{json.dumps(name)}]
 local head=productionHead()
 if not head or request.hash~=item.Hash or request.index~=item.Index or not matches(head)
    or not sameScope(request) or UI.IsGameCoreBusy()~=false then return nil end
 if not head.Location then return true end
 return true,head.Location.x,head.Location.y
end
local function confirm()
 local valid,x,y=observe()
 if not valid then return end
 local ok,turns=pcall(function() return bq:GetTurnsLeft() end)
 pCity=CityManager.GetCity(me,request.city%65536)
 local current,cx,cy=observe()
 if current and x==cx and y==cy then return ok and integer(turns) and turns>=0 and tostring(turns) or "?" end
end
local ok,turns=pcall(confirm)
if ok and turns then print("{confirmed}|"..request.token.."|"..turns) else print("{pending}") end""")


def build_verify_building_at(city_id: int, item_name: str, position: tuple[int, int], token: str) -> str:
    x, y = position
    check = f"""
 if item.IsWonder~=true and item.IsWonder~=1 then return false end
 if head.Location and (head.Location.x~={x} or head.Location.y~={y}) then return false end
 local valid,plot,city=productionSite({x},{y},request.city)
 if not valid or not plot then return false end
 local typeKnown,placed=pcall(function() return GameInfo.Buildings[plot:GetWonderType()] end)
 if not typeKnown then placed=nil end
 if placed and placed.BuildingType~={json.dumps(item_name)} then return false end
 if not placed and request.emptySite~=true then return false end
 if city and placed then return true end
 local districtInfo=GameInfo.Districts and GameInfo.Districts.DISTRICT_WONDER
 if districtInfo then for _,district in pCity:GetDistricts():Members() do
  if district:GetType()==districtInfo.Index and district:GetOwner()==me and district:GetX()=={x} and district:GetY()=={y} then return true end
 end end
 return false"""
    return _production_receipt(city_id, "BUILDING", item_name, token, check, placed=True)


def build_verify_production(city_id: int, kind: str, item_name: str, target: tuple[int, int] | None, token: str) -> str:
    if kind == "BUILDING" and target is not None:
        return build_verify_building_at(city_id, item_name, target, token)
    check = "return true"
    if kind == "DISTRICT" and target is not None:
        x, y = target
        check = f"""
 if not head.Location or head.Location.x~={x} or head.Location.y~={y} then return false end
 if not productionSite({x},{y},request.city) then return false end
 for _,d in pCity:GetDistricts():Members() do
  if d:GetType()==item.Index and d:GetX()=={x} and d:GetY()=={y} then
   if d:GetOwner()~=me then return false end
   if not d.GetCity then return true end
   local city=d:GetCity()
   return city:GetID()==request.city and city:GetOwner()==me
  end
 end
 return false"""
    if kind == "UNIT":
        check = """
 local standard=MilitaryFormationTypes.STANDARD_FORMATION
 return integer(standard) and standard>=0 and bq:GetCurrentProductionTypeModifier()==standard
    and head.MilitaryFormationType==standard"""
    return _production_receipt(city_id, kind, item_name, token, check)


def _city_focus_state(city_id: int, focus: str) -> str:
    return W_CORE + f"""
local focusScope=wScope()
{_lua_get_city(city_id)}; local focus={json.dumps(focus)}
local function checkCity(key)
 local c=wCity(me,{city_id})
 assert(table.concat({{c:GetID(),c:GetOwner(),c:GetX(),c:GetY()}},",")==key,"CITY_CHANGED")
 assert(sameScope(focusScope) and UI.IsGameCoreBusy()==false,"FOCUS_STATE_CHANGED")
 return c
end
local ok,state=pcall(function()
 local owner,id,x,y=pCity:GetOwner(),pCity:GetID(),pCity:GetX(),pCity:GetY()
 assert(owner==me and id=={city_id} and scopeIndex(x) and scopeIndex(y),"CITY_CHANGED")
 local citizens,result,indices,names,targetFound=pCity:GetCitizens(),{{city=table.concat({{id,owner,x,y}},","),rows={{}},current={{}},goal={{}}}},{{}},{{}},(focus=="DEFAULT")
 for row in GameInfo.Yields() do
  local idx,name=row.Index,row.YieldType
  if type(idx)~="number" or idx%1~=0 or idx<0 or type(name)~="string" or not name:match("^YIELD_[A-Z0-9_]+$") or indices[idx] or names[name] then error("yield identity unknown") end
  assert(GameInfo.Yields[name].Index==idx,"YIELD_CHANGED")
  indices[idx]=true; names[name]=true
  local fav,ign=citizens:IsFavoredYield(idx),citizens:IsDisfavoredYield(idx)
  if type(fav)~="boolean" or type(ign)~="boolean" or (fav and ign) then error("citizen focus unknown") end
  local wFav,wIgn,pfx=(focus==name),(focus~="DEFAULT" and focus~=name and ign),idx..","..name..","
  if focus==name then targetFound=true end
  result.current[#result.current+1]=pfx..(fav and "1" or "0")..","..(ign and "1" or "0")
  result.goal[#result.goal+1]=pfx..(wFav and "1" or "0")..","..(wIgn and "1" or "0")
  result.rows[#result.rows+1]={{index=idx,name=name,favored=fav,ignored=ign,wantedFavored=wFav,wantedIgnored=wIgn}}
 end
 for _,key in ipairs({{"FOOD","PRODUCTION","GOLD","SCIENCE","CULTURE","FAITH"}}) do
  assert(names["YIELD_"..key],"INCOMPLETE_YIELD_SET")
 end
 assert(targetFound,"YIELD_UNAVAILABLE")
 checkCity(result.city)
 table.sort(result.current); table.sort(result.goal); result.current=table.concat(result.current,";"); result.goal=table.concat(result.goal,";"); return result
end)
if not ok then print("ERR:FOCUS_STATE_UNKNOWN|City identity or complete Citizens preferences unavailable"); print("{SENTINEL}"); return end"""


def build_city_yield_focus_query(city_id: int, focus: str = "DEFAULT", *, witness_token: str | None = None,
                                 expected_city: str = "", expected_goal: str = "") -> str:
    code = _city_focus_state(city_id, focus)
    if witness_token is not None:
        return end_lua(code + f"""
local receipt=type(__civmcpCityFocus)=="table" and __civmcpCityFocus[{city_id}%65536]
if receipt and receipt.token=={json.dumps(witness_token)} and receipt.complete==true and receipt.city==state.city and receipt.goal==state.current and state.city=={json.dumps(expected_city)} and state.current=={json.dumps(expected_goal)} then
 print("CITY_FOCUS_CONFIRMED|"..receipt.token.."|"..pCity:GetID().."|"..state.current) else print("CITY_FOCUS_OBSERVED|"..pCity:GetID().."|"..state.current) end""")
    return end_lua(code + """
print("CITY_FOCUS_CITY|"..state.city); print("CITY_FOCUS_CURRENT|"..state.current); print("CITY_FOCUS_GOAL|"..state.goal)
for _,row in ipairs(state.rows) do print("FOCUS|"..row.name.."|"..(row.favored and "favored" or (row.ignored and "disfavored" or "neutral"))) end""")


def build_set_yield_focus(city_id: int, yield_type: str, *, expected_city: str, expected_current: str,
                          expected_goal: str, witness_token: str) -> str:
    return end_lua(LUA_GAME_TERMINAL + _city_focus_state(city_id, yield_type) + f"""
if state.city~={json.dumps(expected_city)} or state.current~={json.dumps(expected_current)} or state.goal~={json.dumps(expected_goal)} then print("ERR:FOCUS_CHANGED_NO_SUBMIT|City or citizen preferences changed"); print("{SENTINEL}"); return end
if type(CityManager.RequestCommand)~="function" or CityCommandTypes.SET_FOCUS==nil or CityCommandTypes.PARAM_FLAGS==nil or CityCommandTypes.PARAM_DATA0==nil or CityCommandTypes.PARAM_YIELD_TYPE==nil then print("ERR:FOCUS_COMMAND_NO_SUBMIT|Native SET_FOCUS unavailable"); print("{SENTINEL}"); return end
if __civmcpCityFocus~=nil and type(__civmcpCityFocus)~="table" then print("ERR:FOCUS_COMMAND_NO_SUBMIT|Receipt unavailable"); print("{SENTINEL}"); return end
__civmcpCityFocus=__civmcpCityFocus or {{}}; local receipt={{token={json.dumps(witness_token)},city=state.city,goal=state.goal,complete=false}}; __civmcpCityFocus[{city_id}%65536]=receipt
local function beforeCommand()
 assert(not gameTerminal(me) and GameConfiguration.IsPaused()==false and Players[me]:IsTurnActive()==true,"INACTIVE_TURN")
 return checkCity(state.city)
end
if not pcall(beforeCommand) then print("ERR:FOCUS_CHANGED_NO_SUBMIT|City or turn unavailable"); print("{SENTINEL}"); return end
local function setFlag(row,flag,value)
 assert(GameInfo.Yields[row.name].Index==row.index,"YIELD_CHANGED")
 local city=beforeCommand()
 local result=CityManager.RequestCommand(city,CityCommandTypes.SET_FOCUS,{{[CityCommandTypes.PARAM_FLAGS]=flag,[CityCommandTypes.PARAM_YIELD_TYPE]=row.index,[CityCommandTypes.PARAM_DATA0]=(value and 1 or 0)}})
 -- A previous command may already have taken effect. Never retry the batch.
 assert(result==nil or result==true,"FOCUS_COMMAND_UNCONFIRMED")
end
for _,row in ipairs(state.rows) do
 if row.ignored~=row.wantedIgnored then setFlag(row,1,row.wantedIgnored) end
 if row.favored~=row.wantedFavored then setFlag(row,0,row.wantedFavored) end
end
receipt.complete=true; print("OK:CITY_FOCUS_REQUESTED|"..pCity:GetID())""")


def _json_int(v) -> int:
    if type(v) not in (int, float) or not math.isfinite(float(v)) or float(v) != math.floor(float(v)): raise ValueError("Expected a finite integer")
    return int(float(v))
def _json_number(v) -> float:
    if type(v) not in (int, float) or not math.isfinite(float(v)): raise ValueError("Expected a finite number")
    return float(v)
def _string_list(v) -> list[str]:
    if type(v) is not list or any(type(i) is not str for i in v): raise ValueError("Expected a native JSON string list")
    return list(v)
def _tile_hints(v) -> list[str]: return [i for i in _string_list(v) if re.fullmatch(r"[A-Z][A-Z0-9_]*@-?\d+,-?\d+", i)]
def _city_id(parts: list) -> int | None:
    try: return _json_int(parts[1])
    except (IndexError, ValueError, TypeError, OverflowError): return None


def _attach_city_majorities(records: list[list], cities: list[CityInfo]) -> None:
    by_city, facts, counts = {}, {}, {}
    for city in cities: counts[city.city_id] = counts.get(city.city_id, 0) + 1
    for parts in records:
        tag = parts[0]
        if tag.startswith(("ERR:", "Error:", "DECISION_ERROR")): return
        if tag not in ("CITYRELIGION", "CITYFACTS"): continue
        if (cid := _city_id(parts)) is None: return
        if tag == "CITYFACTS": facts[cid] = facts.get(cid, 0) + 1
        else: by_city.setdefault(cid, []).append(parts)
    if by_city.keys() - counts.keys(): return
    for city in cities:
        entries = by_city.get(city.city_id, [])
        if len(entries) != 1 or facts.get(city.city_id) != 1 or counts[city.city_id] != 1: continue
        parts = entries[0]
        try:
            if len(parts) != 8: continue
            owner, observer, seed = (_json_int(parts[i]) for i in (2, 3, 5))
            if not 0 <= owner <= 63 or owner != observer or owner != city.owner_id or not parts[4].startswith("CIVILIZATION_") or (parts[4].removeprefix("CIVILIZATION_").lower(), seed) != city.game_identity:
                continue
            religion, name = parts[6], parts[7]
            if religion is not None and (religion := _json_int(religion)) < -1: continue
            if name is not None and (type(name) is not str or not name or religion is None or religion < 0): continue
            city.religion_majority_id, city.religion_majority_name, city.religion_majority_source = religion, name, "InGame"
        except (ValueError, TypeError, AttributeError): continue


def parse_cities_response(lines: list[str]) -> tuple[list[CityInfo], list[str]]:
    return observe_cities_response(lines).value


def _check_city_map(cities, records, problems):
    if len({c.city_id % 65536 for c in cities}) != len(cities):
        problems.append("Multiple generations of the same city slot")
    if len({(c.owner_id, c.game_identity) for c in cities if c.game_identity is not None}) > 1:
        problems.append("Owned cities disagree on player or world")
    occupied = set()
    for c in cities:
        sites = [f"DISTRICT_CITY_CENTER@{c.x},{c.y}", *c.districts]
        for site in sites:
            location = re.fullmatch(r"DISTRICT_[A-Z0-9_]+@([0-9]+,[0-9]+)", site)
            if not location or location[1] in occupied:
                problems.append(f"Invalid or overlapping city site in {c.city_id}")
                break
            occupied.add(location[1])
        if c.completed_districts and not set(c.completed_districts) <= set(sites):
            problems.append(f"Completed site is missing from city {c.city_id}")
            c.completed_districts = c.damaged_district_sites = None

    # Names can repeat. Each unordered pair is possible once per pair of cities.
    names = Counter(c.name for c in cities)
    pairs, distances = Counter(), []
    for r in records:
        if r[0] != "DIST":
            continue
        try:
            if len(r) != 4 or not isinstance(r[1], str) or not isinstance(r[2], str):
                raise ValueError
            a, b = sorted(r[1:3])
            count = names[a] * names[b] if a != b else names[a] * (names[a] - 1) // 2
            pairs[a, b] += 1
            distance = _json_int(r[3])
            if distance <= 0 or pairs[a, b] > count:
                raise ValueError
        except (ValueError, OverflowError):
            problems.append("Invalid city distance or endpoint pair")
            return []
        distances.append(f"{r[1]} <-> {r[2]}: {distance} tiles")
    return distances


def observe_cities_response(lines: list[str], *, require_count: bool = False) -> Observation[tuple[list[CityInfo], list[str]]]:
    try: records = decode_rows(lines, "CITY_JSON")
    except (ValueError, TypeError, OverflowError): return Observation(([], []), ("City response contains an invalid JSON frame",))
    cities, problems, city_by_id, counts = [], [], {}, []
    details = {"CITYATTACKS", "CITYRESOURCES", "CITYSITES", "CITYTILES", "CITYBLDG", "CITYCONVERSION", "CITYFACTS", "CITYPOWER", "CITYQUEUE"}
    occurrences = Counter((r[0], _city_id(r)) for r in records if r[0] in details)
    # A missing world identity is optional. If all copies lack one, keep the basic census.
    located = {_city_id(r) for r in records if r[0] == "CITYFACTS" and len(r) in (6, 7) and r[4] is not None}
    # Bind by full city ID, not by adjacency. Ignore every copy of ambiguous evidence.
    for parts in sorted(records, key=lambda r: r[0] != "CITY"):
        tag = parts[0]
        if tag in details:
            cid = _city_id(parts)
            if tag == "CITYFACTS" and cid in city_by_id and cid not in located:
                continue
            if cid not in city_by_id or occurrences[tag, cid] != 1:
                problems.append(f"City response has ambiguous or unbound {tag} for {cid}")
                continue
        if tag == "CITY_COUNT":
            try:
                if len(parts) != 2 or (cnt := _json_int(parts[1])) < 0: raise ValueError("Invalid city count")
                counts.append(cnt)
            except (ValueError, TypeError, OverflowError): problems.append("City count is invalid")
        elif tag in ("CITYRELIGION", "DIST"): continue
        elif tag in ("CITYATTACKS", "CITYRESOURCES", "CITYSITES", "CITYTILES", "CITYBLDG"):
            city = city_by_id[cid]
            try:
                if tag == "CITYATTACKS" and len(parts) == 3: city.attack_targets_known = parts[2] if type(parts[2]) is bool else None
                elif tag == "CITYRESOURCES" and len(parts) == 3 and type(parts[2]) is bool: city.resource_visibility_known = parts[2]
                elif tag == "CITYSITES" and len(parts) == 3: city.archaeology_sites = _tile_hints(parts[2])
                elif tag == "CITYTILES" and len(parts) in (4, 5):
                    city.unimproved_resources, city.pillaged_improvements = _tile_hints(parts[2]), _tile_hints(parts[3])
                    if len(parts) == 5:
                        city.occupied_repairs = [v for v in _tile_hints(parts[4]) if v in city.pillaged_improvements]
                elif tag == "CITYBLDG" and len(parts) in (3, 4):
                    if len(parts) == 4 and type(parts[3]) is not bool: continue
                    buildings = _string_list(parts[2])
                    if len(set(buildings)) != len(buildings) or any(not re.fullmatch(r"[A-Z0-9_]+", b) for b in buildings):
                        continue
                    # Absence is completion evidence only for a consistent inventory.
                    damaged = city.pillaged_buildings
                    if len(set(damaged)) != len(damaged) or not set(damaged) <= {"BUILDING_" + b for b in buildings}:
                        continue
                    city.buildings = buildings
                    city.building_damage_known = len(parts) == 4 and parts[3] is True
            except ValueError: pass
        elif tag == "CITYQUEUE":
            if len(parts) == 3 and type(parts[2]) is int and parts[2] > 1:
                city_by_id[cid].queue_size = parts[2]
        elif tag == "CITYPOWER":
            if len(parts) == 7 and type(parts[5]) is bool and type(parts[6]) is bool:
                try:
                    amounts = [_json_number(v) for v in parts[2:5]]
                except (ValueError, OverflowError):
                    continue
                if min(amounts) >= 0:
                    city_by_id[cid].power = CityPower(*amounts, parts[5], parts[6])
        elif tag == "CITYCONVERSION":
            city = city_by_id.get(_city_id(parts))
            if (city and len(parts) == 5 and city.currently_building == parts[2]
                    and all(isinstance(v, str) and v.startswith("BUILDING_") for v in parts[3:])):
                city.project_conversion = (parts[3], parts[4])
        elif tag == "CITYFACTS":
            try:
                cid, owner, seed = (_json_int(parts[i]) for i in (1, 2, 4))
                if len(parts) in (6, 7) and parts[3].startswith("CIVILIZATION_") and cid in city_by_id:
                    c = city_by_id[cid]
                    c.owner_id, c.game_identity = owner, (parts[3].removeprefix("CIVILIZATION_").lower(), seed)
                    sites = _string_list(parts[5])
                    if len(sites) != len(set(sites)) or any(
                            not re.fullmatch(r"DISTRICT_[A-Z0-9_]+@[0-9]+,[0-9]+", s) for s in sites):
                        continue
                    c.completed_districts = sites
                    if len(parts) == 7 and parts[6] is not None:
                        damage = _string_list(parts[6])
                        if (len(set(damage)) == len(damage) and set(damage) <= set(sites)
                                and Counter(d.split("@")[0] for d in damage) == Counter(c.pillaged_districts)):
                            c.damaged_district_sites = damage
            except (IndexError, ValueError, TypeError, AttributeError): pass
        elif tag != "CITY" or len(parts) not in (34, 35, 36):
            problems.append("City response contains a truncated or unrecognized row")
        else:
            try:
                city = CityInfo(
                    city_id=_json_int(parts[1]), name=parts[2], x=_json_int(parts[3]), y=_json_int(parts[4]), population=_json_int(parts[5]),
                    food=_json_number(parts[6]), production=_json_number(parts[7]), gold=_json_number(parts[8]), science=_json_number(parts[9]),
                    culture=_json_number(parts[10]), faith=_json_number(parts[11]), housing=_json_number(parts[12]), amenities=_json_int(parts[13]),
                    turns_to_grow=_json_int(parts[14]), currently_building=parts[15], production_turns_left=_json_int(parts[16]),
                    defense_strength=_json_number(parts[17]), garrison_hp=_json_int(parts[18]), garrison_max_hp=_json_int(parts[19]),
                    wall_hp=_json_int(parts[20]), wall_max_hp=_json_int(parts[21]), attack_targets=_string_list(parts[22]),
                    pillaged_districts=_string_list(parts[23]), districts=_string_list(parts[24]),
                    loyalty=_json_number(parts[25]) if parts[25] is not None else None,
                    loyalty_max=_json_number(parts[26]) if parts[26] is not None else None,
                    loyalty_per_turn=_json_number(parts[27]) if parts[27] is not None else None,
                    turns_to_loyalty_flip=_json_int(parts[28]) if parts[28] is not None else None,
                    food_surplus=_json_number(parts[29]), food_stored=_json_number(parts[30]), growth_threshold=_json_int(parts[31]),
                    pillaged_buildings=_string_list(parts[32]), garrison_unit=parts[33],
                    turns_to_starvation=_json_int(parts[34]) if len(parts)>=35 and parts[34] is not None else None,
                    growth_multiplier=_json_number(parts[35]) if len(parts)==36 and parts[35] is not None else None)
                if any(type(v) is not str for v in (city.name, city.currently_building, city.garrison_unit)): raise ValueError("City JSON text field is invalid")
            except (ValueError, TypeError, OverflowError):
                problems.append("City response contains invalid city fields"); continue
            if min(city.city_id, city.x, city.y) < 0 or city.population <= 0 or not city.name.strip():
                problems.append("Invalid city identity, position or population")
                continue
            if not city.currently_building.strip() or (city.currently_building == "nothing" and city.production_turns_left != 0):
                problems.append("Invalid production queue head or empty queue duration")
                continue
            if (any(v is not None and v < 0 for v in (city.loyalty, city.loyalty_max))
                    or city.loyalty is not None and city.loyalty_max is not None and city.loyalty > city.loyalty_max):
                problems.append("Invalid city loyalty")
                continue
            if not (city.defense_strength >= 0 and 0 <= city.garrison_hp <= city.garrison_max_hp and 0 <= city.wall_hp <= city.wall_max_hp):
                problems.append("City defenses are outside observed bounds")
                continue
            if city.city_id in city_by_id:
                problems.append(f"City response repeats city ID {city.city_id}"); continue
            city_by_id[city.city_id] = city; cities.append(city)
    if (require_count or counts) and counts != [len(cities)]:
        problems.append("City count missing, duplicated or inconsistent with the observed cities")
    _attach_city_majorities(records, cities)
    distances = _check_city_map(cities, records, problems)
    return Observation((cities, distances), tuple(problems))


def _check_production_rows(lines):
    # Each item is emitted as one ordered group. Never attach a later quote
    # to an earlier item with the same name (e.g. a district repair).
    seen, pending, count, repairs = set(), [], 0, False
    for line in lines:
        if line.startswith("ERR:"):
            raise ValueError(line)
        if pending:
            if not line.startswith(pending.pop() + "|"):
                raise ValueError("Incomplete or mismatched production detail")
            continue
        if line in ("DISTRICTS:", "PROJECTS:", "REPAIRS:"):
            repairs = line == "REPAIRS:"
            continue
        fields = line.split("|")
        if fields[0] not in ("UNIT", "BUILDING", "DISTRICT", "PROJECT") or len(fields) < 5:
            raise ValueError("Unexpected production row")
        kind, name = fields[:2]
        key = "|".join((kind, name))
        identity = (key, *fields[5:])
        if identity in seen:
            raise ValueError("Duplicate production option")
        seen.add(identity)
        count += 1
        valid_repair = fields[5:6] == ["REPAIR"] and (
            (kind == "BUILDING" and len(fields) == 6)
            or (kind == "DISTRICT" and len(fields) == 7 and re.fullmatch(r"[0-9]+,[0-9]+", fields[6])))
        if len(fields) != 5 and not valid_repair:
            raise ValueError("Invalid production suffix")
        if not repairs:
            if kind in ("UNIT", "BUILDING"):
                pending.extend(["PURCHASE|" + key + "|YIELD_FAITH", "PURCHASE|" + key + "|YIELD_GOLD"])
            pending.append("PRODUCIBLE|" + key)
        elif fields[4] != "-1" or not valid_repair:
            raise ValueError("Invalid production repair")
        pending.append("PRODUCTION_FACTS|" + key)
    if pending:
        raise ValueError("Missing production detail")
    return count


def _production_rules(kind, rules):
    if not isinstance(rules, dict):
        raise ValueError("Invalid production rules")
    for key, value in rules.items():
        if key in ("name", "description"):
            if isinstance(value, str):
                continue
        elif key == "production_to_yield_percent" and kind == "PROJECT":
            if isinstance(value, dict) and all(re.fullmatch(r"YIELD_[A-Z0-9_]+", k) and type(v) is int for k, v in value.items()):
                continue
        elif key in ("prerequisites", "any_building", "excludes", "consumes_building"):
            if isinstance(value, list) and all(isinstance(v, str) and re.fullmatch(r"(?:TECH|CIVIC|PROJECT|DISTRICT|BUILDING)_[A-Z0-9_]+", v) for v in value):
                continue
        raise ValueError("Invalid production rule field")
    return rules


def parse_city_production_response(lines: list[str], *, expected_city: int | None = None) -> list[ProductionOption]:
    lines = [line for line in lines if line != SENTINEL]
    if expected_city is not None or any(line.startswith("PRODUCTION_COUNT|") for line in lines):
        if not lines or not lines[-1].startswith("PRODUCTION_COUNT|"):
            raise ValueError(next((l for l in lines if l.startswith("ERR:")), "Missing production count"))
        _, city, count = lines.pop().split("|")
        if (not re.fullmatch(r"[0-9]+", city) or (expected_city is not None and city != str(expected_city))
                or count != str(_check_production_rows(lines))):
            raise ValueError("Mismatched production city or count")
    options, indexed, tristate = [], {}, {"true": True, "false": False, "nil": None}
    balances = {}

    def number(v):
        if v == "nil": return None
        r = float(v)
        if not math.isfinite(r) or r < 0: raise ValueError("Invalid production amount")
        return r

    def flag(raw):
        if raw not in tristate: raise ValueError("Unknown production eligibility")
        return tristate[raw]
    for line in lines:
        if line.startswith("ERR:"): raise ValueError(line)
        if line.startswith(("UNITS:", "BUILDINGS:", "DISTRICTS:", "PROJECTS:", "REPAIRS:")): continue
        parts = line.split("|")
        if parts[0] == "PRODUCTION_FACTS":
            rules = loads(unquote(parts.pop()[6:])) if parts[-1].startswith("RULES=") else None
            materials = parts.pop().removeprefix("MATERIALS=") if parts[-1].startswith("MATERIALS=") else None
            limit = parts.pop().removeprefix("LIMIT=") if parts[-1].startswith("LIMIT=") else None
            population = parts.pop().removeprefix("POPULATION=") if parts[-1].startswith("POPULATION=") else None
            if len(parts) not in (5, 6) or not options or (options[-1].category, options[-1].item_name) != (parts[1], parts[2]):
                raise ValueError("Malformed or unbound production facts")
            if rules is not None:
                options[-1].production_rules = _production_rules(parts[1], rules)
            if limit is not None:
                if parts[1] != "PROJECT" or not re.fullmatch(r"[1-9][0-9]*", limit):
                    raise ValueError("Invalid project limit")
                options[-1].max_player_instances = int(limit)
            if population is not None:
                options[-1].population_rule = parse_janissary_population(parts[1], parts[2], population)
            if materials is not None:
                if parts[1] not in ("UNIT", "PROJECT") or materials.count(",") != 1 or materials == ",":
                    raise ValueError("Invalid production material detail")
                start, upkeep = materials.split(",")
                if parts[1] == "PROJECT" and upkeep:
                    raise ValueError("Unexpected project upkeep")
                options[-1].strategic_cost = parse_resource_cost(start)
                options[-1].resource_upkeep = parse_resource_cost(upkeep, upkeep=True)
            if len(parts) == 6:
                if parts[1] == "UNIT" and parts[5] in (
                    "NO_COST_PROGRESSION", "COST_PROGRESSION_GAME_PROGRESS", "COST_PROGRESSION_PREVIOUS_COPIES"
                ):
                    options[-1].purchase_cost_model = parts[5]
                elif parts[1] == "BUILDING" and parts[5] in ("ordinary", "unplaced", "placed"):
                    options[-1].building_placement = parts[5]
                elif (parts[1] == "DISTRICT" and not options[-1].is_repair
                      and re.fullmatch(r"RESUME@(?:0|[1-9][0-9]*),(?:0|[1-9][0-9]*)", parts[5])):
                    options[-1].resume_site = parts[5].split("@")[1]
                else:
                    raise ValueError("Invalid production model or building placement")
            options[-1].base_cost, options[-1].production_progress = number(parts[3]), number(parts[4])
        elif parts[0] == "PRODUCIBLE":
            if len(parts) not in (4, 5) or (len(parts) == 5 and (parts[3] != "false" or not parts[4])):
                raise ValueError("Malformed production eligibility")
            option = indexed[(parts[1], parts[2])]
            option.can_produce = flag(parts[3])
            if option.resume_site is not None and option.can_produce is not True:
                raise ValueError("Cannot resume an unavailable district")
            if len(parts) == 5:
                option.production_reasons = [unquote(reason) for reason in parts[4].split(";")]
            if option.turns is not None and option.can_produce is not True:
                raise ValueError("Production duration requires a producible item")
        elif parts[0] == "PURCHASE":
            if len(parts) != 9: raise ValueError("Malformed purchase quote")
            option = indexed[(parts[1], parts[2])]
            cost = number(parts[4])
            balance = None if parts[5] == "nil" else float(parts[5])
            if balance is not None and not math.isfinite(balance):
                raise ValueError("Invalid purchase balance")
            # Both fields are serialized from gold.cost, with different Lua precision.
            if parts[3] == "YIELD_GOLD" and not math.isclose(option.gold_cost, -1 if cost is None else cost):
                raise ValueError("Inconsistent gold purchase quote")
            allowed = flag(parts[6])
            if allowed and (cost is None or balance is None or balance < cost):
                raise ValueError("Purchase eligibility conflicts with price or balance")
            if balance is not None and balances.setdefault(parts[3], balance) != balance:
                raise ValueError("Conflicting player balances for one currency")
            visible = flag(parts[7])
            reasons = [unquote(v) for v in parts[8].split(";") if v]
            if allowed and reasons:
                raise ValueError("Purchase marked both available and blocked")
            if "CURRENCY_NOT_SUPPORTED" in reasons and (cost is not None or visible is not False or allowed is not False):
                raise ValueError("Unsupported purchase currency has an offer")
            option.purchases.append(PurchaseQuote(
                currency=parts[3], cost=cost, balance=balance, can_purchase=allowed,
                visible=visible, reasons=reasons))
        elif len(parts) >= 3 and parts[0] in ("UNIT", "BUILDING", "DISTRICT", "PROJECT"):
            if len(parts) > 3 and parts[3] != "nil" and not re.fullmatch(r"[0-9]+", parts[3]):
                raise ValueError("Invalid production duration")
            if not parts[1].strip():
                raise ValueError("Missing production item identity")
            gold = float(parts[4]) if len(parts) > 4 else -1
            if parts[0] in ("DISTRICT", "PROJECT") and gold != -1:
                raise ValueError("Unexpected gold quote on a production-only order")
            if not math.isfinite(gold) or (gold < 0 and gold != -1):
                raise ValueError("Invalid production gold price")
            is_repair, rx, ry = len(parts) > 5 and parts[5] == "REPAIR", None, None
            if is_repair and parts[0] == "DISTRICT" and len(parts) > 6 and len(c := parts[6].split(",")) == 2:
                rx, ry = int(c[0]), int(c[1])
            opt = ProductionOption(
                category=parts[0], item_name=parts[1], cost=number(parts[2]),
                turns=int(parts[3]) if len(parts) > 3 and re.fullmatch(r"\d+", parts[3]) else None,
                gold_cost=gold, is_repair=is_repair, repair_x=rx, repair_y=ry)
            options.append(opt)
            indexed[(opt.category, opt.item_name)] = opt
    return options


def _focus_preparation(rows: list[str], city_id: int, owner: int, focus: str) -> dict[str, str]:
    """Check the goal against the complete observed preferences before skipping or writing."""
    identity, current, goal, *flags = (r for r in rows if r != SENTINEL)
    city = identity.removeprefix("CITY_FOCUS_CITY|")
    if not identity.startswith("CITY_FOCUS_CITY|") or not re.fullmatch(rf"{city_id},{owner},[0-9]+,[0-9]+", city):
        raise ValueError("City identity mismatch")
    if not current.startswith("CITY_FOCUS_CURRENT|"):
        raise ValueError("Missing current preferences")
    actual = current.split("|", 1)[1]
    expected, observed, names, indices = [], [], set(), set()
    for item in actual.split(";"):
        match = re.fullmatch(r"([0-9]+),(YIELD_[A-Z0-9_]+),(0|1),(0|1)", item)
        if not match:
            raise ValueError("Malformed preference")
        index, name, favored, ignored = match.groups()
        if name in names or int(index) in indices or favored == ignored == "1":
            raise ValueError("Ambiguous preference")
        names.add(name)
        indices.add(int(index))
        label = "favored" if favored == "1" else "disfavored" if ignored == "1" else "neutral"
        observed.append(f"FOCUS|{name}|{label}")
        keep = ignored if focus not in ("DEFAULT", name) else "0"
        expected.append(f"{index},{name},{int(focus == name)},{keep}")
    wanted = ";".join(expected)
    if (not {"YIELD_" + k for k in ("FOOD", "PRODUCTION", "GOLD", "SCIENCE", "CULTURE", "FAITH")} <= names
            or (focus != "DEFAULT" and focus not in names) or sorted(flags) != sorted(observed)
            or goal != "CITY_FOCUS_GOAL|" + wanted):
        raise ValueError("Incomplete preferences or inconsistent goal")
    return {"CITY": city, "CURRENT": actual, "GOAL": wanted}


def confirm_city_focus(rows: list[str], city: str, name: str, token: str, goal: str) -> str | None:
    if [r for r in rows if r != SENTINEL and not r.startswith("ACTION_IDENTITY|")] == [f"CITY_FOCUS_CONFIRMED|{token}|{city}|{goal}"]:
        return f"{'FOCUS_CLEARED' if name == 'DEFAULT' else 'FOCUS_SET'}|city:{city}|{name}|Native Citizens confirmed."
    return None


def confirm_production(rows: list[str], item: str, token: str, *, placed_building: bool) -> str | None:
    tag = "BUILDING_PRODUCTION" if placed_building else "PRODUCTION"
    evidence = [r for r in rows if not r.startswith("ACTION_IDENTITY|") and r != SENTINEL]
    if len(evidence) != 1:
        return None
    prefix, _, turns = evidence[0].rpartition("|")
    if prefix != f"{tag}|{token}" or (turns != "?" and not re.fullmatch(r"[0-9]+", turns)):
        return None
    return f"PRODUCING|{item}" + (f"|{turns} turns" if turns != "?" else "")
