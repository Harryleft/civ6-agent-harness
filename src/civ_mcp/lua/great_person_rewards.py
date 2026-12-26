"""Optional asset observations for gifts declared by this individual's rules."""

import re

from civ_mcp.lua._witness import W_NUM_RE, finite_num, one_row


LUA_GRANTS = '''
local grantFields={
 MODIFIER_PLAYER_UNIT_GRANT_UNIT_WITH_EXPERIENCE="UnitType",
 MODIFIER_SINGLE_CITY_GRANT_UNIT_IN_CITY="UnitType",
 MODIFIER_SINGLE_CITY_GRANT_BUILDING_IN_CITY_IGNORE="BuildingType"
}
local function grantPlot(r)
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot:GetX()==r.x and plot:GetY()==r.y)
 return plot
end
local function grantCity(r)
 local plot=grantPlot(r)
 assert(plot:GetOwner()==r.owner)
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city:GetOwner()==r.owner)
 return count(city:GetID()),city:GetBuildings()
end
local function spaceSite(r,district)
 local plot=grantPlot(r)
 assert(plot:GetOwner()==r.owner and GameInfo.Districts[plot:GetDistrictType()].DistrictType==district)
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city:GetOwner()==r.owner)
 return count(city:GetID()),city:GetBuildQueue()
end
local function observeSpaceProject(r,district)
 local id,queue=spaceSite(r,district)
 local hash=queue:GetCurrentProductionTypeHash()
 assert(scopeInteger(hash) and hash~=0)
 for project in GameInfo.Projects() do
  if project.Hash==hash and project.PrereqDistrict==district then
   local index=count(project.Index)
   local progress,cost=wNonneg(queue:GetProjectProgress(index)),wNonneg(queue:GetProjectCost(index))
   assert(progress<cost and project.ProjectType:match("^PROJECT_[A-Z0-9_]+$"))
   local before={id=id,district=district,index=index,hash=hash,name=project.ProjectType,progress=progress,cost=cost}
   -- A completed project leaves the queue. Without this optional event,
   -- changing production cannot establish completion.
   if pcall(wCheckEv,{"CityProjectCompleted"}) then
    local function completed(owner,city,item)
     if city==id and item==index and wOwnerEvent(r,__civmcpUnitEffect,owner) then before.completed=true end
    end
    r.handlers.CityProjectCompleted=completed
    pcall(Events.CityProjectCompleted.Add,completed)
   end
   return before
  end
 end
end
local function spaceChange(r,before)
 local id,queue=spaceSite(r,before.district)
 assert(id==before.id)
 local label="city:"..id.." "..before.name
 if before.completed then return label.." completed:event" end
 assert(queue:GetCurrentProductionTypeHash()==before.hash and queue:GetProjectCost(before.index)==before.cost)
 local progress=wNonneg(queue:GetProjectProgress(before.index))
 if progress>before.progress then return label..string.format(" progress:%.17g->%.17g",before.progress,progress) end
end
local function grantBaseline(r)
 local person=GameInfo.GreatPersonIndividuals[r.individual]
 assert(person.Index==nil or person.Index==r.individual)
 assert(type(person.GreatPersonIndividualType)=="string" and
  person.GreatPersonClassType==GameInfo.Units[r.unitType].UnitType:gsub("^UNIT_GREAT_","GREAT_PERSON_CLASS_"))
 local linked,fields,modifiers={},{},{}
 for row in GameInfo.GreatPersonIndividualActionModifiers() do
  if row.GreatPersonIndividualType==person.GreatPersonIndividualType then linked[row.ModifierId]=true end
 end
 if not next(linked) then return end
 for row in GameInfo.Modifiers() do
  if linked[row.ModifierId] then
   fields[row.ModifierId]=grantFields[row.ModifierType]
   modifiers[row.ModifierType]=true
  end
 end
 local g={units={},buildings={}}
 if modifiers.MODIFIER_PLAYER_GRANT_SPECIFIC_TECH_BOOST or modifiers.MODIFIER_PLAYER_GRANT_RANDOM_TECHNOLOGY_BOOST_BY_ERA then
  g.tech=true
 end
 if modifiers.MODIFIER_PLAYER_GRANT_INFLUENCE_TOKEN then
  local ok,value=pcall(function() return count(Players[r.owner]:GetInfluence():GetTokensToGive()) end)
  if ok then g.envoys=value end
 end
 if modifiers.MODIFIER_UNIT_GRANT_PLOT then
  g.unowned=grantPlot(r):GetOwner()==-1
 end
 local space=person.ActionRequiresIncompleteSpaceRaceProject
 if modifiers.MODIFIER_SINGLE_CITY_GRANT_PRODUCTION_IN_CITY and (space==true or space==1) then
  g.project=observeSpaceProject(r,person.ActionRequiresCompletedDistrictType)
 end
 if not next(fields) then return g end
 for row in GameInfo.ModifierArguments() do
  if fields[row.ModifierId] and fields[row.ModifierId]==row.Name then
   local key=row.Value
   if row.Name=="UnitType" and key:match("^UNIT_[A-Z0-9_]+$") then
    g.units[key]=true
   elseif row.Name=="BuildingType" and key:match("^BUILDING_[A-Z0-9_]+$") then
    local info=GameInfo.Buildings[key]
    local id,buildings=grantCity(r)
    if info.BuildingType==key and buildings:HasBuilding(count(info.Index))==false then
     g.city=id
     g.buildings[key]=info.Index
    end
   end
  end
 end
 if next(g.units) then
  g.owned={}
  for _,u in Players[r.owner]:GetUnits():Members() do
   assert(u:GetOwner()==r.owner)
   g.owned[count(u:GetID())]=true
  end
  assert(g.owned[r.id])
 end
 return g
end
local function grantChanges(r)
 local g,facts=r.grants,{}
 if g.project then facts[#facts+1]=spaceChange(r,g.project) end
 if g.envoys then
  local after=count(Players[r.owner]:GetInfluence():GetTokensToGive())
  if after>g.envoys then facts[#facts+1]="envoys:"..g.envoys.."->"..after end
 end
 if g.unowned and grantPlot(r):GetOwner()==r.owner then
  facts[#facts+1]="plot:"..r.x..","..r.y.." unowned->owned"
 end
 if g.owned then
  for _,u in Players[r.owner]:GetUnits():Members() do
   local id=count(u:GetID())
   if not g.owned[id] and u:GetOwner()==r.owner then
    local key=GameInfo.Units[u:GetType()].UnitType
    if g.units[key] then facts[#facts+1]="unit:"..id.." "..key end
   end
  end
 end
 if g.city then
  local id,buildings=grantCity(r)
  if g.city==id then
   for key,index in pairs(g.buildings) do
    if buildings:HasBuilding(index)==true then facts[#facts+1]="city:"..id.." "..key end
   end
  end
 end
 if #facts>0 then table.sort(facts);return table.concat(facts,"; ") end
end
'''


def grant_note(lines: list[str], token: str, actor: int, individual: str) -> str:
    row = one_row(lines, "GP_GRANTS|", 5)
    if not row or row[1:4] != [token, str(actor), individual]:
        return ""
    for item in row[4].split("; "):
        project = re.fullmatch(
            rf"city:[0-9]+ PROJECT_[A-Z0-9_]+ (?:completed:event|progress:({W_NUM_RE})->({W_NUM_RE}))", item,
        )
        if project:
            if project[1] is not None:
                before, after = (finite_num(v, minimum=0) for v in project.groups())
                if before is None or after is None or after <= before:
                    return ""
            continue
        if re.fullmatch(r"plot:[0-9]+,[0-9]+ unowned->owned", item):
            continue
        envoys = re.fullmatch(r"envoys:([0-9]+)->([0-9]+)", item)
        if envoys and int(envoys[2]) > int(envoys[1]):
            continue
        match = re.fullmatch(r"unit:([0-9]+) UNIT_[A-Z0-9_]+|city:[0-9]+ BUILDING_[A-Z0-9_]+", item)
        if not match or match[1] == str(actor):
            return ""
    return f"|Observed gains (attribution unverified): {row[4]}"
