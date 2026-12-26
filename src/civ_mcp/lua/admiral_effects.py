import json
from copy import deepcopy

from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import W_CORE, emit


LUA_HISTORY = LUA_DENSE_LEN + r'''
local function ownedTypes(ids,catalog,column)
 local seen,names={},A()
 for i=1,assert(_denseLen(ids)) do
  local def=catalog[ids[i]]
  assert(integer(ids[i]) and ((not def.Index and not def.Hash) or def.Index==ids[i] or def.Hash==ids[i]))
  local name=def[column]
  assert(type(name)=="string" and name~="" and not seen[name])
  seen[name]=true
  names[#names+1]=name
 end
 table.sort(names)
 return names
end
local function navalAbilities()
 local holders,seen,ships={},{},A()
 local complete=true
 for _,unit in p:GetUnits():Members() do
  local id=unit:GetID()
  assert(integer(id) and id>=0 and unit:GetOwner()==me and not seen[id])
  seen[id]=true
  local row=GameInfo.Units[unit:GetType()]
  assert(type(row.Domain)=="string" and (row.Domain~="DOMAIN_SEA" or type(row.FormationClass)=="string"))
  if row.Domain=="DOMAIN_SEA" and row.FormationClass=="FORMATION_CLASS_NAVAL" then
   local function measure(field,fn)
    return read("admiral.ship."..id.."."..field,function()
     local n=fn()
     assert(type(n)=="number" and n>=0 and n<math.huge)
     return n
    end)
   end
   local names=read("admiral.ship."..id..".abilities",function()
    return ownedTypes(unit:GetAbility():GetAbilities(),GameInfo.UnitAbilities,"UnitAbilityType")
   end)
   local promotions=read("admiral.ship."..id..".promotions",function()
    return ownedTypes(unit:GetExperience():GetPromotions(),GameInfo.UnitPromotions,"UnitPromotionType")
   end)
   assert(type(row.UnitType)=="string")
   ships[#ships+1]={unit_id=id,unit_type=row.UnitType,x=unit:GetX(),y=unit:GetY(),abilities=names,promotions=promotions,
     max_moves=measure("max_moves",function()return unit:GetMaxMoves()end),
     moves_remaining=measure("moves_remaining",function()return unit:GetMovesRemaining()end),
     xp=measure("xp",function()return unit:GetExperience():GetExperiencePoints()end)}
   if names==NULL then complete=false end
   for _,ability in ipairs(names) do
    local list=holders[ability] or A()
    list[#list+1]=id
    holders[ability]=list
   end
  end
 end
 table.sort(ships,function(a,b)return a.unit_id<b.unit_id end)
 data.admiral_ships=ships
 for _,list in pairs(holders) do table.sort(list) end
 return complete and holders or NULL
end
local function admiralHistory()
 local people,links,abilities={},{},{}
 for _,item in ipairs(rows) do
  if item.claimant_id==me then
   local person=GameInfo.GreatPersonIndividuals[item.individual_id]
   if person and person.GreatPersonClassType=="GREAT_PERSON_CLASS_ADMIRAL" then
    local key=person.GreatPersonIndividualType
    assert(type(key)=="string" and not people[key] and (person.Index==nil or person.Index==item.individual_id))
    people[key]=item
   end
  end
 end
 local candidates,live={},{}
 if offset==0 and (target_player<0 or target_player==me) then
  for person in GameInfo.GreatPersonIndividuals() do
   if person.GreatPersonClassType=="GREAT_PERSON_CLASS_ADMIRAL" then
    local key=person.GreatPersonIndividualType
    if not people[key] then candidates[key]=true end
   end
  end
  if next(candidates) then
   read("admiral.live",function()
    for _,u in p:GetUnits():Members() do
     if u:GetOwner()==me and GameInfo.Units[u:GetType()].UnitType=="UNIT_GREAT_ADMIRAL" then
      live[GameInfo.GreatPersonIndividuals[u:GetGreatPerson():GetIndividual()].GreatPersonIndividualType]=true
     end
    end
    return true
   end)
  end
 end
 if not next(people) and not next(candidates) then return end
 local definitions,grants,types={},{},{}
 for def in GameInfo.Modifiers() do
  local kind=def.ModifierType
  types[def.ModifierId]=kind
  if kind=="MODIFIER_PLAYER_UNITS_GRANT_ABILITY" or kind=="MODIFIER_PLAYER_UNIT_GRANT_ABILITY" then
   grants[def.ModifierId]=kind
  end
  if (def.Permanent==true or def.Permanent==1)
     and (grants[def.ModifierId]
       or kind=="MODIFIER_PLAYER_UNITS_ADJUST_VALID_TERRAIN"
       or kind=="MODIFIER_PLAYER_ADJUST_WAR_WEARINESS"
       or kind=="MODIFIER_PLAYER_ADJUST_TRADE_ROUTE_CAPACITY"
       or kind=="MODIFIER_SINGLE_CITY_ADJUST_TRADE_ROUTE_YIELD_TO_OTHERS"
       or kind=="MODIFIER_SINGLE_CITY_ADJUST_TRADE_ROUTE_YIELD_FROM_OTHERS"
       or kind=="MODIFIER_PLAYER_UNIT_ADJUST_UNIT_EXPERIENCE_MODIFIER"
       or kind=="MODIFIER_PLAYER_CITIES_ADJUST_MILITARY_UNITS_PRODUCTION") then
   definitions[def.ModifierId]=kind
  end
 end
 for link in GameInfo.GreatPersonIndividualActionModifiers() do
  if (people[link.GreatPersonIndividualType] or candidates[link.GreatPersonIndividualType]) and definitions[link.ModifierId] then
   assert(link.ModifierId:match("^[A-Z0-9_]+$") and not links[link.ModifierId])
   assert(type(link.AttachmentTargetType)=="string")
   links[link.ModifierId]=link
  end
 end
 local births=read("admiral.auras",function()
  local found={}
  for link in GameInfo.GreatPersonIndividualBirthModifiers() do
   if (people[link.GreatPersonIndividualType] or live[link.GreatPersonIndividualType]) and grants[link.ModifierId] then
    assert(link.ModifierId:match("^[A-Z0-9_]+$"))
    found[link.ModifierId]=true
   end
  end
  return found
 end)
 if births==NULL then data.admiral_auras=NULL end
 if not next(links) and not next(births) then return end
 for arg in GameInfo.ModifierArguments() do
  if (links[arg.ModifierId] or births[arg.ModifierId]) and arg.Name=="AbilityType" then
   assert(not abilities[arg.ModifierId] and type(arg.Value)=="string" and arg.Value:match("^ABILITY_[A-Z0-9_]+$"))
   abilities[arg.ModifierId]=arg.Value
  end
 end
 local children={}
 for _,ability in pairs(abilities) do children[ability]=A() end
 if next(children) then
  children=read("admiral.ability_modifiers",function()
   for child in GameInfo.UnitAbilityModifiers() do
    local list=children[child.UnitAbilityType]
    if list then
     assert(child.ModifierId:match("^[A-Z0-9_]+$"))
     list[#list+1]={modifier_id=child.ModifierId,modifier_type=types[child.ModifierId] or missing("admiral.modifier_type")}
    end
   end
   return children
  end)
 end
 local holders
 local function grant(effect,id)
  local ability=abilities[id]
  effect.ability=ability or missing("admiral.ability")
  effect.ability_modifiers=children[ability] or NULL
  if holders==nil then holders=read("admiral.naval_units",navalAbilities) end
  if ability and holders~=NULL then effect.naval_unit_ids=holders[ability] or A()
  else effect.naval_unit_ids=NULL end
 end
 for id in pairs(births) do
  local aura={modifier_id=id,modifier_type=grants[id]}
  grant(aura,id)
  data.admiral_auras=data.admiral_auras or A()
  data.admiral_auras[#data.admiral_auras+1]=aura
 end
 for id,link in pairs(links) do
  local item=people[link.GreatPersonIndividualType]
  local kind=definitions[id]
  local effect={individual_type=link.GreatPersonIndividualType,modifier_id=id,
                modifier_type=kind,attachment=link.AttachmentTargetType}
  if grants[id] then grant(effect,id) end
  if item then
   item.admiral_effects=item.admiral_effects or A()
   item.admiral_effects[#item.admiral_effects+1]=effect
  else
   data.admiral_candidates=data.admiral_candidates or A()
   data.admiral_candidates[#data.admiral_candidates+1]=effect
  end
 end
end
'''


