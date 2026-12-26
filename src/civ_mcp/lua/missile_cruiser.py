from civ_mcp.lua._helpers import native_integer


LUA_NAVAL_ROSTER = r"""
local function warship(info)
    return info and info.Domain=="DOMAIN_SEA" and info.FormationClass=="FORMATION_CLASS_NAVAL"
        and type(info.UnitType)=="string" and info.UnitType:match("^UNIT_[A-Z0-9_]+$")
end
local fleet,hasCruiser={},false
local function trackShip(unit,info)
    local kind=warship(info)
    if kind and unit:GetOwner()==me then
        fleet[unit:GetID()]=kind
        if kind=="UNIT_MISSILE_CRUISER" then hasCruiser=true end
    end
end
"""


LUA_CRUISER_DEFENSE = r"""
local function shipType(id,allowLost)
    if not integer(id) or id<0 then return end
    local ship=UnitManager.GetUnit(me,id%65536)
    if allowLost and ship==nil and production.combatDeaths[id] then return fleet[id] end
    if not ship or ship:GetOwner()~=me or ship:GetID()~=id then return end
    return warship(GameInfo.Units[ship:GetType()])
end
local function recordCruiser(id,owner,aircraft)
    local hit={ship=id,owner=owner,aircraft=aircraft}
    production.cruiserDefense=production.cruiserDefense or {}
    table.insert(production.cruiserDefense,hit)
    return hit
end
local function defendingCruiser(data,allowLost)
    local v=CombatVisType
    if not integer(ComponentType.UNIT) or v.DEFENDER==v.ANTI_AIR or v.DEFENDER==v.INTERCEPTOR or v.DEFENDER==v.ATTACKER then return end
    local side=data[v.DEFENDER]
    if type(side)~="table" or side.playerID~=me or side.componentType~=ComponentType.UNIT then return end
    local id=side.componentID
    if fleet[id]=="UNIT_MISSILE_CRUISER" and shipType(id,allowLost)==fleet[id] then return id end
end
local function supportingDamage(data,key)
    local p=CombatResultParameters
    local side=data[key]
    if type(side)~="table" then return 0 end
    local c,amount=side[p.ID],side[p.DAMAGE_FROM]
    if type(c)~="table" or c.player~=me or c.type~=ComponentType.UNIT or not integer(c.id) or c.id<0
        or not integer(amount) or amount<=0 then return 0 end
    local unit=airSourceUnit(c,me)
    if not unit or key==p.INTERCEPTOR and GameInfo.Units[unit:GetType()].Domain~="DOMAIN_AIR" then return 0 end
    return amount
end
local function cruiserAttacker(data)
    local p=CombatResultParameters
    if not p or not ComponentType or not CombatTypes or not integer(CombatTypes.AIR) or type(data)~="table"
        or data[p.COMBAT_TYPE]~=CombatTypes.AIR then return end
    local side=data[p.ATTACKER]
    local actor=type(side)=="table" and side[p.ID]
    if type(actor)=="table" and integer(ComponentType.UNIT) and actor.type==ComponentType.UNIT
        and integer(actor.player) and actor.player>=0 and actor.player<=63 and actor.player~=me
        and integer(actor.id) and actor.id>=0 and actor.id<4294967296 then return actor end
end
local function cruiserCombat(data)
    local attacker=cruiserAttacker(data)
    if not attacker then return end
    local p=CombatResultParameters
    local attack,defense=data[p.ATTACKER],data[p.DEFENDER]
    local defender=defense[p.ID]
    if defender.type~=ComponentType.UNIT or defender.player~=me then return end
    local id=defender.id
    if fleet[id]~="UNIT_MISSILE_CRUISER" or shipType(id)~=fleet[id] then return end
    local hit=recordCruiser(id,attacker.player,attacker.id)
    local damage,received,maximum=defense[p.DAMAGE_FROM],attack[p.DAMAGE_TO],attack[p.MAX_HIT_POINTS]
    local final=attack[p.FINAL_DAMAGE_TO]
    hit.received,hit.final=received,final
    hit.support=supportingDamage(data,p.ANTI_AIR)+supportingDamage(data,p.INTERCEPTOR)
    if integer(received) and received>=0 and integer(maximum) and maximum>0 and received<=maximum
        and (final==nil or integer(final) and received<=final and final<=maximum) then
        if integer(damage) and damage>=0 and damage+hit.support<=received then hit.damage=damage end
        local ok,plane=pcall(visibleAircraft,attacker.player,attacker.id)
        if ok and plane then hit.total=received end
    elseif (received==nil or maximum==nil) and integer(final) and integer(damage) and damage>=0
        and (maximum==nil or integer(maximum) and final<=maximum) then
        hit.candidate=damage
    end
    return hit
end
local function cruiserAircraftDefender(r,damage)
    local target=r.result.target
    if target.player~=me or target.type~=ComponentType.UNIT or target.id==r.battery then return end
    local u=airSourceUnit(target,me)
    local info=u and GameInfo.Units[u:GetType()]
    if info and info.Domain=="DOMAIN_AIR" and info.UnitType:match("^UNIT_[A-Z0-9_]+$") then
        r.airDefender=table.concat({target.id,info.UnitType,damage},"|")
    end
end
local function visibleDamage(plane)
    local value=plane:GetDamage()
    if integer(value) and value>=0 and value<=plane:GetMaxDamage() then return value end
end
local function finishCruiserRaid(r,data,battery,kind)
    local self=r.cruiser and defendingCruiser(data,true)==r.cruiser
    local cover=kind=="UNIT_MISSILE_CRUISER" and battery==r.battery
    if not self and not cover then return end
    local old,new=r.old,r.new
    if not r.ambiguous and not old and r.initial then
        local ok,value=pcall(function() return visibleDamage(visibleAircraft(r.owner,r.id)) end)
        if ok and value then
            if value>r.initial then
                old,new=r.initial,value
            elseif cover and value==r.initial and r.hit and r.hit.total>0 and value==r.hit.final
                and matchAirResult(r.result,data,me) then
                old,new=value-r.hit.total,value
            end
            if cover then r.old,r.new=old,new end
        end
    end
    if not self then return end
    local hit=r.direct or recordCruiser(r.cruiser,r.owner,r.id)
    if old and not r.ambiguous then
        local total=new-old
        if (hit.received~=nil and hit.received~=total) or (hit.final~=nil and hit.final~=new) then
            hit.damage=nil
        elseif hit.candidate and hit.candidate+hit.support<=total then
            hit.damage=hit.candidate
        end
        hit.total=total
    end
end
"""


