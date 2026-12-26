import re

from civ_mcp.lua._helpers import native_integer


LUA_AIR_DAMAGE = """
local function airResult(data)
 local p=CombatResultParameters
 if not p or not CombatTypes or CombatTypes.AIR==nil or type(data)~="table" or data[p.COMBAT_TYPE]~=CombatTypes.AIR then return end
 local function number(v) return type(v)=="number" and v>=0 and v%1==0 end
 local function role(key)
  local side=data[key]
  local c=type(side)=="table" and side[p.ID]
  if type(c)~="table" or not number(c.player) or c.player>63 or not number(c.id) or not number(c.type) then return end
  local n=side[p.DAMAGE_FROM]
  return {player=c.player,id=c.id,type=c.type,damage=number(n) and n or nil}
 end
 local a,d=role(p.ATTACKER),role(p.DEFENDER)
 if not a or not d or a.type~=ComponentType.UNIT or a.player==d.player then return end
 local attacker=data[p.ATTACKER]
 local total,final=attacker[p.DAMAGE_TO],attacker[p.FINAL_DAMAGE_TO]
 if not number(total) or not number(final) or total>final then return end
 return {actor=a,target=d,aa=role(p.ANTI_AIR),fighter=role(p.INTERCEPTOR),total=total,final=final}
end
local function airSourceUnit(c,me)
 local u=UnitManager.GetUnit(c.player,c.id%65536)
 if not u or u:GetOwner()~=c.player or u:GetID()~=c.id then return end
 if c.player~=me then
  local vis=PlayersVisibility[me]
  if vis:IsUnitVisible(u)~=true or vis:IsVisible(u:GetX(),u:GetY())~=true then return end
 end
 return u
end
local function matchAirResult(e,data,me)
 if not e then return end
 local function matches(c,key)
  local side=data[key]
  return c and type(side)=="table" and c.type==side.componentType and c.player==side.playerID and c.id==side.componentID
 end
 local v=CombatVisType
 if not matches(e.actor,v.ATTACKER) or not matches(e.target,v.DEFENDER) then return end
 local function damage(c,key)
  if not matches(c,key) or not c.damage or c.damage>e.total or c.type~=ComponentType.UNIT or c.player==e.actor.player then return end
  if key==v.ATTACKER or key==v.DEFENDER or v.ANTI_AIR==v.INTERCEPTOR then return end
  if c.player~=me and e.actor.player~=me then return end
  local u=airSourceUnit(c,me)
  if not u then return end
  if key==v.INTERCEPTOR and GameInfo.Units[u:GetType()].Domain~="DOMAIN_AIR" then return end
  return c.damage
 end
 if e.aa and e.fighter and e.aa.id==e.fighter.id and e.aa.player==e.fighter.player then return end
 local d=e.target.damage
 local function readDamage(c,key)
  local ok,n=pcall(damage,c,key)
  if ok then return n end
 end
 local aa,ic=readDamage(e.aa,v.ANTI_AIR),readDamage(e.fighter,v.INTERCEPTOR)
 if (d or 0)+(aa or 0)+(ic or 0)>e.total then return end
 return {total=e.total,final=e.final,defender=d,aa=aa,interceptor=ic}
end
"""

LUA_AIR_COVER = """
local function airInteger(v) return type(v)=="number" and v%1==0 end
local function airCover(me,owner,x,y,defender,prior)
 local vis,found=PlayersVisibility and PlayersVisibility[me],{}
 if not vis or (prior and not next(prior)) then return found end
 local function observe(u,px,py)
  if vis:IsUnitVisible(u)~=true or u:GetOwner()~=owner then return end
  local id=u:GetID()
  if not airInteger(id) or id<0 or id>=4294967296 or id==defender then return end
  local old=prior and prior[id]
  if prior and not old then return end
  local aa=u:GetAntiAirCombat()
  if not airInteger(aa) or aa<=0 then return end
  local kind=GameInfo.Units[u:GetType()].UnitType
  if type(kind)~="string" or not kind:match("^UNIT_[A-Z0-9_]+$") then return end
  if old and (old.type~=kind or old.x~=px or old.y~=py or old.anti_air_strength~=aa) then return end
  local c=u:GetComponentID()
  if not airInteger(c.type) or c.type~=ComponentType.UNIT or c.id~=id or c.player~=owner or u:GetX()~=px or u:GetY()~=py then return end
  if vis:IsVisible(px,py)~=true or vis:IsUnitVisible(u)~=true then return end
  if found[id]~=nil then found[id]=false;return end
  found[id]={owner=owner,id=id,type=kind,x=px,y=py,anti_air_strength=aa}
 end
 local function scan(px,py)
  if not airInteger(px) or not airInteger(py) or px<0 or py<0 or vis:IsVisible(px,py)~=true then return end
  local stack=Map.GetUnitsAt(px,py)
  if stack then for u in stack:Units() do pcall(observe,u,px,py) end end
 end
 pcall(scan,x,y)
 for dir=0,5 do
  pcall(function()
   local plot=Map.GetAdjacentPlot(x,y,dir)
   if plot then scan(plot:GetX(),plot:GetY()) end
  end)
 end
 return found
end
"""

