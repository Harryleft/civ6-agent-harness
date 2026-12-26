from __future__ import annotations

from collections import Counter
import math
import re

from civ_mcp.lua._helpers import (_LUA_ACTION_SCOPE, _LUA_KNOWN_RESOURCE, _LUA_UNIT_OWNER_LABEL, _LUA_VISIBLE_UNIT,
                                  SENTINEL, _bail, _bail_lua, _lua_get_unit)
from civ_mcp.lua import national_parks, unit_support
from civ_mcp.lua.priority_target import LUA_PRIORITY_ADVICE
from civ_mcp.lua.carrier import LUA_AIR_BASE, LUA_CARRIER, read_carrier
from civ_mcp.lua.rebase import LUA_REBASE_ADVICE
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows
from civ_mcp.lua._witness import W_CORE
from civ_mcp.lua._query_lib import (LUA_CITY_CENTER, LUA_COMBAT_TARGET, LUA_COMBAT_VISIBILITY, LUA_DENSE_LEN, LUA_FINITE_NN, LUA_INT,
                                    LUA_PROMOTION_AVAILABLE, LUA_READ_SAFE, end_lua)
from civ_mcp.lua.military_engineer import CONSTRUCTION_ADVICE
from civ_mcp.lua.district_target import LUA_DISTRICT_TARGET
from civ_mcp.lua.immortal import LUA_IMMORTAL, LUA_IMMORTAL_ADVICE
from civ_mcp.lua.great_person_sites import LUA_PERSON_UNITS
from civ_mcp.lua.models import (BuilderInfo, BuilderTask, BuilderTaskReport, CombatEstimate,
                                PathingEstimate, ThreatInfo, UnitInfo)
from civ_mcp.lua.resource_facts import LUA_BUILDER_TYPES, LUA_BASE_UNIT_UPKEEP, parse_resource_cost
from civ_mcp.lua.siege import LUA_SIEGE_LIVING
from civ_mcp.lua.vampire import LUA_VAMPIRE_STATE
from civ_mcp.lua.turn_readiness import LUA_TURN_READINESS
from civ_mcp.observation import Observation

_LUA_ATTACK_COUNT = """
local function unitAttacksRemaining(unit)
 local ok,value=pcall(function() return unit:GetAttacksRemaining() end)
 if ok and type(value)=="number" and value>=0 and value<math.huge and value==math.floor(value) then return value end
 return nil
end
"""

_LUA_ATTACK_MODE = LUA_IMMORTAL + _LUA_ATTACK_COUNT + """
local function gdrCityCapture(unitType,wall,garrison,distance)
 return unitType=="UNIT_GIANT_DEATH_ROBOT" and wall==0 and garrison==0 and distance==1
end
local function nativeAttackRange(unit)
 local ok,v=pcall(function() return unit:GetRange() end)
 if ok and type(v)=="number" and v>=0 and v<math.huge and v==math.floor(v) then return v end
end
local function classifyUnitAttack(unit,immortalMelee,gdrMelee)
 local info=GameInfo and GameInfo.Units and GameInfo.Units[unit:GetType()]
 if not info or (info.Domain~="DOMAIN_AIR" and info.Domain~="DOMAIN_LAND" and info.Domain~="DOMAIN_SEA") then return nil end
 if immortalMelee then
  if isImmortal(info) and immortalMeleeOperation() then return "MELEE",info end
  return nil
 end
 local function valid(v) return type(v)=="number" and v==v and v>=0 and v<math.huge end
 local function strength(method,field)
  local base=info[field]; local ok,nat=pcall(function() return unit[method](unit) end)
  if ok and valid(nat) then return valid(base) and math.max(base,nat) or nat,nat end; if valid(base) then return base end
 end
 -- Rules can establish capability, but only GetCombat reflects a hero's current era.
 local combat,nativeCombat=strength("GetCombat","Combat")
 local ranged=strength("GetRangedCombat","RangedCombat")
 local bombard,nativeBombard=strength("GetBombardCombat","Bombard")
 -- Red Death permits both modes. Never change a requested ranged attack
 -- to a melee charge just because the ranged target was refused.
 if gdrMelee then
  if info.UnitType=="UNIT_CRIPPLED_GDR" and info.Domain=="DOMAIN_LAND" and combat and combat>0 then return "MELEE",info end
  return nil
 end
 -- Current native range includes support and modifiers; a base value is not its upper bound.
 local range=nativeAttackRange(unit)
 if isImmortal(info) then
  if ranged and ranged>0 then return "RANGED",info,range end
  return nil
 end
 if info.Domain=="DOMAIN_AIR" then if (combat and combat>0) or (ranged and ranged>0) or (bombard and bombard>0) then return "AIR",info,range end
 elseif ranged~=nil and bombard~=nil then
  if bombard>ranged and bombard>0 then return "BOMBARD",info,range,nil,nativeBombard end
  if ranged>0 or bombard>0 then return "RANGED",info,range end
  if combat and combat>0 then return "MELEE",info,range,nativeCombat end
 end
 return nil
end
"""

_LUA_MELEE_ELIGIBILITY = """
local function meleeAttackEligibility(unit,params)
 local ok,code,reason=pcall(function()
  local moves=unit:GetMovesRemaining()
  if type(moves)~="number" or moves~=moves or moves==math.huge then return "ATTACK_PATH_UNKNOWN","Native movement points unavailable; no attack submitted." end
  if moves<=0 then return "NO_MOVES","Unit has no movement points for melee attack." end
  local zoc=unit:HasMovedIntoZOC()
  if type(zoc)~="boolean" then return "ATTACK_PATH_UNKNOWN","Native Zone of Control status unavailable; no attack submitted." end
  local eligible=UnitManager.CanStartOperation(unit,UnitOperationTypes.MOVE_TO,nil,params)
  if type(eligible)~="boolean" then return "ATTACK_PATH_UNKNOWN","Native melee eligibility unavailable; no attack submitted." end
  if eligible~=true then return "ATTACK_BLOCKED","Native melee target unavailable; no attack submitted." end
  if UI.IsGameCoreBusy()~=false then return "ATTACK_PATH_UNKNOWN","Native movement path unavailable while core is busy; no attack submitted." end
  local tx,ty=params[UnitOperationTypes.PARAM_X],params[UnitOperationTypes.PARAM_Y]
  local dest=Map.GetPlot(tx,ty); if not dest then return "ATTACK_PATH_UNKNOWN","Native target plot unavailable; no attack submitted." end
  local function intMin(v,m) return type(v)=="number" and v>=m and v<math.huge and v==math.floor(v) end
  local function denseLen(t)
   if type(t)~="table" then return nil end; local n=0
   for k in pairs(t) do if not intMin(k,1) then return nil end; n=n+1 end
   for i=1,n do if t[i]==nil then return nil end end; return n
  end
  local destination=dest:GetIndex()
  -- SelectedUnit.lua checks attack targets separately from movement after ZOC entry.
  -- Require the actual plot, not a presumed exemption based on cavalry class.
  if zoc then
   local targets=UnitManager.GetReachableTargets(unit)
   local n=denseLen(targets)
   if not n then return "ATTACK_PATH_UNKNOWN","Native targets after ZOC entry unavailable; no attack submitted." end
   local found=false
   for i=1,n do
    if not intMin(targets[i],0) then return "ATTACK_PATH_UNKNOWN","Malformed native attack target; no attack submitted." end
    if targets[i]==destination then found=true end
   end
   if not found then return "ZOC","Target not listed for attack after ZOC entry; no attack submitted." end
   local ids=unit:GetAbility():GetAbilities()
   local exempt=false
   for i=1,assert(denseLen(ids)) do
    local ability=GameInfo.UnitAbilities[ids[i]]
    if ability and ability.UnitAbilityType=="ABILITY_IGNORE_ZOC" then exempt=true end
   end
   if not exempt then return "ZOC","No current exemption from zone of control." end
  end
  local path=UnitManager.GetMoveToPathEx(unit,destination)
  if type(path)~="table" then return "ATTACK_PATH_UNKNOWN","Native movement path unavailable; no attack submitted." end
  local count=denseLen(path.plots)
  if count==nil or count<2 or denseLen(path.turns)~=count then return "ATTACK_PATH_UNKNOWN","Native movement path incomplete; no attack submitted." end
  for i=1,count do
   if not intMin(path.plots[i],0) or not intMin(path.turns[i],1) or (i>1 and path.turns[i]<path.turns[i-1]) then
    return "ATTACK_PATH_UNKNOWN","Native movement path malformed; no attack submitted."
   end
   local p=Map.GetPlotByIndex(path.plots[i])
   if not p or (i==1 and (p:GetX()~=unit:GetX() or p:GetY()~=unit:GetY())) or (i==count and (p:GetX()~=tx or p:GetY()~=ty)) then
    return "ATTACK_PATH_UNKNOWN","Native movement path does not match attack; no attack submitted."
   end
  end
  if path.turns[1]~=1 then return "ATTACK_PATH_UNKNOWN","Native movement path has no current-turn origin; no attack submitted." end
  if path.turns[count]>1 then return "ATTACK_DEFERRED","Native melee path arrives after this turn; no attack submitted." end
 end)
 if not ok then return "ATTACK_PATH_UNKNOWN","Native melee eligibility unavailable; no attack submitted." end
 return code,reason
end
"""

_LUA_ATTACK_VISIBILITY = (
    'local function attackTargetVisibility(owner,x,y) local ok,v=pcall(function() return PlayersVisibility[owner]:IsVisible(x,y) end); '
    'if ok and type(v)=="boolean" then return v end; return nil end\n'
)

# Encode only typed observations. tostring would allow strings and tables
# with __tostring to masquerade as a Boolean confirmation.
_LUA_CORE_BUSY = """
local function coreBusyText()
 local ok,v=pcall(function() return UI.IsGameCoreBusy() end)
 if ok and type(v)=="boolean" then return v and "true" or "false" end
 return "unknown"
end
"""


_LUA_UNIT_READINESS = (
    'local function unitReady(unit) local ok,v=pcall(function() return unit:IsReadyToMove() end); '
    'if ok and type(v)=="boolean" then return v end; return nil end\n'
)


_LUA_UNIT_STAT = LUA_INT + LUA_READ_SAFE + """
local function unitStat(unit,method)
 local value=observed(function() return unit[method](unit) end)
 if integer(value) and value>=0 then return value end
 return nil
end
local function airDefense(unit,entry)
 local base=entry and entry.AntiAirCombat
 if not integer(base) or base<0 then base=nil end
 return base,unitStat(unit,"GetAntiAirCombat")
end
"""


_ACTIVITIES = ("AWAKE", "HOLD", "SLEEP", "HEAL", "SENTRY", "OPERATION", "INTERCEPT")
_LUA_ACTIVITIES = """
local activityNames={}
for _,name in ipairs({""" + ",".join(map(repr, _ACTIVITIES)) + """}) do
 local code=ActivityTypes and ActivityTypes["ACTIVITY_"..name]
 if integer(code) then activityNames[code]=name end
end
"""


