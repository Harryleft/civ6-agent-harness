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
local function cruiserCombat(data)
    local p=CombatResultParameters
    if not integer(CombatTypes.AIR) or data[p.COMBAT_TYPE]~=CombatTypes.AIR then return end
    local attack,defense=data[p.ATTACKER],data[p.DEFENDER]
    local attacker,defender=attack[p.ID],defense[p.ID]
    if not integer(ComponentType.UNIT) or defender.type~=ComponentType.UNIT or defender.player~=me
        or attacker.type~=ComponentType.UNIT or not integer(attacker.player) or attacker.player<0
        or attacker.player>63 or attacker.player==me or not integer(attacker.id) or attacker.id<0 then return end
    local damage,received,maximum=defense[p.DAMAGE_FROM],attack[p.DAMAGE_TO],attack[p.MAX_HIT_POINTS]
    if not integer(damage) or damage<=0 or not integer(received) or received<damage
        or not integer(maximum) or received>maximum then return end
    local id=defender.id
    if fleet[id]~="UNIT_MISSILE_CRUISER" or shipType(id)~=fleet[id] then return end
    production.cruiserDefense=production.cruiserDefense or {}
    production.cruiserDefense[id.."|"..damage]=true
end
local function onCruiserCombat(data)
    if inDefenseWindow() and type(data)=="table" then pcall(cruiserCombat,data) end
end
if hasCruiser then
    pcall(function()
        if type(Events.Combat.Remove)~="function" then return end
        production.retireCruiser=function() Events.Combat.Remove(onCruiserCombat) end
        Events.Combat.Add(onCruiserCombat)
    end)
end
"""


def cruiser_defenses(rows: list[str], token: str, previous) -> dict[int, set[int]]:
    results = {}
    for row in rows:
        if not row.startswith(f"CRUISER_DEFENSE|{token}|"):
            continue
        fields = row.split("|")
        if len(fields) != 4:
            continue
        try:
            uid = native_integer(fields[2], minimum=0, maximum=2**32 - 1)
            damage = native_integer(fields[3], minimum=1, maximum=2**31 - 1)
        except ValueError:
            continue
        ship = previous.units.get(uid)
        if ship and ship.unit_type == "UNIT_MISSILE_CRUISER":
            results.setdefault(uid, set()).add(damage)
    return results
