from __future__ import annotations

import re

from civ_mcp.lua._json_wire import LUA_JSON, loads
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import W_CORE, finite_num, j, one_row
from civ_mcp.lua.admiral_effects import read_unit_modifiers
from civ_mcp.lua.air_damage import LUA_AIR_COVER


# UnitPanel.GetCombatModifierList reads these optional labels per combatant.
# They explain the native total; never parse or add localized values to it.
_MODIFIER_GROUPS = (
    "interceptor", "anti_air", "health", "terrain", "opponent",
    "modifier", "assist", "promotion", "defenses", "resources",
)
_MODIFIER_LUA = LUA_JSON + r"""
local function previewGroup(side,name)
 local key=CombatResultParameters["PREVIEW_TEXT_"..string.upper(name)]
 local items=key and side[key]
 if not _denseLen(items) then return nil end
 local labels=A()
 for i,item in ipairs(items) do
  local text=Locale.Lookup(item)
  if type(text)~="string" or not text:find("%S") then return nil end
  labels[i]=text
 end
 return labels
end
local function previewLabels(side)
 local groups={}
 for _,name in ipairs(__GROUPS__) do
  -- Missing or partial groups are unknown. An explicit empty list is evidence.
  local ok,texts=pcall(previewGroup,side,name)
  if ok then groups[name]=texts end
 end
 return groups
end
""".replace("__GROUPS__", "{" + ",".join(map(j, _MODIFIER_GROUPS)) + "}")


_AIR_PREVIEW = LUA_AIR_COVER + """
local coverBefore
local function previewDefense(me,t,defender,result)
 local p=CombatResultParameters
 local aa,ic=result[p.ANTI_AIR],result[p.INTERCEPTOR]
 local c=type(aa)=="table" and aa[p.ID]
 local fighter=type(ic)=="table" and ic[p.ID]
 local selected,labels
 if type(c)=="table" and c.type==ComponentType.UNIT and c.player==t[1] and coverBefore[c.id]
  and not (type(fighter)=="table" and c.player==fighter.player and c.id==fighter.id and c.type==fighter.type) then
  selected,labels=c.id,previewLabels(aa)
 end
 local current=airCover(me,t[1],t[3],t[4],defender,coverBefore)
 local role,rows=current[selected],A()
 for id,u in pairs(current) do
  if u and id~=selected then rows[#rows+1]=u end
 end
 if not role and #rows==0 then return end
 table.sort(rows,function(a,b) return a.id<b.id end)
 if role then
  local strength,modifier,damage=aa[p.COMBAT_STRENGTH],aa[p.STRENGTH_MODIFIER],aa[p.DAMAGE_FROM]
  if scopeIndex(strength) then role.combat_strength=strength end
  if scopeInteger(modifier) then role.strength_modifier=modifier end
  if scopeIndex(damage) and damage<=result[p.ATTACKER][p.DAMAGE_TO] then role.damage_from=damage end
  if next(labels) then role.modifier_text=labels end
 end
 return {estimated_anti_air=role or nil,visible_candidates=#rows>0 and rows or nil}
end
"""


