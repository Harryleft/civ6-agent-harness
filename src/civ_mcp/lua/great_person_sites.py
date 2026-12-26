"""Shared non-cultural Great Person roster, transfer actions and advisor lens."""

from civ_mcp.lua._query_lib import LUA_DENSE_LEN, LUA_READ_SAFE

PERSON_UNITS = tuple("UNIT_GREAT_" + kind for kind in (
    "GENERAL", "ADMIRAL", "ENGINEER", "MERCHANT", "PROPHET", "SCIENTIST",
))
LUA_PERSON_UNITS = "local personUnits={" + ",".join(k + "=true" for k in PERSON_UNITS) + "}\n"

# The same revealed-plot validation is used for the Admiral's passive lens.
# Only transfers need a per-plot permission check. Ports are Admiral-specific.
LUA_PERSON_SITES = LUA_PERSON_UNITS + LUA_DENSE_LEN + LUA_READ_SAFE + """
local function revealedPlots(plots,operation)
 assert(_denseLen(plots))
 local out,seen=A(),{}
 for _,index in ipairs(plots) do
  assert(type(index)=="number" and index>=0 and index%1==0 and not seen[index])
  seen[index]=true
  local revealed=PlayersVisibility[me]:IsRevealed(index)
  assert(type(revealed)=="boolean")
  if revealed then
   local plot=Map.GetPlotByIndex(index)
   assert(plot:GetIndex()==index)
   local x,y=plot:GetX(),plot:GetY()
   local eligible=true
   if operation then
    if gpClass~="GREAT_PERSON_CLASS_ADMIRAL" then
     local city=CityManager.GetCityAt(x,y)
     eligible=city and city:GetX()==x and city:GetY()==y and city:GetOwner()==me
    end
    local params={[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}
    eligible=eligible==true and UnitManager.CanStartOperation(unit,operation,nil,params)
    assert(type(eligible)=="boolean")
   end
   if eligible then out[#out+1]=A({x,y}) end
  end
 end
 return out
end
if personUnits[uInfo.UnitType] then
 local transfers=observed(function()
  local op=GameInfo.UnitOperations.UNITOPERATION_TELEPORT_TO_CITY.Hash
  assert(type(op)=="number")
  return revealedPlots(UnitManager.GetOperationTargets(unit,op)[UnitOperationResults.PLOTS],op)
 end)
 emit("GP_TRANSFERS",transfers)
end
"""
