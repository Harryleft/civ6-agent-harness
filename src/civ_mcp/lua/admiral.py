"""Native Great Admiral lenses and transfer sites. No inferred aura or rewards."""


# WorldInput targets plot coordinates. Only the trade chooser requires city
# centers. Keep the exact requested harbor, including replacement districts.
LUA_ADMIRAL_PORT = """
local function admiralPort(owner,x,y)
 for _,city in Players[owner]:GetCities():Members() do
  for _,district in city:GetDistricts():Members() do
   if district:GetX()==x and district:GetY()==y then
    assert(city:GetOwner()==owner,"HARBOR_NOT_OWNED")
    local kind=GameInfo.Districts[district:GetType()].DistrictType
    local replacement=GameInfo.DistrictReplaces[kind]
    if kind=="DISTRICT_HARBOR" or (replacement and replacement.ReplacesDistrictType=="DISTRICT_HARBOR") then
     return {id=integer(city:GetID()),owner=owner,x=x,y=y,port=integer(district:GetID())}
    end
   end
  end
 end
end
"""

LUA_ADMIRAL_ADVICE = """
local highlightEnabled=true
if gpClass=="GREAT_PERSON_CLASS_ADMIRAL" then
 local individual=observed(function() return gp:GetIndividual() end)
 if type(individual)~="number" or individual<0 or individual%1~=0 then individual=nil end
 local info=observed(function() return GameInfo.GreatPersonIndividuals[individual] end)
 -- Many Admirals disable the activation lens even while Retire is legal.
 if info and (info.ActionEffectTileHighlighting==false or info.ActionEffectTileHighlighting==0) then
  highlightEnabled=false
 end
 local passive=observed(function()
  local has=gp:HasPassiveEffect()
  if has==false then return "" end
  assert(has==true)
  local text=gp:GetPassiveEffectText()
  assert(type(text)=="string" and text~="")
  return text
 end)
 local canRetire=observed(function()
  local command=GameInfo.UnitCommands.UNITCOMMAND_ACTIVATE_GREAT_PERSON
  local allowed=UnitManager.CanStartCommand(unit,command.Hash,false,true)
  assert(type(allowed)=="boolean")
  return allowed
 end)
 local area=observed(function()
  assert(info and info.AreaHighlightRadius~=nil)
  return revealedPlots(gp:GetAreaHighlightPlots())
 end)
 emit("GP_ADMIRAL",individual,passive,canRetire,area)
end
"""


# A retirement can be confirmed even when the target is unreadable. Keep only
# primitive facts across submission, never native unit handles.
LUA_ADMIRAL_RETIREMENT = """
local function shipBeforeRetirement(r)
 local info=GameInfo.GreatPersonIndividuals[r.individual]
 if not info or info.GreatPersonClassType~="GREAT_PERSON_CLASS_ADMIRAL"
    or info.ActionRequiresMilitaryUnitDomain~="DOMAIN_SEA" then return end
 local ship
 for _,u in Players[r.owner]:GetUnits():Members() do
  if u:GetX()==r.x and u:GetY()==r.y and u:GetOwner()==r.owner then
   local row=GameInfo.Units[u:GetType()]
   if row.Domain=="DOMAIN_SEA" and row.FormationClass=="FORMATION_CLASS_NAVAL_COMBAT" then
    assert(not ship)
    ship={id=count(u:GetID()),unitType=count(u:GetType())}
    if info.ActionRequiresUnitMilitaryFormation=="STANDARD_MILITARY_FORMATION" then
     assert(count(u:GetMilitaryFormation())==MilitaryFormationTypes.STANDARD_MILITARY_FORMATION)
     ship.formation=true
    elseif info.ActionRequiresUnitCanGainExperience==true or info.ActionRequiresUnitCanGainExperience==1 then
     ship.xp=count(u:GetExperience():GetExperiencePoints())
    end
   end
  end
 end
 return ship
end
local function shipChange(r)
 local ship=r.admiralShip
 local u=effectUnit(r.owner,ship.id)
 assert(u:GetType()==ship.unitType and u:GetX()==r.x and u:GetY()==r.y)
 local prefix=" ship:"..ship.id.." "
 if ship.formation then
  local formation=count(u:GetMilitaryFormation())
  if formation==MilitaryFormationTypes.CORPS_FORMATION then return prefix.."formation:standard->fleet" end
  if formation==MilitaryFormationTypes.ARMY_FORMATION then return prefix.."formation:standard->armada" end
 elseif ship.xp then
  local xp=count(u:GetExperience():GetExperiencePoints())
  if xp>ship.xp then return prefix.."xp:"..ship.xp.."->"..xp end
 end
end
"""
