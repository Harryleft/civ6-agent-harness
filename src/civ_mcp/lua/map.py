from __future__ import annotations

import math
import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, _LUA_ACTION_SCOPE, _LUA_KNOWN_RESOURCE, _LUA_UNIT_OWNER_LABEL, _LUA_VISIBLE_UNIT, SENTINEL, _bail, _bail_lua, _lua_get_city, _lua_get_unit
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, valid_cells
from civ_mcp.lua._query_lib import _BOOL, LUA_CLEAN_BAR, LUA_DENSE_LEN, LUA_INT, end_lua
from civ_mcp.lua.cities import LUA_BUILD_PERMISSION, _production_head
from civ_mcp.lua.models import (
    DistrictPlacement, FogBoundary, NearbyResource, OwnedResource, PurchasableTile,
    ResourceStockpile, SettleCandidate, StrategicMapData, TileInfo, UnclaimedResource, WonderPlacement, PlacedWonder,
)
from civ_mcp.lua.notifications import LUA_TURN_WORLD
from civ_mcp.lua.resource_facts import BUILDER_TYPES, LUA_RESOURCE_FACTS
from civ_mcp.lua.tile_facts import LUA_TILE_PURCHASE_FACTS

_SETTLE_PREAMBLE = _LUA_KNOWN_RESOURCE + """local allCities,loyaltyWarnings,candidates={},{},{}
for i=0,62 do if Players[i] and Players[i]:IsAlive() then for _,c in Players[i]:GetCities():Members() do
    local plot=Map.GetPlot(c:GetX(),c:GetY()); if i==me or (plot and vis:IsVisible(plot:GetIndex())) then allCities[#allCities+1]={x=c:GetX(),y=c:GetY()} end
end end end
pcall(function() local v=Map.GetContinentPlotsLoyalty(); if type(v)=="table" then loyaltyWarnings=v end end)
local classPrefix={RESOURCECLASS_STRATEGIC="S",RESOURCECLASS_LUXURY="L",RESOURCECLASS_BONUS="B",RESOURCECLASS_ARTIFACT="A"}
local function currentVisibility(plot) local ok,v=pcall(function() return vis:IsVisible(plot:GetIndex()) end); if ok and type(v)=="boolean" then return v end end
local function currentOwner(plot,visible) if visible~=true then return nil end; local ok,v=pcall(function() return plot:GetOwner() end); if ok and type(v)=="number" and v==v and v>=-1 and v<=63 and v==math.floor(v) then return v end end
local function currentYield(plot,kind) local ok,v=pcall(function() return plot:GetYield(kind) end); if ok and type(v)=="number" and v==v and math.abs(v)<math.huge then return v end end
"""

_SETTLE_SCORE_BODY = """local tooClose=false
for _,city in ipairs(allCities) do if Map.GetPlotDistance(cx,cy,city.x,city.y)<=3 then tooClose=true;break end end
if not tooClose then
    local totalF,totalP,dynamicTiles,visibleTiles,foodTiles,prodTiles,resourceTiles,resList=0,0,0,0,0,0,0,{}
    for ry=-3,3 do for rx=-3,3 do
        local tx,ty=cx+rx,cy+ry; local tPlot=Map.GetPlot(tx,ty)
        if tPlot and Map.GetPlotDistance(cx,cy,tx,ty)<=3 and vis:IsRevealed(tPlot:GetIndex()) then
            dynamicTiles=dynamicTiles+1
            if currentVisibility(tPlot)==true then
                visibleTiles=visibleTiles+1; local food,prod=currentYield(tPlot,0),currentYield(tPlot,1)
                if food~=nil then totalF=totalF+food; foodTiles=foodTiles+1 end; if prod~=nil then totalP=totalP+prod; prodTiles=prodTiles+1 end
                local ok,rIdx=pcall(function() return knownResourceIndex(me,tPlot) end)
                if ok and rIdx~=nil then if rIdx<0 then resourceTiles=resourceTiles+1 else
                    local rE=GameInfo.Resources[rIdx]; if rE and type(rE.ResourceType)=="string" then
                        resourceTiles=resourceTiles+1; resList[#resList+1]=(classPrefix[rE.ResourceClassType] or "?")..":"..rE.ResourceType:gsub("RESOURCE_","")
                    end end end
            end
        end
    end end
    local waterType=cPlot:IsFreshWater() and "fresh" or (cPlot:IsCoastalLand() and "coast" or "none")
    local defScore=(cPlot:IsHills() and 2 or 0)+(cPlot:IsRiver() and 1 or 0)
    for ady=-1,1 do for adx=-1,1 do if adx~=0 or ady~=0 then
        local ap=Map.GetPlot(cx+adx,cy+ady); if ap and vis:IsRevealed(ap:GetIndex()) and ap:IsHills() and Map.GetPlotDistance(cx,cy,cx+adx,cy+ady)==1 then defScore=defScore+1 end
    end end end
    local loyalty=loyaltyWarnings and tonumber(loyaltyWarnings[cPlot:GetIndex()])
    if loyalty and (loyalty~=loyalty or math.abs(loyalty)==math.huge) then loyalty=nil end
    candidates[#candidates+1]={x=cx,y=cy,score=0,f=foodTiles==dynamicTiles and totalF or nil,p=prodTiles==dynamicTiles and totalP or nil,
        water=waterType,def=defScore,res=table.concat(resList,","),loy=loyalty,known=resourceTiles==dynamicTiles,owner=centerOwner,
        visible=centerVisible,dynamic=dynamicTiles,current=visibleTiles,foodCount=foodTiles,prodCount=prodTiles,resCount=resourceTiles,
        foodSubtotal=foodTiles>0 and totalF or nil,prodSubtotal=prodTiles>0 and totalP or nil}
end
"""


def _settle_output(limit: int) -> str:
    return end_lua("""local function wire(v) if v==nil then return '?' end; if type(v)=='number' then return string.format('%.17g',v) end; return tostring(v) end
for i=1,#candidates do local c=candidates[i]; print("SETTLE|"..c.x..","..c.y.."|"..c.score.."|"..wire(c.f).."|"..wire(c.p).."|"..c.water.."|"..c.def.."|"..c.res.."|"..wire(c.loy).."|"..wire(c.known).."|"..wire(c.owner).."|"..wire(c.visible).."|"..c.dynamic.."|"..c.current.."|"..c.foodCount.."|"..c.prodCount.."|"..c.resCount.."|"..wire(c.foodSubtotal).."|"..wire(c.prodSubtotal)) end
if #candidates==0 then print("NONE") end; print("SETTLE_TOTAL|"..#candidates)""")


_MAP_UNIT_SIGHTINGS = """
local me=Game.GetLocalPlayer()
local vis=PlayersVisibility[me]
for pid=0,63 do
 local player=Players[pid]
 if pid~=me and player and player:IsAlive() then
  for _,unit in player:GetUnits():Members() do
   local x,y=unit:GetX(),unit:GetY()
   if x>=0 and y>=0 and vis:IsVisible(x,y) and vis:IsUnitVisible(unit)==true then
    print("MAP_VISIBLE_UNIT|"..pid..","..unit:GetID()..","..x..","..y)
   end
  end
 end
end
"""


def _map_visibility_query(include_units):
    return LUA_TURN_WORLD + end_lua("""
local before=turnWorld()
local ids={}
local resources=Players[Game.GetLocalPlayer()]:GetResources()
for row in GameInfo.Resources() do
    local visible=resources:IsResourceVisible(row.Index)
    assert(type(visible)=="boolean","Native resource visibility unavailable")
    if visible then ids[#ids+1]=tostring(row.Index) end
end
""" + (_MAP_UNIT_SIGHTINGS if include_units else "") + """
if before and turnWorld()==before then print("MAP_RESOURCE_TYPES|"..before.."|"..table.concat(ids,",")) end
""")


