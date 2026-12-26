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
  local u=UnitManager.GetUnit(c.player,c.id%65536)
  if not u or u:GetOwner()~=c.player or u:GetID()~=c.id then return end
  if c.player~=me then
   local vis=PlayersVisibility[me]
   if e.actor.player~=me or vis:IsUnitVisible(u)~=true or vis:IsVisible(u:GetX(),u:GetY())~=true then return end
  end
  if key==v.INTERCEPTOR and GameInfo.Units[u:GetType()].Domain~="DOMAIN_AIR" then return end
  return c.damage
 end
 if e.aa and e.fighter and e.aa.id==e.fighter.id and e.aa.player==e.fighter.player then return end
 local d=e.target.damage
 local aa,ic=damage(e.aa,v.ANTI_AIR),damage(e.fighter,v.INTERCEPTOR)
 if (d or 0)+(aa or 0)+(ic or 0)>e.total then return end
 return {total=e.total,final=e.final,defender=d,aa=aa,interceptor=ic}
end
"""

LUA_ATTACK_AIR_DAMAGE = LUA_AIR_DAMAGE + """
local function watchAirDamage(r,actor,active)
 local event=Events.Combat
 if not event or type(event.Remove)~="function" then return end
 local id,old=actor:GetID(),actor:GetDamage()
 local function collect(data)
  if not r.entered or r.closed or not active() then return end
  local ok,e=pcall(airResult,data)
  if not ok or not e or e.actor.player~=r.owner or e.actor.id~=id or e.final~=old+e.total then return end
  if r.airResult~=nil then r.airResult=false;r.airDamage=nil else r.airResult=e end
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
  r.airDamage=table.concat({"AIR_DAMAGE",r.token,hit.total,hit.defender or "?",hit.aa or "?",hit.interceptor or "?"},"|")
 end
end
"""


def air_damage_fields(rows: list[str], token: str | None, before: int | None, after: int | None) -> str:
    fields = ["unknown"] * 3
    events = [r.split("|") for r in rows if r.startswith("AIR_DAMAGE|")]
    if token and len(events) == 1 and len(events[0]) == 6 and events[0][1] == token and before is not None and after is not None:
        try:
            total = native_integer(events[0][2], minimum=0, maximum=before)
            amounts = [None if v == "?" else native_integer(v, minimum=0, maximum=total) for v in events[0][3:]]
            if total == before - after and sum(v or 0 for v in amounts) <= total:
                fields = [str(v) if v is not None else "unknown" for v in amounts]
        except ValueError:
            pass
    return f"|defender_damage:{fields[0]}|anti_air_damage:{fields[1]}|interceptor_damage:{fields[2]}"