def build_units_query() -> str:
    from civ_mcp.lua.air_pillage import LUA_AIR_PILLAGE
    return end_lua(LUA_JSON + LUA_PERSON_UNITS + LUA_BUILDER_TYPES + LUA_AIR_PILLAGE + LUA_PRIORITY_ADVICE + CONSTRUCTION_ADVICE + LUA_CITY_CENTER + LUA_SIEGE_LIVING + LUA_DISTRICT_TARGET + LUA_PROMOTION_AVAILABLE + _LUA_UNIT_STAT + _LUA_ACTIVITIES + LUA_BASE_UNIT_UPKEEP + LUA_REBASE_ADVICE + LUA_CARRIER + LUA_AIR_BASE + national_parks.LUA_PARK_REPORT + _LUA_ATTACK_MODE + _LUA_MELEE_ELIGIBILITY + LUA_IMMORTAL_ADVICE + _LUA_UNIT_READINESS + LUA_COMBAT_VISIBILITY + _LUA_ATTACK_VISIBILITY + r"""
-- Possessing a passive does not establish whether a terrain bonus was applied.
local function passives(u)
 local ids=u:GetAbility():GetAbilities()
 local present={}
 for i=1,assert(_denseLen(ids)) do
  local key=ids[i]
  assert(integer(key))
  local row=GameInfo.UnitAbilities[key]
  assert((row.Index==nil and row.Hash==nil) or row.Index==key or row.Hash==key)
  local name=row.UnitAbilityType
  assert(type(name)=="string" and name~="" and not present[name])
  present[name]=true
 end
 return present
end
-- The type's base upkeep does not include formation modifiers or prove a shortfall.
local function currentUpkeep(me,ut)
 local row=GameInfo.Units_XP2 and GameInfo.Units_XP2[ut]
 local upkeep=row and row.UnitType==ut and baseUnitUpkeep(row)
 if not upkeep then return end
 local stock=observed(function()
  local resource=GameInfo.Resources[row.ResourceMaintenanceType]
  local supplies=Players[me]:GetResources()
  if resource.ResourceType==row.ResourceMaintenanceType and integer(resource.Index)
     and resource.Index>=0 and supplies:IsResourceVisible(resource.Index)==true then
   return supplies:GetResourceAmount(resource.Index)
  end
 end)
 return upkeep..":"..(integer(stock) and stock>=0 and stock or "?")
end

""" + unit_support.LUA_SUPPORT + r"""
local rows,emit=rowSink(); local id=Game.GetLocalPlayer()
local function heroStatus(u,ut)
 if ut~="UNIT_QUESTING_KNIGHT" and not ut:match("^UNIT_HERO_") then return end
 local life=observed(function() return u:GetProperty(UnitPropertyKeys.LifespanRemaining) end)
 if not integer(life) or life<0 then life=nil end
 return {life=life or NULL}
end
-- UnitFlagManager.GetLevyTurnsRemaining treats zero turns left as active.
-- Report the current formation only. CombatManager owns all strength modifiers.
local function activeLevy(u,turn)
 local cs=unitStat(u,"GetCombat")
 if cs==nil then return nil end
 if cs==0 then return false end
 local original=u:GetOriginalOwner()
 if not integer(original) or original<0 then return nil end
 if original==id then return false end
 local start,duration=u:GetProperty("LEVY_TURN"),u:GetProperty("LEVY_DURATION")
 if start~=nil and duration~=nil then
  if not integer(start) or not integer(duration) or start>turn or duration<0 then return nil end
  return turn<=start+duration
 end
 local influence=Players[original]:GetInfluence()
 local elapsed=influence:GetLevyTurnCounter()
 if not integer(elapsed) then return nil end
 if elapsed<0 then return false end
 local suzerain,limit=influence:GetSuzerain(),influence:GetLevyTurnLimit()
 if not integer(suzerain) or not integer(limit) or limit<0 then return nil end
 return suzerain==id and elapsed<=limit
end
local function adjacentLevies(x,y)
 local turn,count=Game.GetCurrentGameTurn(),0
 if not integer(turn) then return nil end
 for _,other in Players[id]:GetUnits():Members() do
  local ox,oy=other:GetX(),other:GetY()
  if ox~=-9999 then
   local distance=Map.GetPlotDistance(x,y,ox,oy)
   if not integer(distance) or distance<0 then return nil end
   if distance==1 then
    if other:GetOwner()~=id then return nil end
    local active=activeLevy(other,turn)
    if active==nil then return nil end
    if active then count=count+1 end
   end
  end
 end
 if Game.GetCurrentGameTurn()==turn then return count end
end
local improvementActors={}
if GameInfo.Improvement_ValidBuildUnits then
 for link in GameInfo.Improvement_ValidBuildUnits() do
  if not (link.ValidRepairOnly==true or link.ValidRepairOnly==1) then
   local links=improvementActors[link.UnitType] or {}
   if link.ImprovementType then links[link.ImprovementType]=link end
   improvementActors[link.UnitType]=links
  end
 end
end
for _,u in Players[id]:GetUnits():Members() do
 local x,y=u:GetX(),u:GetY()
 if x~=-9999 then
  local uid,entry=u:GetID(),GameInfo.Units[u:GetType()]
  local ut=(entry and entry.UnitType or "UNKNOWN")
  local charges
  -- Units with build charges (including combat units) need a live balance, even at zero.
  if builderTypes[ut] or ut=="UNIT_BUILDER" or ut=="UNIT_VAMPIRE" or ut=="UNIT_MILITARY_ENGINEER" or (entry and integer(entry.BuildCharges) and entry.BuildCharges>0) then
   charges=unitStat(u,"GetBuildCharges")
  else charges=u:GetBuildCharges() or 0 end
  local cs,rs=unitStat(u,"GetCombat"),unitStat(u,"GetRangedCombat")
  -- Rule strength is not an effective interception result or a native attack action.
  local baseAA,aa=airDefense(u,entry)
  local flags=observed(function() return passives(u) end)
  local extra={anti_air=aa}
  if ut=="UNIT_HUNGARY_BLACK_ARMY" then
   extra.levies=observed(function() return adjacentLevies(x,y) end)
  elseif ut=="UNIT_OTTOMAN_BARBARY_CORSAIR" and flags and flags.ABILITY_CORSAIR and flags.ABILITY_COASTAL_RAID then
   local cost=observed(function() return GlobalParameters.COASTAL_RAID_ADVANCED_MOVEMENT_COST end)
   if integer(cost) and cost>=0 then extra.raid_cost=cost end
  end
  local buildCharges=charges
  if (ut=="UNIT_BUILDER" or ut=="UNIT_MILITARY_ENGINEER") and u:GetMovesRemaining()>0 then
   local actions=A()
   constructionOptions(u,id,ut,buildCharges,function(kind) actions[#actions+1]=kind end)
   if #actions>0 then extra.construction=actions end
  end
  local nm = Locale.Lookup(u:GetName())
  local gp=u:GetGreatPerson()
  -- Great Person uses are independent of build charges (e.g. Corporations).
  local person=personUnits[ut]
  if gp and not person then
   local gpc=observed(function() return gp:GetActionCharges() end); if gpc and gpc>0 then charges=gpc end
  end
  local relName,rIdx="",observed(function() return u:GetReligionType() end)
  local spreads,canSpread
  if ut=="UNIT_MISSIONARY" then
   spreads=unitStat(u,"GetSpreadCharges")
   canSpread=observed(function()
    if spreads==0 or u:GetMovesRemaining()<=0 or (integer(rIdx) and rIdx<=0) then return false end
    if spreads==nil or not integer(rIdx) or UI.IsGameCoreBusy()~=false then return nil end
    local op=GameInfo.UnitOperations.UNITOPERATION_SPREAD_RELIGION
    if not integer(op.Hash) or op.InterfaceMode~=nil or not integer(OperationResultsTypes.NO_TARGETS) then return nil end
    local allowed=UnitManager.CanStartOperation(u,op.Hash,nil,false,OperationResultsTypes.NO_TARGETS)
    if type(allowed)=="boolean" then return allowed end
   end)
  elseif not person and charges==0 then local sp=observed(function() return u:GetSpreadCharges() end); if sp and sp>0 then charges=sp end end
  if integer(rIdx) and rIdx>=0 then for row in GameInfo.Religions() do if row.Index==rIdx then relName=row.ReligionType; break end end end
  local targets=A()
  local mode,_,attackRange,_,nativeBombard=classifyUnitAttack(u)
  local attacksRemaining=unitAttacksRemaining(u)
  local immortal=isImmortal(entry)
  local rng=mode=="MELEE" and 1 or attackRange
  if immortal then rng=math.max(1,attackRange or 0) end
  if (mode or immortal) and attacksRemaining~=nil and rng and rng>0 and (mode=="AIR" or u:GetMovesRemaining()>0) then
   local function inspectTile(tx,ty,d)
    if PlayersVisibility[id]:IsVisible(tx,ty)==true then
     local occupants,losOK,requiresAttack,orders={},nil,false,""
     local city=observed(function() return CityManager.GetCityAt(tx,ty) end)
     local known,district=pcall(function() if not city then return combatDistrictAt(tx,ty) end end)
     if known and (city or district) then
      -- A defended district is a target even without a unit garrison.
      -- Keep the two defense pools separate and ask native permission each read.
      local target=observed(function()
       if not siegeLiving(u,u:GetMaxDamage()-u:GetDamage()) then return end
       local target=city or district
       local owner,cid=target:GetOwner(),target:GetID()
       if not integer(owner) or owner<0 or owner>63 or owner==id or not integer(cid) or cid<0
        or target:GetX()~=tx or target:GetY()~=ty or Players[id]:GetDiplomacy():IsAtWarWith(owner)~=true then return end
       local center=district or _cityCenter(city)
       if not center or center:GetOwner()~=owner then return end
       local wall,garrison=districtPools(center)
       local melee=mode=="MELEE" or (not district and gdrCityCapture(ut,wall,garrison,d))
       if attacksRemaining<=0 or ((district or not immortal and not melee) and wall==0 and garrison==0) then return end
       local params={[UnitOperationTypes.PARAM_X]=tx,[UnitOperationTypes.PARAM_Y]=ty}
       if immortal then
        orders=immortalOrders(u,tx,ty,d,attackRange,mode=="RANGED" and (wall>0 or garrison>0))
        if not orders then return end
       elseif melee then
        params[UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.ATTACK
        if meleeAttackEligibility(u,params)~=nil then return end
       else
        local op=UnitOperationTypes.RANGE_ATTACK; if mode=="AIR" then op=UnitOperationTypes.AIR_ATTACK end
        if op==nil or UnitManager.CanStartOperation(u,op,nil,params)~=true then return end
       end
       local kind=district and GameInfo.Districts[district:GetType()].DistrictType or "DISTRICT_CITY_CENTER"
       return kind.."@"..tx..","..ty.."(wall:"..wall..",garrison:"..garrison..",owner:"..owner..",id:"..cid..")"
      end)
      if target then occupants[#occupants+1]=target end
     elseif known then
      local pu=Map.GetUnitsAt(tx,ty); if pu then for other in pu:Units() do
       -- As in visibleCombatTarget, an unresolved escort stack is not an attack candidate.
       if not combatUnitVisible(id,other) then occupants={}; break end
       local oo=other:GetOwner()
       if oo~=id and (oo==63 or Players[id]:GetDiplomacy():IsAtWarWith(oo)) then
        if losOK==nil then
         if immortal then
          orders=immortalOrders(u,tx,ty,d,attackRange,mode=="RANGED" and attacksRemaining>0)
          losOK=orders~=nil
         elseif mode=="MELEE" then losOK=meleeAttackEligibility(u,{[UnitOperationTypes.PARAM_X]=tx,[UnitOperationTypes.PARAM_Y]=ty,[UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.ATTACK})==nil
         else
          local op=UnitOperationTypes.RANGE_ATTACK; if mode=="AIR" then op=UnitOperationTypes.AIR_ATTACK end
          losOK=op~=nil and observed(function() return UnitManager.CanStartOperation(u,op,nil,{[UnitOperationTypes.PARAM_X]=tx,[UnitOperationTypes.PARAM_Y]=ty}) end)==true
         end
        end
        if not losOK or attackTargetVisibility(id,tx,ty)~=true or not combatUnitVisible(id,other) then occupants={}; break end
        local eI=GameInfo.Units[other:GetType()]
        if not eI or eI.Combat~=0 then requiresAttack=true end
        occupants[#occupants+1]=(eI and eI.UnitType or "UNKNOWN").."@"..tx..","..ty.."("..(other:GetMaxDamage()-other:GetDamage()).."hp)"
       end
      end end
     end
     if #occupants>0 and (attacksRemaining>0 or ((mode=="MELEE" or immortal) and not requiresAttack)) then targets[#targets+1]=table.concat(occupants,", ")..orders end
    end
   end
   -- Wrap and de-duplicate only through native hex coordinates. Retain
   -- the offset fallback for rulesets without the range helper.
   local seen={}
   for dy=-rng,rng do for dx=-rng,rng do
    local tx,ty=x+dx,y+dy
    if Map.GetPlotXYWithRangeCheck then
     local plot=Map.GetPlotXYWithRangeCheck(x,y,dx,dy,rng)
     local index=plot and plot:GetIndex()
     if index and not seen[index] then
      seen[index]=true;tx,ty=plot:GetX(),plot:GetY()
     else tx=nil end
    end
    local d=tx and Map.GetPlotDistance(x,y,tx,ty)
    if d and d>=1 and d<=rng then inspectTile(tx,ty,d) end
   end end
   -- SelectedUnit.lua also lists move-and-attack destinations. Treat them
   -- as candidates only; visibility, war, permission and path still apply.
   if mode=="MELEE" and attacksRemaining>0 then
    local reachable=observed(function()
     if UI.IsGameCoreBusy()==false then return UnitManager.GetReachableTargets(u) end
    end)
    if type(reachable)=="table" then
     local seen={}
     for _,index in ipairs(reachable) do
      if integer(index) and index>=0 and not seen[index] then
       seen[index]=true
       local plot=observed(function() return Map.GetPlotByIndex(index) end)
       if plot then
        local tx,ty=plot:GetX(),plot:GetY()
        local d=Map.GetPlotDistance(x,y,tx,ty)
        if d>1 then inspectTile(tx,ty,d) end
       end
      end
     end
    end
   end
  end
  if mode=="AIR" and attacksRemaining and attacksRemaining>0 then
   pcall(addAirPillageTargets,u,id,targets)
  end
  local promotable=observed(function() return promotionAvailable(u) end)
  local canUp,upName,upCost,upResource,upReasons=nil,"",0,"",A()
  -- Publish only after the entire native quote succeeds. A failed getter
  -- must never leave a partially initialized free upgrade in the roster.
  -- nil means the native quote is unknown; only an explicit refusal is false.
  pcall(function()
   local allowed,res=UnitManager.CanStartCommand(u,UnitCommandTypes.UPGRADE,false,true)
   if type(allowed)~="boolean" then return end
   -- UnitPanel can report a price and reasons even while the command is disabled.
   if not allowed then
    canUp=false
    local reasons=observed(function() return res[UnitOperationResults.FAILURE_REASONS] end)
    if type(reasons)=="table" then
     for _,key in ipairs(reasons) do
      local reason=observed(function() return Locale.Lookup(key) end)
      if type(reason)=="string" and reason~="" then upReasons[#upReasons+1]=reason end
     end
    end
   end
   local tgt=type(res)=="table" and UnitCommandResults and UnitCommandResults.UNIT_TYPE and res[UnitCommandResults.UNIT_TYPE]
   if not integer(tgt) or tgt<0 then return end
   local cost=u:GetUpgradeCost()
   if not integer(cost) or cost<0 then return end
   local info=GameInfo.Units[tgt]
   if not info or (info.Index~=nil and info.Index~=tgt) or type(info.UnitType)~="string"
      or not info.UnitType:match("^UNIT_[A-Z0-9_]+$") or info.UnitType==ut then return end
   local term=""
   if GameInfo.Units_XP2~=nil then
    local idx,amount=u:GetUpgradeResourceCost()
    if not integer(idx) or idx< -1 then return end
    if idx>=0 then
     local r=GameInfo.Resources[idx]
     local stock=Players[id]:GetResources():GetResourceAmount(idx)
     if not integer(amount) or amount<0 or not integer(stock) or stock<0 or (allowed and stock<amount) or r.Index~=idx
        or not r.ResourceType:match("^RESOURCE_[A-Z0-9_]+$") then return end
     term=r.ResourceType..":"..amount..":"..stock
    end
   end
   canUp,upName,upCost,upResource=allowed,info.UnitType,cost,term
  end)
  local validImps=A()
  local actionCharges=unitStat(u,parkActorType(ut) and "GetParkCharges" or "GetActionCharges")
  if ut=="UNIT_SOOTHSAYER" then actionCharges=unitStat(u,"GetDisasterCharges") end
  if ut=="UNIT_SCHOLAR" or ut=="UNIT_PLAGUE_DOCTOR" or ut=="UNIT_FLAGELLANT" then
   actionCharges=observed(function()
    local used,cap=u:GetProperty("Charges"),u:GetProperty("MaxCharges")
    if integer(used) and integer(cap) and cap>0 and used>=0 and used<=cap then return cap-used end
   end)
  end
  if person then actionCharges=unitStat(gp,"GetActionCharges") end
  if u:GetMovesRemaining()>0 then
   if buildCharges~=nil and (buildCharges>0 or improvementActors[ut]) and GameInfo.Improvements then
    -- Expansion improvements such as solar farms can have Buildable=false.
    for imp in GameInfo.Improvements() do
     pcall(function()
      if builderTypes[ut] and ut~="UNIT_BUILDER" then
       local link=improvementActors[ut] and improvementActors[ut][imp.ImprovementType]
       if (link and buildCharges==0 and link.ConsumesCharge~=false) or (not link and improvementActors[ut] and next(improvementActors[ut])) then return end
      end
      if not buildsAdjacent(imp) and improvementAllowed(u,imp,x,y,false)==true then
       validImps[#validImps+1]=imp.ImprovementType
      end
     end)
    end
   end
  end
  local damage,maximum=u:GetDamage(),u:GetMaxDamage()
  emit("UNIT",uid,uid%65536,nm,ut,x,y,u:GetMovesRemaining(),u:GetMaxMoves(),maximum-damage,maximum,
   cs,rs,charges,targets,promotable,canUp,upName,upCost,validImps,relName,unitReady(u),actionCharges,upResource,unitStat(u,"GetReligiousHealCharges"),baseAA,spreads,canSpread)
  if #upReasons>0 then extra.upgrade_reasons=upReasons end
  if entry and entry.PromotionClass=="PROMOTION_CLASS_SIEGE" then
   local function owned(name)
    local value=observed(function()
     local row=GameInfo.UnitPromotions[name]
     if row and row.UnitPromotionType==name and integer(row.Index) and row.Index>=0 then
      return u:GetExperience():HasPromotion(row.Index)
     end
    end)
    if type(value)=="boolean" then return value end
    return NULL
   end
   -- Support and promotions may change range. Only CanStartOperation authorizes a target.
   extra.siege={bombard=integer(nativeBombard) and nativeBombard or NULL,attack_range=attackRange or NULL,
    expert_crew=owned("PROMOTION_EXPERT_CREW"),forward_observers=owned("PROMOTION_FORWARD_OBSERVERS")}
  end
  extra.hero=heroStatus(u,ut)
  local activity=observed(function() return UnitManager.GetActivityType(u) end)
  extra.condition={activity=activityNames[activity] or NULL,fortify_turns=unitStat(u,"GetFortifyTurns") or NULL,
                          attacks_remaining=attacksRemaining or NULL}
  if mode=="RANGED" or mode=="BOMBARD" then
   local sight=entry.BaseSightRange
   extra.ranged={range=attackRange or NULL,base_sight_range=integer(sight) and sight>=0 and sight or NULL}
  end
  extra.upkeep=observed(function() return currentUpkeep(id,ut) end)
  if flags then
   extra.movement={clear_terrain_start=flags.ABILITY_HEAVY_CHARIOT==true,ignore_zoc=flags.ABILITY_IGNORE_ZOC==true}
  end
  if entry and entry.Domain=="DOMAIN_LAND" then
   local embarked=observed(function() return u:IsEmbarked() end)
   if type(embarked)=="boolean" then extra.embarked=embarked end
  end
  local function listed(name)
   if not flags then return NULL end
   return flags[name]==true
  end
  if (entry and entry.FormationClass=="FORMATION_CLASS_SUPPORT") or (baseAA or 0)>0 or (aa or 0)>0 then
   extra.air_cover_listed=listed("ABILITY_ANTI_AIR_COVER")
  end
  recordSupport(flags,extra,uid,ut,entry,x,y,damage,maximum,mode,attackRange)
  if ut=="UNIT_AIRCRAFT_CARRIER" then
   local planes=observed(function() return carrierAircraft(u) end)
   if planes then for _,pair in ipairs(planes) do A(pair) end; A(planes) end
   extra.carrier={slots=unitStat(u,"GetAirSlots") or NULL,aircraft=planes or NULL}
  end
  if entry and entry.PromotionClass=="PROMOTION_CLASS_NAVAL_RAIDER" then
   extra.raider={stealth=listed("ABILITY_STEALTH"),see_hidden=listed("ABILITY_SEE_HIDDEN"),
                 ignore_zoc=listed("ABILITY_IGNORE_ZOC")}
  elseif ut=="UNIT_DESTROYER" then
   extra.see_hidden=listed("ABILITY_SEE_HIDDEN")
  end
  if entry and entry.Domain=="DOMAIN_AIR" then
   -- The current activity alone cannot predict a future interception.
   local intercept=ActivityTypes and ActivityTypes.ACTIVITY_INTERCEPT
   extra.air={attack_range=integer(attackRange) and attackRange or NULL,intercept_activity=NULL}
   if integer(activity) and integer(intercept) then extra.air.intercept_activity=activity==intercept end
   if extra.air.intercept_activity==false then
    extra.station=observed(function() return airBase(id,uid,x,y) end)
   end
   extra.bases=rebaseAdvice(u,entry,x,y)
  end
  if ut=="UNIT_SPEC_OPS" or (entry and entry.Domain=="DOMAIN_AIR" and (entry.CanTargetAir==true or entry.CanTargetAir==1)) then
   extra.priority=observed(function() return priorityAdvice(u) end) or NULL
  end
  if parkActorType(ut) then
   extra.park=observed(function() return parkReport(u,id,actionCharges) end) or {}
  end
  if next(extra) then local row=rows[#rows];row[#row+1]=extra end
 end
end
matchSupport(id)
print("UNITS_JSON|"..encode({schema_version=1,rows=rows}))""")