def _engine_query(keys):
    wanted = ",".join(f"[{json.dumps(key)}]=A()" for key in sorted(keys))
    return emit('local ok=pcall(function() local wanted={' + wanted + r'''}
local scope=wScope()
local function objectType(obj)
 local kind=GameEffects.GetObjectType(obj)
 assert(type(kind)=="string" and kind~="")
 return kind
end
local roster
local function unitObject(obj)
 local id,owner,sub,value,kind,x,y=GameEffects.GetObjectString(obj):match(
  "^Unit: (%d+), Owner: (%d+), SubType: (%d+), SubValue: (%-?%d+), Type: (%d+) Position: (%d+)x(%d+)$")
 id=assert(tonumber(id))
 assert(tonumber(owner)==scope.owner)
 if not roster then
  local units={}
  for _,unit in Players[scope.owner]:GetUnits():Members() do
   local uid=wInt(unit:GetID(),0)
   assert(unit:GetOwner()==scope.owner and not units[uid])
   units[uid]=unit
  end
  roster=units
 end
 local unit=assert(roster[id])
 assert(unit:GetType()==tonumber(kind) and unit:GetX()==tonumber(x) and unit:GetY()==tonumber(y))
 local row={unit_id=id,unit_type=GameInfo.Units[unit:GetType()].UnitType,x=tonumber(x),y=tonumber(y)}
 if sub=="1" then
  for _,entry in ipairs(unit:GetAbility():GetAbilities()) do
   local ability=GameInfo.UnitAbilities[entry.Ability]
   if ability.Hash==tonumber(value) then
    assert(not row.ability)
    row.ability=ability.UnitAbilityType
    row.ability_count=wInt(entry.Count,1)
   end
  end
  assert(row.ability)
 else
  assert(sub=="0" and value=="0")
  if row.unit_type=="UNIT_GREAT_ADMIRAL" then row.individual_id=wInt(unit:GetGreatPerson():GetIndividual(),0) end
 end
 return row
end
local function binding(obj,kind)
 if kind~="LOC_MODIFIER_OBJECT_UNIT" then return nil end
 local ok,row=pcall(unitObject,obj)
 return ok and row or NULL
end
local function subjects(inst,count)
 local objects=GameEffects.GetModifierSubjects(inst)
 if objects==nil and count==0 then return A() end
 assert(_denseLen(objects)==count)
 local list,seen=A(),{}
 for _,obj in ipairs(objects) do
  assert(not seen[wInt(obj,0)])
  seen[obj]=true
  local owner=GameEffects.GetObjectsPlayerId(obj)
  assert(scopePlayer(owner))
  if owner==scope.owner then
   local kind=objectType(obj)
   list[#list+1]={object_id=obj,type=kind,unit=binding(obj,kind)}
  end
 end
 return list
end
local seen={}
local mods=GameEffects.GetModifiers()
for i=1,assert(_denseLen(mods)) do
 local inst=wInt(mods[i],0)
 assert(not seen[inst])
 seen[inst]=true
 local id=GameEffects.GetModifierDefinition(inst).Id
 assert(type(id)=="string")
 local matches=wanted[id]
 if matches then
  local owner=GameEffects.GetModifierOwner(inst)
  local player=GameEffects.GetObjectsPlayerId(owner)
  assert(scopePlayer(player))
  if player==scope.owner then
   local count=wInt(GameEffects.GetModifierSubjectCount(inst),0)
   local typed,kind=pcall(objectType,owner)
   local known,list=pcall(subjects,inst,count)
   matches[#matches+1]={id=inst,active=wBool(GameEffects.GetModifierActive(inst)),subject_count=count,
                        owner_type=typed and kind or NULL,owner_unit=binding(owner,kind),
                        owner_object_id=kind=="LOC_MODIFIER_OBJECT_UNIT" and owner or nil,
                        local_subjects=known and list or NULL}
  end
 end
end
assert(sameScope(scope))
print("ADMIRAL_INSTANCES|"..encode({scope=scope,modifiers=wanted}))
end)
if not ok then print("ERR:ADMIRAL_SCAN_UNAVAILABLE") end
''', W_CORE, LUA_JSON, LUA_DENSE_LEN)