async def read_core_map(conn, build, parse, *, include_units=False):
    """GameCore supplies terrain and yields; only InGame exposes resource visibility."""
    probe = [line for line in await conn.execute_write(_map_visibility_query(include_units)) if line != SENTINEL]
    pattern = r"MAP_RESOURCE_TYPES\|(CIVILIZATION_[A-Z0-9_]+\|-?\d+\|\d+\|\d+)\|((?:\d+(?:,\d+)*)?)"
    match = re.fullmatch(pattern, probe[-1]) if probe else None
    if match is None:
        raise ValueError("Native resource visibility unavailable or world changed")
    world, indices = match.groups()
    entries = ",".join(f"[{int(index)}]=true" for index in indices.split(",") if index)
    sightings = []
    for row in probe[:-1]:
        sighting = re.fullmatch(r"MAP_VISIBLE_UNIT\|(\d+,\d+,\d+,\d+)", row)
        if not include_units or sighting is None:
            raise ValueError("Native unit visibility unavailable")
        sightings.append(f'["{sighting[1]}"]=true')
    units = ",".join(sightings)
    lookup = f"""local allowedResources={{{entries}}}
local allowedUnits={{{units}}}
local function visibleMapUnit(owner,unit,x,y)
 return allowedUnits[owner..","..unit:GetID()..","..x..","..y]==true
end
local function knownResourceIndex(_,plot)
 local index=plot:GetResourceType(); if allowedResources[index] then return index end; return -1
end
"""
    # Both observations must refer to the same player, world and turn.
    source = build(lookup).removesuffix(end_lua(""))
    check = f'turnWorld()=="{world}"'
    guarded = LUA_TURN_WORLD + f"if {check} then\n{source}\nend\n"
    rows = await conn.execute_read(guarded + end_lua(f'if {check} then print("MAP_SCOPE_OK") end'))
    rows = [row for row in rows if row != SENTINEL]
    if not rows or rows[-1] != "MAP_SCOPE_OK":
        raise ValueError("World changed while reading map")
    return parse(rows[:-1])


def build_map_area_query(center_x: int, center_y: int, radius: int = 2, *, resource_lookup=_LUA_KNOWN_RESOURCE + _LUA_VISIBLE_UNIT) -> str:
    return LUA_JSON + end_lua(f"""local cx,cy,r={center_x},{center_y},{radius}
local me=Game.GetLocalPlayer(); local vis=PlayersVisibility[me]; local rows,emit=rowSink()
{resource_lookup}{_LUA_UNIT_OWNER_LABEL}
local seen={{}}
for dy=-r,r do for dx=-r,r do
    local plot=Map.GetPlotXYWithRangeCheck(cx,cy,dx,dy,r)
    if plot then
        local x,y,plotIdx=plot:GetX(),plot:GetY(),plot:GetIndex()
        if not seen[plotIdx] and vis:IsRevealed(plotIdx) then
            seen[plotIdx]=true
            local visible=vis:IsVisible(plotIdx); local terrain=GameInfo.Terrains[plot:GetTerrainType()].TerrainType
            local hills,river,coastal=plot:IsHills() and true or false,plot:IsRiver() and true or false,plot:IsCoastalLand() and true or false
            local owner,ownerName=visible and plot:GetOwner() or nil,""
            if owner and owner>=0 then
                local cfg,p=PlayerConfigurations[owner],Players[owner]
                if cfg and p and p:IsAlive() then ownerName=Locale.Lookup(cfg:GetCivilizationShortDescription()); if not p:IsMajor() then ownerName=ownerName..":CS" end
                elseif owner==63 then ownerName="Barbarian" end
            end
            local featureIdx=visible and plot:GetFeatureType() or -1; local feature=featureIdx>=0 and GameInfo.Features[featureIdx].FeatureType or nil
            local resIdx,resource,resourceClass=visible and knownResourceIndex(me,plot) or nil,nil,nil
            if resIdx and resIdx>=0 then local rE=GameInfo.Resources[resIdx]; if rE then resource,resourceClass=rE.ResourceType,rE.ResourceClassType end end
            local impIdx,imp,pillaged=visible and plot:GetImprovementType() or -1,nil,nil
            if visible then pillaged=false end
            if impIdx>=0 then imp=GameInfo.Improvements[impIdx].ImprovementType; pillaged=plot:IsImprovementPillaged() and true or false end
            local freshWater,yields,unitList,visTag=nil,nil,nil,"revealed"
            if visible then
                visTag,freshWater,yields="visible",plot:IsFreshWater() and true or false,A({{}})
                for yi=0,5 do local v=plot:GetYield(yi); assert(v~=nil); yields[yi+1]=v end
                local uParts={{}}
                for i=0,63 do if i~=me and Players[i] and Players[i]:IsAlive() then
                    local units=Players[i]:GetUnits()
                    if units then for _,u in units:Members() do if u:GetX()==x and u:GetY()==y and visibleMapUnit(i,u,x,y) then
                        local e=GameInfo.Units[u:GetType()]; local ut=e and e.UnitType or "UNKNOWN"
                        local lbl=unitOwnerLabel(i)
                        uParts[#uParts+1]=lbl.." "..ut:gsub("UNIT_","")
                    end end end
                end end
                if #uParts>0 then unitList=A(uParts) end
            end
            local myParts,myUnits={{}},Players[me]:GetUnits()
            if myUnits then for _,u in myUnits:Members() do if u:GetX()==x and u:GetY()==y then
                local e=GameInfo.Units[u:GetType()]; myParts[#myParts+1]=(e and e.UnitType or "UNKNOWN"):gsub("UNIT_","")
            end end end
            local myUnitList=#myParts>0 and A(myParts) or nil
            local distIdx=visible and plot:GetDistrictType() or -1; local dInfo=distIdx>=0 and GameInfo.Districts[distIdx] or nil
            local distName=dInfo and dInfo.DistrictType or nil
            local routeType,routePillaged
            if visible then pcall(function()
                routeType=plot:GetRouteType()
                if routeType and routeType>=0 then
                    local damaged=plot:IsRoutePillaged()
                    if type(damaged)=="boolean" then routePillaged=damaged end
                end
            end) end
            local moveCost=visible and 1 or nil
            if visible and terrain~="TERRAIN_OCEAN" and terrain~="TERRAIN_COAST" then
                if plot:IsHills() then moveCost=2 end
                if featureIdx>=0 then local fI=GameInfo.Features[featureIdx]; if fI and fI.MovementChange then moveCost=moveCost+math.max(0,fI.MovementChange) end end
                if routeType and routeType>=0 then
                    if routePillaged==false then moveCost=1 elseif routePillaged==nil then moveCost=nil end
                end
            end
            emit("TILE",x,y,terrain,feature,resource,hills,river,coastal,imp,owner,visTag,freshWater,yields,unitList,myUnitList,resourceClass,pillaged,distName,ownerName~="" and ownerName or nil,routeType,moveCost,routePillaged)
        end
    end
end end
print("MAP_JSON|"..encode({{schema_version=1,rows=rows}}))""")