_LUA_MOVE_OCCUPANTS = """
local function moveOccupants(me,units,x,y)
 local capture=false
 if units then for other in units:Units() do
  local owner=other:GetOwner()
  if owner~=me then
   local plotVisible=PlayersVisibility[me]:IsVisible(x,y)
   assert(type(plotVisible)=="boolean","Plot visibility unknown")
   local visible=plotVisible and PlayersVisibility[me]:IsUnitVisible(other)
   assert(type(visible)=="boolean","Unit visibility unknown")
   if visible then
    local war=owner==63 or Players[me]:GetDiplomacy():IsAtWarWith(owner)
    assert(type(war)=="boolean","War relation unknown")
    if war then
     local info=GameInfo.Units[other:GetType()]
     assert(info and type(info.FormationClass)=="string","Unit formation class unknown")
     if info.FormationClass~="FORMATION_CLASS_CIVILIAN" and info.FormationClass~="FORMATION_CLASS_SUPPORT" then
      return nil,"ENEMY_UNIT_MOVE|Visible hostile combat unit occupies the destination."
     end
     capture=true
    end
   end
  end
 end end
 return capture
end
"""


# 原地耗点可能没有移动段完成事件。正常确认和重连均须看到本次移动已被停用并清空。
LUA_CLEARED_MOVE = """
local function clearedMove(q,u)
 if q.uncertain or q.chainInvalid or q.moveCapable~=true or q.moveStage~="CLEARED" then return end
 local op=GameInfo.UnitOperations.UNITOPERATION_MOVE_TO
 if op.Hash~=q.moveHash or op.Index~=q.moveIndex or op.Hash~=UnitOperationTypes.MOVE_TO then return end
 if u:GetX()~=q.moveX or u:GetY()~=q.moveY or UnitManager.GetQueuedDestination(u)~=nil then return end
 if q.moveX~=q.fromX or q.moveY~=q.fromY then return "CLEARED" end
 local moves=u:GetMovesRemaining()
 if scopeIndex(q.movesBefore) and scopeIndex(moves) and moves>0 and moves<q.movesBefore
    and u:IsReadyToMove()==true and UI.IsProcessingMessages()==false then return "BLOCKED" end
end
"""


def _move_city_guard(target_x: int, target_y: int) -> str:
    return f"""
if CityManager and CityManager.GetCityAt then
 local known,hostile=pcall(function()
  local visible=PlayersVisibility[me]:IsVisible({target_x},{target_y})
  assert(type(visible)=="boolean")
  if not visible then return false end
  local city=CityManager.GetCityAt({target_x},{target_y})
  if not city then return false end
  local owner=city:GetOwner()
  assert(integer(owner) and owner>=0 and owner<=63)
  return owner~=me and Players[me]:GetDiplomacy():IsAtWarWith(owner)
 end)
 if not known or type(hostile)~="boolean" then {_bail("ERR:MOVE_TARGET_UNKNOWN|City eligibility unavailable.")} end
 if hostile then {_bail("ERR:ENEMY_CITY_MOVE|An enemy city requires an eligible attacker. For siege support, choose a legal adjacent tile.")} end
end"""


def build_move_unit(unit_index: int, target_x: int, target_y: int, *, witness_token: str | None = None,
                    seed_visibility: bool = False) -> str:
    visibility = ""
    if seed_visibility:
        from civ_mcp.lua.map import build_revealed_tiles_seed_query
        visibility = f"pcall(function()\n{build_revealed_tiles_seed_query()}\nend)"
    witness = ""
    if witness_token is not None:
        witness = f"""
local prior=__civmcpMoveSegment
if prior and not prior.closed then {_bail("ERR:OUTCOME_UNKNOWN|Prior native movement witness is unresolved; no move submitted.")} end
if prior and prior.handler then pcall(function() Events.UnitOperationSegmentComplete.Remove(prior.handler) end) end
for name,handler in pairs(prior and prior.moveHandlers or {{}}) do pcall(function() Events[name].Remove(handler) end) end
local q={{token="{witness_token}",owner=me,id=unit:GetID(),civ=PlayerConfigurations[me]:GetCivilizationTypeName(),
 seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),turn=Game.GetCurrentGameTurn(),fromX=fromX,fromY=fromY,
 targetX={target_x},targetY={target_y},movesBefore=unit:GetMovesRemaining(),done=false,closed=false,entered=false,returned=false}}
__civmcpMoveSegment=q
q.handler=function(player,unitID,hCommand,iData1) pcall(function()
 if __civmcpMoveSegment~=q or q.entered~=true or player~=q.owner or unitID~=q.id or not sameScope(q) or q.closed or q.done then return end
 q.done=true; q.rawCommand,q.rawData=tostring(hCommand),tostring(iData1)
 pcall(function() Events.UnitOperationSegmentComplete.Remove(q.handler) end)
end) end
if not pcall(function() Events.UnitOperationSegmentComplete.Add(q.handler) end) then
 q.closed=true; pcall(function() Events.UnitOperationSegmentComplete.Remove(q.handler) end)
 {_bail("ERR:MOVE_WITNESS_UNAVAILABLE|Native movement witness unavailable; no move submitted.")}
end
q.moveHandlers={{}}
local partialArmed=pcall(function()
 local op=GameInfo.UnitOperations.UNITOPERATION_MOVE_TO
 assert(scopeIndex(op.Index) and scopeInteger(op.Hash) and op.Hash==UnitOperationTypes.MOVE_TO)
 q.moveIndex,q.moveHash=op.Index,op.Hash
 local function bind(name,observe)
  local handler=function(owner,id,a,b)
   if __civmcpMoveSegment~=q or q.entered~=true or owner~=q.owner or id~=q.id then return end
   local ok=pcall(function() if not sameScope(q) then q.uncertain=true; return end; if q.uncertain or q.chainInvalid then return end; observe(a,b) end)
   if not ok then q.uncertain=true end
  end
  q.moveHandlers[name]=handler; assert(Events[name].Add(handler)~=false)
 end
 bind("UnitOperationAdded",function(slot,idx) if q.moveStage==nil and slot==0 and idx==q.moveIndex then q.moveStage="ADDED" elseif q.moveStage~=nil then q.chainInvalid=true end end)
 bind("UnitMoveComplete",function(x,y) if q.moveStage=="ADDED" and scopeIndex(x) and scopeIndex(y) then q.moveX,q.moveY,q.moveStage=x,y,"MOVED" elseif q.moveStage~=nil then q.chainInvalid=true end end)
 bind("UnitOperationDeactivated",function(hash,reason)
  if not q.moveStage then return end
  if hash~=q.moveHash or reason~=1 or (q.moveStage~="ADDED" and q.moveStage~="MOVED") then q.chainInvalid=true; return end
  if q.moveStage=="ADDED" then q.moveX,q.moveY=q.fromX,q.fromY end
  q.moveStage="DEACTIVATED"
 end)
 bind("UnitOperationsCleared",function(a,b) if q.moveStage=="DEACTIVATED" and a==0 and b==0 then q.moveStage="CLEARED" elseif q.moveStage~=nil then q.chainInvalid=true end end)
end)
q.moveCapable=partialArmed
if not partialArmed then for name,handler in pairs(q.moveHandlers) do pcall(function() Events[name].Remove(handler) end) end end"""
    return end_lua(f"""{_LUA_ACTION_SCOPE}{LUA_INT}{LUA_DENSE_LEN}{LUA_READ_SAFE}{_LUA_MOVE_OCCUPANTS}
{_lua_get_unit(unit_index)}
{_move_city_guard(target_x, target_y)}
if unit:GetMovesRemaining()<=0 then
 local count=observed(function() return unit:GetFormationUnitCount() end)
 if type(count)=="number" and count>1 then
  {_bail("ERR:NO_MOVES|Selected unit has no movement points. Check unit list for another member of this escort formation with moves remaining and issue the move to that member.")}
 end
 {_bail("ERR:NO_MOVES|Unit has no movement points remaining this turn. Use skip or wait until next turn.")}
end
if observed(function() return UnitManager.CanStartOperation(unit,UnitOperationTypes.MOVE_TO,nil,true) end)~=true then
 {_bail("ERR:CANNOT_MOVE|Native movement eligibility unavailable or refused; no move submitted.")}
end
local unitInfo=GameInfo.Units[unit:GetType()]; local isCivilian=(unitInfo and unitInfo.FormationClass=="FORMATION_CLASS_CIVILIAN"); local religiousMover=false
if isCivilian and unitInfo.TrackReligion==true then
 local layerOK,occupied=pcall(function()
  local function rUnits(x,y,vis)
   local plot=Map.GetPlot(x,y); assert(plot); local units=Units.GetUnitsInPlotLayerID(plot,3); assert(type(units)=="table")
   local cnt=0; for k,o in pairs(units) do assert(scopeIndex(k) and k>0); if vis then assert(vis:IsUnitVisible(o)==true) end
    assert(scopeIndex(o:GetID()) and scopePlayer(o:GetOwner()) and o:GetX()==x and o:GetY()==y); cnt=cnt+1 end
   for i=1,cnt do assert(units[i]~=nil) end; return units
  end
  local found=0; for _,o in ipairs(rUnits(unit:GetX(),unit:GetY())) do if o:GetID()==unit:GetID() and o:GetOwner()==me then found=found+1 end end; assert(found==1)
  local vis=PlayersVisibility[me]; assert(vis:IsVisible({target_x},{target_y})==true); return #rUnits({target_x},{target_y},vis)>0
 end)
 if not layerOK then {_bail("ERR:MOVE_LAYER_UNKNOWN|Native religious placement layer unavailable or unverified; no move submitted.")} end
 if occupied then {_bail("ERR:STACKING_CONFLICT|Native religious placement layer is occupied; no move submitted.")} end
 religiousMover=true
end
local tgtUnits=Map.GetUnitsAt({target_x},{target_y})
if tgtUnits then for other in tgtUnits:Units() do if other:GetOwner()==me then
 local oi=GameInfo.Units[other:GetType()]; local oc=(oi and oi.FormationClass=="FORMATION_CLASS_CIVILIAN")
 local sepAir=oi and oi.Domain=="DOMAIN_AIR" and unitInfo and (unitInfo.Domain=="DOMAIN_LAND" or unitInfo.Domain=="DOMAIN_SEA")
 local sepSup=unitInfo and oi and unitInfo.Domain=="DOMAIN_LAND" and oi.Domain=="DOMAIN_LAND" and ((unitInfo.FormationClass=="FORMATION_CLASS_LAND_COMBAT" and oi.FormationClass=="FORMATION_CLASS_SUPPORT") or (unitInfo.FormationClass=="FORMATION_CLASS_SUPPORT" and oi.FormationClass=="FORMATION_CLASS_LAND_COMBAT"))
 -- A land escort and a ship can share a tile if the target and path checks below allow entry.
 local sepNaval=unitInfo and oi and ((unitInfo.Domain=="DOMAIN_SEA" and oi.Domain=="DOMAIN_LAND") or (unitInfo.Domain=="DOMAIN_LAND" and oi.Domain=="DOMAIN_SEA"))
 if isCivilian==oc and not religiousMover and not sepAir and not sepNaval and not sepSup then
  {_bail_lua(f'"ERR:STACKING_CONFLICT|Friendly "..(oi and oi.UnitType or "unit").." already on ({target_x},{target_y}). Cannot stack same formation class."')}
 end
end end end
local fromX,fromY=unit:GetX(),unit:GetY()
local params={{[UnitOperationTypes.PARAM_X]={target_x},[UnitOperationTypes.PARAM_Y]={target_y}}}
local ignoreFog=observed(function() return UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION end)
local function mFlag(v) return integer(v) and v>0 end
if not mFlag(ignoreFog) or UnitOperationTypes.PARAM_MODIFIERS==nil then {_bail("ERR:MOVE_MODIFIER_UNAVAILABLE|Native fog movement modifier unavailable; no move submitted.")} end
params[UnitOperationTypes.PARAM_MODIFIERS]=ignoreFog
local known,hasHostile,refusal=pcall(moveOccupants,me,tgtUnits,{target_x},{target_y})
if not known then {_bail("ERR:MOVE_TARGET_UNKNOWN|Native target occupancy or war relationship unavailable; no move submitted.")} end
if refusal then {_bail_lua('"ERR:"..refusal.." No move submitted."')} end
if hasHostile then
 local atk=UnitOperationMoveModifiers.ATTACK; if not mFlag(atk) then {_bail("ERR:MOVE_MODIFIER_UNAVAILABLE|Native hostile movement modifier unavailable; no move submitted.")} end
 params[UnitOperationTypes.PARAM_MODIFIERS]=ignoreFog+atk
end
if observed(function() return UnitManager.CanStartOperation(unit,UnitOperationTypes.MOVE_TO,nil,params) end)~=true then
 {_bail("ERR:CANNOT_MOVE_TARGET|Native target movement eligibility unavailable or refused; no move submitted.")}
end
local pathOK,pathStatus=pcall(function()
 if UI.IsGameCoreBusy()~=false then return "UNKNOWN" end
 local dest=Map.GetPlot({target_x},{target_y}); if not dest then return "UNKNOWN" end
 local path=UnitManager.GetMoveToPathEx(unit,dest:GetIndex()); if type(path)~="table" then return "UNKNOWN" end
 local count=_denseLen(path.plots); if count==nil or _denseLen(path.turns)~=count then return "UNKNOWN" end
 if count==0 then return PlayersVisibility[me]:IsVisible({target_x},{target_y})==true and "NO_PATH" or "UNKNOWN" end
 if count<2 then return "UNKNOWN" end
 for i=1,count do
  if not integer(path.plots[i]) or path.plots[i]<0 or not integer(path.turns[i]) or path.turns[i]<1 or (i>1 and path.turns[i]<path.turns[i-1]) then return "UNKNOWN" end
  local plot=Map.GetPlotByIndex(path.plots[i]); if not plot then return "UNKNOWN" end
  if (i==1 and (plot:GetX()~=fromX or plot:GetY()~=fromY)) or (i==count and (plot:GetX()~={target_x} or plot:GetY()~={target_y})) then return "UNKNOWN" end
 end
 if path.turns[1]~=1 then return "UNKNOWN" end
 local fs=Map.GetPlotByIndex(path.plots[2]); if fs:GetX()==fromX and fs:GetY()==fromY then return "UNKNOWN" end
 return path.turns[2]>1 and "DEFERRED" or "VALID"
end)
if pathOK and pathStatus=="DEFERRED" then {_bail("ERR:MOVE_DEFERRED|Native first movement step is after this turn; no move submitted; existing orders unchanged. Wait until the next turn or choose another reachable destination.")} end
if pathOK and pathStatus=="NO_PATH" then {_bail("ERR:NO_PATH|Visible destination has no native movement path; no move submitted.")} end
if not pathOK or pathStatus~="VALID" then {_bail("ERR:PATH_UNKNOWN|Native movement path unavailable or unverified; no move submitted.")} end
{visibility}
{witness}
{"q.entered=true; q.returned=" if witness_token is not None else ""}UnitManager.RequestOperation(unit, UnitOperationTypes.MOVE_TO, params){" ~= false" if witness_token is not None else ""}
{('if not q.returned then ' + _bail("ERR:OUTCOME_UNKNOWN|Native movement returned false after entry.") + ' end') if witness_token else ""}
print((hasHostile and "OK:CAPTURE_MOVE|" or "OK:MOVING_TO|").. {target_x} ..",".. {target_y} .."|from:"..fromX..","..fromY)""")