def _instances(lines, identity, keys):
    packet = decode_frame(lines, "ADMIRAL_INSTANCES")
    scope = dict(owner=identity['player_id'], civ=identity['civilization'], seed=identity['seed'], turn=identity['turn'])
    if not isinstance(packet, dict) or packet.get('scope') != scope:
        raise ValueError("Admiral observation changed world or turn")
    result = packet.get("modifiers")
    if type(result) is not dict or result.keys() != keys:
        raise ValueError("Incomplete Admiral modifier scan")
    seen = set()
    for rows in result.values():
        if type(rows) is not list:
            raise ValueError("Unknown Admiral instances")
        for row in rows:
            if (type(row) is not dict or type(row.get("active")) is not bool
                    or any(type(row.get(k)) is not int or row[k] < 0 for k in ("id", "subject_count"))
                    or row["id"] in seen):
                raise ValueError("Invalid Admiral instance")
            if "owner_type" not in row or "local_subjects" not in row:
                raise ValueError("Missing Admiral object observations")
            objects = row["local_subjects"]
            if objects is not None and (type(objects) is not list or len(objects) > row["subject_count"]
                    or any(type(obj) is not dict or type(obj.get("object_id")) is not int
                           or obj["object_id"] < 0 or not isinstance(obj.get("type"), str) for obj in objects)
                    or len({obj["object_id"] for obj in objects}) != len(objects)):
                raise ValueError("Invalid Admiral subjects")
            seen.add(row["id"])
    return result