def build_strategic_map_query(*, resource_lookup=_LUA_KNOWN_RESOURCE) -> str:
    return LUA_JSON + resource_lookup + end_lua("""local me=Game.GetLocalPlayer(); local vis=PlayersVisibility[me]
local rows,emit=rowSink(); local w,h=Map.GetGridSize(); local directions={DirectionTypes.DIRECTION_NORTHEAST,DirectionTypes.DIRECTION_EAST,DirectionTypes.DIRECTION_SOUTHEAST,
 DirectionTypes.DIRECTION_SOUTHWEST,DirectionTypes.DIRECTION_WEST,DirectionTypes.DIRECTION_NORTHWEST}
for _,c in Players[me]:GetCities():Members() do
    local cx,cy,fogDists=c:GetX(),c:GetY(),{}
    for _,direction in ipairs(directions) do
        local px,py,fd=cx,cy,-1
        for distance=1,15 do
            local plot=Map.GetAdjacentPlot(px,py,direction)
            if not plot then fd=-2; break end
            if not vis:IsRevealed(plot:GetIndex()) then fd=distance; break end
            px,py=plot:GetX(),plot:GetY()
        end
        fogDists[#fogDists+1]=fd
    end
    emit("FOG",Locale.Lookup(c:GetName()),cx,cy,A(fogDists))
end
for y=0,h-1 do for x=0,w-1 do local plot=Map.GetPlot(x,y); if plot and vis:IsVisible(plot:GetIndex()) and plot:GetOwner()==-1 then
    local rIdx=knownResourceIndex(me,plot); if rIdx and rIdx>=0 then local res=GameInfo.Resources[rIdx]; if res and res.ResourceClassType~="RESOURCECLASS_BONUS" then
        emit("UNCLAIMED",res.ResourceType,x,y,res.ResourceClassType)
    end end
end end end
print("STRATEGIC_JSON|"..encode({schema_version=1,rows=rows}))""")


def parse_strategic_map_response(lines: list[str]) -> StrategicMapData:
    fog, unclaimed = [], []
    for p in _json_rows(lines, "STRATEGIC_JSON"):
        if p[0] == "FOG" and len(p) == 5: fog.append(FogBoundary(*p[1:5]))
        elif p[0] == "UNCLAIMED" and len(p) == 5: unclaimed.append(UnclaimedResource(*p[1:5]))
    return StrategicMapData(fog, unclaimed)


_FOUNDING_RULES = LUA_CLEAN_BAR + """
local function foundingEligibility(unit)
 local ok,allowed,results=pcall(function()
  return UnitManager.CanStartOperation(unit,UnitOperationTypes.FOUND_CITY,nil,false,OperationResultsTypes.ALL)
 end)
 if ok and type(allowed)=="boolean" then return allowed,results end
end
local function foundingRefusal(unit,results)
 local reason="Native rules refused founding on this tile."
 pcall(function()
  local failures=results[UnitOperationResults.FAILURE_REASONS]
  if type(failures)=="table" and failures[1] then reason=_cleanBar(Locale.Lookup(failures[1])) end
 end)
 local readMoves,moves=pcall(function() return unit:GetMovesRemaining() end)
 if readMoves and moves==0 then reason=reason.." The unit has 0 movement points. Recheck this tile next turn." end
 return reason
end
"""


def build_found_city(unit_index: int) -> str:
    return end_lua(_FOUNDING_RULES + f"""{_lua_get_unit(unit_index)}
local allowed,results=foundingEligibility(unit)
if allowed==nil then
 {_bail("ERR:FOUND_ELIGIBILITY_UNKNOWN|Could not read native founding eligibility. No founding request was submitted.")}
end
if not allowed then {_bail_lua('"ERR:CANNOT_FOUND|"..foundingRefusal(unit,results)')} end
local x,y,originalID=unit:GetX(),unit:GetY(),unit:GetID()
local plot=Map.GetPlot(x,y)
local readCity,isCity=pcall(function() return plot:IsCity() end)
if not readCity or type(isCity)~="boolean" then
 {_bail("ERR:FOUND_ELIGIBILITY_UNKNOWN|Could not establish the founding tile has no city. No founding request was submitted.")}
end
if isCity then {_bail("ERR:FOUND_CITY_ALREADY_EXISTS|No founding request was submitted.")} end
if UnitManager.RequestOperation(unit,UnitOperationTypes.FOUND_CITY)==false then
 {_bail("ERR:OUTCOME_UNKNOWN|Native founding request returned false after entry.")}
end
print("OK:FOUND_REQUESTED|"..x..","..y.."|unit:"..originalID)""")


def build_verify_city_at(x: int, y: int) -> str:
    return end_lua(f'local p=Map.GetPlot({x},{y}); print((p and p:IsCity() and p:GetOwner()==Game.GetLocalPlayer()) and ("OK:CITY_EXISTS|owner:"..p:GetOwner()) or "OK:NO_CITY")')


def _observed_city_owner(lines: list[str]) -> int | None:
    witnesses = [line.removeprefix("OK:") for line in lines
                 if line.removeprefix("OK:").startswith(("CITY_EXISTS", "NO_CITY", "ERR:"))]
    if len(witnesses) == 1 and (match := re.fullmatch(r"CITY_EXISTS\|owner:([0-9]+)(?:\|city:[0-9]+)?", witnesses[0])):
        return int(match[1])
    return None


def parse_verify_city_at(lines: list[str]) -> bool:
    return _observed_city_owner(lines) is not None


def build_settle_advisor_query(unit_index: int) -> str:
    return _FOUNDING_RULES + LUA_GAME_TERMINAL + f"""{_lua_get_unit(unit_index)}
local rule=GameInfo.Units[unit:GetType()]
local canFound=rule and rule.FoundCity
if canFound==false or canFound==0 then {_bail("ERR:UNIT_CANNOT_FOUND_CITY")} end
if canFound~=true and canFound~=1 then {_bail("ERR:FOUNDING_CAPABILITY_UNKNOWN")} end
local sx,sy,vis=unit:GetX(),unit:GetY(),PlayersVisibility[me]
-- UnitPanel exposes FEATURE_TYPE for the selected tile only. Nearby terrain
-- candidates cannot establish legality or removal effects at a future site.
local status,detail="unknown",""
local known,finished=pcall(gameTerminal,me)
if known and not finished then
 local allowed,results=foundingEligibility(unit)
 if allowed==false then status="ineligible"; detail=foundingRefusal(unit,results)
 elseif allowed==true then
  status="eligible"
  local ok,feature=pcall(function()
   local key=assert(UnitOperationResults.FEATURE_TYPE)
   local index=results[key]
   if index==nil then return "" end
   return GameInfo.Features[index].FeatureType
  end)
  detail=ok and type(feature)=="string" and _cleanBar(feature) or "?"
 end
elseif known then status="game over" end
print("FOUND_HERE|"..unit:GetID().."|"..sx..","..sy.."|"..status.."|"..detail)
{_SETTLE_PREAMBLE}
local seen={{}}
for dy=-5,5 do for dx=-5,5 do
    local cPlot=Map.GetPlot(sx+dx,sy+dy)
    if cPlot and not seen[cPlot:GetIndex()] then
      seen[cPlot:GetIndex()]=true
      local cx,cy=cPlot:GetX(),cPlot:GetY()
      if Map.GetPlotDistance(sx,sy,cx,cy)<=5 and vis:IsVisible(cPlot:GetIndex()) and not cPlot:IsWater() and not cPlot:IsMountain() then
        local centerVisible=true; local centerOwner=currentOwner(cPlot,centerVisible)
        if centerOwner==nil or centerOwner==-1 then {_SETTLE_SCORE_BODY} end
      end
    end
end end
{_settle_output(5)}"""


