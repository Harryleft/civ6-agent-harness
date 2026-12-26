"""Native Great General observations. Area, unit abilities and retirement are independent."""
from __future__ import annotations

import re

from civ_mcp.lua._json_wire import valid_cells
from civ_mcp.lua._query_lib import LUA_DENSE_LEN, LUA_INT, LUA_READ_SAFE
from civ_mcp.lua.models import GeneralAdvice


# Sun Tzu has an authored collection despite being a general. The collection
# selects the work witness; action charges do not count remaining creations.
LUA_GENERAL_WORK = '''
local function generalWorks(def)
 if not def or def.GreatPersonClassType~="GREAT_PERSON_CLASS_GENERAL" then return nil end
 local works=def.GreatWorkCollection
 if works==nil and GameInfo.GreatWorks and type(def.GreatPersonIndividualType)=="string" then
  -- CivilopediaPage_GreatPerson binds by individual even without a cached collection.
  works={}
  for row in GameInfo.GreatWorks() do
   if row.GreatPersonIndividualType==def.GreatPersonIndividualType then works[#works+1]=row end
  end
 end
 if type(works)=="table" and next(works) then return works end
end
'''

LUA_GENERAL_ADVISOR = LUA_GENERAL_WORK + LUA_DENSE_LEN + LUA_INT + LUA_READ_SAFE + r'''
local generalHighlightsDisabled=false
if gpClass=="GREAT_PERSON_CLASS_GENERAL" then
 local function text(value)
  if type(value)=="string" and value~="" then return value end
 end
 local id=unit:GetID()
 local individual=observed(function()return gp:GetIndividual()end)
 if not integer(individual) or individual<0 then individual=nil end
 local def=observed(function()return GameInfo.GreatPersonIndividuals[individual]end)
 local key=def and text(def.GreatPersonIndividualType)
 local createsWork=observed(function()return generalWorks(def)end)~=nil
 local highlights=def and def.ActionEffectTileHighlighting
 if highlights==0 then highlights=false elseif highlights==1 then highlights=true end
 if type(highlights)~="boolean" then highlights=nil end
 generalHighlightsDisabled=highlights==false
 local passive=observed(function()
  if gp:HasPassiveEffect()==true then return text(gp:GetPassiveEffectText()) end
 end)
 local allowed,detail,reason
 local function descriptions(entries)
  if not _denseLen(entries) then return nil end
  local lines={}
  for _,entry in ipairs(entries) do lines[#lines+1]=assert(text(Locale.Lookup(entry))) end
  return text(table.concat(lines," / "))
 end
 pcall(function()
  assert(uInfo.UnitType=="UNIT_GREAT_GENERAL" and unit:GetOwner()==me and individual)
  assert(not def or def.GreatPersonClassType==gpClass)
  assert(UI.IsGameCoreBusy()==false)
  local cmd=GameInfo.UnitCommands.UNITCOMMAND_ACTIVATE_GREAT_PERSON.Hash
  assert(integer(cmd))
  local can,results=UnitManager.CanStartCommand(unit,cmd,false,true)
  if type(can)=="boolean" and (not can or charges>0 or createsWork) then allowed=can end
  if type(results)=="table" then
   detail=descriptions(results[UnitOperationResults.ADDITIONAL_DESCRIPTION])
   reason=descriptions(results[UnitOperationResults.FAILURE_REASONS])
  end
 end)
 -- The lens is geometric. A unit in the area need not have either ability,
 -- and a reported ability can come from another nearby general.
 local sites={}
 local area=observed(function()
  local plots=gp:GetAreaHighlightPlots()
  assert(_denseLen(plots))
  local coords,seen=A(),{}
  for _,idx in ipairs(plots) do
   assert(integer(idx) and idx>=0 and not seen[idx]);seen[idx]=true
   local revealed=PlayersVisibility[me]:IsRevealed(idx)
   assert(type(revealed)=="boolean")
   if revealed then
    local plot=Map.GetPlotByIndex(idx)
    assert(plot:GetIndex()==idx)
    local x,y=plot:GetX(),plot:GetY()
    assert(integer(x) and integer(y) and x>=0 and y>=0)
    coords[#coords+1]=A({x,y});sites[x..","..y]=true
   end
  end
  return coords
 end)
 local abilities=area and observed(function()
  local rows=A()
  for _,other in Players[me]:GetUnits():Members() do
   local uid=other:GetID()
   if uid~=id and other:GetOwner()==me and sites[other:GetX()..","..other:GetY()] then
    local ok,strength,movement=pcall(function()
     local list=other:GetAbility():GetAbilities()
     assert(_denseLen(list))
     local found={}
     for _,index in ipairs(list) do
      local ability=GameInfo.UnitAbilities[index].UnitAbilityType
      assert(text(ability));found[ability]=true
     end
     return found.ABILITY_GREAT_GENERAL_STRENGTH==true,found.ABILITY_GREAT_GENERAL_MOVEMENT==true
    end)
    if not ok then strength,movement=NULL,NULL end
    rows[#rows+1]=A({uid,strength,movement})
   end
  end
  return rows
 end)
 emit("GP_GENERAL",id,individual,key,passive,allowed,detail,reason,highlights,createsWork,
      def and def.GreatPersonClassType==gpClass and text(def.ActionRequiresCompletedDistrictType) or nil,area,abilities)
end
'''