# Keep siege observations in the same actor/target binding as the native simulation.
LUA_SIEGE_FACTS = LUA_DENSE_LEN + r'''
local siegeBefore
local function akkadSuzerain(owner)
 local minors=PlayerManager.GetAliveMinors()
 assert(_denseLen(minors))
 for _,minor in ipairs(minors) do
  local suzerain=minor:GetInfluence():GetSuzerain()
  assert(suzerain==-1 or scopePlayer(suzerain))
  if suzerain==owner then
   local id=minor:GetID()
   assert(scopePlayer(id) and id~=owner and Players[owner]:GetDiplomacy():HasMet(id)==true)
   local leader=PlayerConfigurations[id]:GetLeaderTypeName()
   assert(type(leader)=="string" and leader:match("^LEADER_"))
   if leader=="LEADER_MINOR_CIV_AKKAD" then
    local ok,disabled=pcall(function() return minor:GetInfluence():IsSuzerainUniqueBonusDisabled() end)
    if ok and type(disabled)=="boolean" then return disabled and "disabled" or "enabled" end
    return "true"
   end
  end
 end
 return "false"
end
local function siegeFacts(owner,actorID,actorType,city)
 local x,y=city:GetX(),city:GetY()
 assert(attackTargetVisibility(owner,x,y)==true,"city visibility changed")
 local hp,cap,building,ancient="-","-","-","-"
 pcall(function()
  local center=_cityCenter(city);local kind=DefenseTypes.DISTRICT_OUTER
  assert(kind~=nil)
  local maximum,damage=center:GetMaxDamage(kind),center:GetDamage(kind)
  assert(scopeIndex(maximum) and scopeIndex(damage) and damage<=maximum)
  hp,cap=maximum-damage,maximum
  local b=city:GetBuildings()
  for _,name in ipairs({"BUILDING_STAR_FORT","BUILDING_CASTLE","BUILDING_WALLS"}) do
   local row=GameInfo.Buildings[name];assert(scopeIndex(row.Index))
   local has=b:HasBuilding(row.Index);assert(type(has)=="boolean")
   if has then
    building=name
    if name=="BUILDING_WALLS" and scopeIndex(row.OuterDefenseHitPoints) then ancient=row.OuterDefenseHitPoints end
    return
   end
  end
  building="none"
 end)
 local class=GameInfo.Units[actorType].PromotionClass
 if type(class)~="string" or not class:match("^PROMOTION_CLASS_[A-Z0-9_]+$") then class="-" end
 local ok,rams,towers=pcall(function()
  local ids,others,seen,actor={},{},{},false
  local units,count=Players[owner]:GetUnits(),0
  for _,u in units:Members() do
   local id,kind=u:GetID(),u:GetType()
   local info=GameInfo.Units[kind]
   assert(info and info.UnitType and u:GetOwner()==owner and scopeIndex(id) and not seen[id])
   seen[id]=true;count=count+1
   if id==actorID then assert(kind==actorType);actor=true end
   if info.UnitType=="UNIT_BATTERING_RAM" or info.UnitType=="UNIT_SIEGE_TOWER" then
    local ux,uy=u:GetX(),u:GetY()
    assert(scopeIndex(ux) and scopeIndex(uy))
    local distance=Map.GetPlotDistance(ux,uy,x,y);assert(scopeIndex(distance))
    if distance==1 then
     if info.UnitType=="UNIT_SIEGE_TOWER" then
      others[#others+1]=id
     else
      local read,known=pcall(function()
       if u:IsDead()~=false or u:IsDelayedDeath()~=false then return end
       for _,index in ipairs(u:GetAbility():GetAbilities()) do
        if GameInfo.UnitAbilities[index].UnitAbilityType=="ABILITY_ENABLE_WALL_ATTACK_PROMOTION_CLASS" then return true end
       end
      end)
      ids[#ids+1]=id..(read and known and "+" or "?")
     end
    end
   end
  end
  assert(actor and count==units:GetCount())
  table.sort(ids);table.sort(others)
  return #ids==0 and "none" or table.concat(ids,","),#others==0 and "none" or table.concat(others,",")
 end)
 local known,akkad=pcall(akkadSuzerain,owner)
 return table.concat({hp,cap,building,ancient,class,ok and rams or "-",ok and towers or "-",known and akkad or "-"},"|"),
  class=="PROMOTION_CLASS_MELEE" or class=="PROMOTION_CLASS_ANTI_CAVALRY"
end
'''