def build_global_settle_scan(center_x=None, center_y=None, radius=None) -> str:
    region = (center_x, center_y, radius)
    if any(v is not None for v in region):
        if any(type(v) is not int for v in region) or not 0 <= radius <= 20:
            raise ValueError("center_x, center_y and radius (0..20) must be provided together")
        guard = f"Map.GetPlotDistance(cx,cy,{center_x},{center_y})<={radius}"
        validate = f'if Map.GetPlot({center_x},{center_y})==nil then {_bail("ERR:INVALID_CENTER")} end'
    else:
        guard, validate = "true", ""
    return f"""local me=Game.GetLocalPlayer(); local vis,pTech=PlayersVisibility[me],Players[me]:GetTechs(); local w,h=Map.GetGridSize()
{validate}
{_SETTLE_PREAMBLE}
for y=0,h-1 do for x=0,w-1 do
    local cx,cy=x,y; local cPlot=Map.GetPlot(cx,cy)
    if cPlot and {guard} and vis:IsRevealed(cPlot:GetIndex()) and not cPlot:IsWater() and not cPlot:IsMountain() then
        local centerVisible=currentVisibility(cPlot); local centerOwner=currentOwner(cPlot,centerVisible)
        if centerOwner==nil or centerOwner==-1 then {_SETTLE_SCORE_BODY} end
    end
end end
{_settle_output(10)}"""


_LUA_STOCK = LUA_JSON + LUA_INT + r'''
local rows,emit=rowSink()
local function stock(pRes,idx,name)
 local imported=pRes:GetResourceImportPerTurn(idx)
 local base,bonus=pRes:GetResourceAccumulationPerTurn(idx),pRes:GetBonusResourcePerTurn(idx)
 local unit,power=pRes:GetUnitResourceDemandPerTurn(idx),pRes:GetPowerResourceDemandPerTurn(idx)
 local ok,reserved=pcall(function()return pRes:GetReservedResourceAmount(idx)end)
 if not ok or not integer(reserved) or reserved<0 then reserved=nil end
 local income,usage
 if integer(base) and integer(bonus) and integer(imported) then income=base+bonus+imported end
 if integer(unit) and integer(power) and unit>=0 and power>=0 then usage=unit+power end
 emit("STOCKPILE",name,pRes:GetResourceAmount(idx),pRes:GetResourceStockpileCap(idx),income,usage,imported,reserved)
end
'''


def build_empire_resources_query() -> str:
    return _LUA_STOCK + _LUA_KNOWN_RESOURCE + LUA_RESOURCE_FACTS + end_lua("""local me=Game.GetLocalPlayer(); local vis,pRes=PlayersVisibility[me],Players[me]:GetResources()
local resourceObservationKnown=true
local function emitResourceFacts(scope,plot,f) emit("RESOURCE_DETAIL",scope,plot:GetX(),plot:GetY(),f.owner_id,f.visible_now,f.improvement_type,f.pillaged,f.work_unit) end
local classMap={RESOURCECLASS_STRATEGIC="strategic",RESOURCECLASS_LUXURY="luxury",RESOURCECLASS_BONUS="bonus",RESOURCECLASS_ARTIFACT="artifact"}
for row in GameInfo.Resources() do
    local ok,visible=pcall(function() return pRes:IsResourceVisible(row.Index) end); if not ok or type(visible)~="boolean" then resourceObservationKnown=false end
    if ok and visible==true then
        local cls,rName=classMap[row.ResourceClassType],row.ResourceType:gsub("RESOURCE_","")
        if cls=="strategic" then
            stock(pRes,row.Index,rName)
        elseif cls=="luxury" then
            local amt=pRes:GetResourceAmount(row.Index)
            if not integer(amt) or amt<0 then resourceObservationKnown=false
            elseif amt>0 then emit("LUXURY_OWNED",rName,amt) end
        end
    end
end
local myCities,seen={},{}; for _,c in Players[me]:GetCities():Members() do myCities[#myCities+1]={name=Locale.Lookup(c:GetName()),x=c:GetX(),y=c:GetY()} end
local mapW,mapH=Map.GetGridSize()
for x=0,mapW-1 do for y=0,mapH-1 do local plot=Map.GetPlot(x,y); if plot and plot:GetOwner()==me then
    local rIdx=knownResourceIndex(me,plot); if rIdx==nil then resourceObservationKnown=false end
    if rIdx and rIdx>=0 then
        local rE=GameInfo.Resources[rIdx]; local f=resourcePlotFacts(me,plot,rE); local improved=nil
        if f.improvement_type~=nil then improved=f.improvement_type~="NONE" end
        emit("OWNED",(rE.ResourceType:gsub("RESOURCE_","")),classMap[rE.ResourceClassType] or "unknown",improved,x,y); emitResourceFacts("owned",plot,f); seen[x..","..y]=true
    end
end end end
for _,city in ipairs(myCities) do for dy=-5,5 do for dx=-5,5 do
    local tPlot=Map.GetPlot(city.x+dx,city.y+dy)
    if tPlot then
        local tx,ty=tPlot:GetX(),tPlot:GetY()
        local key=tx..","..ty
        if not seen[key] and vis:IsRevealed(tPlot:GetIndex()) and tPlot:GetOwner()~=me then
        local rIdx=knownResourceIndex(me,tPlot); if rIdx==nil then resourceObservationKnown=false end
        if rIdx and rIdx>=0 then
            local rE=GameInfo.Resources[rIdx]; local consumable=rE.ResourceClassType=="RESOURCECLASS_BONUS" or resourceWorkUnit(rE)=="UNIT_ARCHAEOLOGIST"
            if not consumable or vis:IsVisible(tPlot:GetIndex()) then
                local nearest,dist=nil,math.huge; for _,c in ipairs(myCities) do local d=Map.GetPlotDistance(c.x,c.y,tx,ty); if d<dist then nearest,dist=c,d end end
                if dist<=5 then emit("NEARBY",(rE.ResourceType:gsub("RESOURCE_","")),classMap[rE.ResourceClassType] or "unknown",tx,ty,nearest.name,dist); emitResourceFacts("nearby",tPlot,resourcePlotFacts(me,tPlot,rE)); seen[key]=true end
            end
        end
    end
end end end end
print("EMPIRE_JSON|"..encode({schema_version=2,rows=rows,row_count=#rows})); print("RESOURCE_SCAN|true|"..tostring(resourceObservationKnown))""")


def build_advice_query(query: str, city_id: int | None) -> str:
    """Native placement arrays and builder readiness can survive a score defeat."""
    if city_id is not None and (type(city_id) is not int or city_id < 0):
        raise ValueError("Invalid city id")
    return _LUA_ACTION_SCOPE + LUA_GAME_TERMINAL + end_lua(f"""
local owner=Game.GetLocalPlayer()
local scope={{owner=owner,turn=Game.GetCurrentGameTurn(),civ=PlayerConfigurations[owner]:GetCivilizationTypeName(),
 seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")}}
local requested={city_id if city_id is not None else 'nil'}
local function current()
 local known,finished=pcall(gameTerminal,owner)
 if not known then print("ERR:OUTCOME_UNKNOWN|Cannot establish whether the game is active");return false end
 if finished then print("ERR:GAME_OVER|No current actions after the game has ended");return false end
 if requested then
  local city=CityManager.GetCity(owner,requested%65536)
  if not city then print("ERR:CITY_NOT_FOUND");return false end
  if city:GetID()~=requested then print("ERR:CITY_ID_CHANGED");return false end
  if city:GetOwner()~=owner then print("ERR:CITY_NOT_OWNED");return false end
 end
 if not sameScope(scope) then print("ERR:ADVICE_SCOPE_UNKNOWN");return false end
 return true
end
local function collect()
{query}
end
if current() then
 collect()
 if current() then print("ADVICE_VERIFIED") end
end""")


