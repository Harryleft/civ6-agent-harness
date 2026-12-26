"""Targeted coastal raids in InGame. Native permission includes leader-granted abilities."""
import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._query_lib import LUA_DENSE_LEN, LUA_READ_SAFE
from civ_mcp.lua._witness import SENTINEL, emit, finite_num, j, one_row
from civ_mcp.lua.pillage import _LUA_PILLAGE_PLOT


_COMMON = _LUA_PILLAGE_PLOT + LUA_DENSE_LEN + LUA_READ_SAFE + LUA_GAME_TERMINAL + '''
local function actor(r)
 local unit=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(unit and wEntity(r,unit,r,{{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},
  {"GetType","unitType",scopeIndex},{"GetX","originX",scopeIndex},{"GetY","originY",scopeIndex}}),"RAIDER_CHANGED")
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"RAID_SCOPE_CHANGED")
 return unit
end
local function prepare(id)
 local r=wScope(nil,{id=id})
 assert(not gameTerminal(r.owner) and UI.IsGameCoreBusy()==false,"RAID_UNAVAILABLE")
 local u=wUnit(r.owner,id,"UNIT_ID_CHANGED",true)
 r.unitType,r.originX,r.originY=wInt(u:GetType(),0),wInt(u:GetX(),0),wInt(u:GetY(),0)
 r.op=wInt(UnitOperationTypes.COASTAL_RAID,nil,"RAID_OPERATION_UNAVAILABLE")
 assert(GameInfo.UnitOperations.UNITOPERATION_COASTAL_RAID.Hash==r.op,"RAID_OPERATION_CHANGED")
 return r,u
end
local function targets(u,r)
 local list=UnitManager.GetOperationTargets(u,r.op)[UnitOperationResults.PLOTS]
 assert(_denseLen(list),"RAID_TARGETS_UNKNOWN")
 local seen={}
 for _,idx in ipairs(list) do
  assert(scopeIndex(idx) and not seen[idx],"RAID_TARGETS_UNKNOWN")
  seen[idx]=true
 end
 return list,seen
end
local function visiblePlot(r,x,y)
 local plot=Map.GetPlot(x,y)
 assert(plot and plot:GetX()==x and plot:GetY()==y and scopeIndex(plot:GetIndex()),"RAID_PLOT_UNKNOWN")
 assert(PlayersVisibility[r.owner]:IsVisible(x,y)==true,"RAID_PLOT_NOT_VISIBLE")
 return plot
end
local function snapshot(r,x,y)
 local plot=visiblePlot(r,x,y)
 local s=pillageState(plot,true)
 assert(s.index==plot:GetIndex() and s.x==x and s.y==y,"RAID_TARGET_CHANGED")
 local info=s.improvement>=0 and GameInfo.Improvements[s.improvement]
 if info then
  if info.BarbarianCamp==true or info.BarbarianCamp==1 then s.site="camp"
  elseif info.Goody==true or info.Goody==1 then s.site="village" end
 end
 local stack=Map.GetUnitsAt(x,y)
 if stack then for other in stack:Units() do
  if PlayersVisibility[r.owner]:IsUnitVisible(other)==true and other:GetOwner()~=r.owner then
   local t=GameInfo.Units[other:GetType()]
   if t and t.FormationClass=="FORMATION_CLASS_CIVILIAN" then
    assert(not s.civilian and other:GetX()==x and other:GetY()==y,"RAID_CIVILIAN_AMBIGUOUS")
    s.civilian={owner=wInt(other:GetOwner(),0),id=wInt(other:GetID(),0),unitType=wInt(other:GetType(),0)}
   end
  end
 end end
 local c=s.civilian
 s.signature=s.fingerprint.."|"..(s.site or "").."|"..(c and table.concat({c.owner,c.id,c.unitType},",") or "")
 return s
end
-- WorldInput.CoastalRaid uses explicit coordinates and handles a war prompt separately.
-- A raid request here never consents to a declaration of war.
local function startsWar(u,s)
 local war=CombatManager.IsAttackChangeWarState(u:GetComponentID(),s.x,s.y)
 assert(war==nil or type(war)=="table","WAR_STATE_UNKNOWN")
 return war and next(war)~=nil
end
local function permitted(u,r,s)
 if startsWar(u,s) then return nil,"RAID_WOULD_DECLARE_WAR" end
 local params={[UnitOperationTypes.PARAM_X]=s.x,[UnitOperationTypes.PARAM_Y]=s.y}
 local allowed=UnitManager.CanStartOperation(u,r.op,nil,params)
 assert(type(allowed)=="boolean","RAID_ELIGIBILITY_UNKNOWN")
 if not allowed then return nil,"CANNOT_COASTAL_RAID" end
 assert(params[UnitOperationTypes.PARAM_X]==s.x and params[UnitOperationTypes.PARAM_Y]==s.y,"RAID_PARAMETERS_CHANGED")
 if s.civilian or s.site then return params end
 for _,k in ipairs(s.keys) do if s.states[k]==false then return params end end
 return nil,"RAID_EFFECT_UNOBSERVABLE"
end
'''


