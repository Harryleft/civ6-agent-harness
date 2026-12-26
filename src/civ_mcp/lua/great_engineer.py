"""Optional wonder observations for the existing Great Person activation receipt."""

import re

from civ_mcp.lua._witness import W_NUM_RE, finite_num


LUA_ENGINEER_RULE = '''
local function needsWonder(individual)
 return individual and individual.GreatPersonClassType=="GREAT_PERSON_CLASS_ENGINEER"
  and (individual.ActionRequiresIncompleteWonder==true or individual.ActionRequiresIncompleteWonder==1)
end
'''

LUA_ENGINEER_WITNESS = LUA_ENGINEER_RULE + '''
local function engineerSite(r)
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot:GetX()==r.x and plot:GetY()==r.y and plot:GetOwner()==r.owner)
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city:GetOwner()==r.owner)
 local index=count(plot:GetWonderType())
 local item=GameInfo.Buildings[index]
 assert(item.Index==index and (item.IsWonder==true or item.IsWonder==1))
 assert(item.BuildingType:match("^BUILDING_[A-Z0-9_]+$") and scopeInteger(item.Hash) and item.Hash~=0)
 local site={city=count(city:GetID()),index=index,name=item.BuildingType,hash=item.Hash}
 site.complete=wBool(plot:IsWonderComplete())
 assert(city:GetBuildings():HasBuilding(index)==site.complete)
 -- The queue may already have advanced when the wonder completes.
 if not site.complete then
  local queue=city:GetBuildQueue()
  assert(queue:GetCurrentProductionTypeHash()==item.Hash)
  site.progress=wNonneg(queue:GetBuildingProgress(index))
  site.cost=wNonneg(queue:GetBuildingCost(index))
  assert(site.progress<site.cost)
 end
 return site
end
local function prepareEngineer(r)
 if GameInfo.Units[r.unitType].UnitType~="UNIT_GREAT_ENGINEER" then return end
 local individual=GameInfo.GreatPersonIndividuals[r.individual]
 if not needsWonder(individual) or (individual.Index~=nil and individual.Index~=r.individual) then return end
 r.wonderAction=true
 local before=engineerSite(r)
 if not before.complete then r.wonderBefore=before end
end
local function engineerResult(r)
 local before=r.wonderBefore
 assert(before)
 local after=engineerSite(r)
 assert(before.city==after.city and before.index==after.index and before.name==after.name and before.hash==after.hash)
 local site=" wonder:"..before.name.." city:"..before.city
 if after.complete then return site.." completed" end
 assert(before.cost==after.cost and after.progress>before.progress)
 return site..string.format(" progress:%.17g->%.17g",before.progress,after.progress)
end
'''


def engineer_observation(target: str) -> str | None:
    match = re.fullmatch(
        rf"at:[0-9]+,[0-9]+ wonder:BUILDING_[A-Z0-9_]+ city:[0-9]+ "
        rf"(?:completed|progress:({W_NUM_RE})->({W_NUM_RE}))", target,
    )
    if not match:
        return None
    if match[1] is not None:
        before, after = (finite_num(v, minimum=0) for v in match.groups())
        if before is None or after is None or after <= before:
            return None
    return "Activation confirmed. Wonder state observed separately."