def build_unit_position_query(unit_index: int, move_target_x: int | None = None, move_target_y: int | None = None,
                              *, witness_token: str | None = None) -> str:
    diag_block = path_probe = witness_probe = ""
    if move_target_x is not None and move_target_y is not None:
        diag_block = f"""pcall(function()
 local plot=Map.GetPlot({move_target_x},{move_target_y}); if not plot then print("DIAG|UNKNOWN|tile does not exist"); return end
 if plot:IsWater() then
  local info=u and GameInfo.Units[u:GetType()]
  local access=info and info.Domain=="DOMAIN_SEA" and "naval entry" or "crossing"
  print("DIAG|WATER|water tile - "..access.." eligibility unconfirmed")
 elseif plot:IsMountain() then print("DIAG|MOUNTAIN|mountain tile - this unit's entry and path eligibility unconfirmed")
 elseif plot:IsImpassable() then print("DIAG|IMPASSABLE|terrain marked impassable - this unit's path eligibility unconfirmed")
 else local owner=plot:GetOwner()
  if owner>=0 and owner~=me then
   local atWar=false; pcall(function() atWar=Players[me]:GetDiplomacy():IsAtWarWith(owner) end)
   if atWar then print("DIAG|UNKNOWN|tile is enemy territory but movement still blocked - check path")
   else local cn="player "..owner; pcall(function() local cfg=PlayerConfigurations[owner]; cn=cfg and Locale.Lookup(cfg:GetCivilizationShortDescription()) or cn end)
    print("DIAG|FOREIGN_TERRITORY|foreign territory ("..cn..") - entry or path restriction unconfirmed") end
  else print("DIAG|UNKNOWN|tile appears passable - path may be blocked by intermediate tiles") end
 end
end)"""
        path_probe = f"""pcall(function()
 if not u or UI.IsGameCoreBusy()~=false then return end
 local dest=Map.GetPlot({move_target_x},{move_target_y}); if not dest then return end
 local path=UnitManager.GetMoveToPathEx(u,dest:GetIndex())
 if type(path)~="table" or type(path.plots)~="table" or type(path.turns)~="table" or #path.plots<2 or #path.plots~=#path.turns then return end
 local f,l=Map.GetPlotByIndex(path.plots[1]),Map.GetPlotByIndex(path.plots[#path.plots])
 if not f or not l or f:GetX()~=u:GetX() or f:GetY()~=u:GetY() or l:GetX()~={move_target_x} or l:GetY()~={move_target_y} then return end
 for i=1,#path.plots do
  if not Map.GetPlotByIndex(path.plots[i]) or type(path.turns[i])~="number" or path.turns[i]<1 or path.turns[i]%1~=0 then return end
  if i>1 and path.turns[i]<path.turns[i-1] then return end
 end
 local np,nt=Map.GetPlotByIndex(path.plots[2]),tonumber(path.turns[2])
 if np and nt then print("PATH_STEP|"..np:GetX().."|"..np:GetY().."|turn:"..nt) end
end)"""
    if witness_token is not None:
        witness_probe = LUA_CLEARED_MOVE + f"""pcall(function()
 local q=__civmcpMoveSegment; if not q or q.token~="{witness_token}" or not u then return end
 if q.owner~=me or q.id~=u:GetID() or q.turn~=Game.GetCurrentGameTurn() or q.civ~=PlayerConfigurations[me]:GetCivilizationTypeName()
  or q.seed~=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") or q.targetX~={move_target_x} or q.targetY~={move_target_y} then return end
 print("MOVE_WITNESS|"..q.token.."|"..q.owner.."|"..q.id.."|"..q.civ.."|"..string.format("%.0f",q.seed).."|"..string.format("%.0f",q.turn).."|"..q.fromX.."|"..q.fromY
  .."|"..q.targetX.."|"..q.targetY.."|"..tostring(q.done).."|rawCommand:"..tostring(q.rawCommand).."|rawData:"..tostring(q.rawData))
 local plot=nil; pcall(function() local qd=UnitManager.GetQueuedDestination(u); plot=qd and Map.GetPlotByIndex(qd) end)
 local qm=plot and plot:GetX()==q.targetX and plot:GetY()==q.targetY
 if plot then print("QUEUED_TARGET|"..plot:GetX().."|"..plot:GetY()) end
 if UI.IsGameCoreBusy()~=false then return end
 local moved,reached=(u:GetX()~=q.fromX or u:GetY()~=q.fromY),(u:GetX()==q.targetX and u:GetY()==q.targetY)
 local ns=u:GetMovesRemaining()<=0; pcall(function() ns=ns or u:GetMovementMovesRemaining()<=0 end); pcall(function() ns=ns or u:HasMovedIntoZOC() end)
 local sz=false; pcall(function() sz=not moved and u:HasMovedIntoZOC()==true end)
 if reached or u:GetMovesRemaining()<=0 or (ns and moved) or (q.done and qm and (moved or sz)) then
  q.closed=true; pcall(function() Events.UnitOperationSegmentComplete.Remove(q.handler) end)
 end
end)
pcall(function()
 local q=__civmcpMoveSegment
 if not q or not u or q.token~="{witness_token}" or q.targetX~={move_target_x} or q.targetY~={move_target_y} then return end
 if not sameScope(q) or q.entered~=true or q.returned~=true or u:GetOwner()~=q.owner or u:GetID()~=q.id then return end
 local chain=clearedMove(q,u)
 if not chain or UI.IsGameCoreBusy()~=false or UI.IsProcessingMessages()~=false then return end
 if not sameScope(q) or q.uncertain or q.chainInvalid or q.moveStage~="CLEARED" then return end
 q.closed=true; print("MOVE_INTERRUPTED|"..q.token.."|"..q.owner.."|"..q.id.."|"..q.civ.."|"..string.format("%.0f",q.seed).."|"..string.format("%.0f",q.turn)
  .."|"..q.fromX.."|"..q.fromY.."|"..q.targetX.."|"..q.targetY.."|"..q.moveX.."|"..q.moveY.."|entered:true|returned:true|chain:"..chain.."|queue:nil")
end)"""
    id_guard = (f'local original=__civmcpMoveSegment; if u and (not original or original.token~="{witness_token}" or original.id~=u:GetID()) then u=nil end'
                if witness_token is not None and unit_index < 65536 else "")
    sc_guard = (f'local original=__civmcpMoveSegment; if original and original.token=="{witness_token}" then sameScope(original); if original.invalid then print("MOVE_SCOPE_INVALID|{witness_token}"); print("{SENTINEL}"); return end end'
                if witness_token is not None else "")
    return end_lua(_LUA_CORE_BUSY + f"""{_LUA_ACTION_SCOPE}
local me=Game.GetLocalPlayer()
local u=Players[me]:GetUnits():FindID({unit_index}); if u and {unit_index}>=65536 and u:GetID()~={unit_index} then u=nil end
{id_guard}
{sc_guard}
if u then
 local busy,mm,zoc=coreBusyText(),"",""
 pcall(function() local v=u:GetMovementMovesRemaining(); if type(v)=="number" then mm="|movement_moves:"..v end end)
 pcall(function() local v=u:HasMovedIntoZOC(); if type(v)=="boolean" then zoc="|zoc:"..tostring(v) end end)
 print("POS|"..u:GetX().."|"..u:GetY().."|moves:"..u:GetMovesRemaining()..mm..zoc.."|busy:"..busy.."|owner:"..me.."|id:"..u:GetID())
else print("POS|GONE") end
{path_probe}
{diag_block}
{witness_probe}
{sc_guard}""")


def build_attack_unit(unit_index: int, target_x: int, target_y: int, *, siege_token: str | None = None, immortal_melee: bool = False, gdr_melee: bool = False) -> str:
    from civ_mcp.lua.air_damage import LUA_ATTACK_AIR_DAMAGE
    from civ_mcp.lua.crash_effects import UNIT_ATTACK_WITNESS
    from civ_mcp.lua.siege import build_city_attack_branch
    city_branch = build_city_attack_branch(unit_index, target_x, target_y, siege_token) if siege_token else ""
    attack_witness = UNIT_ATTACK_WITNESS if siege_token else ""
    changed = _bail("ERR:ATTACK_TARGET_CHANGED|Original target no longer identifiable; no attack submitted.")

    def send(op):
        recheck = f'local current=currentEnemy(); if not current then {changed} end\n '
        if siege_token:
            return recheck + f'''local sent,reason=trackedAttack("{siege_token}",me,unit,current,{target_x},{target_y},UnitOperationTypes.{op},params,currentEnemy)
 if reason=="changed" then {_bail("ERR:ATTACK_SCOPE_CHANGED|Original attacker or turn changed or unavailable; no attack submitted.")} end
 if reason=="lost" then {changed} end
 if sent==nil then {_bail("ERR:ATTACK_OBSERVER_UNAVAILABLE|Native combat observer unavailable; no attack submitted.")} end
 if not sent then {_bail("ERR:OUTCOME_UNKNOWN|Native attack returned false after entry.")} end'''
        return recheck + f'UnitManager.RequestOperation(unit,UnitOperationTypes.{op},params)'

    return end_lua(f"""{_lua_get_unit(unit_index)}
{_LUA_ATTACK_VISIBILITY}{_LUA_ATTACK_MODE}{_LUA_MELEE_ELIGIBILITY}
local targetVisible=attackTargetVisibility(me,{target_x},{target_y})
if targetVisible==nil then {_bail("ERR:TARGET_VISIBILITY_UNKNOWN|Current target visibility unavailable; no attack submitted.")} end
if not targetVisible then {_bail("ERR:TARGET_NOT_VISIBLE|Target is no longer visible; no attack submitted.")} end
local mode,unitInfo,attackRange,nativeCombat=classifyUnitAttack(unit,{str(immortal_melee).lower()},{str(gdr_melee).lower()})
if not mode then {_bail("ERR:ATTACK_CAPABILITY_UNKNOWN|Unit has no known attack capability")} end
local isRanged,isAir,ux,uy=(mode=="RANGED" or mode=="BOMBARD"),(mode=="AIR"),unit:GetX(),unit:GetY()
local dist=Map.GetPlotDistance(ux,uy,{target_x},{target_y})
{LUA_ATTACK_AIR_DAMAGE if siege_token else ""}{city_branch}
{LUA_COMBAT_TARGET}
local enemy=visibleCombatTarget(me,{target_x},{target_y})
if enemy==nil then {_bail(f"ERR:NO_ENEMY|No identifiable hostile target at ({target_x},{target_y})")} end
local ei=GameInfo.Units[enemy:GetType()]; local enemyName=ei and ei.UnitType or "UNKNOWN"
local enemyOwner,enemyID=enemy:GetOwner(),enemy:GetID()
-- Detection on a visible tile can change during eligibility and observer setup.
local function currentEnemy()
 local current=attackTargetVisibility(me,{target_x},{target_y})==true and visibleCombatTarget(me,{target_x},{target_y})
 if current and current:GetOwner()==enemyOwner and current:GetID()==enemyID then return current end
end
if enemyOwner~=63 and not Players[me]:GetDiplomacy():IsAtWarWith(enemyOwner) then
 local oc=PlayerConfigurations[enemyOwner]; local on=oc and Locale.Lookup(oc:GetCivilizationDescription()) or ("player "..enemyOwner)
 {_bail_lua('"ERR:NOT_AT_WAR|Cannot attack "..enemyName.." — you are at peace with "..on..". Declare war first or target a different unit."')}
end
local enemyHP,enemyMaxHP,myHP=(enemy:GetMaxDamage()-enemy:GetDamage()),enemy:GetMaxDamage(),(unit:GetMaxDamage()-unit:GetDamage())
local attacksRemaining=unitAttacksRemaining(unit)
if attacksRemaining==nil then {_bail("ERR:ATTACK_AVAILABILITY_UNKNOWN|Native remaining attack count unavailable; no attack submitted.")} end
-- Entering an undefended noncombat tile can consume only movement.
if attacksRemaining==0 and (mode~="MELEE" or not ei or ei.Combat~=0) then {_bail("ERR:NO_ATTACKS_REMAINING|Unit has no attacks remaining; no attack submitted.")} end
local beforeTag="|target_owner:"..enemyOwner.."|target_id:"..enemyID.."|attacks_before:"..attacksRemaining
local enemyInfo=GameInfo.Units[enemy:GetType()]
if not isRanged and not isAir and enemyInfo and enemyInfo.Combat==0 then
 beforeTag=beforeTag.."|civilian_entry:1|origin_x:"..ux.."|origin_y:"..uy.."|moves_before:"..unit:GetMovesRemaining()
end
local params={{[UnitOperationTypes.PARAM_X]={target_x},[UnitOperationTypes.PARAM_Y]={target_y}}}
{attack_witness}
if isRanged then
 if unit:GetMovesRemaining()<=0 then {_bail("ERR:NO_MOVES|Unit has no movement points for ranged attack. Ranged attacks require movement. Move and attack on separate turns, or attack before moving.")} end
 local rng=attackRange; if not rng or rng<=0 then {_bail("ERR:ATTACK_CAPABILITY_UNKNOWN|Attack range unavailable")} end
 if dist>rng then {_bail_lua('"ERR:OUT_OF_RANGE|Target at distance "..dist.." but range is "..rng..". Move closer first."')} end
 if UnitOperationTypes.RANGE_ATTACK==nil then {_bail("ERR:ATTACK_CAPABILITY_UNKNOWN|Native ranged attack operation unavailable")} end
 local known,eligible=pcall(function() return UnitManager.CanStartOperation(unit,UnitOperationTypes.RANGE_ATTACK,nil,params) end)
 if not known or type(eligible)~="boolean" then {_bail("ERR:ATTACK_ELIGIBILITY_UNKNOWN|Native ranged eligibility unavailable; no attack submitted.")} end
 if eligible==true then
  {send("RANGE_ATTACK")}; print("OK:RANGE_ATTACK|target:"..enemyName.." at ({target_x},{target_y})|pre_hp:"..enemyHP.."/"..enemyMaxHP.."|your HP:"..myHP.."|range:"..rng.." dist:"..dist..beforeTag)
 else {_bail("ERR:RANGED_TARGET_UNAVAILABLE|Native ranged target unavailable; cause not reported. No attack submitted.")} end
elseif isAir then
 local rng=attackRange; if not rng or rng<=0 then {_bail("ERR:ATTACK_CAPABILITY_UNKNOWN|Attack range unavailable")} end
 if dist>rng then {_bail_lua('"ERR:OUT_OF_RANGE|Target at distance "..dist.." but air range is "..rng..". Rebase closer first."')} end
 if UnitOperationTypes.AIR_ATTACK==nil then {_bail("ERR:ATTACK_CAPABILITY_UNKNOWN|Native air attack operation unavailable")} end
 local known,eligible=pcall(function() return UnitManager.CanStartOperation(unit,UnitOperationTypes.AIR_ATTACK,nil,params) end)
 if not known or type(eligible)~="boolean" then {_bail("ERR:AIR_ATTACK_ELIGIBILITY_UNKNOWN|Native air eligibility unavailable; no attack submitted.")} end
 if not eligible then {_bail("ERR:AIR_ATTACK_BLOCKED|Native air target unavailable")} end
 {send("AIR_ATTACK")}; print("OK:AIR_ATTACK|target:"..enemyName.." at ({target_x},{target_y})|pre_hp:"..enemyHP.."/"..enemyMaxHP.."|aircraft HP:"..myHP.."|range:"..rng.." dist:"..dist..beforeTag)
else
 local myCS=nativeCombat or "unknown"; params[UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.ATTACK
 local code,reason=meleeAttackEligibility(unit,params); if code then {_bail_lua('"ERR:"..code.."|"..reason')} end
 {send("MOVE_TO")}; print("OK:MELEE_ATTACK|target:"..enemyName.." at ({target_x},{target_y})|pre_hp:"..enemyHP.."/"..enemyMaxHP.."|your HP:"..myHP.." CS:"..myCS..beforeTag)
end""")


def build_attack_followup_query(target_x: int, target_y: int, attacker_index: int | None = None, *, siege_token: str | None = None) -> str:
    from civ_mcp.lua.crash_effects import LUA_VISIBLE_RETREAT
    from civ_mcp.lua.prize_ships import PRIZE_OBSERVATION
    from civ_mcp.lua.siege import build_city_attack_observation
    siege_probe = build_city_attack_observation(attacker_index, siege_token) if attacker_index is not None and siege_token else ""
    attacker_probe = final_guard = ""
    if attacker_index is not None:
        # A short slot is only a selector; evidence belongs to the submitted full ID.
        identity_guard = ""
        if siege_token is not None:
            identity_guard = _LUA_ACTION_SCOPE + LUA_VAMPIRE_STATE + f"""
local original=__civmcpUnitAttack
if not original or original.token~="{siege_token}" or original.entered~=true or original.returned~=true
 or original.x~={target_x} or original.y~={target_y} or not sameScope(original)
 or original.actor%65536~={attacker_index}%65536 or ({attacker_index}>=65536 and original.actor~={attacker_index}) then
 print("ATTACK_WITNESS_UNAVAILABLE");print("{SENTINEL}");return
end
if original.airDamage and not original.invalid then record(original.airDamage) end
if original.interceptor then record("AIR_INTERCEPTOR|{siege_token}") end
if attacker and (attacker:GetOwner()~=me or attacker:GetID()~=original.actor) then attacker=nil end
if original.vampire and attacker and attacker:GetType()~=original.vampire.unitType then attacker=nil end
vampire=vampireState(original,attacker)
{PRIZE_OBSERVATION.replace('print(', 'record(')}
{LUA_VISIBLE_RETREAT}
if original.hussar and original.combat then pcall(function()
 local u=Players[original.targetOwner]:GetUnits():FindID(original.defender)
 local px,py=visibleRetreat(original,u)
 if px then
  local e=GameInfo.Units[u:GetType()]
  record("UNIT|"..e.UnitType.."|"..(u:GetMaxDamage()-u:GetDamage()).."/"..u:GetMaxDamage().."|owner:"..u:GetOwner().."|id:"..u:GetID().."|now_at:"..px..","..py)
 end
end) end
if original.carrierLoss and not attacker then
 local ok,hit=pcall(original.carrierLoss)
 if ok and hit then record(hit) end
end
if original.slingerKill then
 local ok,hit=pcall(original.slingerKill,attacker)
 if ok and hit then record(hit) end
end"""
            # A getter may advance the turn. Release the observations only
            # after both the attacker and target have been read in this scope.
            final_guard = f"""
if attacker then
 local ok,matched=pcall(function()
  local current=Players[me]:GetUnits():FindID({attacker_index})
  return current and current:GetOwner()==me and current:GetID()==original.actor
 end)
 if not ok or not matched then actorRow="ATTACKER|gone" end
end
if original~=__civmcpUnitAttack or original.token~="{siege_token}" or not sameScope(original) then
 print("ATTACK_WITNESS_UNAVAILABLE");print("{SENTINEL}");return
end"""
        attacker_probe = _LUA_ATTACK_COUNT + f"""local me=Game.GetLocalPlayer(); local attacker=Players[me]:GetUnits():FindID({attacker_index})
if attacker and {attacker_index}>=65536 and attacker:GetID()~={attacker_index} then attacker=nil end
local vampire=""
{identity_guard}
if attacker then local busy=coreBusyText()
 {LUA_READ_SAFE}{LUA_FINITE_NN}
 local function movement(method)
  local value=observed(function() return attacker[method](attacker) end)
  return finiteNonnegative(value) and value or "unknown"
 end
 local moves,actual=movement("GetMovesRemaining"),movement("GetMovementMovesRemaining")
 local attacks=unitAttacksRemaining(attacker) or "unknown"
 actorRow="ATTACKER|hp:"..(attacker:GetMaxDamage()-attacker:GetDamage()).."|moves:"..moves.."|attacks:"..attacks.."|busy:"..busy.."|x:"..attacker:GetX().."|y:"..attacker:GetY().."|movement_moves:"..actual..vampire
else actorRow="ATTACKER|gone"..vampire end"""
    return end_lua(_LUA_CORE_BUSY + f"""{LUA_CITY_CENTER}{LUA_COMBAT_VISIBILITY}{siege_probe}
local rows,actorRow={{}},nil
local function record(row) rows[#rows+1]=row end
{attacker_probe}
local found,visible=false,false
pcall(function() local vis,p=PlayersVisibility[Game.GetLocalPlayer()],Map.GetPlot({target_x},{target_y}); visible=vis and p and vis:IsVisible(p:GetIndex()) end)
if visible then for i=0,63 do if Players[i] and Players[i]:IsAlive() then
 for _,u in Players[i]:GetUnits():Members() do if u:GetX()=={target_x} and u:GetY()=={target_y} and combatUnitVisible(Game.GetLocalPlayer(),u) and u:GetOwner()==i then
  local e=GameInfo.Units[u:GetType()]; record("UNIT|"..(e and e.UnitType or "UNKNOWN").."|"..(u:GetMaxDamage()-u:GetDamage()).."/"..u:GetMaxDamage().."|owner:"..i.."|id:"..u:GetID()); found=true
 end end
 pcall(function() for _,c in Players[i]:GetCities():Members() do if c:GetX()=={target_x} and c:GetY()=={target_y} then
  local d=_cityCenter(c); if d then
   local wM,gM=(d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0),(d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON) or 0)
   local wH,gH=(wM-(d:GetDamage(DefenseTypes.DISTRICT_OUTER) or 0)),(gM-(d:GetDamage(DefenseTypes.DISTRICT_GARRISON) or 0))
   if wM>0 or gM>0 then record("CITY_DEF|wall:"..wH.."/"..wM.."|garrison:"..gH.."/"..gM) end
  end
 end end end)
end end end
if not visible then record("TARGET_NOT_VISIBLE") elseif not found then record("EMPTY") end
local finalBusy=coreBusyText()
{final_guard}
if actorRow then print(actorRow) end
print("CORE_BUSY|"..finalBusy)
for _,row in ipairs(rows) do print(row) end""")