def binding_context(unit_id: int, x: int, y: int, scope: tuple, token: str) -> str:
    civ, seed, turn, owner = scope
    tok = j(token)
    return W_CORE + LUA_SIEGE_FACTS + _MODIFIER_LUA + _AIR_PREVIEW + f'''
local previewScope={{civ={j(civ)},seed={seed},turn={turn},owner={owner}}}
local previewActorFacts,previewTargetFacts,previewTargetKind,previewEnemy,previewCity,previewDistrict,previewMode
local function previewFinite(v) return type(v)=="number" and v==v and math.abs(v)<math.huge end
local function previewComponent(c) assert(type(c)=="table" and scopePlayer(c.player) and scopeIndex(c.id) and scopeIndex(c.type),"component identity unavailable");return {{c.player,c.id,c.type}} end
local function previewUnitFacts(u)
 local c=previewComponent(u:GetComponentID());local f={{u:GetOwner(),u:GetID(),u:GetX(),u:GetY(),u:GetType(),u:GetMaxDamage()-u:GetDamage(),c[1],c[2],c[3]}}
 assert(scopePlayer(f[1]) and scopeIndex(f[2]) and scopeIndex(f[3]) and scopeIndex(f[4]) and scopeIndex(f[5]) and previewFinite(f[6]) and f[6]>0 and f[1]==c[1],"unit identity unavailable");return f
end
local function previewCityFacts(city)
 local ctr=GameInfo.Districts["DISTRICT_CITY_CENTER"];assert(ctr,"city center unavailable");local c,hp
 for _,d in city:GetDistricts():Members() do
  if d:GetType()==ctr.Index then assert(not c,"ambiguous city center");c=previewComponent(d:GetComponentID());hp=d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON)-d:GetDamage(DefenseTypes.DISTRICT_GARRISON) end
 end
 assert(c and previewFinite(hp) and hp>=0,"city defense unavailable");local f={{city:GetOwner(),city:GetID(),city:GetX(),city:GetY(),ctr.Index,hp,c[1],c[2],c[3]}}
 assert(scopePlayer(f[1]) and scopeIndex(f[2]) and scopeIndex(f[3]) and scopeIndex(f[4]) and scopeIndex(f[5]) and f[1]==c[1],"city identity unavailable");return f
end
local function previewDistrictFacts(d)
 local c=previewComponent(d:GetComponentID());local wall,hp=districtPools(d)
 local f={{d:GetOwner(),d:GetID(),d:GetX(),d:GetY(),d:GetType(),hp,c[1],c[2],c[3],wall}}
 assert(scopePlayer(f[1]) and scopeIndex(f[2]) and scopeIndex(f[5]) and f[1]==c[1] and c[3]==ComponentType.DISTRICT and (hp>0 or wall>0),"district unavailable");return f
end
local function previewSame(a,e) for i=1,#e do assert(a[i]==e[i],"actor or target changed during preview") end end
local function previewFindUnitTarget()
 local units=Map.GetUnitsAt({x},{y});assert(units,"hostile target unavailable");local cands={{}}
 for o in units:Units() do
  local vis=PlayersVisibility[{owner}]:IsUnitVisible(o);assert(type(vis)=="boolean","unit visibility unavailable");assert(vis,"hidden unit target is not supported")
  local oo=o:GetOwner();assert(scopePlayer(oo),"unit owner unavailable");if oo~={owner} then cands[#cands+1]=o end
 end
 assert(#cands>0,"hostile target unavailable");if #cands==1 then return cands[1] end;local tgt,sOwner
 for _,o in ipairs(cands) do
  local oo=o:GetOwner();assert(not sOwner or sOwner==oo,"ambiguous unit target");sOwner=oo
  local info=GameInfo.Units[o:GetType()];assert(info and previewFinite(info.Combat) and info.Combat>=0,"unit combat classification unavailable")
  if info.Combat>0 then assert(not tgt,"ambiguous unit target");tgt=o end
 end;assert(tgt,"hostile military target unavailable");return tgt
end
local function previewFindTarget()
 local c=CityManager.GetCityAt({x},{y});if c then return nil,c,nil end
 local d=combatDistrictAt({x},{y});if d then return nil,nil,d end
 return previewFindUnitTarget(),nil,nil
end
local function previewFacts(enemy,city,district)
 if city then return previewCityFacts(city),"city" end
 if district then return previewDistrictFacts(district),"district" end
 return previewUnitFacts(enemy),"unit"
end
local function previewRefusal(code,reason) return "COMBAT_PREVIEW_INELIGIBLE|"..{tok}.."|"..code.."|"..(reason or "") end
local function previewCheckWar() local to=previewTargetFacts[1];assert(to~={owner} and (to==63 or Players[{owner}]:GetDiplomacy():IsAtWarWith(to)==true),"target is not at war") end
local function previewStart(unit)
 assert(sameScope(previewScope),"world or turn changed or unavailable");previewActorFacts=previewUnitFacts(unit)
 assert(previewActorFacts[1]=={owner} and previewActorFacts[2]=={unit_id},"original actor identity changed")
 previewActorFacts[10],previewActorFacts[11]=unit:GetMovesRemaining(),unit:GetAttacksRemaining()
 assert(previewFinite(previewActorFacts[10]) and scopeIndex(previewActorFacts[11]),"actor attack availability unknown")
 previewEnemy,previewCity,previewDistrict=previewFindTarget()
 previewTargetFacts,previewTargetKind=previewFacts(previewEnemy,previewCity,previewDistrict)
 assert(previewTargetFacts[3]=={x} and previewTargetFacts[4]=={y},"target position changed");previewCheckWar()
end
local function previewAvailability(mode) previewMode=mode;if mode~="AIR" and previewActorFacts[10]<=0 then return previewRefusal("NO_MOVES") end;if previewActorFacts[11]==0 then return previewRefusal("NO_ATTACKS_REMAINING") end end
local function previewAir(unit,range,params)
 local op=UnitOperationTypes.AIR_ATTACK
 if not scopeInteger(CombatTypes.AIR) or CombatResultParameters.COMBAT_TYPE==nil or op==nil or not range then
  return "ESTIMATE_UNKNOWN|air preview unavailable"
 end
 local dist=wInt(Map.GetPlotDistance(unit:GetX(),unit:GetY(),{x},{y}),0)
 if dist>range then return previewRefusal("OUT_OF_RANGE") end
 local war=CombatManager.IsAttackChangeWarState(unit:GetComponentID(),{x},{y})
 if war~=nil and type(war)~="table" then return "ESTIMATE_UNKNOWN|war state unavailable" end
 if war and next(war) then return previewRefusal("WAR_STATE_CHANGE") end
 local allowed=UnitManager.CanStartOperation(unit,op,nil,params)
 if type(allowed)~="boolean" then return "ESTIMATE_UNKNOWN|native air eligibility unavailable" end
 if not allowed then return previewRefusal("AIR_TARGET_UNAVAILABLE") end
 coverBefore=airCover({owner},previewTargetFacts[1],{x},{y},previewEnemy and previewTargetFacts[2])
end
local function previewBind(enemy,city,district,defHP)

 if city and not siegeBefore then siegeBefore=siegeFacts({owner},previewActorFacts[2],previewActorFacts[5],city) end
 local facts,kind=previewFacts(enemy,city,district);assert(kind==previewTargetKind,"target kind changed")
 previewSame(facts,previewTargetFacts);assert(defHP==previewTargetFacts[6],"target HP changed before simulation")
end
local function previewFinish(mode,att,def,result)
 local labels
 if att and def then
  local actor,target=previewLabels(att),previewLabels(def)
  local defense
  if mode=="AIR" and coverBefore and next(coverBefore) then
   local ok,value=pcall(previewDefense,{owner},previewTargetFacts,previewEnemy and previewTargetFacts[2],result)
   if ok then defense=value end
  end
  if next(actor) or next(target) or defense then
   labels=encode({{attacker=actor,target=target,air_defense=defense}}):gsub("|","\\\\u007c")
  end
 end
 assert(sameScope(previewScope),"world or turn changed or unavailable");assert(UI.IsGameCoreBusy()==false,"core state changed or unavailable")
 assert(attackTargetVisibility({owner},{x},{y})==true,"target visibility changed or unavailable")
 local actor=UnitManager.GetUnit({owner},{unit_id});assert(actor,"original actor unavailable")
 local af=previewUnitFacts(actor);af[10],af[11]=actor:GetMovesRemaining(),actor:GetAttacksRemaining();previewSame(af,previewActorFacts)
 local enemy,city,district=previewFindTarget();previewBind(enemy,city,district,previewTargetFacts[6])
 previewCheckWar();assert(sameScope(previewScope),"world or turn changed or unavailable")
 local extra=""
 if siegeBefore and def then
  assert(siegeBefore==siegeFacts({owner},af[2],af[5],city),"siege context changed")
  assert(sameScope(previewScope) and UI.IsGameCoreBusy()==false and attackTargetVisibility({owner},{x},{y})==true,"siege scope changed")
  local damage=def[CombatResultParameters.DEFENSE_DAMAGE_TO]
  extra="|"..siegeBefore.."|"..(previewFinite(damage) and damage>=0 and damage or "-")
 end
 local a,t=previewActorFacts,previewTargetFacts
 return table.concat({{"COMBAT_PREVIEW_BINDING",{tok},mode,a[1],a[2],a[3],a[4],a[7],a[8],a[9],previewTargetKind,t[1],t[2],t[3],t[4],t[7],t[8],t[9],a[6],t[6],labels}},"|")..extra
end
'''


