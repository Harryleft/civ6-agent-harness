"""Sanguine Pact rules shared by tile and combat witnesses."""
import re

LUA_CASTLE_COST = '''
-- The repair link charges nothing. Each new castle instead modifies the
-- empire's vampires, including the builder, without expending that unit.
local function castleCost()
 local amount,unitType
 for arg in GameInfo.ModifierArguments() do
  if arg.ModifierId=="SECRET_SOCIETIES_SINGLE_CASTLE_REDUCE_BUILD_CHARGES" then
   if arg.Name=="Amount" then amount=tonumber(arg.Value)
   elseif arg.Name=="UnitType" then unitType=arg.Value end
  end
 end
 assert(unitType=="UNIT_VAMPIRE" and scopeInteger(amount) and amount<0,"CASTLE_QUOTA_UNKNOWN")
 return -amount
end
'''

LUA_VAMPIRE_STATE = '''
-- A unit missing from the battle tile is not a death witness. Report only
-- the bound actor's current position, never a similarly named replacement.
local function vampireState(r,u)
 local v=r.vampire
 if not v then return "" end
 local ok,state,returned=pcall(function()
  assert(u and u:GetID()==v.id and u:GetOwner()==r.owner and u:GetType()==v.unitType)
  assert(GameInfo.Units[v.unitType].UnitType=="UNIT_VAMPIRE")
  local x,y,hp=u:GetX(),u:GetY(),u:GetMaxDamage()-u:GetDamage()
  assert(scopeIndex(x) and scopeIndex(y) and scopeIndex(hp) and hp>0)
  local site="field"
  if r.combat and (x~=v.x or y~=v.y) and (x~=r.x or y~=r.y) then
   local city=CityManager.GetCityAt(x,y)
   if city and city:GetOwner()==r.owner and city:IsCapital()==true then site="capital"
   else
    local plot=Map.GetPlot(x,y)
    local imp=GameInfo.Improvements[plot:GetImprovementType()]
    if imp and imp.ImprovementType=="IMPROVEMENT_VAMPIRE_CASTLE" and plot:GetImprovementOwner()==r.owner then site="castle" end
   end
  end
  return v.id.."@"..site..":"..x..","..y,site=="castle" or site=="capital"
 end)
 return "|vampire:"..(ok and state or "unknown"),ok and returned
end
'''


def valid_vampire_state(value: str, unit_id: int) -> bool:
    from civ_mcp.lua.units import _matches_unit_id

    if value == "vampire:unknown":
        return True
    match = re.fullmatch(r"vampire:([0-9]+)@(?:capital|castle|field):[0-9]+,[0-9]+", value)
    return bool(match and _matches_unit_id(match[1], unit_id))
