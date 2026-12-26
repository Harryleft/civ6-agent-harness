"""Conventional air strikes against unoccupied improvements and districts."""
import re

from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, emit, j, one_row
from civ_mcp.lua.pillage import _LUA_PILLAGE_PLOT


# WorldInput.OnInterfaceModeChange_Air_Attack pairs plot indices with target
# modifiers. A highlight alone is not permission to send the operation.
LUA_AIR_PILLAGE = _LUA_PILLAGE_PLOT + LUA_DENSE_LEN + """
local function airTargets(u)
 local op=UnitOperationTypes.AIR_ATTACK
 assert(op~=nil and UnitOperationResults.MODIFIER_IS_TARGET~=nil,"AIR_OPERATION_UNKNOWN")
 local r=UnitManager.GetOperationTargets(u,op)
 local plots,mods=r[UnitOperationResults.PLOTS],r[UnitOperationResults.MODIFIERS]
 local n=_denseLen(plots)
 assert(n and n==_denseLen(mods),"AIR_TARGETS_UNKNOWN")
 local selected,seen={},{}
 for i,index in ipairs(plots) do
  assert(scopeIndex(index) and not seen[index],"AIR_TARGETS_AMBIGUOUS")
  seen[index]=true
  if mods[i]==UnitOperationResults.MODIFIER_IS_TARGET then selected[#selected+1]=index end
 end
 return selected
end
local function airSite(me,x,y)
 assert(wBool(PlayersVisibility[me]:IsVisible(x,y),"VISIBILITY_UNKNOWN"),"AIR_SITE_NOT_VISIBLE")
 assert(CityManager.GetCityAt(x,y)==nil,"USE_CITY_ATTACK")
 local units=Map.GetUnitsAt(x,y)
 if units then for _ in units:Units() do error("AIR_SITE_NOT_EMPTY") end end
 local plot=Map.GetPlot(x,y)
 assert(plot:GetX()==x and plot:GetY()==y and scopeIndex(plot:GetIndex()),"AIR_PLOT_UNKNOWN")
 local owner=plot:GetOwner()
 assert(scopePlayer(owner) and owner~=me,"NOT_ENEMY_PLOT")
 assert(wBool(Players[me]:GetDiplomacy():IsAtWarWith(owner),"WAR_STATE_UNKNOWN"),"NOT_AT_WAR")
 local site=pillageState(plot)
 assert(site.owner==owner,"AIR_SITE_CHANGED")
 for _,key in ipairs(site.keys) do if site.states[key]==false then return site end end
 error("ALREADY_PILLAGED")
end
local function airPermission(u,x,y)
 local range=wInt(u:GetRange(),1,"AIR_RANGE_UNKNOWN")
 local dist=wInt(Map.GetPlotDistance(u:GetX(),u:GetY(),x,y),1,"AIR_DISTANCE_UNKNOWN")
 assert(dist<=range,"OUT_OF_RANGE")
 local war=CombatManager.IsAttackChangeWarState(u:GetComponentID(),x,y)
 assert(war==nil or type(war)=="table","WAR_STATE_UNKNOWN")
 assert(not war or next(war)==nil,"WAR_STATE_CHANGE")
 local p={[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}
 local known,allowed=pcall(UnitManager.CanStartOperation,u,UnitOperationTypes.AIR_ATTACK,nil,p)
 assert(known and type(allowed)=="boolean","AIR_ELIGIBILITY_UNKNOWN")
 assert(allowed,"AIR_TARGET_REFUSED")
 return p
end
local function addAirPillageTargets(u,me,targets)
 if UI.IsGameCoreBusy()~=false then return end
 for _,index in ipairs(airTargets(u)) do
  local ok,label=pcall(function()
   local plot=Map.GetPlotByIndex(index)
   local x,y=plot:GetX(),plot:GetY()
   assert(Map.GetPlot(x,y):GetIndex()==index)
   local site=airSite(me,x,y)
   airPermission(u,x,y)
   local layer=site.district>=0 and ("district:"..site.district) or ("improvement:"..site.improvement)
   return "air_pillage@"..x..","..y.."("..layer..",owner:"..site.owner..")"
  end)
  if ok then targets[#targets+1]=label end
 end
end
"""