def _valid_labels(groups) -> bool:
    return isinstance(groups, dict) and all(
        name in _MODIFIER_GROUPS and isinstance(values, list)
        and all(isinstance(text, str) and text.strip() for text in values)
        for name, values in groups.items()
    )


def _bind_air_defense(binding: dict, defense) -> bool:
    if (binding["mode"] != "AIR" or not isinstance(defense, dict) or not defense
            or defense.keys() - {"visible_candidates", "estimated_anti_air"}):
        return False
    candidates = defense.get("visible_candidates", [])
    if not isinstance(candidates, list) or ("visible_candidates" in defense and not candidates):
        return False
    target = binding["target"]
    seen = {target["id"]} if target["kind"] == "unit" else set()
    fields = {"owner", "id", "x", "y", "type", "anti_air_strength"}
    for unit in candidates + ([defense["estimated_anti_air"]] if "estimated_anti_air" in defense else []):
        if not isinstance(unit, dict) or not fields <= unit.keys():
            return False
        if (any(type(unit[k]) is not int or unit[k] < 0 for k in fields - {"type"})
                or unit["owner"] != target["owner"] or unit["id"] in seen or unit["id"] >= 2**32
                or not unit["anti_air_strength"] or not isinstance(unit["type"], str)
                or not re.fullmatch(r"UNIT_[A-Z0-9_]+", unit["type"])):
            return False
        seen.add(unit["id"])
        extra = unit.keys() - fields
        if not extra:
            continue
        if (unit is not defense.get("estimated_anti_air")
                or extra - {"combat_strength", "strength_modifier", "damage_from", "modifier_text"}
                or not _valid_labels(unit.get("modifier_text", {}))
                or any(type(unit[k]) is not int or (unit[k] < 0 and k != "strength_modifier")
                       for k in extra - {"modifier_text"})):
            return False
    binding["air_defense"] = defense | {
        "limitations": "Other visible, same-owner units with positive anti-air strength on or adjacent to the target "
                       "are candidates only. The estimated role and total modifiers do not establish a support unit's damage share.",
    }
    return True


