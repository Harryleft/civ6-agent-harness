"""Discovered heroes and the native commands currently offered to a local unit."""
import re

from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import W_CORE, emit, j
from civ_mcp.lua.purchase_facts import LUA_PURCHASE_FACTS
from civ_mcp.operations import MODE_ACTIONS

# Only these public action names differ from their native identifier.
_NAMES = {"beowulf_challenge": "KILL_WEAKER_UNIT", "oya_storm": "AREA_DAMAGE_HEAL", "recruit_followers": "SPREAD_DISSENT"}
_NATIVE = {action: _NAMES.get(action, action.upper()) for action in MODE_ACTIONS}
_SCOPE = W_CORE + LUA_JSON + '''
local function observe(fn)
 local ok,value=pcall(fn)
 if ok and value~=nil then return value end
 return NULL
end
local function report(prefix,read)
 local ok,data=pcall(function()
  local r=wScope()
  assert(UI.IsGameCoreBusy()==false and sameScope(r),"WORLD_UNAVAILABLE")
  read(r)
  assert(UI.IsGameCoreBusy()==false and sameScope(r),"WORLD_CHANGED")
  return r
 end)
 if ok then print(prefix.."|"..encode(data)) else print("ERR:"..tostring(data)) end
end
'''


def build_heroes(city_id: int) -> str:
    if type(city_id) is not int or not 0 <= city_id <= 2147483647:
        raise ValueError("Expected a full owned city ID.")
    return emit('''
report("HEROES",function(r)
 local city=wCity(r.owner,cityID)
 local heroes=Game.GetHeroesManager()
 local function canBuild(name)
  local h=wInt(GameInfo.Projects[name].Hash)
  if not wBool(city:GetBuildQueue():CanProduce(h,true)) then return false end
  return wBool(CityManager.CanStartOperation(city,CityOperationTypes.BUILD,{[CityOperationTypes.PARAM_PROJECT_TYPE]=h},true))
 end
 r.city_id=cityID
 r.discovery_allowed=observe(function() return canBuild("PROJECT_DISCOVER_NEXT_HERO") end)
 r.heroes=A()
 local alive={}
 for _,u in Players[r.owner]:GetUnits():Members() do
  assert(u:GetOwner()==r.owner)
  local t=GameInfo.Units[wInt(u:GetType(),0)].UnitType
  if t:match("^UNIT_HERO_") then
   assert(not alive[t],"DUPLICATE_HERO")
   alive[t]=wInt(u:GetID(),0)
  end
 end
 for hero in GameInfo.HeroClasses() do
  local index=wInt(hero.Index,0)
  if wBool(heroes:IsHeroDiscovered(r.owner,index)) then
   local typeName=hero.UnitType
   local claim=wInt(heroes:GetHeroClaimPlayer(index),-1)
   local row={unit_type=typeName,claimed=claim~=-1,ours=claim==r.owner}
   if claim==-1 then
    row.project=hero.CreationProjectType
    row.project_allowed=observe(function() return canBuild(row.project) end)
   elseif claim==r.owner then
    row.unit_id=alive[typeName] or NULL
    if not alive[typeName] then
     row.origin_city_id=observe(function() return wInt(heroes:GetHeroOriginCityID(index).id,0) end)
     if row.origin_city_id==cityID then
      row.recall=observe(function()
       local q=purchaseFacts(city,"UNIT",GameInfo.Units[typeName],"YIELD_FAITH",false)
       return {cost=wNonneg(q.cost),balance=wNonneg(q.balance),allowed=wBool(q.can_purchase)}
      end)
     end
    end
   end
   assert(heroes:GetHeroClaimPlayer(index)==claim,"HERO_CLAIM_CHANGED")
   table.insert(r.heroes,row)
  end
 end
 wCity(r.owner,cityID)
end)''', _SCOPE, LUA_PURCHASE_FACTS, f"local cityID={city_id}")