def _placement_targets(call_lua: str, plots_key: str, *, allow_empty: bool = False) -> str:
    label = "Native purchasable tiles unavailable" if allow_empty else "Native placement"
    no_targets = f"ERR:NO_TARGETS|{label}" if allow_empty else "ERR:NO_TARGETS|No valid placement targets found"
    bad_targets = f"ERR:TARGETS_UNKNOWN|{label}" if allow_empty else f"ERR:TARGETS_UNKNOWN|{label} result is unavailable"
    bad_plots = f"ERR:TARGETS_UNKNOWN|{label}" if allow_empty else f"ERR:TARGETS_UNKNOWN|{label} plots are unavailable"
    empty_clause = "if indices==nil then indices={} end" if allow_empty else f'if indices==nil or #indices==0 then {_bail("ERR:NO_TILES|No valid placement tiles found")} end'
    return LUA_DENSE_LEN + LUA_INT + f"""local targets={call_lua}
if targets==nil then {_bail(no_targets)} end; if type(targets)~="table" then {_bail(bad_targets)} end
local indices=targets[{plots_key}]
if indices~=nil then
 if not _denseLen(indices) then {_bail(bad_plots)} end
 for _,id in ipairs(indices) do if not integer(id) or id<0 then {_bail(bad_plots)} end end
end
{empty_clause}"""


_PLACEMENT_CONTENTS = _LUA_KNOWN_RESOURCE + """
local function placementContents(me,plot)
    local function name(index,rows,key)
        if index==-1 then return "none" end
        local row=index and rows and rows[index]
        return row and row[key] or "unknown"
    end
    return name(knownResourceIndex(me,plot),GameInfo.Resources,"ResourceType"),
           name(plot:GetImprovementType(),GameInfo.Improvements,"ImprovementType")
end
"""


def build_district_advisor_query(city_id: int, district_type: str) -> str:
    if not re.fullmatch(r"DISTRICT_[A-Z0-9_]+", district_type):
        raise ValueError("district_type must be a DISTRICT_ identifier")
    return LUA_CLEAN_BAR + _PLACEMENT_CONTENTS + end_lua(f"""{_lua_get_city(city_id)}
local me=Game.GetLocalPlayer(); local dist=GameInfo.Districts["{district_type}"]
if dist==nil then {_bail(f"ERR:DISTRICT_NOT_FOUND|{district_type}")} end
if pCity:GetOwner()~=me then {_bail("ERR:CITY_NOT_OWNED")} end
if pCity:GetBuildQueue():CanProduce(dist.Hash,true)~=true then {_bail(f"ERR:CANNOT_PRODUCE|{district_type} cannot be produced in this city")} end
-- Placement targets omit occupied sites. For repeatable district types a
-- damaged instance does not rule out additional builds on new tiles.
{LUA_BUILD_PERMISSION}
{_production_head("DISTRICT", district_type)}
local head
if bq:GetCurrentProductionTypeHash()==dist.Hash then
 head=productionHead()
 if not head or not head.Location then {_bail("ERR:TARGETS_UNKNOWN|Inconsistent district queue")} end
end
local function existingSite(d)
  local complete=d:IsComplete()
  if type(complete)~="boolean" then return nil end
  if not complete then return "DRESUME" end
  if dist.OnePerCity==true or head then
   local damaged=d:IsPillaged()
   if type(damaged)~="boolean" then return nil end
   if damaged then return "DREPAIR" end
  end
  return false
end
local candidate,ambiguous
for _,d in pCity:GetDistricts():Members() do
 if d:GetType()==dist.Index and d:GetOwner()==me then
  local x,y=d:GetX(),d:GetY()
  if not head or head.Location.x==x and head.Location.y==y then
   local tag=existingSite(d)
   if tag==nil then {_bail("ERR:TARGETS_UNKNOWN|Cannot verify district condition")} end
   if tag then
    if candidate then ambiguous=true end
    candidate={{x=x,y=y,tag=head and "DACTIVE" or tag}}
   end
  end
 end
end
if ambiguous or head and not candidate then {_bail("ERR:TARGETS_UNKNOWN|Cannot identify a unique district site")} end
if candidate then
 local x,y,tag=candidate.x,candidate.y,candidate.tag
 if not integer(x) or not integer(y) or x<0 or y<0 then {_bail("ERR:TARGETS_UNKNOWN|Invalid district site")} end
 if not head then
  local ok,allowed=pcall(buildPermission,pCity,CityOperationTypes.PARAM_DISTRICT_TYPE,dist.Hash,x,y)
  if not ok or type(allowed)~="boolean" then {_bail("ERR:TARGETS_UNKNOWN|Cannot verify existing district order")} end
  if not allowed then {_bail_lua('"ERR:CANNOT_START|Cannot start work on the existing district at ("..x..","..y..") now"')} end
 end
 print(tag.."|"..x..","..y);print(tag.."_TOTAL|1");print("{SENTINEL}");return
end
{_placement_targets(f'CityManager.GetOperationTargets(pCity,CityOperationTypes.BUILD,{{[CityOperationTypes.PARAM_DISTRICT_TYPE]=dist.Hash}})', 'CityOperationResults.PLOTS')}
local function adj(plot,name)
    local info=GameInfo.Yields and GameInfo.Yields[name]
    local ok,v=pcall(function() return plot:GetAdjacencyYield(me,pCity:GetID(),dist.Index,info.Index) end)
    if ok and type(v)=="number" and v==v and math.abs(v)<math.huge then return v end
end
local function val(v) return v==nil and "?" or string.format("%.17g",v) end
for _,pIdx in ipairs(indices) do
    local plot=Map.GetPlotByIndex(pIdx); if not plot then {_bail("ERR:TARGETS_UNKNOWN|A native placement plot could not be read")} end
    local s,p,g,f,c,food=adj(plot,"YIELD_SCIENCE"),adj(plot,"YIELD_PRODUCTION"),adj(plot,"YIELD_GOLD"),adj(plot,"YIELD_FAITH"),adj(plot,"YIELD_CULTURE"),adj(plot,"YIELD_FOOD")
    local total=(s and p and g and f and c and food) and (s+p+g+f+c+food) or nil
    local tI,fI=GameInfo.Terrains[plot:GetTerrainType()],GameInfo.Features[plot:GetFeatureType()]
    local terrain=(tI and Locale.Lookup(tI.Name) or "unknown")..(plot:IsHills() and " Hills" or "")..(fI and (" "..Locale.Lookup(fI.Name)) or "")
    local resource,improvement=placementContents(me,plot)
    print("DPLOT|"..plot:GetX()..","..plot:GetY().."|"..val(s).."|"..val(p).."|"..val(g).."|"..val(f).."|"..val(c).."|"..val(total).."|".._cleanBar(terrain).."|"..val(food).."|"..resource.."|"..improvement)
end
print("DPLOT_TOTAL|"..#indices)""")


