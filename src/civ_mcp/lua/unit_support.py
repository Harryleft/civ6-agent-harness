"""Local support observations. Candidate lists describe position and tags, never applied bonuses."""

import re


CHANNELS = {
    "UNIT_MEDIC": ("healing",),
    "UNIT_SUPPLY_CONVOY": ("healing", "movement"),
    "UNIT_OBSERVATION_BALLOON": ("range",),
    "UNIT_DRONE": ("range", "bombard"),
}

_LUA_CHANNELS = ",".join(kind + '={"' + '","'.join(keys) + '"}' for kind, keys in CHANNELS.items())

LUA_SUPPORT = "local supportChannels={" + _LUA_CHANNELS + "}\n" + r"""
local roster,sources={},{}
local function recordSupport(present,extra,uid,kind,entry,x,y,damage,maximum,mode,reach)
 local member={uid=uid,kind=kind,x=x,y=y,domain=entry and entry.Domain,
               wounded=damage>0 and damage<maximum,reach=reach,classified=mode~=nil}
 roster[#roster+1]=member
 if not supportChannels[kind] then return end
 local abilities=observed(function()
  if not present then return nil end
  local names=A()
  for name in pairs(present) do names[#names+1]=name end
  table.sort(names)
  return names
 end)
 local sight=entry.BaseSightRange
 extra.support={abilities=abilities or NULL,base_sight=integer(sight) and sight>=0 and sight or NULL,candidates={}}
 member.report=extra.support
 sources[#sources+1]=member
end

-- Receiver tags differ for observation range and drone bombard strength.
local function supportTags()
 local tags={CLASS_OBSERVATION={},CLASS_DRONE={},CLASS_FORWARD_OBSERVER={},CLASS_TARGETTING_ASSIST={}}
 for t in GameInfo.TypeTags() do
  if tags[t.Tag] then tags[t.Tag][t.Type]=true end
 end
 return tags
end

local function matchSupport(owner)
 if #sources==0 then return end
 local tags
 for _,s in ipairs(sources) do
  if s.kind=="UNIT_OBSERVATION_BALLOON" or s.kind=="UNIT_DRONE" then
   tags=observed(supportTags)
   break
  end
 end
 local function current(m)
  local u=UnitManager.GetUnit(owner,m.uid%65536)
  if u and u:GetOwner()==owner and u:GetID()==m.uid and GameInfo.Units[u:GetType()].UnitType==m.kind
   and u:GetX()==m.x and u:GetY()==m.y then return u end
 end
 local function candidates(s,key)
  local tag
  if key=="range" then
   if not tags or not tags.CLASS_OBSERVATION[s.kind] then return nil end
   tag=tags.CLASS_FORWARD_OBSERVER
  elseif key=="bombard" then
   if not tags or not tags.CLASS_DRONE[s.kind] then return nil end
   tag=tags.CLASS_TARGETTING_ASSIST
  end
  if tag and not next(tag) then return nil end
  local result=A()
  for _,t in ipairs(roster) do
   if t~=s then
    if tag and t.kind=="UNKNOWN" then return nil end
    if key=="movement" and type(t.domain)~="string" then return nil end
    if (key=="healing" and t.wounded) or (key=="movement" and t.domain=="DOMAIN_LAND") or (tag and tag[t.kind]) then
     local d=Map.GetPlotDistance(s.x,s.y,t.x,t.y)
     if not integer(d) or d<0 then return nil end
     local other=current(t)
     if not other then return nil end
     if d==0 or d==1 then
      local item={unit_id=t.uid,distance=d}
      if key=="range" then
       -- A tag can match even when the attack classifier returned no mode.
       if not t.classified then t.reach=unitStat(other,"GetRange");t.classified=true end
       item.current_range=integer(t.reach) and t.reach or NULL
      end
      if key=="bombard" then item.bombard_combat=unitStat(other,"GetBombardCombat") or NULL end
      result[#result+1]=item
     end
    end
   end
  end
  if current(s) then return result end
 end
 for _,s in ipairs(sources) do
  for _,key in ipairs(supportChannels[s.kind]) do
   s.report.candidates[key]=observed(function() return candidates(s,key) end) or NULL
  end
 end
end
"""


def _count(value):
    return type(value) is int and value >= 0


def read_report(unit, report):
    channels = CHANNELS.get(unit.unit_type)
    if not channels or not isinstance(report, dict) or report.keys() != {"abilities", "base_sight", "candidates"}:
        raise ValueError("Invalid unit support report")
    abilities, sight, candidates = report["abilities"], report["base_sight"], report["candidates"]
    if abilities is not None and (not isinstance(abilities, list)
            or not all(isinstance(a, str) and re.fullmatch(r"[A-Z0-9_]+", a) for a in abilities)
            or len(set(abilities)) != len(abilities)):
        raise ValueError("Invalid support abilities")
    if sight is not None and not _count(sight):
        raise ValueError("Invalid base sight")
    if not isinstance(candidates, dict) or candidates.keys() != set(channels):
        raise ValueError("Invalid support channels")
    for key, rows in candidates.items():
        if rows is None:
            continue
        if not isinstance(rows, list):
            raise ValueError("Invalid support candidates")
        metric = {"range": "current_range", "bombard": "bombard_combat"}.get(key)
        fields = {"unit_id", "distance"}
        if metric:
            fields.add(metric)
        seen = set()
        for row in rows:
            if (not isinstance(row, dict) or row.keys() != fields or not _count(row["unit_id"])
                    or row["unit_id"] in seen or not _count(row["distance"]) or row["distance"] > 1
                    or metric and row[metric] is not None and not _count(row[metric])):
                raise ValueError("Invalid support candidate")
            seen.add(row["unit_id"])
        rows.sort(key=lambda row: row["unit_id"])
    unit.support_abilities = sorted(abilities) if abilities is not None else None
    unit.support_base_sight = sight
    unit.support_candidates = candidates


def consistent(source, roster):
    for key, rows in source.support_candidates.items():
        for row in rows or ():
            target = roster.get(row["unit_id"])
            if (target is None or target is source
                    or (row["distance"] == 0) != ((target.x, target.y) == (source.x, source.y))
                    or key == "healing" and not 0 < target.health < target.max_health):
                return False
    return True