def parse_binding(lines: list[str], token: str, unit_id: int, x: int, y: int, owner: int) -> dict | None:
    p = one_row(lines, 'COMBAT_PREVIEW_BINDING|', (20, 21, 29, 30))
    if not p or p[1] != token or p[2] not in {'MELEE', 'RANGED', 'BOMBARD', 'AIR'} or p[10] not in {'unit', 'city', 'district'}:
        return None
    idx = (3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17)
    if any(not re.fullmatch(r'\d+', p[i]) for i in idx):
        return None
    n = {i: int(p[i]) for i in idx}
    if n[3] != owner or n[4] != unit_id or n[7] != owner or n[11] == owner or n[11] > 63 or n[15] != n[11] or (n[13], n[14]) != (x, y):
        return None
    ent = lambda s, c: {'owner': n[s], 'id': n[s + 1], 'x': n[s + 2], 'y': n[s + 3], 'component': {'player': n[c], 'id': n[c + 1], 'type': n[c + 2]}}
    ahp, thp = finite_num(p[18]), finite_num(p[19])
    if ahp is None or thp is None or ahp <= 0 or thp < 0 or (thp == 0 and p[10] == "unit"):
        return None
    binding = {'mode': p[2], 'attacker': ent(3, 7) | {'hp': ahp}, 'target': ent(11, 15) | {'kind': p[10], 'hp': thp}}
    if len(p) in (21, 30):
        if any(line.startswith("COMBAT_PREVIEW_INELIGIBLE|") for line in lines):
            return None
        try:
            labels = loads(p[20])
        except ValueError:
            return None
        if not isinstance(labels, dict):
            return None
        if "air_defense" in labels and not _bind_air_defense(binding, labels.pop("air_defense")):
            return None
        if set(labels) != {"attacker", "target"}:
            return None
        for side, groups in labels.items():
            if not _valid_labels(groups):
                return None
            if groups:
                binding[side]["modifier_text"] = groups
    if len(p) in (29, 30) and (p[10] != "city" or not bind_siege(binding, *p[-9:])):
        return None
    return binding