def build_wonder_advisor_query(city_id: int, wonder_name: str) -> str:
    if not re.fullmatch(r"BUILDING_[A-Z0-9_]+", wonder_name):
        raise ValueError("wonder_name must be a BUILDING_ identifier")
    return _PLACEMENT_CONTENTS + end_lua(f"""{_lua_get_city(city_id)}
local brow=GameInfo.Buildings["{wonder_name}"]
if brow==nil then {_bail(f"ERR:WONDER_NOT_FOUND|{wonder_name}")} end
if pCity:GetOwner()~=me then {_bail("ERR:CITY_NOT_OWNED")} end
if brow.IsWonder~=true and brow.IsWonder~=1 then {_bail(f"ERR:NOT_A_WONDER|{wonder_name} is not a wonder")} end
local queue=pCity:GetBuildQueue()
if queue:CanProduce(brow.Hash,true)~=true then {_bail(f"ERR:CANNOT_PRODUCE|{wonder_name} cannot be produced in this city")} end
local known,placed=pcall(function() return queue:HasBeenPlaced(brow.Hash) end)
if not known or type(placed)~="boolean" then {_bail("ERR:TARGETS_UNKNOWN|Wonder placement status unavailable")} end
if placed then
 {_production_head("BUILDING", wonder_name)}
 if queue:GetCurrentProductionTypeHash()==brow.Hash then
  if not productionHead() then {_bail("ERR:TARGETS_UNKNOWN|Inconsistent wonder queue")} end
  print("WACTIVE");print("{SENTINEL}");return
 end
 if queue:CanProduce(brow.Hash,false,true)~=true then {_bail("ERR:CANNOT_START|Cannot resume this wonder now")} end
 {LUA_BUILD_PERMISSION}
 local ok,allowed=pcall(buildPermission,pCity,CityOperationTypes.PARAM_BUILDING_TYPE,brow.Hash)
 if not ok or type(allowed)~="boolean" then {_bail("ERR:TARGETS_UNKNOWN|Cannot verify wonder order")} end
 if not allowed then {_bail("ERR:CANNOT_START|Cannot resume this wonder now")} end
 print("WRESUME");print("{SENTINEL}");return
end
{_placement_targets(f'CityManager.GetOperationTargets(pCity,CityOperationTypes.BUILD,{{[CityOperationTypes.PARAM_BUILDING_TYPE]=brow.Hash}})', 'CityOperationResults.PLOTS')}
for _,pIdx in ipairs(indices) do
    local plot=Map.GetPlotByIndex(pIdx); if not plot then {_bail("ERR:TARGETS_UNKNOWN|A native placement plot could not be read")} end
    local tI,fI=GameInfo.Terrains[plot:GetTerrainType()],GameInfo.Features[plot:GetFeatureType()]
    local resName,impName=placementContents(me,plot)
    print("WPLOT|"..plot:GetX()..","..plot:GetY().."|"..(tI and tI.TerrainType or "?").."|"..(fI and fI.FeatureType or "none").."|"..tostring(plot:IsRiver()).."|"..tostring(plot:IsCoastalLand()).."|"..resName.."|"..impName.."|0")
end
print("WPLOT_TOTAL|"..#indices)""")


def build_purchasable_tiles_query(city_id: int) -> str:
    targets = 'CityManager.GetCommandTargets(city,CityCommandTypes.PURCHASE,{[CityCommandTypes.PARAM_PLOT_PURCHASE]=1})'
    return _LUA_KNOWN_RESOURCE + LUA_TILE_PURCHASE_FACTS + end_lua(f"""{_lua_get_city(city_id)}
local city=pCity
local cityX,cityY=city:GetX(),city:GetY()
{_placement_targets(targets, 'CityCommandResults.PLOTS', allow_empty=True)}
local function locate(index)
    local plot=Map.GetPlotByIndex(index);if not plot then return end
    local x,y=plot:GetX(),plot:GetY()
    local at=integer(x) and integer(y) and x>=0 and y>=0 and Map.GetPlot(x,y)
    if at and plot:GetIndex()==index and at:GetIndex()==index and at:GetX()==x and at:GetY()==y
        and plot:GetOwner()==-1 and at:GetOwner()==-1 then return plot,x,y end
end
local quotes,rows={{}},{{}}
local clsMap={{RESOURCECLASS_STRATEGIC="strategic",RESOURCECLASS_LUXURY="luxury",RESOURCECLASS_BONUS="bonus"}}
local function wire(v) if v==nil then return "?" end; if type(v)=="number" then return string.format("%.17g",v) end; return (tostring(v):gsub("|","/")) end
for _,index in ipairs(indices) do
    local plot,x,y=locate(index)
    if not plot or quotes[index] then {_bail("ERR:TARGETS_UNKNOWN|Purchase plot changed or already owned")} end
    local cost,balance,allowed,reason=tilePurchaseQuote(city,me,plot)
    quotes[index]={{x=x,y=y,cost=cost,balance=balance,allowed=allowed}}
    local info=GameInfo.Terrains[plot:GetTerrainType()]; local terrain=(info and Locale.Lookup(info.Name) or "unknown")..(plot:IsHills() and " Hills" or "")
    local resource,class,res="","",knownResourceIndex(me,plot)
    if res==nil then resource="unknown" elseif res>=0 then local r=GameInfo.Resources[res]; if r then resource,class=Locale.Lookup(r.Name),clsMap[r.ResourceClassType] or "unknown" else resource="unknown" end end
    rows[#rows+1]=("PTILE|"..x..","..y.."|"..wire(cost).."|"..wire(terrain).."|"..wire(resource).."|"..wire(class).."|"..wire(balance).."|"..wire(allowed).."|"..reason)
end
-- A later CanStartCommand can invalidate an earlier tile. Compare by
-- plot index, so native list reordering alone is harmless.
city=CityManager.GetCity(me,{city_id}%65536)
if not city or city:GetOwner()~=me or city:GetID()~={city_id} or city:GetX()~=cityX or city:GetY()~=cityY then
    {_bail("ERR:CITY_ID_CHANGED")}
end
local latest={targets}
if type(latest)~="table" then {_bail("ERR:TARGETS_UNKNOWN|Purchase list unavailable")} end
local currentPlots=latest[CityCommandResults.PLOTS]
if currentPlots==nil then currentPlots={{}} end
if _denseLen(currentPlots)~=#rows then {_bail("ERR:TARGETS_UNKNOWN|Purchase list changed")} end
for _,index in ipairs(currentPlots) do
    local q=quotes[index]
    if not q then {_bail("ERR:TARGETS_UNKNOWN|Purchase list changed")} end
    local plot,x,y=locate(index)
    if not plot or q.x~=x or q.y~=y then {_bail("ERR:TARGETS_UNKNOWN|Purchase plot changed")} end
    local cost,balance,allowed=tilePurchaseQuote(city,me,plot)
    if cost~=q.cost or balance~=q.balance or allowed~=q.allowed then {_bail("ERR:TARGETS_UNKNOWN|Purchase terms changed")} end
    quotes[index]=nil
end
if not tilePurchaseWindow(me) then {_bail("ERR:TARGETS_UNKNOWN|Tile purchase window unavailable")} end
for _,row in ipairs(rows) do print(row) end
print("PTILE_TOTAL|"..#rows)""")


def _json_rows(lines: list[str], prefix: str, ignore=()) -> list[list]:
    return decode_rows([line for line in lines if not line.startswith(ignore)], prefix)


def _float(value) -> float | None:
    try: n = float(value); return n if math.isfinite(n) else None
    except (IndexError, TypeError, ValueError): return None


def _map_tile(values: list) -> TileInfo:
    if len(values) not in (21, 22): raise ValueError("Malformed native map tile row")
    if len(values) == 22 and values[21] is not None and type(values[21]) is not bool:
        raise ValueError("Malformed route damage flag")
    values = list(values)
    if values[12] is not None:
        try:
            if len(values[12]) != 6: raise ValueError("Malformed native map yields")
            values[12] = tuple(float(v) for v in values[12])
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Invalid native map yields") from exc
        if not all(math.isfinite(v) for v in values[12]): raise ValueError("Nonfinite native map yield")
    if isinstance(values[15], str) and values[15].startswith("RESOURCECLASS_"):
        values[15] = values[15].removeprefix("RESOURCECLASS_").lower()
    else:
        values[15] = None
    return TileInfo(*values)


def parse_map_response(lines: list[str]) -> list[TileInfo]:
    return [_map_tile(row[1:]) for row in _json_rows(lines, "MAP_JSON") if row[0] == "TILE"]


