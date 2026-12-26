"""Optional asset observations for gifts declared by this individual's rules."""

import re

from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import W_NUM_RE, finite_num, one_row


LUA_GRANTS = LUA_DENSE_LEN + '''
local grantFields={
 MODIFIER_PLAYER_UNIT_GRANT_ABILITY="AbilityType",
 MODIFIER_PLAYER_ADJUST_FREE_RESOURCE_EXTRACTION="ResourceType",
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
-- Each optional metric is independent. Keep scalar identities and readers,
-- never units or city handles that may expire after submission.
local function trackGain(g,label,read)
 local ok,before=pcall(read)
 if ok then g.metrics[label]={before=before,read=read} end
end
local function militaryRecipient(r,person)
 local domain=person.ActionRequiresMilitaryUnitDomain
 local land=person.GreatPersonClassType=="GREAT_PERSON_CLASS_GENERAL" and domain=="DOMAIN_LAND"
 assert(land or (person.GreatPersonClassType=="GREAT_PERSON_CLASS_ADMIRAL" and domain=="DOMAIN_SEA"))
 local formation=land and "FORMATION_CLASS_LAND_COMBAT" or "FORMATION_CLASS_NAVAL"
 local id,kind
 for _,u in Players[r.owner]:GetUnits():Members() do
  if u:GetID()~=r.id and u:GetOwner()==r.owner and u:GetX()==r.x and u:GetY()==r.y then
   local row=GameInfo.Units[u:GetType()]
   if row.Domain==domain and row.FormationClass==formation then
    assert(not id)
    id,kind=count(u:GetID()),count(u:GetType())
   end
  end
 end
 assert(id)
 return "unit:"..id.." ",function()
  local u=effectUnit(r.owner,id)
  local row=GameInfo.Units[kind]
  assert(u:GetType()==kind and u:GetX()==r.x and u:GetY()==r.y and row.Domain==domain and row.FormationClass==formation)
  return u
 end
end
local function shipHasAbility(abilities,key)
 local ids=abilities:GetAbilities()
 local present=0
 for i=1,assert(_denseLen(ids)) do
  local row=GameInfo.UnitAbilities[count(ids[i])]
  assert(type(row.UnitAbilityType)=="string" and row.UnitAbilityType~="")
  if row.UnitAbilityType==key then present=1 end
 end
 return present
end
local function trackLoyalty(g,r)
 local function ownedCity()
  local plot=grantPlot(r)
  local city=Cities.GetPlotPurchaseCity(plot)
  assert(plot:GetOwner()==r.owner and city:GetOwner()==r.owner)
  return city
 end
 local id=count(ownedCity():GetID())
 trackGain(g,"city:"..id.." loyalty_per_turn",function()
  local city=ownedCity()
  assert(city:GetID()==id)
  return wNum(city:GetCulturalIdentity():GetLoyaltyPerTurn())
 end)
end
local function trackResource(g,r,key)
 local fromPlot=key==nil
 local index=fromPlot and count(grantPlot(r):GetResourceType()) or count(GameInfo.Resources[key].Index)
 key=key or GameInfo.Resources[index].ResourceType
 assert(key:match("^RESOURCE_[A-Z0-9_]+$"))
 trackGain(g,key..(fromPlot and " amount" or " accumulation_per_turn"),function()
  local resources=Players[r.owner]:GetResources()
  local row=GameInfo.Resources[index]
  assert(row.ResourceType==key and GameInfo.Resources[key].Index==index)
  if fromPlot then
   assert(grantPlot(r):GetResourceType()==index and resources:IsResourceVisible(row.Hash)==true)
   return wNonneg(resources:GetResourceAmount(key))
  end
  return wNum(resources:GetResourceAccumulationPerTurn(key))
 end)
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
 local g={units={},buildings={},metrics={}}
 if modifiers.MODIFIER_SINGLE_CITY_ADJUST_IDENTITY_PER_TURN then pcall(trackLoyalty,g,r) end
 if modifiers.MODIFIER_PLAYER_GRANT_FREE_RESOURCE_FROM_UNIT_PLOT then pcall(trackResource,g,r) end
 local label,recipient
 if modifiers.MODIFIER_PLAYER_UNIT_ADJUST_GRANT_EXPERIENCE or modifiers.MODIFIER_PLAYER_UNIT_GRANT_ABILITY then
  local ok
  ok,label,recipient=pcall(militaryRecipient,r,person)
  local eligible=person.ActionRequiresUnitCanGainExperience
  if ok and modifiers.MODIFIER_PLAYER_UNIT_ADJUST_GRANT_EXPERIENCE and (eligible==true or eligible==1) then
   -- The existing ship receipt already records XP. Promotion ownership
   -- changes separately from an XP increase or an opportunity to promote.
   if not (r.admiralShip and r.admiralShip.xp) then
    trackGain(g,label.."xp",function()return count(recipient():GetExperience():GetExperiencePoints())end)
   end
   trackGain(g,label.."promotions",function()
    local list=recipient():GetExperience():GetPromotions()
    assert(type(list)=="table")
    local seen,n={},0
    for i,index in pairs(list) do
     assert(count(i)>0 and i<=#list and not seen[count(index)])
     seen[index]=true
     n=n+1
    end
    assert(n==#list)
    return n
   end)
  end
 end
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
   if row.Name=="ResourceType" then
    if type(key)=="string" then pcall(trackResource,g,r,key) end
   elseif row.Name=="AbilityType" and recipient and type(key)=="string" and key:match("^ABILITY_[A-Z0-9_]+$") then
    local admiral=person.GreatPersonClassType=="GREAT_PERSON_CLASS_ADMIRAL"
    trackGain(g,label..key,function()
     local abilities=recipient():GetAbility()
     if admiral then return shipHasAbility(abilities,key) end
     return count(abilities:GetAbilityCount(key))
    end)
   elseif row.Name=="UnitType" and key:match("^UNIT_[A-Z0-9_]+$") then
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
 for label,metric in pairs(g.metrics) do
  local ok,after=pcall(metric.read)
  if ok and after>metric.before then
   facts[#facts+1]=label..string.format(":%.17g->%.17g",metric.before,after)
  end
 end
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
        gain = re.fullmatch(
            r"(city:[0-9]+ loyalty_per_turn|RESOURCE_[A-Z0-9_]+ (?:amount|accumulation_per_turn))"
            rf":({W_NUM_RE})->({W_NUM_RE})", item,
        )
        if gain:
            floor = 0 if gain[1].endswith(" amount") else None
            before, after = (finite_num(v, minimum=floor) for v in gain.groups()[1:])
            if before is None or after is None or after <= before:
                return ""
            continue
        recipient = re.fullmatch(r"unit:([0-9]+) (?:xp|promotions|ABILITY_[A-Z0-9_]+):([0-9]+)->([0-9]+)", item)
        if recipient:
            if int(recipient[1]) == actor or int(recipient[2]) >= int(recipient[3]):
                return ""
            continue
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