def parse_blocked_diagnostic(lines: list[str]) -> str:
    for line in lines:
        if line.startswith("DIAG|") and len(p := line.split("|", 2)) >= 3:
            return p[2]
    return "unit did not move — impassable terrain, border, or no path"


def build_combat_estimate_query(unit_index: int, target_x: int, target_y: int, *, preview_scope: tuple | None = None, preview_token: str = "", immortal_melee: bool = False, gdr_melee: bool = False) -> str:
    strict = preview_scope is not None
    binding = ""
    if strict:
        from civ_mcp.lua.combat_preview import binding_context
        binding = binding_context(unit_index, target_x, target_y, preview_scope, preview_token)
    r_refusal = 'previewRefusal("RANGED_TARGET_UNAVAILABLE")' if strict else '"ESTIMATE_UNKNOWN|ranged target unavailable"'
    r_chk = f'''local el=UnitOperationTypes.RANGE_ATTACK and UnitManager.CanStartOperation(unit,UnitOperationTypes.RANGE_ATTACK,nil,params)
 if type(el)~="boolean" then return "ESTIMATE_UNKNOWN|native ranged eligibility unavailable" end
 if not el then return {r_refusal} end'''
    m_ref = ('if code then if code=="ATTACK_PATH_UNKNOWN" then return "ESTIMATE_UNKNOWN|"..code.."|"..reason end; return previewRefusal(code,reason) end'
             if strict else 'if code then return "ESTIMATE_UNKNOWN|"..reason end')
    sc_chk = (r"""if not ok and tostring(result):match("ambiguous unit target$") then ok=true; result="ESTIMATE_UNKNOWN|ambiguous unit target" end
if ok and type(result)=="string" and result:match("^COMBAT_PREVIEW_INELIGIBLE|") then local b,r=pcall(previewFinish,previewMode); if b then result=r..'\n'..result else ok=false end end
local scoped,valid=pcall(sameScope,previewScope); if not scoped or not valid then ok=true; result="ESTIMATE_UNKNOWN|world or turn changed or unavailable" end""" if strict else "")
    return end_lua(f"""{_lua_get_unit(unit_index)}
{_LUA_ATTACK_VISIBILITY}{_LUA_ATTACK_MODE}{_LUA_MELEE_ELIGIBILITY}{LUA_CITY_CENTER}{LUA_SIEGE_LIVING}{LUA_DISTRICT_TARGET}
{binding}
{"" if strict else LUA_COMBAT_TARGET}
local function preview()
 local vis=attackTargetVisibility(me,{target_x},{target_y})
 if vis==nil then return "ESTIMATE_UNKNOWN|current target visibility unavailable" end
 if not vis then return "ESTIMATE_UNKNOWN|target not visible" end
 if not UI or not UI.IsGameCoreBusy or UI.IsGameCoreBusy()~=false then return "ESTIMATE_UNKNOWN|core busy or state unavailable" end
 if not CombatManager or not CombatResultParameters then return "ESTIMATE_UNKNOWN|native combat preview unavailable" end
 {"previewStart(unit)" if strict else ""}
 local params={{[UnitOperationTypes.PARAM_X]={target_x},[UnitOperationTypes.PARAM_Y]={target_y}}}
 local mode,info,range=classifyUnitAttack(unit,{str(immortal_melee).lower()},{str(gdr_melee).lower()})
 if not mode then return "ESTIMATE_UNKNOWN|unit attack capability unavailable" end
 {"local blocked=previewAvailability(mode); if blocked then return blocked end" if strict else ""}
 if mode~="AIR" and unit:GetMovesRemaining()<=0 then return "ESTIMATE_UNKNOWN|unit has no moves" end
 local attacksRemaining=unitAttacksRemaining(unit); if attacksRemaining==nil or attacksRemaining<=0 then return "ESTIMATE_UNKNOWN|native remaining attacks unavailable or exhausted" end
 local isRanged,combatType=(mode=="RANGED" or mode=="BOMBARD"),nil
 if mode=="AIR" then
  {"local blocked=previewAir(unit,range,params); if blocked then return blocked end" if strict else 'return "ESTIMATE_UNKNOWN|air preview requires a bound target"'}
 elseif isRanged then
  if not range or range<=0 or Map.GetPlotDistance(unit:GetX(),unit:GetY(),{target_x},{target_y})>range then return "ESTIMATE_UNKNOWN|ranged target out of known range" end
  {r_chk}; if mode=="BOMBARD" then combatType=CombatTypes.BOMBARD else combatType=CombatTypes.RANGED end
  if combatType==nil then return "ESTIMATE_UNKNOWN|ranged combat type unavailable" end
 else
  params[UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.ATTACK
  local code,reason=meleeAttackEligibility(unit,params); {m_ref}
 end
 if attackTargetVisibility(me,{target_x},{target_y})~=true then return "ESTIMATE_UNKNOWN|target visibility changed" end
 local enemy={"previewEnemy and previewFindUnitTarget()" if strict else f"visibleCombatTarget(me,{target_x},{target_y})"}
 local city={"previewCity" if strict else f"CityManager.GetCityAt({target_x},{target_y})"}
 if city and not siegeLiving(unit,unit:GetMaxDamage()-unit:GetDamage()) then return "ESTIMATE_UNKNOWN|city attacker unavailable" end
 local district={"previewDistrict" if strict else f"not city and combatDistrictAt({target_x},{target_y})"}
 local defenderID,defenderType,defenderHP,owner
 if city then owner=city:GetOwner(); local d=_cityCenter(city); if d then defenderID=d:GetComponentID(); defenderType="DISTRICT_CITY_CENTER"; defenderHP=d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON)-d:GetDamage(DefenseTypes.DISTRICT_GARRISON) end
 elseif district then
  local wall,hp=districtPools(district);assert(hp>0 or wall>0,"district defeated")
  owner=district:GetOwner();defenderID=district:GetComponentID();defenderType=GameInfo.Districts[district:GetType()].DistrictType;defenderHP=hp
 elseif enemy then owner=enemy:GetOwner(); defenderID=enemy:GetComponentID(); local ei=GameInfo.Units[enemy:GetType()]; defenderType=ei and ei.UnitType or "UNKNOWN"; defenderHP=enemy:GetMaxDamage()-enemy:GetDamage() end
 if not defenderID or owner==me then return "ESTIMATE_UNKNOWN|hostile target unavailable" end
 if owner~=63 and not Players[me]:GetDiplomacy():IsAtWarWith(owner) then return "ESTIMATE_UNKNOWN|target is not at war" end
 {"previewBind(enemy,city,district,defenderHP)" if strict else ""}
 -- UnitPanel.GetCombatResults leaves combatType nil for air plots. Only
 -- accept a simulation that actually returned AIR for the bound defender.
 local result; if city or mode=="AIR" or district then result=CombatManager.SimulateAttackInto(unit:GetComponentID(),combatType,{target_x},{target_y}) else result=CombatManager.SimulateAttackVersus(unit:GetComponentID(),enemy:GetComponentID(),combatType) end
 if type(result)~="table" then return "ESTIMATE_UNKNOWN|native preview missing" end
 if mode=="AIR" and result[CombatResultParameters.COMBAT_TYPE]~=CombatTypes.AIR then return "ESTIMATE_UNKNOWN|air combat type unconfirmed" end
 local att,def=result[CombatResultParameters.ATTACKER],result[CombatResultParameters.DEFENDER]
 local function sameComp(a,e) return type(a)=="table" and type(e)=="table" and a.player~=nil and a.id~=nil and a.type~=nil and a.player==e.player and a.id==e.id and a.type==e.type end
 if type(att)~="table" or type(def)~="table" or not sameComp(att[CombatResultParameters.ID],unit:GetComponentID()) or not sameComp(def[CombatResultParameters.ID],defenderID) then
  return "ESTIMATE_UNKNOWN|native preview target mismatch or malformed"
 end
 local function fin(v) return type(v)=="number" and v==v and v~=math.huge and v~=-math.huge end
 local function str(s) if fin(s[CombatResultParameters.COMBAT_STRENGTH]) and fin(s[CombatResultParameters.STRENGTH_MODIFIER]) then return s[CombatResultParameters.COMBAT_STRENGTH]+s[CombatResultParameters.STRENGTH_MODIFIER] end end
 local attCS,defCS,attDmg,defDmg,attHP=str(att),str(def),att[CombatResultParameters.DAMAGE_TO],def[CombatResultParameters.DAMAGE_TO],(unit:GetMaxDamage()-unit:GetDamage())
 if city and not siegeLiving(unit,attHP) then return "ESTIMATE_UNKNOWN|city attacker unavailable" end
 if not fin(attCS) or not fin(defCS) or not fin(attDmg) or not fin(defDmg) or not fin(attHP) or not fin(defenderHP) or attDmg<0 or defDmg<0 then return "ESTIMATE_UNKNOWN|native preview values malformed" end
 local ui=GameInfo.Units[unit:GetType()]
 return ({"previewFinish(mode,att,def,result) .. '\\n'" if strict else "''"}).."NATIVE_ESTIMATE|"..(ui and ui.UnitType or "UNKNOWN").."|"..defenderType.."|"..attCS.."|"..defCS.."|"..(isRanged and "1" or "0").."|"..attHP.."|"..defenderHP.."|"..attDmg.."|"..defDmg
end
local ok,result=pcall(preview)
{sc_chk}
print(ok and result or "ESTIMATE_UNKNOWN|native preview unavailable")""")


def parse_combat_estimate(lines: list[str], att_cs: int, def_cs: int, *, allow_fractional: bool = False) -> CombatEstimate | None:
    for line in lines:
        if not line.startswith("NATIVE_ESTIMATE|"):
            continue
        p = line.split("|")
        if len(p) != 10 or p[5] not in ("0", "1") or not p[1] or not p[2]:
            return None
        try:
            ea, ed, mh, eh, ad, dd = ((float(p[i]) if allow_fractional else int(p[i])) for i in (3, 4, 6, 7, 8, 9))
        except ValueError:
            return None
        # A city with a depleted garrison still exists and can be captured.
        if ((allow_fractional and not all(math.isfinite(v) for v in (ea, ed, mh, eh, ad, dd)))
                or mh <= 0 or eh < 0 or (eh == 0 and not p[2].startswith("DISTRICT_")) or ad < 0 or dd < 0):
            return None
        return CombatEstimate(attacker_type=p[1], defender_type=p[2], attacker_cs=ea, defender_cs=ed, is_ranged=p[5] == "1",
                              modifiers=["native rules; individual modifiers not listed"], attacker_hp=mh, defender_hp=eh,
                              est_damage_to_attacker=ad, est_damage_to_defender=dd)
    return None


def build_threat_scan_query() -> str:
    return end_lua(LUA_JSON + _LUA_UNIT_STAT + _LUA_UNIT_OWNER_LABEL + r"""
-- The same hull can carry fleet gold, be an infamous pirate, or have no scenario markers.
local function galleonRole(u,info)
 if not info or info.UnitType~="UNIT_GALLEON" then return end
 return observed(function()
  local gold,fleet=u:GetProperty("TreasureFleetGoldShip"),u:GetProperty("TreasureFleetID")
  local pirate,points=u:GetProperty("InfamousPirateID"),u:GetProperty("KillInfamyPoints")
  if gold==nil and fleet==nil and pirate==nil and points==nil then return "unmarked" end
  if integer(gold) and gold>0 and integer(fleet) and fleet>=0 and pirate==nil and points==nil then
   return "treasure fleet #"..fleet
  end
  if integer(pirate) and pirate>0 and integer(points) and points>0 and gold==nil and fleet==nil then
   return "infamous pirate #"..pirate.." ("..points.." infamy)"
  end
 end)
end
local rows,emit=rowSink(); local me=Game.GetLocalPlayer(); local pDiplo,pVis,myPos=Players[me]:GetDiplomacy(),PlayersVisibility[me],{}
local function detected(u,x,y)
 if x==-9999 or pVis:IsVisible(x,y)~=true then return false end
 local visible=pVis:IsUnitVisible(u)
 assert(type(visible)=="boolean","Unit visibility unavailable")
 return visible
end
for _,c in Players[me]:GetCities():Members() do myPos[#myPos+1]={c:GetX(),c:GetY()} end
for _,u in Players[me]:GetUnits():Members() do local ux,uy=u:GetX(),u:GetY(); if ux~=-9999 then myPos[#myPos+1]={ux,uy} end end
for pid=0,63 do if pid~=me and Players[pid] and Players[pid]:IsAlive() then
 local isMajor,isBarb=Players[pid]:IsMajor(),(pid==63)
 if isMajor or isBarb or pDiplo:IsAtWarWith(pid) then
  local ownerName=unitOwnerLabel(pid)
  for _,bu in Players[pid]:GetUnits():Members() do local bx,by=bu:GetX(),bu:GetY()
   if detected(bu,bx,by) and bu:GetOwner()==pid then
    local e=GameInfo.Units[bu:GetType()]
    local bcs,brs=unitStat(bu,"GetCombat"),unitStat(bu,"GetRangedCombat")
    -- Passive air defense is a threat even when both offensive strengths are zero.
    local baseAA,aa=airDefense(bu,e)
    if (bcs or (e and e.Combat) or 0)>0 or (brs or (e and e.RangedCombat) or 0)>0 or (baseAA or 0)>0 or (aa or 0)>0 then
     local minD=999; for _,pos in ipairs(myPos) do local d=Map.GetPlotDistance(pos[1],pos[2],bx,by); if d<minD then minD=d end end
     if detected(bu,bx,by) and bu:GetOwner()==pid then
      emit("THREAT",e and e.UnitType or "UNKNOWN",bx,by,bu:GetMaxDamage()-bu:GetDamage(),bu:GetMaxDamage(),bcs,brs,minD,pid,ownerName,not isMajor and not isBarb,bu:GetID(),baseAA,aa,galleonRole(bu,e))
     end
    end
   end
  end
 end
end end
print("THREATS_JSON|"..encode({schema_version=1,rows=rows}))""")


def build_fortify_unit(unit_index: int, witness_token: str = "") -> str:
    return _build_readiness_action(unit_index, "fortify", witness_token)


def build_skip_unit(unit_index: int, witness_token: str = "", *, exact_id: bool = False) -> str:
    return _build_readiness_action(unit_index, "skip", witness_token, exact_id=exact_id)