LUA_ATTACK_AIR_DAMAGE = LUA_AIR_DAMAGE + LUA_AIR_COVER + """
local function visibleAirSource(c,me)
 if not c or c.type~=ComponentType.UNIT or c.player==me or not c.damage then return end
 local ok,kind=pcall(function()
  local u=airSourceUnit(c,me)
  if not u then return end
  local name=GameInfo.Units[u:GetType()].UnitType
  if type(name)=="string" and name:match("^UNIT_[A-Z0-9_]+$") and airSourceUnit(c,me) then return name end
 end)
 if ok then return kind end
end
local function watchAirDamage(r,actor,active)
 local event=Events.Combat
 if not event or type(event.Remove)~="function" then return end
 local id,old=actor:GetID(),actor:GetDamage()
 local owner=r.targetOwner or (r.city and r.city.owner)
 r.cover=airCover(r.owner,owner,r.x,r.y,r.defender)
 local function collect(data)
  if not r.entered or r.closed or not active() then return end
  local ok,e=pcall(airResult,data)
  if not ok or not e or e.actor.player~=r.owner or e.actor.id~=id or e.final~=old+e.total then return end
  if r.airResult~=nil then r.airResult=false;r.airDamage=nil;return end
  r.airResult=e
  for _,role in ipairs({"target","aa","fighter"}) do
   local c=e[role]
   if c then c.kind=visibleAirSource(c,r.owner) end
  end
  if e.aa and e.aa.kind then
   local p=CombatResultParameters
   local aa=data[p.ANTI_AIR]
   e.aa.strength,e.aa.modifier=aa[p.COMBAT_STRENGTH],aa[p.STRENGTH_MODIFIER]
  end
 end
 r.handlers.Combat=collect
 if event.Add(collect)==false then r.handlers.Combat=nil end
end
local function finishAirDamage(r,data)
 if r.handlers.Combat then
  pcall(function() Events.Combat.Remove(r.handlers.Combat) end)
  r.handlers.Combat=nil
 end
 local ok,hit=pcall(matchAirResult,r.airResult,data,r.owner)
 if ok and hit then
  local function source(c,amount)
   if not amount or not c or not c.kind or c.kind~=visibleAirSource(c,r.owner) then return "?" end
   return table.concat({c.player,c.id,c.kind},":")
  end
  local e=r.airResult
  local aa=source(e.aa,hit.aa)
  r.airDamage=table.concat({"AIR_DAMAGE",r.token,hit.total,hit.defender or "?",hit.aa or "?",hit.interceptor or "?",
    source(e.target,hit.defender),aa,source(e.fighter,hit.interceptor)},"|")
  if aa~="?" then
   local strength,modifier=e.aa.strength,e.aa.modifier
   local others={}
   for id,u in pairs(airCover(r.owner,e.target.player,r.x,r.y,r.defender,r.cover)) do
    if u and id~=e.aa.id and (not e.fighter or id~=e.fighter.id) then
     others[#others+1]=table.concat({u.owner,id,u.type},":")
    end
   end
   table.sort(others)
   r.airDamage=r.airDamage.."|"..table.concat({airInteger(strength) and strength>=0 and strength or "?",
    airInteger(modifier) and modifier or "?",#others>0 and table.concat(others,",") or "?"},"|")
  end
 end
end
"""


def _air_source(source: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"([0-9]{1,2}):([0-9]{1,10}):UNIT_[A-Z0-9_]+", source)
    if match and int(match[1]) <= 63 and int(match[2]) < 2**32:
        return int(match[1]), int(match[2])
    return None


def _air_cover_fields(extras: list[str], sources: list[str]) -> str:
    if len(extras) != 3 or not (role := _air_source(sources[1])):
        return ""
    strength, modifier, candidates = extras
    text = ""
    if re.fullmatch(r"[0-9]+", strength):
        text += f"|anti_air_combat_strength:{strength}"
    if re.fullmatch(r"-?[0-9]+", modifier):
        text += f"|anti_air_strength_modifier:{modifier}"
    seen = {_air_source(source) for source in sources}
    for name in candidates.split(","):
        key = _air_source(name)
        if not key or key[0] != role[0] or key in seen:
            return text
        seen.add(key)
    return text + f"|visible_anti_air_candidates:{candidates}"


def air_damage_fields(rows: list[str], token: str | None, before: int | None, after: int | None) -> str:
    fields = ["unknown"] * 3
    sources = ["unknown"] * 3
    cover = ""
    events = [r.split("|") for r in rows if r.startswith("AIR_DAMAGE|")]
    if token and len(events) == 1 and len(events[0]) in (6, 9, 12) and events[0][1] == token and before is not None and after is not None:
        try:
            total = native_integer(events[0][2], minimum=0, maximum=before)
            amounts = [None if v == "?" else native_integer(v, minimum=0, maximum=total) for v in events[0][3:6]]
            if total == before - after and sum(v or 0 for v in amounts) <= total:
                fields = [str(v) if v is not None else "unknown" for v in amounts]
                for i, source in enumerate(events[0][6:9]):
                    if amounts[i] is not None and _air_source(source):
                        sources[i] = source
                cover = _air_cover_fields(events[0][9:], sources)
        except ValueError:
            pass
    return (f"|defender_damage:{fields[0]}|anti_air_damage:{fields[1]}|interceptor_damage:{fields[2]}"
            f"|defender_source:{sources[0]}|anti_air_source:{sources[1]}|interceptor_source:{sources[2]}{cover}")
