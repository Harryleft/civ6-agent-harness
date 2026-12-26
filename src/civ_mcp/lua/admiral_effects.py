import json
from copy import deepcopy

from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import W_CORE, emit


LUA_HISTORY = LUA_DENSE_LEN + r'''
local function navalAbilities()
 local holders,seen={},{}
 for _,unit in p:GetUnits():Members() do
  local id=unit:GetID()
  assert(integer(id) and id>=0 and unit:GetOwner()==me and not seen[id])
  seen[id]=true
  local row=GameInfo.Units[unit:GetType()]
  assert(type(row.Domain)=="string" and (row.Domain~="DOMAIN_SEA" or type(row.FormationClass)=="string"))
  if row.Domain=="DOMAIN_SEA" and row.FormationClass=="FORMATION_CLASS_NAVAL_COMBAT" then
   local ids,seenAbilities=unit:GetAbility():GetAbilities(),{}
   for i=1,assert(_denseLen(ids)) do
    local def=GameInfo.UnitAbilities[ids[i]]
    assert(integer(ids[i]) and ((not def.Index and not def.Hash) or def.Index==ids[i] or def.Hash==ids[i]))
    local ability=def.UnitAbilityType
    assert(type(ability)=="string" and ability~="" and not seenAbilities[ability])
    seenAbilities[ability]=true
    local list=holders[ability] or A()
    list[#list+1]=id
    holders[ability]=list
   end
  end
 end
 for _,list in pairs(holders) do table.sort(list) end
 return holders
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
 if not next(people) then return end
 local definitions={}
 for def in GameInfo.Modifiers() do
  local kind=def.ModifierType
  if (def.Permanent==true or def.Permanent==1)
     and (kind=="MODIFIER_PLAYER_UNITS_GRANT_ABILITY" or kind=="MODIFIER_PLAYER_UNIT_GRANT_ABILITY"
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
  if people[link.GreatPersonIndividualType] and definitions[link.ModifierId] then
   assert(link.ModifierId:match("^[A-Z0-9_]+$") and not links[link.ModifierId])
   assert(type(link.AttachmentTargetType)=="string")
   links[link.ModifierId]=link
  end
 end
 if not next(links) then return end
 for arg in GameInfo.ModifierArguments() do
  if links[arg.ModifierId] and arg.Name=="AbilityType" then
   assert(not abilities[arg.ModifierId] and type(arg.Value)=="string" and arg.Value:match("^ABILITY_[A-Z0-9_]+$"))
   abilities[arg.ModifierId]=arg.Value
  end
 end
 local holders
 for id,link in pairs(links) do
  local item=people[link.GreatPersonIndividualType]
  local kind=definitions[id]
  local effect={individual_type=link.GreatPersonIndividualType,modifier_id=id,
                modifier_type=kind,attachment=link.AttachmentTargetType}
  if kind=="MODIFIER_PLAYER_UNITS_GRANT_ABILITY" or kind=="MODIFIER_PLAYER_UNIT_GRANT_ABILITY" then
   local ability=abilities[id]
   effect.ability=ability or missing("admiral.ability")
   if holders==nil then holders=read("admiral.naval_units",navalAbilities) end
   if ability and holders~=NULL then effect.naval_unit_ids=holders[ability] or A()
   else effect.naval_unit_ids=NULL end
  end
  local effects=item.admiral_effects or A()
  effects[#effects+1]=effect
  item.admiral_effects=effects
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
  if owner==scope.owner then list[#list+1]={object_id=obj,type=objectType(obj)} end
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
                        owner_type=typed and kind or NULL,local_subjects=known and list or NULL}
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


async def observe(game, report):
    identity = report["identity"]
    entries = [(person, effect) for person in report['data']['people'] or []
               if person['claimant_id'] == identity['player_id'] for effect in person.get('admiral_effects', [])]
    if not entries:
        return
    for person in report['data']['people']:
        if 'admiral_effects' in person:
            person['admiral_effects'].sort(key=lambda effect: effect['modifier_id'])
    keys = {effect['modifier_id'] for _, effect in entries}
    response = await game._guarded_report(lambda: _engine_query(keys), lambda lines: _instances(lines, identity, keys),
                                          state="GameCore_Tuner")
    if response.get("status") in ("unknown", "error"):
        report['status'] = 'partial'
        report['unknown_fields'].append("admiral.instances")
        response = {}
    elif any(m["owner_type"] is None or m["local_subjects"] is None for rows in response.values() for m in rows):
        report["status"] = "partial"
        report["unknown_fields"].append("admiral.objects")
    report["data"]["admiral_scope"] = (
        "Current local modifier instances and naval ability holders are independent observations. "
        "Local subject object IDs are engine handles, distinct from full unit IDs. "
        "Recruitment does not establish retirement. Samples do not prove uninterrupted effects or combat outcomes."
    )
    for person, effect in entries:
        instances = response.get(effect['modifier_id'])
        effect['instances'] = instances
        key = (identity['civilization'], identity['seed'], identity['player_id'], person['individual_id'], person['turn'],
               effect['individual_type'], effect['modifier_id'], effect['modifier_type'], effect.get('ability'), effect['attachment'])
        samples = game._admiral_samples.setdefault(key, {})
        turn = identity['turn']
        if samples and max(samples) > turn:
            samples.clear()
        previous = max((t for t in samples if t < turn), default=None)
        if previous is not None:
            effect['previous'] = deepcopy(samples[previous])
        if (instances is not None and effect.get('naval_unit_ids', []) is not None
                and all(m["owner_type"] is not None and m["local_subjects"] is not None for m in instances)):
            sample = dict(turn=turn, instances=deepcopy(instances))
            if 'naval_unit_ids' in effect:
                sample['naval_unit_ids'] = effect['naval_unit_ids'].copy()
            samples[turn] = sample
            if len(samples) > 2:
                del samples[min(samples)]