def build_cancel_unit_move(unit_index: int, witness_token: str) -> str:
    return end_lua(LUA_TURN_READINESS + f'''{_lua_get_unit(unit_index)}
if {unit_index}>=65536 and unit:GetID()~={unit_index} then {_bail("ERR:UNIT_ID_CHANGED|Runtime unit identity no longer matches")} end
local inspected,reason,queue=pcall(function()
 local info=GameInfo.Units[unit:GetType()]
 if not info or type(info.Spy)~="boolean" or type(info.IgnoreMoves)~="boolean" then return "READINESS_UNKNOWN" end
 if info.Spy or info.IgnoreMoves then return "NOT_MOVE_QUEUE" end
 local facts=localTurnReadiness(me,unit); local queued=facts.queues[unit:GetID()]
 if not facts.queue_identity_known or facts.core_busy~=false then return "READINESS_UNKNOWN" end
 if not queued then return "NO_QUEUED_MOVE" end
 if queued.active_route==true then return "ACTIVE_TRADE_ROUTE" end
 if queued.active_route~=false then return "READINESS_UNKNOWN" end
 return nil,queued
end)
if not inspected then {_bail("ERR:READINESS_UNKNOWN|Cannot verify this unit's queued movement")} end
if reason=="NO_QUEUED_MOVE" then {_bail("OK:NO_QUEUED_MOVE|Existing activity preserved")} end
if reason then {_bail_lua('"ERR:"..reason.."|Queued movement was not cancelled"')} end
local cmd=GameInfo.UnitCommands["UNITCOMMAND_CANCEL"]
if not cmd or type(cmd.Hash)~="number" or not UnitCommandTypes or cmd.Hash~=UnitCommandTypes.CANCEL or type(UnitManager.CanStartCommand)~="function" or type(UnitManager.RequestCommand)~="function" then
 {_bail("ERR:COMMAND_UNAVAILABLE|Native cancel command unavailable")}
end
local checked,allowed=pcall(function() return UnitManager.CanStartCommand(unit,cmd.Hash,false,true) end)
if not checked or type(allowed)~="boolean" then {_bail("ERR:ELIGIBILITY_UNKNOWN|Native cancel eligibility unknown")} end
if not allowed then {_bail("ERR:CANNOT_CANCEL_MOVE|Native cancel command refused")} end
__civmcpCancelMoveRequest={{token="{witness_token}",owner=me,id=unit:GetID(),civ=PlayerConfigurations[me]:GetCivilizationTypeName(),
 seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),turn=Game.GetCurrentGameTurn(),x=queue.x,y=queue.y,target=queue.target,entered=true}}
__civmcpCancelMoveRequest.returned=UnitManager.RequestCommand(unit,cmd.Hash)~=false; print("OK:CANCEL_MOVE_REQUESTED|unit:"..unit:GetID())''')


def build_cancel_unit_move_query(unit_index: int, witness_token: str) -> str:
    return end_lua(_LUA_CORE_BUSY + f'''local me=Game.GetLocalPlayer(); local r=__civmcpCancelMoveRequest; local u=UnitManager.GetUnit(me,{unit_index})
if r and r.token=="{witness_token}" and r.entered==true and r.returned==true and r.owner==me and r.turn==Game.GetCurrentGameTurn()
 and r.civ==PlayerConfigurations[me]:GetCivilizationTypeName() and r.seed==GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") and u and r.id==u:GetID() then
 local busy=coreBusyText()
 local known,tgt=pcall(function() return UnitManager.GetQueuedDestination(u) end)
 print("CANCEL_MOVE|"..r.token.."|"..me.."|"..r.id.."|from:"..r.x..","..r.y.."|now:"..u:GetX()..","..u:GetY()
  .."|queue:"..(known and tgt==nil and "none" or "unknown").."|busy:"..busy.."|entered:true")
end''')


def build_skip_remaining_units() -> str:
    return end_lua(_LUA_UNIT_READINESS + f"""local me=Game.GetLocalPlayer()
local op=GameInfo.UnitOperations.UNITOPERATION_SKIP_TURN
local candidates,blocked={{}},{{}}
for _,unit in Players[me]:GetUnits():Members() do if unit:GetX()~=-9999 then
 local ready=unitReady(unit); if ready==nil then print("ERR:READINESS_UNKNOWN|Cannot determine unit readiness"); print("{SENTINEL}"); return end
 if ready then
  local id=unit:GetID()
  if type(id)~="number" or id<0 or id>4294967295 or id%1~=0 or unit:GetOwner()~=me then {_bail("ERR:READINESS_UNKNOWN|Invalid unit identity; no units submitted")} end
  local ok,allowed=pcall(function() return UnitManager.CanStartOperation(unit,op.Hash,nil,false) end)
  if not ok or type(allowed)~="boolean" then {_bail("ERR:READINESS_UNKNOWN|Cannot verify skip eligibility; no units submitted")} end
  if not allowed then blocked[#blocked+1]=id else candidates[#candidates+1]=id end
 end
end end
if #blocked>0 then
 table.sort(blocked)
 print("ERR:CANNOT_OPERATE|Native skip unavailable for units "..table.concat(blocked,",").."; no units submitted. Inspect unit list.")
 print("{SENTINEL}");return
end
table.sort(candidates)
for _,id in ipairs(candidates) do print("READY_UNIT|"..id) end
print("OK:READY_UNITS|"..table.concat(candidates,","))""")


def _build_readiness_action(unit_index: int, kind: str, witness_token: str, *, exact_id: bool = False) -> str:
    # The roster comes from GetID(), including generation zero. A public
    # short id denotes a slot only when supplied directly by the caller.
    identity = f"unit:GetID()~={unit_index}" if exact_id else f"unit:GetID()%65536~={unit_index % 65536}"
    op, res = ("SKIP_TURN", "SKIPPED") if kind == "skip" else ("FORTIFY", "FORTIFIED")
    return end_lua(W_CORE + f'''{_lua_get_unit(unit_index)}
if unit:GetOwner()~=me or {identity} then {_bail("ERR:UNIT_ID_CHANGED|Runtime unit identity no longer matches")} end
{_LUA_UNIT_READINESS}
local ready=unitReady(unit); if ready==nil then {_bail("ERR:READINESS_UNKNOWN|Cannot determine current unit readiness")} end
if not ready then
 local act=nil; pcall(function() act=UnitManager.GetActivityType(unit) end)
 local wait=ActivityTypes and act~=nil and (act==ActivityTypes.ACTIVITY_SLEEP or act==ActivityTypes.ACTIVITY_HOLD)
 print((wait and "OK:ALREADY_WAITING|activity:" or "OK:NOT_READY|activity:")..tostring(act).."|"..(wait and "Current native activity preserved" or "Existing activity preserved"))
 print("{SENTINEL}"); return
end
if not UnitManager.CanStartOperation or not UnitManager.RequestOperation then {_bail("ERR:OPERATION_UNAVAILABLE|Native unit operation API unavailable")} end
local op,label=GameInfo.UnitOperations["UNITOPERATION_{op}"],"{res}"
local ok,allowed=pcall(function() return op and UnitManager.CanStartOperation(unit,op.Hash,nil,false) end)
if "{kind}"=="fortify" and ok and allowed==false then
 op,label=GameInfo.UnitOperations["UNITOPERATION_SLEEP"],"SLEEPING"
 ok,allowed=pcall(function() return op and UnitManager.CanStartOperation(unit,op.Hash,nil,false) end)
end
if not op then {_bail("ERR:OPERATION_UNAVAILABLE|Native unit operation missing")} end
if not ok or type(allowed)~="boolean" then {_bail("ERR:ELIGIBILITY_UNKNOWN|Native operation eligibility unavailable")} end
if not allowed then {_bail("ERR:CANNOT_OPERATE|Native unit operation rejected")} end
wRetire(__civmcpReadinessRequest)
local r=wScope(me,{{token="{witness_token}",kind="{kind}",id=unit:GetID(),label=label,handlers={{}}}})
__civmcpReadinessRequest=r
local function observe(owner,id,matched)
 if matched and wEvent(r,__civmcpReadinessRequest,owner,id) then r.started=true end
end
if Events and Events.UnitOperationStarted and Events.UnitOperationStarted.Remove then
 r.handlers.UnitOperationStarted=function(o,id,hash) observe(o,id,hash==op.Hash) end
end
if Events and Events.UnitOperationAdded and Events.UnitOperationAdded.Remove and scopeIndex(op.Index) then
 r.handlers.UnitOperationAdded=function(o,id,_,idx) observe(o,id,idx==op.Index) end
end
if not wArm(r) then wRetire(r);r.handlers={{}} end
r.entered=true
r.returned=UnitManager.RequestOperation(unit,op.Hash,{{}})~=false; print("OK:READINESS_REQUESTED|"..label)''')


def build_unit_readiness_query(unit_index: int, kind: str, witness_token: str) -> str:
    return end_lua(W_CORE + _LUA_CORE_BUSY + f'''{_LUA_UNIT_READINESS}
local me=Game.GetLocalPlayer(); local r,u=__civmcpReadinessRequest,UnitManager.GetUnit(me,{unit_index % 65536})
if r and r.token=="{witness_token}" and r.kind=="{kind}" and r.returned==true and sameScope(r)
 and u and u:GetOwner()==me and r.id==u:GetID() then
 local busy=coreBusyText()
 local matched,observed=pcall(function()
  local expected
  if r.kind=="skip" then expected=ActivityTypes.ACTIVITY_HOLD
  elseif r.kind=="fortify" then expected=ActivityTypes.ACTIVITY_SLEEP end
  local actual=UnitManager.GetActivityType(u)
  if scopeInteger(expected) and actual==expected then return true end
  -- 驻防可能仍在执行，也可能转入警戒。额外状态必须匹配本次指令的原生事件。
  if r.started~=true or not scopeInteger(actual) then return false end
  return actual==ActivityTypes.ACTIVITY_OPERATION or actual==ActivityTypes.ACTIVITY_HOLD
   or (r.label=="FORTIFIED" and actual==ActivityTypes.ACTIVITY_SENTRY)
 end)
 if matched and observed==true then
  if busy=="false" and unitReady(u)==false then wRetire(r) end
  print("READINESS|"..r.token.."|"..r.owner.."|"..r.id.."|ready:"..tostring(unitReady(u)).."|busy:"..busy.."|result:"..r.label)
 else
  local ok,act=pcall(function() return UnitManager.GetActivityType(u) end)
  print("READINESS_OBSERVED|activity:"..tostring(ok and act).."|started:"..tostring(r.started==true).."|ready:"..tostring(unitReady(u)))
 end
end''')


def _wire_value(value, kind):
    opt, kind = kind.endswith("?"), kind[:-1] if kind.endswith("?") else kind
    if value is None:
        if opt: return None
        raise ValueError("unexpected native null")
    if kind == "int" and type(value) is int: return value
    if kind == "float" and type(value) in (int, float) and math.isfinite(value) and not (opt and value < 0): return float(value)
    if kind in ("str", "bool") and type(value) is (str if kind == "str" else bool): return value
    if kind.endswith("[]") and type(value) is list: return [_wire_value(item, kind[:-2]) for item in value]
    raise ValueError("invalid native value")


def _wire_row(row, tag, schema):
    if not row or row[0] != tag or len(row) - 1 != len(schema):
        raise ValueError(f"malformed or truncated {tag} row")
    return [_wire_value(v, k) for k, v in zip(schema, row[1:])]


_UNIT_SCHEMA = ("int", "int", "str", "str", "int", "int", "float", "float", "int", "int", "int?", "int?",
                "int", "str[]", "bool?", "bool?", "str", "int", "str[]", "str", "bool?")
_THREAT_SCHEMA = ("str", "int", "int", "int", "int", "int?", "int?", "int", "int", "str", "bool", "int")


def _air_strength(value) -> int | None:
    strength = _wire_value(value, "int?")
    if strength is not None and strength < 0:
        raise ValueError("Invalid anti-air strength")
    return strength


def _read_tactical_options(unit: UnitInfo, extra: dict) -> None:
    if "siege" in extra:
        siege = extra["siege"]
        if not isinstance(siege, dict) or siege.keys() != {"bombard", "attack_range", "expert_crew", "forward_observers"}:
            raise ValueError("Malformed siege observation")
        for key in ("bombard", "attack_range"):
            value = _wire_value(siege[key], "int?")
            if value is not None and value < 0:
                raise ValueError("Invalid siege stat")
        for key in ("expert_crew", "forward_observers"):
            _wire_value(siege[key], "bool?")
        unit.siege = siege

    if "condition" in extra:
        state = extra["condition"]
        if not isinstance(state, dict) or state.keys() != {"activity", "fortify_turns", "attacks_remaining"}:
            raise ValueError("Malformed unit condition")
        unit.activity = _wire_value(state["activity"], "str?")
        unit.fortify_turns = _wire_value(state["fortify_turns"], "int?")
        unit.attacks_remaining = _wire_value(state["attacks_remaining"], "int?")
        if unit.activity is not None and unit.activity not in _ACTIVITIES:
            raise ValueError("Invalid unit activity")
        if (unit.fortify_turns or 0) < 0 or (unit.attacks_remaining or 0) < 0:
            raise ValueError("Invalid fortify or attack count")
    if "ranged" in extra:
        facts = extra["ranged"]
        if not isinstance(facts, dict) or facts.keys() != {"range", "base_sight_range"}:
            raise ValueError("Malformed ranged attack facts")
        unit.ranged_attack = {key: _wire_value(v, "float?" if key == "range" else "int?") for key, v in facts.items()}
        if any(v is not None and v < 0 for v in unit.ranged_attack.values()):
            raise ValueError("Negative ranged attack fact")
    if "upkeep" in extra:
        upkeep = parse_resource_cost(_wire_value(extra["upkeep"], "str"))
        if not upkeep or not upkeep["amount"]:
            raise ValueError("Invalid base upkeep")
        unit.base_resource_upkeep = upkeep
    if "movement" in extra:
        flags = extra["movement"]
        if not isinstance(flags, dict) or flags.keys() != {"clear_terrain_start", "ignore_zoc"}:
            raise ValueError("Malformed movement passives")
        unit.movement_passives = {k: _wire_value(v, "bool") for k, v in flags.items()}
    unit.anti_air_strength = _air_strength(extra.get("anti_air"))
    unit.air_cover_listed = _wire_value(extra.get("air_cover_listed"), "bool?")
    unit.has_see_hidden = _wire_value(extra.get("see_hidden"), "bool?")
    if "carrier" in extra:
        if unit.unit_type != "UNIT_AIRCRAFT_CARRIER":
            raise ValueError("Unexpected carrier manifest")
        unit.air_slots, unit.carried_aircraft = read_carrier(extra["carrier"])
    if (air := extra.get("air")) is not None:
        if not isinstance(air, dict) or air.keys() != {"attack_range", "intercept_activity"}:
            raise ValueError("Invalid air status")
        reach = _wire_value(air["attack_range"], "int?")
        if reach is not None and reach < 0:
            raise ValueError("Invalid air attack range")
        _wire_value(air["intercept_activity"], "bool?")
        unit.air_status = air
        base = _wire_value(extra.get("station"), "str?")
        if base is not None and (air["intercept_activity"] is not False or not re.fullmatch(
                r"(?:DISTRICT|IMPROVEMENT)_[A-Z0-9_]+|carrier(?::[0-9]+)?|district|plot", base)):
            raise ValueError("Invalid aircraft base")
        unit.air_base = base
    if "bases" in extra:
        unit.rebase_targets_known = extra["bases"] is not None
        if unit.rebase_targets_known:
            bases = _wire_value(extra["bases"], "int[][]")
            if any(len(pos) != 2 or min(pos) < 0 for pos in bases) or len(set(map(tuple, bases))) != len(bases):
                raise ValueError("Invalid rebase targets")
            unit.rebase_targets = bases
    if (flags := extra.get("raider")) is not None:
        if not isinstance(flags, dict) or flags.keys() != {"stealth", "see_hidden", "ignore_zoc"}:
            raise ValueError("Malformed naval raider passives")
        unit.naval_raider_passives = {k: _wire_value(v, "bool?") for k, v in flags.items()}
        unit.has_see_hidden = unit.naval_raider_passives["see_hidden"]
    if (options := extra.get("priority")) is not None:
        if not isinstance(options, list):
            raise ValueError("Invalid priority target list")
        unit.priority_targets = []
        for choice in options:
            if (not isinstance(choice, list) or len(choice) != 6
                    or any(type(choice[i]) is not int or choice[i] < 0 for i in (0, 1, 2, 3, 5))
                    or choice[2] > 63 or choice[5] == 0 or not isinstance(choice[4], str)
                    or not re.fullmatch(r"UNIT_[A-Z0-9_]+", choice[4])):
                raise ValueError("Invalid priority target")
            unit.priority_targets.append(dict(zip(("x", "y", "owner", "id", "unit_type", "hp"), choice)))