def _matches_founder(unit_id: int, requested: int) -> bool:
    return unit_id == requested if requested >= 65536 else unit_id % 65536 == requested


def parse_founding_preview(row: str, requested: int) -> str:
    match = re.fullmatch(r"FOUND_HERE\|([0-9]+)\|([0-9]+,[0-9]+)\|(eligible|ineligible|unknown|game over)\|([^|]*)", row)
    if not match or not _matches_founder(int(match[1]), requested):
        return "Current tile founding eligibility unknown."
    uid, tile, status, detail = match.groups()
    preview = f"Founding at ({tile}) [unit:{uid}]: {status}."
    if status == "eligible" and detail:
        if re.fullmatch(r"FEATURE_[A-Z0-9_]+", detail):
            return preview + f" Founding would remove {detail}."
        return preview + " Feature removal unknown."
    return preview + " " + detail if status == "ineligible" and detail else preview


def parse_settle_advisor_response(lines: list[str]) -> list[SettleCandidate]:
    candidates = []
    records = [line for line in lines if line != SENTINEL]
    # The local scan prefixes its terrain rows with a separate current-tile check.
    if records and records[0].startswith("FOUND_HERE|"):
        records = records[1:]
    total = re.fullmatch(r"SETTLE_TOTAL\|([0-9]+)", records[-1]) if records else None
    if total is None: raise ValueError("Native settlement scan incomplete; candidate total unknown")
    body = records[:-1]
    if body == ["NONE"] and int(total[1]) == 0: return []
    if not body or len(body) != int(total[1]):
        raise ValueError("Native settlement scan incomplete; candidate count mismatch")
    for line in body:
        p = line.split("|")
        if p[0] != "SETTLE" or len(p) != 19:
            raise ValueError("Native settlement scan incomplete; malformed candidate")
        xs, ys = p[1].split(",")
        res = [r for r in p[7].split(",") if r] if p[7] else []
        num = lambda i: _float(p[i]) if i < len(p) else None
        cnt = lambda i: int(v) if (v := num(i)) is not None and v >= 0 and v.is_integer() else None
        owner = num(10)
        candidates.append(SettleCandidate(
            x=int(xs), y=int(ys), score=float(p[2]), total_food=num(3), total_prod=num(4), water_type=p[5], resources=res,
            defense_score=int(p[6]), luxury_count=sum(1 for r in res if r.startswith("L:")),
            strategic_count=sum(1 for r in res if r.startswith("S:")), loyalty_pressure=num(8),
            resource_visibility_known=_BOOL.get(p[9]) if len(p) > 9 else None,
            owner_id=int(owner) if owner is not None and -1 <= owner <= 63 and owner.is_integer() else None,
            visible_now=_BOOL.get(p[11]) if len(p) > 11 else None, dynamic_tiles_total=cnt(12), current_visible_tiles=cnt(13),
            food_observed_tiles=cnt(14), production_observed_tiles=cnt(15), resource_observed_tiles=cnt(16),
            observed_food_subtotal=num(17), observed_prod_subtotal=num(18),
        ))
    return candidates


def build_stockpile_query() -> str:
    return _LUA_STOCK + end_lua("""local pRes=Players[Game.GetLocalPlayer()]:GetResources()
for row in GameInfo.Resources() do
    if row.ResourceClassType=="RESOURCECLASS_STRATEGIC" then
        local visible=pRes:IsResourceVisible(row.Index)
        if visible==true then stock(pRes,row.Index,(row.ResourceType:gsub("^RESOURCE_","")))
        elseif visible~=false then emit("VISIBILITY_UNKNOWN") end
    end
end
print("STOCKPILE_JSON|"..encode({schema_version=2,rows=rows,row_count=#rows}))""")


def _resource_name(name):
    return isinstance(name, str) and re.fullmatch(r"[A-Z0-9_]+", name)


def _stockpile(parts, seen):
    if (len(parts) not in (7, 8) or parts[0] != "STOCKPILE" or not _resource_name(parts[1])
            or parts[1] in seen or not valid_cells(parts[2:7], "iiiii")
            or min(parts[2], parts[3], parts[5], parts[6]) < 0
            or (len(parts) == 8 and parts[7] is not None and (type(parts[7]) is not int or parts[7] < 0))):
        raise ValueError("Invalid or repeated strategic stockpile")
    seen.add(parts[1])
    return ResourceStockpile(*parts[1:])


def parse_stockpile_response(lines: list[str]) -> list[ResourceStockpile]:
    seen = set()
    return [_stockpile(row, seen) for row in decode_rows(lines, "STOCKPILE_JSON")]


def _resource_detail(fields):
    if not valid_cells(fields, "NBSBS"):
        raise ValueError("Malformed resource plot details")
    owner, visible, improvement, pillaged, work = fields
    if (owner is not None and (type(owner) is not int or not -1 <= owner <= 63)
            or improvement is not None and not re.fullmatch(r"NONE|IMPROVEMENT_[A-Z0-9_]+", improvement)
            or improvement == "NONE" and pillaged is True
            or work not in (None, *BUILDER_TYPES, "UNIT_ARCHAEOLOGIST")):
        raise ValueError("Invalid resource owner, facility or work unit")
    return dict(owner_id=owner, visible_now=visible, improvement_type=improvement, pillaged=pillaged, work_unit=work)


def parse_empire_resources_response(lines: list[str]) -> tuple[list[ResourceStockpile], list[OwnedResource], list[NearbyResource], dict[str, int]]:
    stockpiles, owned, nearby, luxuries = [], [], [], {}
    seen, plots, details = set(), {}, {}
    for p in _json_rows(lines, "EMPIRE_JSON", ignore=("RESOURCE_SCAN|",)):
        tag = p[0]
        if tag == "STOCKPILE":
            stockpiles.append(_stockpile(p, seen))
        elif tag == "LUXURY_OWNED":
            if not valid_cells(p[1:], "si") or not _resource_name(p[1]) or p[2] <= 0 or p[1] in seen:
                raise ValueError("Invalid or repeated luxury amount")
            seen.add(p[1])
            luxuries[p[1]] = p[2]
        elif tag in ("OWNED", "NEARBY"):
            local = tag == "OWNED"
            if (not valid_cells(p[1:], "ssBii" if local else "ssiisi") or not _resource_name(p[1])
                    or p[2] not in ("strategic", "luxury", "bonus", "artifact", "unknown")
                    or not local and (not p[5].strip() or not 0 <= p[6] <= 5)):
                raise ValueError("Invalid resource tile or nearest city")
            xy = tuple(p[4:6] if local else p[3:5])
            if min(xy) < 0 or xy in plots:
                raise ValueError("Invalid or repeated resource tile")
            plots[xy] = p
        elif tag == "RESOURCE_DETAIL":
            if len(p) != 9 or not valid_cells(p[1:4], "sii") or p[1] not in ("owned", "nearby"):
                raise ValueError("Malformed resource detail key")
            key = tuple(p[1:4])
            if key in details:
                raise ValueError("Repeated resource plot details")
            detail = _resource_detail(p[4:])
            if p[1] == "nearby" and p[5] is not True and any(p[k] is not None for k in (4, 6, 7)):
                raise ValueError("Fogged foreign resource discloses current plot details")
            details[key] = detail
        else:
            raise ValueError("Unknown resource row")
    for xy, p in plots.items():
        detail = details.pop((p[0].lower(), *xy), None)
        if detail is None:
            raise ValueError("Missing resource plot details")
        if p[0] == "OWNED":
            facility = detail["improvement_type"]
            if p[3] is not (None if facility is None else facility != "NONE"):
                raise ValueError("Conflicting resource improvement status")
            owned.append(OwnedResource(*p[1:], **detail))
        else:
            nearby.append(NearbyResource(*p[1:], **detail))
    if details:
        raise ValueError("Unmatched resource plot details")
    return stockpiles, owned, nearby, luxuries