async def observe_ram_modifiers(game, report: dict) -> None:
    unit = report["data"]
    ability = "ABILITY_ENABLE_WALL_ATTACK_PROMOTION_CLASS"
    keys = {"ENABLE_WALL_ATTACK_ANTI_CAVALRY", "ENABLE_WALL_ATTACK_MELEE"}
    instances = {}
    if ability in (unit["abilities"] or []):
        identity = dict(player_id=unit["owner"], civilization=unit["civ"], seed=unit["seed"], turn=unit["turn"])
        instances = await read_unit_modifiers(game, identity, keys)
    matches = []
    for key in sorted(keys):
        for row in instances.get(key, []):
            owner = row.get("owner_unit")
            if not isinstance(owner, dict) or owner.get("ability") != ability:
                continue
            if any(owner.get(k) != unit[k] for k in ("unit_id", "unit_type", "x", "y")):
                continue
            subjects, obj = row["local_subjects"], row.get("owner_object_id")
            bound = None
            if type(obj) is int and subjects is not None and len(subjects) == row["subject_count"]:
                target = next((s for s in subjects if s["object_id"] == obj), None)
                if target is None:
                    bound = False
                elif target.get("unit") == owner:
                    bound = True
            matches.append(dict(modifier_id=key, instance_id=row["id"], active=row["active"], owner_is_subject=bound))
    unit["wall_attack_modifiers"] = matches or None
    if {m["modifier_id"] for m in matches} != keys or any(m["owner_is_subject"] is None for m in matches):
        report["unknown_fields"].append("wall_attack_modifiers")
        report["status"] = "partial"