def _json_unit(row: list) -> UnitInfo:
    # Optional trailing observations preserve older readiness/action-charge frames.
    # Unit-specific observations share one named extension. Positional tails
    # would silently collide when a unit qualifies for multiple abilities.
    extra = {}
    if len(row) == len(_UNIT_SCHEMA) + 8:
        extra, row = row[-1], row[:-1]
        if not isinstance(extra, dict) or extra.keys() - {"upgrade_reasons", "siege", "park", "air", "bases", "raider", "priority", "hero", "raid_cost", "levies", "condition", "ranged", "upkeep", "movement", "embarked", "construction", "anti_air", "air_cover_listed", "see_hidden", "support", "carrier", "station"}:
            raise ValueError("Malformed unit observation")
    resource = heal_charges = base_anti_air_strength = spread_charges = lifespan = raid_cost = levies = None
    native_can_spread = None
    if len(row) == len(_UNIT_SCHEMA) + 7:
        spread_charges = _wire_value(row[-2], "int?")
        native_can_spread = _wire_value(row[-1], "bool?")
        if spread_charges is not None and spread_charges < 0:
            raise ValueError("Invalid spread charges")
        row = row[:-2]
    if "hero" in extra:
        hero = extra["hero"]
        if (not isinstance(hero, dict) or hero.keys() != {"life"} or not isinstance(row[4], str)
                or not (row[4].startswith("UNIT_HERO_") or row[4] == "UNIT_QUESTING_KNIGHT")):
            raise ValueError("Invalid hero status")
        lifespan = _wire_value(hero["life"], "int?")
        if lifespan is not None and lifespan < 0:
            raise ValueError("Invalid remaining lifespan or fortification")
    if extra:
        raid_cost = _wire_value(extra.get("raid_cost"), "int?")
        levies = _wire_value(extra.get("levies"), "int?")
        if raid_cost is not None and (row[4] != "UNIT_OTTOMAN_BARBARY_CORSAIR" or raid_cost < 0):
            raise ValueError("Invalid advanced coastal raid cost")
        if levies is not None and (row[4] != "UNIT_HUNGARY_BLACK_ARMY" or levies < 0):
            raise ValueError("Invalid adjacent levy count")
    reasons = _wire_value(extra.get("upgrade_reasons", []), "str[]")
    if len(row) == len(_UNIT_SCHEMA) + 5:
        heal_charges = _wire_value(row[-2], "int?")
        base_anti_air_strength = _air_strength(row[-1])
        if heal_charges is not None and heal_charges < 0:
            raise ValueError("Invalid religious heal charges")
        row = row[:-2]
    if len(row) == len(_UNIT_SCHEMA) + 3:
        if not isinstance(row[-1], str):
            raise ValueError("Malformed upgrade resource")
        resource = parse_resource_cost(row[-1])
        row = row[:-1]
    schema = _UNIT_SCHEMA if len(row) == len(_UNIT_SCHEMA) + 1 else (*_UNIT_SCHEMA, "int?")
    unit = UnitInfo(*_wire_row(row, "UNIT", schema))
    if reasons and unit.can_upgrade is not False:
        raise ValueError("Unexpected upgrade refusal reasons")
    unit.upgrade_reasons = reasons
    if (unit.can_upgrade or unit.upgrade_target) and (
        unit.upgrade_cost < 0 or unit.upgrade_target == unit.unit_type
        or unit.upgrade_target and not re.fullmatch(r"UNIT_[A-Z0-9_]+", unit.upgrade_target)
    ):
        raise ValueError("Invalid native upgrade target or cost")
    if resource is not None and (unit.can_upgrade is None or not unit.upgrade_target
                                 or resource["amount"] is None or resource["available"] is None
                                 or (unit.can_upgrade and resource["amount"] > resource["available"])):
        raise ValueError("Invalid upgrade resource balance")
    unit.embarked = _wire_value(extra.get("embarked"), "bool?")
    _read_tactical_options(unit, extra)
    if "construction" in extra:
        actions = _wire_value(extra["construction"], "str[]")
        allowed = {"REPAIR_ROUTE", "CLEAR_CONTAMINATION", "DISTRICT_PRODUCTION"}
        if unit.unit_type == "UNIT_BUILDER":
            allowed.update({"HARVEST_RESOURCE", "PLANT_FOREST", "WONDER_PRODUCTION"})
        elif unit.unit_type == "UNIT_MILITARY_ENGINEER":
            allowed.update({"BUILD_ROUTE", "BUILDING_PRODUCTION"})
        else:
            raise ValueError("Invalid construction actor")
        if not set(actions) <= allowed:
            raise ValueError("Invalid construction actions")
        # Preserve the public engineer list while keeping the wire extension named.
        unit.valid_improvements[:0] = actions
    if "support" in extra:
        unit_support.read_report(unit, extra["support"])
    unit.spread_charges = spread_charges
    unit.native_can_spread = native_can_spread
    if "park" in extra:
        national_parks.read_report(unit, extra["park"])
    unit.religious_heal_charges = heal_charges
    unit.upgrade_resource = resource
    unit.base_anti_air_strength = base_anti_air_strength
    unit.lifespan_remaining = lifespan
    unit.advanced_coastal_raid_cost = raid_cost
    unit.adjacent_levied_units = levies
    if unit.unit_id < 0 or unit.unit_index != unit.unit_id % 65536:
        raise ValueError("Invalid unit identity or slot")
    if min(unit.x, unit.y, unit.moves_remaining, unit.max_moves, unit.build_charges) < 0:
        raise ValueError("Invalid on-map position, movement or charges")
    if not 0 <= unit.health <= unit.max_health or unit.max_health <= 0:
        raise ValueError("Invalid unit health")
    if unit.action_charges is not None and unit.action_charges < 0:
        raise ValueError("Invalid action charges")
    return unit

def _json_threat(row: list) -> ThreatInfo:
    role = base = current = None
    if len(row) in (len(_THREAT_SCHEMA) + 2, len(_THREAT_SCHEMA) + 4) and row[1] == "UNIT_GALLEON":
        role, row = _wire_value(row[-1], "str?"), row[:-1]
    if len(row) == len(_THREAT_SCHEMA) + 3:
        base, current = _air_strength(row[-2]), _air_strength(row[-1])
        row = row[:-2]
    return ThreatInfo(*_wire_row(row, "THREAT", _THREAT_SCHEMA), galleon_role=role,
                      base_anti_air_strength=base, anti_air_strength=current)


def parse_units_response(lines: list[str]) -> list[UnitInfo]:
    units = [_json_unit(row) for row in decode_rows(lines, "UNITS_JSON") if row[0] == "UNIT"]
    return _check_unit_slots(Observation(units)).require_complete()
def parse_threat_scan_response(lines: list[str]) -> list[ThreatInfo]: return [_json_threat(r) for r in decode_rows(lines, "THREATS_JSON") if r[0] == "THREAT"]


def _observe_records(lines, prefix, reader, problem):
    try: records = decode_rows(lines, prefix)
    except (ValueError, TypeError, IndexError, OverflowError) as exc: return Observation([], (f"{problem}: {exc}",))
    value, problems = [], []
    for fields in records:
        try: value.append(reader(fields))
        except (ValueError, TypeError, IndexError, OverflowError) as exc: problems.append(f"{problem}: {exc}")
    return Observation(value, tuple(problems))


def observe_units_response(lines: list[str]) -> Observation[list[UnitInfo]]:
    return _check_unit_slots(_observe_records(lines, "UNITS_JSON", _json_unit, "Unit rows could not all be parsed"))


def _check_unit_slots(result):
    roster = {u.unit_id: u for u in result.value}
    if len({u.unit_index for u in result.value}) != len(result.value):
        return Observation([], (*result.problems, "Conflicting local unit slots"))
    for unit in result.value:
        if unit.support_candidates is not None and not unit_support.consistent(unit, roster):
            return Observation([], (*result.problems, "Inconsistent support identity, position or health"))
    return result


def observe_threat_scan_response(lines: list[str]) -> Observation[list[ThreatInfo]]:
    return _observe_records(lines, "THREATS_JSON", _json_threat, "Visible-threat completeness unknown")


def build_pathing_estimate_query(unit_index: int, target_x: int, target_y: int) -> str:
    return LUA_JSON + LUA_FINITE_NN + LUA_INT + LUA_DENSE_LEN + _LUA_MOVE_OCCUPANTS + f"""{_lua_get_unit(unit_index)}
{_move_city_guard(target_x, target_y)}
local rows,emit=rowSink()
local function read(fn,valid) local ok,v=pcall(fn); if ok and valid(v) then return v end end
local function boolean(v) return type(v)=="boolean" end
local moves,movement,zoc,busy=read(function() return unit:GetMovesRemaining() end,finiteNonnegative),read(function() return unit:GetMovementMovesRemaining() end,finiteNonnegative),read(function() return unit:HasMovedIntoZOC() end,boolean),read(function() return UI.IsGameCoreBusy() end,boolean)
local targetOK,targetPlot=pcall(function() return Map.GetPlot({target_x},{target_y}) end)
local flags,moveRefusal,occupancyUnknown
local canTarget=read(function()
 local fog=UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION
 if not integer(fog) or fog<1 or UnitOperationTypes.PARAM_MODIFIERS==nil then return nil end
 local mods=fog
 local known,hostile,reason=pcall(moveOccupants,Game.GetLocalPlayer(),Map.GetUnitsAt({target_x},{target_y}),{target_x},{target_y})
 if not known then occupancyUnknown=true; return nil end
 if reason then moveRefusal=reason; return nil end
 if hostile then local atk=UnitOperationMoveModifiers.ATTACK; if not integer(atk) or atk<1 then return nil end; mods=mods+atk end
 flags=mods; return UnitManager.CanStartOperation(unit,UnitOperationTypes.MOVE_TO,nil,{{[UnitOperationTypes.PARAM_X]={target_x},[UnitOperationTypes.PARAM_Y]={target_y},[UnitOperationTypes.PARAM_MODIFIERS]=mods}})
end,boolean)
local function finish() print("PATHING_JSON|"..encode({{schema_version=1,rows=rows}})); print("{SENTINEL}") end
local function unavailable(reason,turns) emit("PATH",turns,0,0,A(),"native",A(),moves,movement,zoc,busy,canTarget,flags,reason); finish() end
if not targetOK then unavailable("Native target plot unavailable") return end
if not targetPlot then {_bail(f"ERR:INVALID_TARGET|Target ({target_x},{target_y}) is out of bounds")} end
if busy~=false then unavailable("GameCore readiness unknown or busy") return end
local interpreted=pcall(function()
 local ux,uy=unit:GetX(),unit:GetY()
 if integer(ux) and ux>=0 and integer(uy) and uy>=0 and ux==targetPlot:GetX() and uy==targetPlot:GetY() then
  emit("AT_DESTINATION",moves,movement,zoc);finish();return
 end
 if occupancyUnknown then unavailable("Native target occupancy or war relationship unavailable") return end
 if moveRefusal then {_bail_lua('"ERR:"..moveRefusal')} end
 local path=UnitManager.GetMoveToPathEx(unit,targetPlot:GetIndex())
 if type(path)~="table" or type(path.plots)~="table" or type(path.turns)~="table" then unavailable("Native path unavailable") return end
 local count=_denseLen(path.plots)
 if count==nil or _denseLen(path.turns)~=count then unavailable("Native path arrays inconsistent") return end
 if count==0 then local vis=read(function() return PlayersVisibility[Game.GetLocalPlayer()]:IsVisible({target_x},{target_y}) end,boolean); unavailable("Native path empty",vis==true and -1 or nil) return end
 local fromX,fromY,waypoints,turns,cur=unit:GetX(),unit:GetY(),A(),A(),0
 for i=1,count do
  if not integer(path.plots[i]) or path.plots[i]<0 or not integer(path.turns[i]) or path.turns[i]<1 or (i>1 and path.turns[i]<path.turns[i-1]) then unavailable("Native path values inconsistent") return end
  local p=Map.GetPlotByIndex(path.plots[i])
  if not p or (i==1 and (p:GetX()~=fromX or p:GetY()~=fromY)) or (i==count and (p:GetX()~={target_x} or p:GetY()~={target_y})) then unavailable("Native path endpoints unverified") return end
  if i==2 and p:GetX()==fromX and p:GetY()==fromY then unavailable("Native first movement step repeats origin") return end
  waypoints[i]="("..p:GetX()..","..p:GetY()..")"; turns[i]=path.turns[i]; if path.turns[i]==1 then cur=cur+1 end
 end
 if path.turns[1]~=1 then unavailable("Native path turn origin unverified") return end
 emit("PATH",path.turns[count]-1,count,cur,waypoints,"native",turns,moves,movement,zoc,busy,canTarget,flags,""); finish()
end)
if not interpreted then unavailable("Native path lookup or interpretation unavailable") end"""


def _unknown_path() -> PathingEstimate: return PathingEstimate(turns=None, total_tiles=0, reachable_this_turn=0)


def _checked_path(est: PathingEstimate) -> PathingEstimate:
    valid = (est.total_tiles >= 0 and est.reachable_this_turn >= 0 and est.reachable_this_turn <= est.total_tiles
             and not (est.turns == 0 and (est.total_tiles == 0 or est.reachable_this_turn != est.total_tiles)))
    if est.turns is not None and est.turns >= 0:
        valid = valid and (est.game_core_busy is False and len(est.waypoints) == est.total_tiles == len(est.path_turns)
                           and bool(est.path_turns) and est.path_turns[0] == 1 and all(t >= 1 for t in est.path_turns)
                           and est.path_turns == sorted(est.path_turns) and est.path_turns[-1] - 1 == est.turns
                           and est.path_turns.count(1) == est.reachable_this_turn)
    if not valid: est.turns = None
    return est


def _json_path(row: list) -> PathingEstimate:
    if row[0] == "AT_DESTINATION":
        moves, movement, zoc = _wire_row(row, "AT_DESTINATION", ("float?", "float?", "bool?"))
        return PathingEstimate(0, 0, 0, source="native_position", moves_remaining=moves,
                               movement_moves_remaining=movement, moved_into_zoc=zoc, game_core_busy=False)
    values = _wire_row(row, "PATH", ("int?", "int", "int", "str[]", "str", "int[]", "float?", "float?", "bool?", "bool?", "bool?", "int?", "str"))
    if values[4] != "native": raise ValueError("invalid path source")
    return _checked_path(PathingEstimate(*values))


def parse_pathing_estimate(lines: list[str]) -> PathingEstimate:
    try:
        records = decode_rows(lines, "PATHING_JSON")
        return _json_path(records[0]) if len(records) == 1 else _unknown_path()
    except (TypeError, ValueError, IndexError, OverflowError):
        return _unknown_path()


def build_post_move_visibility_query(now_x: int, now_y: int, radius: int = 4, *, resource_lookup=_LUA_KNOWN_RESOURCE + _LUA_VISIBLE_UNIT) -> str:
    return LUA_JSON + end_lua(f"""local rows,emit=rowSink(); local cx,cy,r={now_x},{now_y},{radius}; local me=Game.GetLocalPlayer(); local vis=PlayersVisibility[me]
{resource_lookup}{_LUA_UNIT_OWNER_LABEL}
local seen={{}}
for dy=-r,r do for dx=-r,r do local plot=Map.GetPlot(cx+dx,cy+dy)
 if plot and not seen[plot:GetIndex()] and vis:IsRevealed(plot:GetX(),plot:GetY())==true then
  seen[plot:GetIndex()]=true
  local x,y=plot:GetX(),plot:GetY()
  local terrain=GameInfo.Terrains[plot:GetTerrainType()].TerrainType
  local visible=vis:IsVisible(x,y)==true
  local fi,ri,ii=-1,nil,-1
  if visible then fi,ri,ii=plot:GetFeatureType(),knownResourceIndex(me,plot),plot:GetImprovementType() end
  local featureInfo=fi>=0 and GameInfo.Features[fi] or nil
  local feature=featureInfo and featureInfo.FeatureType
  local wonder=featureInfo and (featureInfo.NaturalWonder==true or featureInfo.NaturalWonder==1)
  local resource,resourceClass
  if ri and ri>=0 then local re=GameInfo.Resources[ri]; if re then resource,resourceClass=re.ResourceType,re.ResourceClassType end end
  local hills,camp,village=plot:IsHills(),nil,nil
  if visible then
   local imp=ii>=0 and GameInfo.Improvements[ii]
   camp=imp and imp.ImprovementType=="IMPROVEMENT_BARBARIAN_CAMP"
   village=imp and (imp.Goody==true or imp.Goody==1)
  end
  local units=nil
  if visible then local uP={{}}
   for pid=0,63 do if pid~=me and Players[pid] and Players[pid]:IsAlive() then for _,u in Players[pid]:GetUnits():Members() do
    if u:GetX()==x and u:GetY()==y and visibleMapUnit(pid,u,x,y) then
     local e=GameInfo.Units[u:GetType()]; local nm=(e and e.UnitType or "UNKNOWN")
     uP[#uP+1]=unitOwnerLabel(pid).." "..nm:gsub("UNIT_","")
    end
   end end end; if #uP>0 then units=A(uP) end
  end
  local cityName=nil
  if visible and plot:IsCity() then local co=plot:GetOwner(); if co>=0 and co~=me then pcall(function()
   for _,c in Players[co]:GetCities():Members() do if c:GetX()==x and c:GetY()==y then cityName=Locale.Lookup(c:GetName()); break end end
  end) end end
  emit("TILE",x,y,terrain,feature,resource,resourceClass,hills,camp,units,cityName,wonder,village)
 end
end end
print("MOVE_SIGHTINGS_JSON|"..encode({{schema_version=1,rows=rows}}))""")