def build_air_pillage(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f"""
local ok,r,actor=pcall(function()
 local me=Game.GetLocalPlayer()
 local s=wScope(me,{{id={unit_id},x={x},y={y},token={j(token)}}})
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local u=wUnit(me,s.id,"AIRCRAFT_CHANGED",true)
 s.unitType,s.fx,s.fy=u:GetType(),u:GetX(),u:GetY()
 assert(GameInfo.Units[s.unitType].Domain=="DOMAIN_AIR","NOT_AN_AIRCRAFT")
 s.attacks=wInt(u:GetAttacksRemaining(),0,"ATTACKS_UNKNOWN")
 assert(s.attacks>0,"NO_ATTACKS_REMAINING")
 s.before=airSite(me,s.x,s.y)
 local index,listed=Map.GetPlot(s.x,s.y):GetIndex(),false
 for _,target in ipairs(airTargets(u)) do if target==index then listed=true end end
 assert(listed,"AIR_TARGET_NOT_LISTED")
 s.params=airPermission(u,s.x,s.y)
 assert(airSite(me,s.x,s.y).fingerprint==s.before.fingerprint,"AIR_SITE_CHANGED")
 local current=wUnit(me,s.id,"AIRCRAFT_CHANGED",true)
 assert(current:GetType()==s.unitType and current:GetX()==s.fx and current:GetY()==s.fy
  and current:GetAttacksRemaining()==s.attacks,"AIRCRAFT_CHANGED")
 assert(type(UnitManager.RequestOperation)=="function" and UI.IsGameCoreBusy()==false and sameScope(s),"AIR_CONTEXT_UNKNOWN")
 return s,current
end)
if not ok then print("ERR:AIR_PILLAGE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpAirPillage=r;r.entered=true
local sent,res=pcall(UnitManager.RequestOperation,actor,UnitOperationTypes.AIR_ATTACK,r.params)
r.returned=sent and res~=false
if r.returned then print("OK:AIR_PILLAGE_REQUESTED|unit:{unit_id}|at:{x},{y}")
else print("ERR:OUTCOME_UNKNOWN|Air strike entered without a complete return") end""", LUA_AIR_PILLAGE)


def build_air_pillage_query(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f"""
local r=__civmcpAirPillage
local ok,damage=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.x=={x} and r.y=={y})
 assert(r.entered and r.returned and sameScope(r) and UI.IsGameCoreBusy()==false)
 assert(PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true)
 local now=pillageState(Map.GetPlot(r.x,r.y))
 if now.target~=r.before.target or #now.keys~=#r.before.keys then r.invalid=true end
 local changed={{}}
 for _,key in ipairs(r.before.keys) do
  if now.states[key]~=r.before.states[key] then
   if now.states[key]~=true then r.invalid=true end
   changed[#changed+1]=key
  end
 end
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and wEntity(r,u,r,{{{{"GetOwner","owner",scopePlayer}},{{"GetID","id",scopeIndex}},{{"GetType","unitType",scopeIndex}}}}))
 assert(wInt(u:GetAttacksRemaining(),0)<r.attacks and #changed>0)
 assert(PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true and UI.IsGameCoreBusy()==false and sameScope(r))
 return table.concat(changed,",")
end)
if ok then print("AIR_PILLAGE_CONFIRMED|"..r.token.."|"..r.owner.."|"..r.id.."|"..r.x.."|"..r.y.."|"..damage) end""", _LUA_PILLAGE_PLOT)


def confirm(rows: list[str], owner: int, unit_id: int, x: int, y: int, token: str) -> str | None:
    row = one_row(rows, "AIR_PILLAGE_CONFIRMED|", 7)
    if not row or row[1:6] != [token, str(owner), str(unit_id), str(x), str(y)]:
        return None
    if not all(re.fullmatch(r"(?:improvement|district|building):[0-9]+", k) for k in row[6].split(",")):
        return None
    return f"AIR_PILLAGED|unit:{unit_id}|at:{x},{y}|damaged:{row[6]}"