def _remember(game, identity, key, row, complete):
    key = (identity["civilization"], identity["seed"], identity["player_id"], *key)
    samples = game._admiral_samples.setdefault(key, {})
    turn = identity["turn"]
    previous = max((t for t in samples if t < turn), default=None)
    if complete:
        sample = {k: row[k] for k in ("instances", "naval_unit_ids", "ability_modifiers") if k in row} or row
        samples[turn] = dict(deepcopy(sample), turn=turn)
        if len(samples) > 2:
            del samples[min(samples)]
    if previous is not None:
        row["previous"] = deepcopy(samples[previous])


def _incomplete(instance):
    return (instance["owner_type"] is None or instance.get("owner_unit", {}) is None
            or instance["local_subjects"] is None
            or any(subject.get("unit", {}) is None for subject in instance["local_subjects"]))


def _active_ships(child, ability, ships):
    if child["instances"] is None or ships is None:
        return None
    active = set()
    for instance in child["instances"]:
        if not instance["active"]:
            continue
        if _incomplete(instance):
            return None
        unit = instance.get("owner_unit")
        if not unit or unit.get("ability") != ability:
            continue
        ship = ships.get(unit["unit_id"])
        if not ship:
            return None
        if (not ship["abilities"] or ability not in ship["abilities"]
                or any(ship[k] != unit[k] for k in ("unit_type", "x", "y"))):
            return None
        if any(subject["object_id"] == instance["owner_object_id"] and subject.get("unit") == unit
               for subject in instance["local_subjects"]):
            active.add(unit["unit_id"])
    return sorted(active)


async def read_unit_modifiers(game, identity, keys):
    return await game._guarded_report(lambda: _engine_query(keys), lambda lines: _instances(lines, identity, keys),
                                      state="GameCore_Tuner")


async def observe(game, report):
    identity, data = report["identity"], report["data"]
    entries = []
    for person in data["people"] or []:
        if person["claimant_id"] == identity["player_id"] and "admiral_effects" in person:
            effects = person["admiral_effects"]
            effects.sort(key=lambda effect: effect["modifier_id"])
            entries.extend(((person["individual_id"], person["turn"], effect["individual_type"], effect["attachment"]), effect)
                           for effect in effects)
    auras = data.get("admiral_auras") or []
    auras.sort(key=lambda aura: aura["modifier_id"])
    entries.extend((("aura",), aura) for aura in auras)
    candidates = data.pop("admiral_candidates", [])
    entries.extend((("instance", effect["individual_type"]), effect) for effect in candidates)
    if not entries:
        return
    ships = {ship["unit_id"]: ship for ship in data["admiral_ships"]} if "admiral_ships" in data else None
    keys = {effect["modifier_id"] for _, effect in entries}
    for _, effect in entries:
        keys.update(child["modifier_id"] for child in effect.get("ability_modifiers") or [])
    response = await read_unit_modifiers(game, identity, keys)
    if response.get("status") in ("unknown", "error"):
        report["status"] = "partial"
        report["unknown_fields"].append("admiral.instances")
        response = {}
    elif any(_incomplete(m) for rows in response.values() for m in rows):
        report["status"] = "partial"
        report["unknown_fields"].append("admiral.objects")
    matches = []
    for source, effect in entries:
        children = effect.get("ability_modifiers", [])
        complete = effect.get("naval_unit_ids", []) is not None and children is not None
        for item in [effect, *(children or [])]:
            instances = response.get(item["modifier_id"])
            item["instances"] = instances
            if item["modifier_type"] is None or instances is None or any(_incomplete(m) for m in instances):
                complete = False
        for child in children or []:
            child["active_naval_unit_ids"] = _active_ships(child, effect["ability"], ships)
        if source[0] == "instance":
            if not effect["instances"] and not any(child["active_naval_unit_ids"] for child in children or []):
                continue
            matches.append(effect)
        if any(child["active_naval_unit_ids"] is None for child in children or []):
            complete = False
            if "admiral.bindings" not in report["unknown_fields"]:
                report["unknown_fields"].append("admiral.bindings")
                report["status"] = "partial"
        key = (*source, effect["modifier_id"], effect["modifier_type"], effect.get("ability"))
        _remember(game, identity, key, effect, complete)
    if matches:
        data["admiral_modifier_matches"] = sorted(matches, key=lambda effect: effect["modifier_id"])
    if not matches and len(entries) == len(candidates):
        data.pop("admiral_ships", None)
        return
    for ship in data.get("admiral_ships", []):
        _remember(game, identity, ("ship", ship["unit_id"], ship["unit_type"]), ship, None not in ship.values())
    data["admiral_scope"] = (
        "Modifier matches identify local effects only, not claimants or retirements. Auras may be shared. "
        "Active naval IDs require a matching ability owner and subject, not the parent grant alone. "
        "Subject handles are not unit IDs. Ship abilities, movement, XP and promotions are separate current readings. "
        "Samples do not prove uninterrupted effects or attributable outcomes."
    )