def parse_post_move_visibility(lines: list[str]) -> list[tuple[int, int, dict]]:
    results = []
    for row in decode_rows(lines, "MOVE_SIGHTINGS_JSON"):
        if row[0] != "TILE" or len(row) not in (11, 12, 13):
            raise ValueError("Malformed post-move tile")
        _, x, y, terrain, feature, resource, resource_class, hills, camp, units, city = row[:11]
        wonder, village = (row[11:] + [None, None])[:2]
        results.append((x, y, dict(terrain=terrain, feature=feature, resource=resource,
                                   resource_class=resource_class.removeprefix("RESOURCECLASS_").lower() if resource_class else None,
                                   hills=hills, camp=camp, units=units, city=city,
                                   village=village is True, natural_wonder=wonder is True)))
    return results


def build_builder_tasks_query() -> str:
    from civ_mcp.lua.resource_facts import LUA_CITY_TERRITORY, LUA_RESOURCE_FACTS, LUA_VISIBLE_HOSTILE
    return end_lua(LUA_JSON + _LUA_KNOWN_RESOURCE + LUA_VISIBLE_HOSTILE + LUA_RESOURCE_FACTS + LUA_CITY_TERRITORY + _LUA_UNIT_READINESS + _LUA_UNIT_STAT + CONSTRUCTION_ADVICE + r"""
local rows,emit=rowSink(); local me=Game.GetLocalPlayer(); local builders={}
for _,u in Players[me]:GetUnits():Members() do
 local e=GameInfo.Units[u:GetType()]
 if e and builderTypes[e.UnitType] and u:GetX()~=-9999 then
  local charges=unitStat(u,"GetBuildCharges")
  if charges==nil then
   -- Retain a null charge row so the parser marks the roster incomplete.
   emit("BUILDER",u:GetID(),u:GetID()%65536,u:GetX(),u:GetY(),nil,u:GetMovesRemaining(),unitReady(u))
  elseif charges>0 then
   builders[#builders+1]={unit=u,kind=e.UnitType,id=u:GetID(),idx=u:GetID()%65536,x=u:GetX(),y=u:GetY(),charges=charges,moves=u:GetMovesRemaining(),ready=unitReady(u)}
  end
 end
end
local buildable,resourceImprovements=scenarioLinks or builderLinks(),{}
local function prerequisiteNote(info,placement)
 if info and info.PrereqTech then
  local tech=GameInfo.Technologies[info.PrereqTech]
  if tech and Players[me]:GetTechs():HasTech(tech.Index)==false then return "PREREQUISITE_TECH_LOCKED" end
 end
 if info and info.PrereqCivic then
  local civic=GameInfo.Civics[info.PrereqCivic]
  if civic and Players[me]:GetCulture():HasCivic(civic.Index)==false then return "PREREQUISITE_CIVIC_LOCKED" end
 end
 if placement then return prerequisiteNote(placement) end
 return "NATIVE_ELIGIBILITY_UNCHECKED"
end
local function emitTask(pri,px,py,imp,res,cls,city,note,repairHash)
 if visibleHostile(me,px,py) then
  emit("TASK",pri,px,py,imp,res,cls,city,-1,999,"VISIBLE_HOSTILE_OCCUPANT")
  return
 end
 local actors=buildable[imp=="REPAIR" and "IMPROVEMENT_"..res or imp]
 local nid,nd=-1,999
 for _,b in ipairs(builders) do
  if b.kind=="UNIT_BUILDER" or (actors and actors[b.kind]) then
   local d=Map.GetPlotDistance(b.x,b.y,px,py)
   if imp=="REPAIR_ROUTE" and b.x==px and b.y==py and b.ready==true and b.moves>0 then return end
   if d<nd then nid,nd=b.id,d end
   if repairHash and b.x==px and b.y==py and b.ready==true and b.moves>0 then
    local allowed=observed(function()
     local op=GameInfo.UnitOperations.UNITOPERATION_REPAIR
     local p=UnitOperationTypes
     return canStart(b.unit,op.Hash,{[p.PARAM_X]=px,[p.PARAM_Y]=py,[p.PARAM_IMPROVEMENT_TYPE]=repairHash},false)
    end)
    if type(allowed)=="boolean" then
     note=allowed and "NATIVE_CURRENT_TILE_ELIGIBLE" or "NATIVE_CURRENT_TILE_DENIED"
     nid,nd=b.id,0
     if allowed then break end
    end
   end
  end
 end
 emit("TASK",pri,px,py,imp,res,cls,city,nid,nd,note or prerequisiteNote(buildable[imp] and GameInfo.Improvements[imp]))
end
for link in GameInfo.Improvement_ValidResources() do
 local info=GameInfo.Improvements[link.ImprovementType]
 if info and buildable[link.ImprovementType] then
  local key=link.ResourceType..":"..info.Domain
  local options=resourceImprovements[key] or {}
  options[#options+1]=info; resourceImprovements[key]=options
 end
end
local featureImprovements={}
if GameInfo.Improvement_ValidFeatures then
 local basic={IMPROVEMENT_LUMBER_MILL=true,IMPROVEMENT_GEOTHERMAL_PLANT=true,IMPROVEMENT_FARM=true,IMPROVEMENT_MINE=true}
 for link in GameInfo.Improvement_ValidFeatures() do
  if basic[link.ImprovementType] and buildable[link.ImprovementType] then
   local options=featureImprovements[link.FeatureType] or {}
   options[#options+1]=link
   featureImprovements[link.FeatureType]=options
  end
 end
end
local function terrainAdvice(plot,cityName,denied)
 local hills,fi=plot:IsHills(),plot:GetFeatureType()
 local function suggest(imp,placement)
  if not (denied and denied[imp]) then
   local note=prerequisiteNote(buildable[imp] and GameInfo.Improvements[imp],placement)
   emitTask("normal",plot:GetX(),plot:GetY(),imp,"","none",cityName,note)
  end
 end
 if fi>=0 then
  local feature=GameInfo.Features[fi]
  if not feature then return end
  if not GameInfo.Improvement_ValidFeatures and feature.FeatureType=="FEATURE_FOREST" then
   suggest("IMPROVEMENT_LUMBER_MILL")
  end
  for _,link in ipairs(featureImprovements[feature.FeatureType] or {}) do
   local imp=link.ImprovementType
   if not ((hills and imp=="IMPROVEMENT_FARM") or (not hills and imp=="IMPROVEMENT_MINE")) then suggest(imp,link) end
  end
 elseif hills then suggest("IMPROVEMENT_MINE")
 else
  local terrain=GameInfo.Terrains[plot:GetTerrainType()]
  if terrain and (terrain.TerrainType=="TERRAIN_GRASS" or terrain.TerrainType=="TERRAIN_PLAINS") then suggest("IMPROVEMENT_FARM") end
 end
end
local allBuilderOptions,adjacentOptions={},{}
for imp in GameInfo.Improvements() do
 if buildable[imp.ImprovementType] then
  local options=buildsAdjacent(imp) and adjacentOptions or allBuilderOptions
  options[#options+1]=imp
 end
end
local function adjacentImprovements(b)
 if #adjacentOptions==0 then return end
 for d=0,5 do
  local plot=Map.GetAdjacentPlot(b.x,b.y,d)
  if plot then
   local x,y=plot:GetX(),plot:GetY()
   if observed(function() return PlayersVisibility[me]:IsVisible(x,y) end)==true
      and plot:IsImprovementPillaged()==false and not visibleHostile(me,x,y) then
    for _,info in ipairs(adjacentOptions) do
     if buildable[info.ImprovementType][b.kind] and info.Index~=plot:GetImprovementType()
        and observed(function() return improvementAllowed(b.unit,info,x,y,true) end)==true then
      emit("TASK","normal",x,y,info.ImprovementType,"","adjacent","",b.id,1,"NATIVE_ADJACENT_TILE_ELIGIBLE")
     end
    end
   end
  end
 end
end
local function currentImprovements(plot,resource,installed,cityName,priority,resourceClass)
 local px,py=plot:GetX(),plot:GetY()
 local candidates={}
 for _,builder in ipairs(builders) do
  if builder.x==px and builder.y==py and builder.ready==true and builder.moves>0 then candidates[#candidates+1]=builder end
 end
 if #candidates==0 then return false end
 local denied={}
 -- Native eligibility can allow a land-domain Industry on marine luxuries.
 local found,complete=false,#allBuilderOptions>0
 for _,info in ipairs(allBuilderOptions) do
  if info.Index~=installed then
   for _,builder in ipairs(candidates) do
    if buildable[info.ImprovementType][builder.kind] then
     local allowed=observed(function() return improvementAllowed(builder.unit,info,px,py,false) end)
     if type(allowed)~="boolean" then complete=false end
     if allowed==false then denied[info.ImprovementType]=true end
     if allowed==true then
      emit("TASK",priority or "normal",px,py,info.ImprovementType,resource and resource.ResourceType:gsub("^RESOURCE_","") or "",
       resourceClass or (installed>=0 and "replacement" or "none"),cityName,builder.id,0,"NATIVE_CURRENT_TILE_ELIGIBLE")
      found=true
      break
     end
    end
   end
  end
 end
 -- An exhaustive negative check must not fall back to static suggestions.
 return found or complete,denied
end
local resourceVisibilityKnown=true
for _,city in Players[me]:GetCities():Members() do
 local cityName=Locale.Lookup(city:GetName())
 local territory,complete=cityTerritory(city)
 if not complete then resourceVisibilityKnown=false end
 for _,plot in ipairs(territory) do
   local px,py=plot:GetX(),plot:GetY()
   if observed(function() return plot:GetRouteType()>=0 and plot:IsRoutePillaged() end)==true then
    emitTask("normal",px,py,"REPAIR_ROUTE","","damaged_route",cityName)
   end
   if not plot:IsMountain() then
    local distIdx,impIdx,resIdx=plot:GetDistrictType(),plot:GetImprovementType(),knownResourceIndex(me,plot)
    if resIdx==nil then resourceVisibilityKnown=false end
    if distIdx<0 then
     if impIdx>=0 then
      local pillaged=observed(function() return plot:IsImprovementPillaged() end)
      if pillaged==true then
       local ii=GameInfo.Improvements[impIdx]
       emitTask("urgent",px,py,"REPAIR",(ii and ii.ImprovementType or "UNKNOWN"):gsub("IMPROVEMENT_",""),
        "pillaged",cityName,nil,ii and ii.Hash)
      elseif pillaged==false and resIdx~=nil then
       currentImprovements(plot,resIdx>=0 and GameInfo.Resources[resIdx] or nil,impIdx,cityName)
      end
     elseif resIdx and resIdx>=0 and impIdx<0 then
      local ri=GameInfo.Resources[resIdx]
      if ri and resourceWorkUnit(ri)~="UNIT_ARCHAEOLOGIST" then
       local rc,rn=(ri.ResourceClassType or ""),ri.ResourceType:gsub("RESOURCE_","")
       local pri=({RESOURCECLASS_STRATEGIC="urgent",RESOURCECLASS_LUXURY="high",RESOURCECLASS_BONUS="high"})[rc] or "normal"
       local options=resourceImprovements[ri.ResourceType..":"..(plot:IsWater() and "DOMAIN_SEA" or "DOMAIN_LAND")] or {}
       local class=({RESOURCECLASS_STRATEGIC="strategic",RESOURCECLASS_LUXURY="luxury",RESOURCECLASS_BONUS="bonus"})[rc] or "unknown"
       local current,denied=currentImprovements(plot,ri,impIdx,cityName,pri,class)
       if current then
        options={}
       elseif #options==0 and rc~="RESOURCECLASS_LEY_LINE" then
        emitTask(pri,px,py,"UNKNOWN",rn,class,cityName,"RESOURCE_IMPROVEMENT_UNKNOWN")
       end
       for _,info in ipairs(options) do
        if not denied or not denied[info.ImprovementType] then
         emitTask(pri,px,py,info.ImprovementType,rn,class,cityName)
        end
       end
      end
     elseif impIdx<0 and (resIdx==nil or resIdx<0) then
      local current,denied
      if resIdx~=nil then current,denied=currentImprovements(plot,nil,impIdx,cityName) end
      if not current and not plot:IsWater() then terrainAdvice(plot,cityName,denied) end
     end
    end
   end
 end
end
emit("RESOURCE_VISIBILITY",resourceVisibilityKnown)
for _,b in ipairs(builders) do
 emit("BUILDER",b.id,b.idx,b.x,b.y,b.charges,b.moves,b.ready)
 if b.kind=="UNIT_BUILDER" and b.ready==true and b.moves>0 then
  adjacentImprovements(b)
  constructionOptions(b.unit,me,"UNIT_BUILDER",b.charges,function(kind,target,city)
   emit("TASK","normal",b.x,b.y,kind,target or "","builder_action",city and tostring(city) or "",
    b.id,0,"NATIVE_CURRENT_TILE_ELIGIBLE")
  end)
 end
end
print("BUILDERS_JSON|"..encode({schema_version=2,row_count=#rows,rows=rows}))""")


def parse_builder_tasks(lines: list[str]) -> BuilderTaskReport:
    tasks, builders, visibility = [], [], None
    rows_complete = True
    for row in decode_rows(lines, "BUILDERS_JSON"):
        try:
            if row[0] == "TASK": tasks.append(BuilderTask(*_wire_row(row, "TASK", ("str", "int", "int", "str", "str", "str", "str", "int", "int", "str"))))
            elif row[0] == "BUILDER": builders.append(BuilderInfo(*_wire_row(row, "BUILDER", ("int", "int", "int", "int", "int", "float", "bool?"))))
            elif row[0] == "RESOURCE_VISIBILITY" and visibility is None and len(row) == 2 and type(row[1]) is bool: visibility = row[1]
            else: rows_complete = False
        except (ValueError, TypeError, IndexError, OverflowError):
            rows_complete = False
    counts = Counter(b.unit_index for b in builders)
    roster = {b.unit_id: b for b in builders
              if counts[b.unit_index] == 1 and b.unit_id >= 0 and b.unit_id % 65536 == b.unit_index
              and min(b.x, b.y, b.moves) >= 0 and b.charges > 0}

    def supported(task: BuilderTask) -> bool:
        if min(task.x, task.y, task.distance) < 0:
            return False
        builder = roster.get(task.nearest_builder_id)
        if task.eligibility_note in {"NATIVE_CURRENT_TILE_ELIGIBLE", "NATIVE_CURRENT_TILE_DENIED"}:
            return (builder is not None and builder.ready is True and builder.moves > 0
                    and (task.x, task.y, task.distance) == (builder.x, builder.y, 0))
        if task.eligibility_note == "NATIVE_ADJACENT_TILE_ELIGIBLE":
            return (builder is not None and builder.ready is True and builder.moves > 0
                    and task.distance == 1 and (task.x, task.y) != (builder.x, builder.y))
        if task.eligibility_note == "VISIBLE_HOSTILE_OCCUPANT":
            return task.nearest_builder_id == -1
        return task.nearest_builder_id == -1 or builder is not None

    confirmed = [task for task in tasks if supported(task)]
    complete = rows_complete and visibility is not None and len(confirmed) == len(tasks) and len(roster) == len(builders)
    return BuilderTaskReport(confirmed, list(roster.values()), visibility, complete)


def _matches_unit_id(raw: str, requested: int) -> bool:
    if not re.fullmatch(r"0|[1-9][0-9]{0,9}", raw):
        return False
    actual = int(raw)
    return actual <= 0xFFFFFFFF and (actual == requested if requested >= 65536 else actual % 65536 == requested)


def confirm_unit_readiness(rows: list[str], kind: str, unit_id: int, owner: int, token: str) -> str | None:
    matched = [row.split("|") for row in rows if row.startswith("READINESS|")]
    if len(matched) != 1 or len(r := matched[0]) != 7: return None
    if r[1] != token or r[2] != str(owner) or not _matches_unit_id(r[3], unit_id) or r[4:6] != ["ready:false", "busy:false"]: return None
    if not r[6].startswith("result:") or kind not in ("skip", "fortify"): return None
    label = r[6].removeprefix("result:")
    return f"{label}|unit:{r[3]}|ready:false" if label in ({"SKIPPED"} if kind == "skip" else {"FORTIFIED", "SLEEPING"}) else None


def confirm_cancel_move(rows: list[str], unit_id: int, owner: int, token: str) -> str | None:
    matched = [row.split("|") for row in rows if row.startswith("CANCEL_MOVE|")]
    if len(matched) != 1 or len(r := matched[0]) != 9: return None
    if (r[1] == token and r[2] == str(owner) and _matches_unit_id(r[3], unit_id)
            and re.fullmatch(r"from:[0-9]+,[0-9]+", r[4]) and r[5] == r[4].replace("from:", "now:", 1) and r[6:] == ["queue:none", "busy:false", "entered:true"]):
        return f"MOVE_CANCELLED|unit:{r[3]}|at:{r[4][5:]}|Position retained; choose the next unit intent separately."
    return None