def bind_siege(binding: dict, hp: str, cap: str, building: str, ancient: str,
                promotion: str, rams: str, towers: str, akkad: str, damage: str) -> bool:
    """A '+' pins an observed XP2 ability to a ram ID. '?' only establishes adjacency."""
    if (any(v != "-" and not v.isdecimal() for v in (hp, cap, ancient))
            or (hp == "-") != (cap == "-") or (hp != "-" and int(hp) > int(cap))
            or building not in {"-", "none", "BUILDING_WALLS", "BUILDING_CASTLE", "BUILDING_STAR_FORT"}
            or promotion != "-" and not re.fullmatch(r"PROMOTION_CLASS_[A-Z0-9_]+", promotion)
            or akkad not in {"-", "true", "false", "enabled", "disabled"} or (rams == "-") != (towers == "-")
            or towers not in {"-", "none"} and not re.fullmatch(r"[0-9]+(?:,[0-9]+)*", towers)
            or rams not in {"-", "none"} and not re.fullmatch(r"[0-9]+[+?](?:,[0-9]+[+?])*", rams)):
        return False
    wall_damage = None if damage == "-" else finite_num(damage, minimum=0)
    if damage != "-" and wall_damage is None:
        return False
    rows = [] if rams in {"-", "none"} else rams.split(",")
    ids = None if rams == "-" else sorted(int(row[:-1]) for row in rows)
    xp2_ids = sorted(int(row[:-1]) for row in rows if row.endswith("+"))
    tower_ids = None if towers == "-" else [] if towers == "none" else sorted(map(int, towers.split(",")))
    nearby = (ids or []) + (tower_ids or [])
    if len(nearby) != len(set(nearby)) or binding["attacker"]["id"] in nearby:
        return False
    eligibility = "unknown"
    if ids == [] or hp == "0":
        eligibility = "ineligible"
    elif xp2_ids:
        if (binding["mode"] != "MELEE" or building in {"BUILDING_CASTLE", "BUILDING_STAR_FORT"}
                or promotion not in {"-", "PROMOTION_CLASS_MELEE", "PROMOTION_CLASS_ANTI_CAVALRY"}):
            eligibility = "ineligible"
        # The wall building may remain after Urban Defenses. A different capacity
        # prevents a positive hint but does not identify the cause of the difference.
        elif promotion != "-" and building == "BUILDING_WALLS" and cap != "-" and cap == ancient:
            eligibility = "candidate"
    context = eligibility
    if eligibility == "candidate":
        if len(xp2_ids) > 1:
            context = "multiple_candidates"
        elif tower_ids or akkad == "enabled":
            context = "competing_support"
        elif ids != xp2_ids or akkad not in {"false", "disabled"}:
            context = "unknown"
        else:
            context = "single_candidate"
    binding["target"].update(wall_hp=None if hp == "-" else int(hp),
                             wall_max_hp=None if cap == "-" else int(cap),
                             wall_building=None if building == "-" else building)
    binding["damage_to_walls"] = wall_damage
    binding["battering_ram"] = {
        "adjacent_unit_ids": ids, "units_with_wall_attack_ability": xp2_ids,
        "candidate_unit_ids": None if eligibility == "unknown" else xp2_ids if eligibility == "candidate" else [],
        "candidate_context": context, "adjacent_siege_tower_ids": tower_ids,
        "akkad_suzerain": None if akkad == "-" else akkad != "false",
        "akkad_unique_bonus_disabled": {"disabled": True, "enabled": False}.get(akkad),
        "attacker_promotion_class": None if promotion == "-" else promotion,
        "eligibility": eligibility,
        "limitations": "Local Expansion 2 candidates only. Single candidate excludes other adjacent local rams, towers and an enabled Akkad bonus. Urban Defenses negate support. "
                       "DEFENSE_DAMAGE_TO estimates wall damage without attributing a bonus.",
    }
    return True


def parse_refusal(line: str, token: str) -> str | None:
    f = line.split('|')
    if (len(f) != 4 or f[0] != 'COMBAT_PREVIEW_INELIGIBLE' or f[1] != token
            or f[2] not in {'NO_MOVES', 'NO_ATTACKS_REMAINING', 'RANGED_TARGET_UNAVAILABLE', 'AIR_TARGET_UNAVAILABLE', 'OUT_OF_RANGE', 'WAR_STATE_CHANGE', 'ZOC', 'ATTACK_BLOCKED', 'ATTACK_DEFERRED'}):
        return None
    return f[2] + (': ' + f[3] if f[3] else '')