def _placement_rows(lines: list[str], tag: str, width: int):
    records = [line for line in lines if line != SENTINEL]
    # The native query reports zero targets separately as ERR:NO_TILES.
    if len(records) < 2 or records[-1] != f"{tag}_TOTAL|{len(records)-1}":
        raise ValueError("Native placement report incomplete")
    seen = set()
    for line in records[:-1]:
        parts = line.split("|")
        if len(parts) != width or parts[0] != tag or not re.fullmatch(r"[0-9]+,[0-9]+", parts[1]):
            raise ValueError("Malformed native placement row")
        xy = tuple(map(int, parts[1].split(",")))
        if xy in seen:
            raise ValueError("Duplicate native placement plot")
        seen.add(xy)
        yield xy, parts


def parse_district_advisor_response(lines: list[str]) -> list[DistrictPlacement]:
    results = []
    for tag in ("DRESUME", "DREPAIR", "DACTIVE"):
        if not any(line.startswith(tag + "|") for line in lines):
            continue
        rows = list(_placement_rows(lines, tag, 2))
        if len(rows) != 1:
            raise ValueError("Ambiguous existing district placement")
        (x, y), _ = rows[0]
        return [DistrictPlacement(x, y, {}, None, "", resume=tag == "DRESUME", repair=tag == "DREPAIR", active=tag == "DACTIVE")]
    for (x, y), p in _placement_rows(lines, "DPLOT", 12):
        vals = zip(("science", "production", "gold", "faith", "culture", "food"), [*p[2:7], p[9]])
        adj = {k: v for k, raw in vals if (v := _float(raw)) is None or v != 0}
        results.append(DistrictPlacement(x, y, adj, _float(p[7]), p[8], p[10], p[11]))
    return results


def parse_wonder_advisor_response(lines: list[str]) -> list[WonderPlacement] | PlacedWonder:
    records = [line for line in lines if line != SENTINEL]
    if records in (["WRESUME"], ["WACTIVE"]):
        return PlacedWonder(active=records == ["WACTIVE"])
    return [WonderPlacement(x, y, p[2], p[3], p[4] == "true", p[5] == "true", p[6], p[7], int(p[8]))
            for (x, y), p in _placement_rows(lines, "WPLOT", 9)]


def _tile_amount(raw: str) -> float | None:
    if raw == "?":
        return None
    value = _float(raw)
    if value is None or value < 0:
        raise ValueError("Invalid tile purchase amount")
    return value


def parse_purchasable_tiles_response(lines: list[str]) -> list[PurchasableTile]:
    if lines == ["PTILE_TOTAL|0"]:
        return []
    results = []
    balances = set()
    for (x, y), p in _placement_rows(lines, "PTILE", 9):
        cost, balance = _tile_amount(p[2]), _tile_amount(p[6])
        if balance is not None:
            balances.add(balance)
        if len(balances) > 1:
            raise ValueError("Tile quotes from different treasury balances")
        if p[7] not in ("true", "false", "?"):
            raise ValueError("Invalid tile purchase permission")
        allowed = _BOOL.get(p[7])
        known = cost is not None and balance is not None
        if known and balance < cost:
            expected = (False, "INSUFFICIENT_GOLD")
        elif allowed is False:
            expected = (False, "NATIVE_INELIGIBLE")
        elif allowed is True and known:
            expected = (True, "ELIGIBLE")
        else:
            expected = (None, "OBSERVATION_UNAVAILABLE")
        if (allowed, p[8]) != expected:
            raise ValueError("Inconsistent tile price and purchase permission")
        results.append(PurchasableTile(x, y, cost, p[3], p[4] or None, p[5] or None, balance, allowed, p[8]))
    return results


def build_revealed_tiles_seed_query() -> str:
    return end_lua("""local vis,parts=PlayersVisibility[Game.GetLocalPlayer()],{}
for idx=0,Map.GetPlotCount()-1 do
    local p=Map.GetPlotByIndex(idx); local rev=vis:IsRevealed(p:GetX(),p:GetY()); assert(type(rev)=="boolean")
    if rev then parts[#parts+1]=p:GetX()..","..p:GetY() end
end
print("REVEALED|"..table.concat(parts,";"))""")


def parse_revealed_tiles_seed(lines: list[str]) -> set[tuple[int, int]]:
    rows = [line.removeprefix("REVEALED|") for line in lines if line.startswith("REVEALED|")]
    if len(rows) != 1 or (rows[0] and not re.fullmatch(r"\d+,\d+(;\d+,\d+)*", rows[0])):
        raise ValueError("Missing, malformed or conflicting visibility baseline")
    return {tuple(map(int, pair.split(","))) for pair in rows[0].split(";")} if rows[0] else set()


def founded_city_query(receipt: str, unit_index: int) -> str:
    match = re.fullmatch(r"FOUND_REQUESTED\|([0-9]+),([0-9]+)\|unit:([0-9]+)", receipt)
    if not match: raise ValueError("founding position or original unit identity unconfirmed")
    x, y, unit_id = map(int, match.groups())
    if not _matches_founder(unit_id, unit_index):
        raise ValueError("founding receipt does not match the requested unit")
    # One GameCore read verifies the destination and the exact original unit.
    # An empty city plot or an absent unit alone never proves founding.
    return end_lua(LUA_INT + f'''local me=Game.GetLocalPlayer()
local plot=Map.GetPlot({x},{y})
local cityID=nil
if plot and plot:IsCity()==true and plot:GetOwner()==me then
 for _,city in Players[me]:GetCities():Members() do
  if city:GetX()=={x} and city:GetY()=={y} and city:GetOwner()==me then
   if cityID~=nil then {_bail("ERR:FOUND_CITY_AMBIGUOUS")} end
   cityID=city:GetID()
  end
 end
end
if cityID~=nil then print("CITY_EXISTS|owner:"..me.."|city:"..cityID) else print("NO_CITY") end
local original=Players[me]:GetUnits():FindID({unit_id})
local originalID=original and original:GetID()
if original and (not integer(originalID) or originalID<0) then
 {_bail("ERR:FOUND_UNIT_ID_UNKNOWN")}
end
local state=originalID=={unit_id} and "present" or "absent"
if state=="present" and cityID~=nil then
 local ok,consumed=pcall(function()
  return original:GetOwner()==me and original:IsDelayedDeath()==true and original:GetX()==-9999 and original:GetY()==-9999
 end)
 if ok and consumed then state="delayed_death_off_map" end
end
print("FOUND_UNIT|{unit_id}|"..state)''')


def confirm_founded_city(rows: list[str], receipt: str, owner: int) -> str | None:
    match = re.fullmatch(r"FOUND_REQUESTED\|([0-9]+),([0-9]+)\|unit:([0-9]+)", receipt)
    if not match or _observed_city_owner(rows) != owner: return None
    units = [r for r in rows if r.startswith("FOUND_UNIT|")]
    cities = [r.removeprefix("OK:") for r in rows if r.removeprefix("OK:").startswith("CITY_EXISTS|")]
    if len(units) != 1 or len(cities) != 1: return None
    unit = re.fullmatch(rf"FOUND_UNIT\|{match[3]}\|(absent|delayed_death_off_map)", units[0])
    if unit is None: return None
    city = re.fullmatch(r"CITY_EXISTS\|owner:[0-9]+\|city:([0-9]+)", cities[0])
    if city is None: return None
    return f"FOUNDED|{match[1]},{match[2]}|unit:{match[3]}|city:{city[1]}|original_unit:{unit[1]}"