def build_targets(unit_id: int) -> str:
    if type(unit_id) is not int or not 0 <= unit_id <= 0xFFFFFFFF:
        raise ValueError("Expected a full unit ID")
    return emit(f'''
local r,u=prepare({unit_id})
local plots=targets(u,r)
local choices,partial=A(),false
for _,idx in ipairs(plots) do
 local ok=pcall(function()
  local plot=Map.GetPlotByIndex(idx)
  local x,y=plot:GetX(),plot:GetY()
  if not wBool(PlayersVisibility[r.owner]:IsVisible(x,y)) then return end
  local s=snapshot(r,x,y)
  assert(s.index==idx)
  if permitted(u,r,s) then
   local item={{x=x,y=y,owner=s.owner,site=s.site,civilian=s.civilian}}
   if s.improvement>=0 then
    local imp=GameInfo.Improvements[s.improvement]
    item.improvement,item.plunder_type_hint=imp.ImprovementType,imp.PlunderType
   elseif s.district>=0 then
    local district=GameInfo.Districts[s.district]
    item.district,item.plunder_type_hint=district.DistrictType,district.PlunderType
   end
   choices[#choices+1]=item
  end
 end)
 if not ok then partial=true end
end
actor(r)
print("RAID_TARGETS|"..encode({{unit_id=r.id,turn=r.turn,targets=choices,partial=partial}}))
''', _COMMON, LUA_JSON)


def parse_targets(lines: list[str], unit_id: int) -> dict:
    data = decode_frame(lines, "RAID_TARGETS")
    if (not isinstance(data, dict) or data.get("unit_id") != unit_id or type(data.get("turn")) is not int
            or type(data.get("partial")) is not bool or not isinstance(data.get("targets"), list)):
        raise ValueError("Unknown coastal raid target set")
    seen = set()
    for item in data["targets"]:
        if not isinstance(item, dict) or any(type(item.get(k)) is not int or item[k] < 0 for k in ("x", "y")):
            raise ValueError("Malformed coastal raid target")
        pos = item["x"], item["y"]
        if pos in seen:
            raise ValueError("Ambiguous coastal raid target")
        seen.add(pos)
    return {"status": "partial" if data.pop("partial") else "observed", "data": data}


# Report net observations, never infer a reward from PlunderType or fixed movement costs.
_BALANCES = '''
local function balances(r,u)
 local p=Players[r.owner]
 local b={}
 b.gold=observed(function() return wNum(p:GetTreasury():GetGoldBalance()) end)
 b.faith=observed(function() return wNonneg(p:GetReligion():GetFaithBalance()) end)
 b.hp=observed(function() return wNonneg(u:GetMaxDamage()-u:GetDamage()) end)
 b.moves=observed(function() return wNonneg(u:GetMovesRemaining()) end)
 b.science=observed(function()
  local t=p:GetTechs();b.tech=wInt(t:GetResearchingTech(),0)
  return wNonneg(t:GetResearchProgress(b.tech))
 end)
 b.culture=observed(function()
  local c=p:GetCulture();b.civic=wInt(c:GetProgressingCivic(),0)
  return wNonneg(c:GetCulturalProgress(b.civic))
 end)
 return b
end
'''


