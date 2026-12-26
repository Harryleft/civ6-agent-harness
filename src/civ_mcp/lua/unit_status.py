"""Inspect one local unit as it exists now, including engine-granted abilities."""
import re

from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._query_lib import LUA_DENSE_LEN, end_lua
from civ_mcp.lua._witness import W_CORE, j
from civ_mcp.lua.archaeology import LUA_ARCHAEOLOGY_HOME, LUA_ARCHAEOLOGY_STATUS


# Keep a failed expansion-only getter independent of the rest of the panel.
_COUNTS = {
    "attacks": "GetAttacksRemaining", "damage": "GetDamage", "max_damage": "GetMaxDamage",
    "build_charges": "GetBuildCharges", "park_charges": "GetParkCharges",
    "action_charges": "GetActionCharges", "spread_charges": "GetSpreadCharges",
    "disaster_charges": "GetDisasterCharges", "heal_charges": "GetReligiousHealCharges",
    "formation_count": "GetFormationUnitCount", "military_formation": "GetMilitaryFormation",
    "combat": "GetCombat", "ranged_combat": "GetRangedCombat", "range": "GetRange",
    "bombard_combat": "GetBombardCombat", "anti_air": "GetAntiAirCombat",
    "religious_strength": "GetReligiousStrength", "air_slots": "GetAirSlots",
}
_MOVEMENT = {"moves": "GetMovesRemaining", "movement_moves": "GetMovementMovesRemaining",
             "max_moves": "GetMaxMoves", "formation_moves": "GetFormationMovesRemaining"}
_FLAGS = {"ready": "IsReadyToMove", "entered_zoc": "HasMovedIntoZOC"}
_ARCHAEOLOGY = {"home_city", "home_building", "home_source", "home_archaeologists", "museum_free", "museum_slots",
                "carried_work", "artifact_index", "can_excavate_here", "conditional_digs", "dig_capacity_basis",
                "pending_reserved", "museum_unreserved"}


def build(unit_id: int) -> str:
    if type(unit_id) is not int or not 0 <= unit_id <= 2147483647:
        raise ValueError("Expected a full native unit ID")
    reads = "\n".join(f'd.{key}=observe(function() return {check}(u:{method}(){suffix}) end)'
                      for group, check, suffix in ((_COUNTS, "wInt", ",0"), (_MOVEMENT, "wNonneg", ""),
                                                   (_FLAGS, "wBool", ""))
                      for key, method in group.items())
    context = W_CORE + LUA_JSON + LUA_DENSE_LEN + LUA_ARCHAEOLOGY_HOME + LUA_ARCHAEOLOGY_STATUS
    return end_lua(context + f"\nlocal id={unit_id}\n" + '''
local function observe(fn)
 local ok,v=pcall(fn)
 if ok and v~=nil then return v end
 return NULL
end
local function kind(u) if u.GetUnitType then return u:GetUnitType() end;return u:GetType() end
local ok,data=pcall(function()
 local d=wScope(nil,{unit_id=id})
 assert(sameScope(d) and UI.IsGameCoreBusy()==false,"WORLD_UNAVAILABLE_OR_BUSY")
 local u=UnitManager.GetUnit(d.owner,id%65536)
 if u==nil and Players[d.owner]:GetUnits():FindID(id)==nil then
  assert(sameScope(d) and UI.IsGameCoreBusy()==false,"UNIT_OR_WORLD_CHANGED")
  d.unit_state="absent"
  return d
 end
 assert(u and u:GetOwner()==d.owner and u:GetID()==id,"UNIT_ID_CHANGED")
 local index=wInt(kind(u),0)
 d.x,d.y=wInt(u:GetX(),0),wInt(u:GetY(),0)
 local info=GameInfo.Units[index]
 assert(info and (info.Index==nil or info.Index==index) and info.UnitType,"UNIT_TYPE_UNAVAILABLE")
 d.unit_type=info.UnitType
''' + reads + '''
 d.activity=observe(function() return wInt(UnitManager.GetActivityType(u)) end)
 d.lifespan=observe(function() return wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),0) end)
 d.abilities=observe(function()
  local ids=u:GetAbility():GetAbilities()
  local values,seen=A(),{}
  for i=1,assert(_denseLen(ids)) do
   local key=wInt(ids[i])
   local row=GameInfo.UnitAbilities[key]
   local value=row.UnitAbilityType
   assert(type(value)=="string" and value~="" and not seen[value])
   seen[value]=true;values[i]=value
  end
  table.sort(values)
  return values
 end)
 if d.unit_type=="UNIT_ARCHAEOLOGIST" then
  local known,pending=pcall(selection,d.owner)
  local facts=archaeologyFacts(d.owner,u,archaeologyHomes(d.owner,known and pending==nil),known,pending)
  d.home_city,d.home_building=facts.home_city or NULL,facts.home_building or NULL
  d.home_source=facts.home_source or NULL
  d.home_archaeologists=facts.home_archaeologists and A(facts.home_archaeologists) or NULL
  d.museum_free,d.museum_slots=facts.museum_free or NULL,facts.museum_slots or NULL
  d.carried_work,d.artifact_index=facts.carried_work or NULL,facts.artifact_index or NULL
  d.can_excavate_here=facts.can_excavate_here==nil and NULL or facts.can_excavate_here
  d.conditional_digs,d.pending_reserved=facts.conditional_digs or NULL,facts.pending_reserved or NULL
  d.museum_unreserved=facts.museum_unreserved or NULL
  d.dig_capacity_basis=facts.dig_capacity_basis or NULL
 end
 local other=wUnit(d.owner,id,nil,true)
 assert(kind(other)==index and other:GetX()==d.x and other:GetY()==d.y
  and sameScope(d) and UI.IsGameCoreBusy()==false,"UNIT_OR_WORLD_CHANGED")
 return d
end)
if ok then print("UNIT_STATUS|"..encode(data)) else print("ERR:"..tostring(data)) end
''')