def parse_general(row: list) -> GeneralAdvice:
    if (len(row) != 13 or type(row[1]) is not int or row[1] < 0
            or row[2] is not None and (type(row[2]) is not int or row[2] < 0)
            or not valid_cells(row[3:11], "SSBSSBbS")):
        raise ValueError("Malformed general identity or retirement advice")
    area, abilities = row[11:]
    if area is None and abilities is not None:
        raise ValueError("General ability observations require an area")
    for values, schema in ((area, "ii"), (abilities, "iBB")):
        if values is not None and (type(values) is not list or any(
                type(item) is not list or not valid_cells(item, schema) or item[0] < 0
                for item in values)):
            raise ValueError("Malformed general observations")
    if area is not None:
        area = [tuple(xy) for xy in area]
        if any(y < 0 for _, y in area) or len(set(area)) != len(area):
            raise ValueError("Invalid general area")
    if abilities is not None:
        abilities = [tuple(entry) for entry in abilities]
        ids = {entry[0] for entry in abilities}
        if row[1] in ids or len(ids) != len(abilities):
            raise ValueError("Invalid general ability subject")
    return GeneralAdvice(*row[1:11], area, abilities)


# Formation grants are single-unit changes. No second military unit is consumed,
# and ordinary FORM_CORPS / FORM_ARMY command events are not prerequisites.
LUA_GENERAL_FORMATION = r'''
local function generalFormationTarget(r)
 local def=GameInfo.GreatPersonIndividuals[r.individual]
 if def.GreatPersonClassType~="GREAT_PERSON_CLASS_GENERAL"
  or def.ActionRequiresMilitaryUnitDomain~="DOMAIN_LAND"
  or def.ActionRequiresUnitMilitaryFormation~="STANDARD_MILITARY_FORMATION" then return nil end
 local candidate
 for _,other in Players[r.owner]:GetUnits():Members() do
  if other:GetID()~=r.id and other:GetX()==r.x and other:GetY()==r.y and other:GetOwner()==r.owner then
   local kind=other:GetType()
   local info=GameInfo.Units[kind]
   if info.Domain=="DOMAIN_LAND" and info.FormationClass=="FORMATION_CLASS_LAND_COMBAT" then
    local level=other:GetMilitaryFormation()
    assert(not candidate and scopeInteger(level) and level==MilitaryFormationTypes.STANDARD_FORMATION)
    candidate={id=count(other:GetID()),unitType=count(kind),level=level}
   end
  end
 end
 return candidate
end
local function generalFormationChange(r)
 local target=r.generalTarget
 local unit=effectUnit(r.owner,target.id)
 assert(unit:GetType()==target.unitType and unit:GetX()==r.x and unit:GetY()==r.y)
 local level=count(unit:GetMilitaryFormation())
 assert(level~=target.level)
 local label
 if level==MilitaryFormationTypes.CORPS_FORMATION then label="corps"
 elseif level==MilitaryFormationTypes.ARMY_FORMATION then label="army"
 else return nil end
 return " target:"..target.id.." formation:standard->"..label
end
'''


def formation_receipt(detail: str, actor: int) -> str | None:
    match = re.fullmatch(r"at:[0-9]+,[0-9]+ target:([0-9]+) formation:standard->(corps|army)", detail)
    if match and int(match[1]) != actor:
        return "Activation confirmed. Same-tile formation change observed. Other rewards not measured."
    return None