def build_submit(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r
local ok,unit=pcall(function()
 local u
 r,u=prepare({unit_id})
 r.token,r.x,r.y,r.handlers={j(token)},{x},{y},{{}}
 local _,set=targets(u,r)
 local plot=visiblePlot(r,r.x,r.y)
 assert(set[plot:GetIndex()],"NOT_RAID_TARGET")
 r.before=snapshot(r,r.x,r.y)
 r.balances=balances(r,u)
 local events={{"UnitOperationStarted"}}
 r.handlers.UnitOperationStarted=function(owner,id,op)
  if wEvent(r,__civmcpRaid,owner,id) then
   if op==r.op then r.started=true else r.invalid=true end
  end
 end
 local c=r.before.civilian
 if c then
  events[#events+1]="UnitCaptured"
  r.handlers.UnitCaptured=function(owner,id,original,captor)
   if owner==c.owner and id==c.id and wOwnerEvent(r,__civmcpRaid,captor) then r.captured=true end
  end
 end
 wCheckEv(events)
 assert(wArm(r),"RAID_OBSERVER_UNAVAILABLE")
 local params,reason=permitted(u,r,r.before)
 assert(params,reason)
 r.params=params
 -- The permission call may re-enter the engine. Never send a stale war decision or plot.
 local _,currentTargets=targets(u,r)
 assert(currentTargets[r.before.index] and not startsWar(u,r.before),"RAID_PERMISSION_CHANGED")
 local current=snapshot(r,r.x,r.y)
 assert(current.signature==r.before.signature,"RAID_TARGET_CHANGED")
 assert(UnitOperationTypes.COASTAL_RAID==r.op and type(UnitManager.RequestOperation)=="function","RAID_OPERATION_UNAVAILABLE")
 assert(not gameTerminal(r.owner),"GAME_FINISHED")
 return actor(r)
end)
if not ok then wRetire(r);print("ERR:COASTAL_RAID_REFUSED|"..tostring(unit));print("{SENTINEL}");return end
wRetire(__civmcpRaid)
__civmcpRaid=r
r.entered=true
local result=UnitManager.RequestOperation(unit,r.op,r.params)
if result~=nil and result~=true then
 r.invalid=true;wRetire(r)
 print("ERR:OUTCOME_UNKNOWN|Contradictory raid response");print("{SENTINEL}");return
end
print("OK:COASTAL_RAID_REQUESTED|unit:{unit_id}|at:{x},{y}")
''', _COMMON, _BALANCES)


def build_query(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpRaid
local ok,effect,net=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.x=={x} and r.y=={y} and r.entered)
 local u=actor(r)
 assert(r.started==true)
 local b,now=r.before,snapshot(r,r.x,r.y)
 assert(now.index==b.index and now.owner==b.owner)
 local result
 if b.site and now.improvement==-1 and now.district==b.district then
  result="removed:"..b.site
 elseif b.civilian and r.captured and not now.civilian and now.target==b.target then
  result="captured:"..b.civilian.owner..":"..b.civilian.id
 else
  result="damaged:"..pillageDamage(b,now)
 end
 local pre,post=r.balances,balances(r,u)
 local values={{}}
 for _,name in ipairs({{"gold","faith","hp","moves","science","culture"}}) do
  local same=(name~="science" or pre.tech==post.tech) and (name~="culture" or pre.civic==post.civic)
  values[#values+1]=same and pre[name] and post[name] and tostring(post[name]-pre[name]) or "unknown"
 end
 assert(PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true)
 actor(r)
 return result,table.concat(values,",")
end)
if ok then
 wRetire(r)
 print("RAID_EFFECT|"..r.token.."|"..r.owner.."|"..r.id.."|"..r.x.."|"..r.y.."|"..effect.."|"..net)
end
''', _COMMON, _BALANCES)


def confirm(rows: list[str], owner: int, unit_id: int, target: tuple[int, int], token: str) -> str | None:
    row = one_row(rows, "RAID_EFFECT|", 8)
    if not row or row[1:6] != [token, str(owner), str(unit_id), *map(str, target)]:
        return None
    if not re.fullmatch(r"damaged:(?:improvement|building|district):[0-9]+|removed:(?:camp|village)|captured:[0-9]+:[0-9]+", row[6]):
        return None
    names = ("gold", "faith", "hp", "moves", "science", "culture")
    values = row[7].split(",")
    if len(values) != len(names) or any(v != "unknown" and finite_num(v) is None for v in values):
        return None
    net = ",".join(f"{k}:{v}" for k, v in zip(names, values))
    return (f"COASTAL_RAID_CONFIRMED|unit:{unit_id}|at:{target[0]},{target[1]}|{row[6]}|net_change:{net}"
            "|Observed changes only. Exact raid rewards unknown.")