def parse(lines: list[str], unit_id: int) -> dict:
    d = decode_frame(lines, "UNIT_STATUS")
    identity = {"owner", "turn", "unit_id", "seed", "civ"}
    optional = {*_COUNTS, *_MOVEMENT, *_FLAGS, "activity", "lifespan", "abilities"}
    if isinstance(d, dict) and d.get("unit_type") == "UNIT_ARCHAEOLOGIST":
        optional.update(_ARCHAEOLOGY)
    if (type(d) is not dict or not identity <= d.keys() or d["unit_id"] != unit_id
            or any(type(d[k]) is not int or d[k] < 0 for k in ("owner", "turn", "unit_id"))
            or d["owner"] > 63 or type(d["seed"]) is not int
            or not isinstance(d["civ"], str) or not re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", d["civ"])):
        raise ValueError("Unit or world identity unavailable")
    if d.keys() == identity | {"unit_state"} and d["unit_state"] == "absent":
        return {"status": "partial", "data": d, "unknown_fields": []}
    if (d.keys() != identity | {"x", "y", "unit_type"} | optional
            or any(type(d[k]) is not int or d[k] < 0 for k in ("x", "y"))
            or not isinstance(d["unit_type"], str) or not re.fullmatch(r"UNIT_[A-Z0-9_]+", d["unit_type"])):
        raise ValueError("Unit or world identity unavailable")
    for field in optional:
        v = d[field]
        if v is None:
            continue
        if field == "abilities":
            valid = (type(v) is list and all(type(a) is str and re.fullmatch(r"[A-Z0-9_]+", a) for a in v)
                     and len(v) == len(set(v)))
        elif field == "home_archaeologists":
            valid = (type(v) is list and all(type(a) is int and a >= 0 for a in v)
                     and unit_id in v and v == sorted(set(v)) and d["home_city"] is not None)
        elif field == "home_source":
            valid = v in ("component", "unit", "unit_city_museum")
        elif field == "dig_capacity_basis":
            valid = v in ("solo_ordinary_no_other_museum_changes", "shared_unallocated")
        elif field == "pending_reserved":
            valid = type(v) is int and v in (0, 1)
        elif field in {"carried_work", "artifact_index"}:
            valid = type(v) is int and v >= -1
        elif field in _FLAGS or field == "can_excavate_here":
            valid = type(v) is bool
        elif field in _MOVEMENT:
            valid = type(v) in (float, int) and v >= 0
        else:
            valid = type(v) is int and (field == "activity" or v >= 0)
        if not valid:
            raise ValueError(f"Malformed unit status field {field}")
    missing = sorted(k for k in optional if d[k] is None)
    return {"status": "partial" if missing else "ok", "data": d, "unknown_fields": missing}


def build_scout_operation(data: dict) -> str:
    return end_lua(W_CORE + LUA_JSON + f'''
local r={{owner={data["owner"]},civ={j(data["civ"])},seed={data["seed"]},turn={data["turn"]},
 unit_id={data["unit_id"]},unit_type="UNIT_SCOUT",x={data["x"]},y={data["y"]}}}
local function scout()
 assert(sameScope(r))
 local u=Players[r.owner]:GetUnits():FindID(r.unit_id)
 assert(u:GetOwner()==r.owner and u:GetID()==r.unit_id and GameInfo.Units[u:GetType()].UnitType==r.unit_type)
 assert(u:GetX()==r.x and u:GetY()==r.y)
 return u
end
local ok=pcall(function()
 local u=scout()
 local explore=wInt(GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Hash)
 local operation=wInt(u:GetOperationType())
 local pending=wBool(u:HasPendingOperations())
 assert(explore~=-1 and pending==(operation~=-1))
 if pending and operation~=explore then
  assert(GameInfo.UnitOperations[operation].Hash==operation)
 end
 r.auto_exploring=operation==explore
 r.has_pending_operations=pending
 scout()
end)
if ok then print("SCOUT_OPERATION|"..encode(r)) else print("ERR:SCOUT_OPERATION_UNKNOWN") end
''')


def parse_scout_operation(lines: list[str], data: dict) -> dict:
    result = decode_frame(lines, "SCOUT_OPERATION")
    identity = {k: data[k] for k in ("owner", "civ", "seed", "turn", "unit_id", "unit_type", "x", "y")}
    if (type(result) is not dict or type(result.get("auto_exploring")) is not bool
            or type(result.get("has_pending_operations")) is not bool
            or (result["auto_exploring"] and not result["has_pending_operations"])
            or any(type(result.get(k)) is not type(v) or result[k] != v for k, v in identity.items())):
        raise ValueError("Scout operation or identity unavailable")
    return {"auto_exploring": result["auto_exploring"], "has_pending_operations": result["has_pending_operations"]}