def _decode(lines: list[str], label: str, key: str, requested: int) -> dict:
    data = decode_frame(lines, label)
    if (type(data) is not dict or type(data.get("seed")) is not int
            or not all(type(data.get(k)) is int and data[k] >= 0 for k in (key, "turn", "owner"))
            or data[key] != requested or data["owner"] > 63
            or not isinstance(data.get("civ"), str) or not re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", data["civ"])):
        raise ValueError("Missing or changed identity")
    return data


def parse_heroes(lines: list[str], city_id: int) -> dict:
    data = _decode(lines, "HEROES", "city_id", city_id)
    if type(data.get("heroes")) is not list or type(data.get("discovery_allowed")) not in (bool, type(None)):
        raise ValueError("Incomplete hero report")
    partial = data.get("discovery_allowed") is None
    seen = set()
    for hero in data["heroes"]:
        name = hero.get("unit_type") if type(hero) is dict else None
        if (type(name) is not str or not re.fullmatch(r"UNIT_HERO_[A-Z0-9_]+", name) or name in seen
                or type(hero.get("claimed")) is not bool or type(hero.get("ours")) is not bool):
            raise ValueError("Malformed or duplicate hero")
        seen.add(name)
        if not hero["claimed"]:
            if hero["ours"] or hero.get("project") != "PROJECT_CREATE_" + name.removeprefix("UNIT_"):
                raise ValueError("Unknown devotion project")
            if type(hero.get("project_allowed")) not in (type(None), bool):
                raise ValueError("Invalid project permission")
            partial |= hero.get("project_allowed") is None
        elif hero["ours"]:
            for field in ("unit_id", "origin_city_id"):
                value = hero.get(field)
                if value is not None and (type(value) is not int or value < 0):
                    raise ValueError("Invalid hero origin or unit")
            if hero.get("unit_id") is None:
                origin = hero.get("origin_city_id")
                partial |= origin is None or (origin == city_id and hero.get("recall") is None)
        if (quote := hero.get("recall")) is not None:
            if (not hero["ours"] or hero.get("unit_id") is not None or hero.get("origin_city_id") != city_id
                    or type(quote) is not dict or type(quote.get("allowed")) is not bool
                    or not all(type(quote.get(k)) in (int, float) and quote[k] >= 0 for k in ("cost", "balance"))
                    or (quote["allowed"] and quote["cost"] > quote["balance"])):
                raise ValueError("Invalid recall quote")
    return {"status": "partial" if partial else "ready", "data": data}


def build_options(unit_id: int) -> str:
    if type(unit_id) is not int or not 0 <= unit_id <= 2147483647:
        raise ValueError("Expected a full owned unit ID.")
    names = ",".join(f'{key}={j(value)}' for key, value in _NATIVE.items())
    targeted = ",".join(key+"=true" for key, spec in MODE_ACTIONS.items() if spec.required)
    return emit('''
report("MODE_ACTIONS",function(r)
 local u=wUnit(r.owner,id,nil,true)
 local kind=wInt(u:GetType(),0)
 local unitType=GameInfo.Units[kind].UnitType
 r.unit_id,r.unit_type,r.x,r.y=id,unitType,wInt(u:GetX(),0),wInt(u:GetY(),0)
 r.actions={}
 local function option(key)
  local name=names[key]
  local op=unitType=="UNIT_SOOTHSAYER"
  if not targeted[key] then
   if op then
    local hash=wInt(GameInfo.UnitOperations["UNITOPERATION_"..name].Hash)
    return {native_allowed=wBool(UnitManager.CanStartOperation(u,hash,nil,false,OperationResultsTypes.NO_TARGETS))}
   end
   local hash=wInt(GameInfo.UnitCommands["UNITCOMMAND_"..name].Hash)
   return {native_allowed=wBool(UnitManager.CanStartCommand(u,hash,false,true))}
  end
  local cmd,plots,t
  if op then
   cmd="UNITOPERATION_"..name
   plots=UnitManager.GetOperationTargets(u,cmd)[UnitOperationResults.PLOTS]
   t=UnitOperationTypes
  else
   cmd=wInt(UnitCommandTypes[name])
   plots=UnitManager.GetCommandTargets(u,cmd)[CityCommandResults.PLOTS]
   t=UnitCommandTypes
  end
  assert(t.PARAM_X~=nil and t.PARAM_Y~=nil and t.PARAM_X~=t.PARAM_Y)
  local targets,seen=A(),{}
  for i=1,assert(_denseLen(plots)) do
   local idx=wInt(plots[i],0)
   assert(not seen[idx]);seen[idx]=true
   local p=Map.GetPlotByIndex(idx)
   local x,y=wInt(p:GetX(),0),wInt(p:GetY(),0)
   local args={[t.PARAM_X]=x,[t.PARAM_Y]=y}
   local allowed=observe(function()
    if op then return wBool(UnitManager.CanStartOperation(u,cmd,nil,args)) end
    return wBool(UnitManager.CanStartCommand(u,cmd,args))
   end)
   targets[i]={x=x,y=y,native_allowed=allowed}
  end
  return {targets=targets}
 end
 if unitType:match("^UNIT_HERO_") then
  local hero=GameInfo.HeroClasses[wInt(u:GetHeroClassType(),0)]
  assert(hero.UnitType==unitType)
  for link in GameInfo.HeroClassUnitCommands() do
   if link.HeroClassType==hero.HeroClassType then
    for key,name in pairs(names) do
     if link.UnitCommandType=="UNITCOMMAND_"..name then r.actions[key]=observe(function() return option(key) end) end
    end
   end
  end
 else
  local choices={UNIT_CULTIST={"recruit_followers"},UNIT_SOOTHSAYER={"cause_disaster","soothsayer_sacrifice"},
                 UNIT_MODE_ZOMBIE={"release_levy"}}
  for _,key in ipairs(choices[unitType] or {}) do r.actions[key]=observe(function() return option(key) end) end
 end
 local current=wUnit(r.owner,id,nil,true)
 assert(current:GetType()==kind and current:GetX()==r.x and current:GetY()==r.y,"UNIT_CHANGED")
end)''', _SCOPE, LUA_DENSE_LEN, f"local id,names,targeted={unit_id},{{{names}}},{{{targeted}}}")


def parse_options(lines: list[str], unit_id: int) -> dict:
    data = _decode(lines, "MODE_ACTIONS", "unit_id", unit_id)
    if (type(data.get("actions")) is not dict or type(data.get("unit_type")) is not str
            or not all(type(data.get(k)) is int and data[k] >= 0 for k in ("x", "y"))):
        raise ValueError("Invalid mode action report")
    partial = False
    for key, item in data["actions"].items():
        if key not in MODE_ACTIONS or (item is not None and type(item) is not dict):
            raise ValueError("Invalid native mode action")
        if item is None:
            partial = True
            continue
        plots = item.get("targets") if MODE_ACTIONS[key].required else [item]
        if type(plots) is not list:
            raise ValueError("Missing native target list")
        seen = set()
        for plot in plots:
            if type(plot) is not dict or type(plot.get("native_allowed")) not in (type(None), bool):
                raise ValueError("Invalid native permission")
            partial |= plot.get("native_allowed") is None
            if MODE_ACTIONS[key].required:
                xy = plot.get("x"), plot.get("y")
                if any(type(v) is not int or v < 0 for v in xy) or xy in seen:
                    raise ValueError("Missing or duplicate native target")
                seen.add(xy)
    return {"status": "partial" if partial else "ready", "data": data}