def cruiser_defenses(rows: list[str], token: str, previous) -> dict[int, list[tuple[int | None, int | None]]]:
    results = {}
    for row in dict.fromkeys(r for r in rows if r.startswith(f"CRUISER_DEFENSE|{token}|")):
        fields = row.split("|")
        if len(fields) != 5:
            continue
        try:
            uid = native_integer(fields[2], minimum=0, maximum=2**32 - 1)
            total, damage = (None if v == "?" else native_integer(v, minimum=0, maximum=2**31 - 1) for v in fields[3:])
        except ValueError:
            continue
        ship = previous.units.get(uid)
        if ship and ship.unit_type == "UNIT_MISSILE_CRUISER":
            if total is not None and damage is not None and damage > total:
                damage = None
            results.setdefault(uid, []).append((total, damage))
    return results


def unknown_cruiser_share(role: str) -> str:
    return f"引擎未提供独立证据，未核实本舰的 {role}.DAMAGE_FROM，伤害份额未知。"


def cruiser_defense_message(ship, total: int | None, damage: int | None) -> str:
    actor = f"Your {ship.name} ({ship.unit_type}, id:{ship.unit_id})"
    if damage:
        message = f"{actor} dealt {damage} damage in air self-defense."
    else:
        message = f"{actor} defended against an air attack."
        if damage == 0:
            message += " defender_damage:0."
    if total is not None:
        message += f" Incoming aircraft took {total} damage in total."
    if damage is None:
        message += " " + unknown_cruiser_share("DEFENDER")
    return message
