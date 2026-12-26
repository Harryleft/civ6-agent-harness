"""Carrier observations from UnitFlagManager.UpdateAircraftCounter."""

# Membership comes from the ship, not from aircraft sharing its plot.
LUA_CARRIER = """
local function carrierAircraft(ship)
 local present,planes=ship:GetAirUnits()
 if present==false and planes==nil then return {} end
 local count=_denseLen(planes)
 if type(present)~="boolean" or not count or (not present and count>0) then return nil end
 local manifest,seen={},{}
 for i,plane in ipairs(planes) do
  local owner,id=plane:GetOwner(),plane:GetID()
  if type(owner)~="number" or owner%1~=0 or owner<0 or owner>63
     or type(id)~="number" or id%1~=0 or id<0 or id>4294967295 then return nil end
  seen[owner]=seen[owner] or {}
  if seen[owner][id%65536] then return nil end
  seen[owner][id%65536]=true
  manifest[i]={owner,id}
 end
 return manifest
end
"""


# Shared by the roster and return-to-base confirmation. A host roster can
# prove stationing even when the optional descriptive type is unavailable.
LUA_AIR_BASE = """
local function airBase(owner,id,x,y)
 local plot=Map.GetPlot(x,y)
 local function contains(list)
  if not _denseLen(list) then return false end
  local matches=0
  for _,a in ipairs(list) do
   if a:GetOwner()==owner and a:GetID()==id then matches=matches+1 end
  end
  return matches==1
 end
 local district=observed(function()
  local did=plot:GetDistrictID()
  if did<0 then return end
  local d=Players[plot:GetOwner()]:GetDistricts():FindID(did)
  if not d or (d.GetID and d:GetID()~=did) then return end
  local present,list=d:GetAirUnits()
  if present==true and contains(list) then
   return observed(function() return GameInfo.Districts[d:GetType()].DistrictType end) or "district"
  end
 end)
 if district then return district end
 local carrier=observed(function()
  for _,ship in ipairs(Units.GetUnitsInPlot(plot)) do
   if ship:GetAirSlots()>0 then
    for _,pair in ipairs(carrierAircraft(ship) or {}) do
     if pair[1]==owner and pair[2]==id then
      if ship.GetOwner and ship:GetOwner()==owner then return "carrier:"..ship:GetID() end
      return "carrier"
     end
    end
   end
  end
 end)
 if carrier then return carrier end
 if contains(plot:GetAirUnits()) then
  return observed(function()
   local imp=GameInfo.Improvements[plot:GetImprovementType()]
   if imp and imp.AirSlots>0 then return imp.ImprovementType end
  end) or "plot"
 end
end
"""


# The native rebase request only accepts a plot. Bind a ship on open water
# separately so a city sharing a tile with a carrier retains its own semantics.
_BOUND_CARRIER = """
local function boundCarrier(r)
 local ship=UnitManager.GetUnit(r.owner,r.carrier%65536)
 if not ship then return nil end
 if not wEntity(r,ship,r,{{"GetID","carrier",scopeIndex},{"GetOwner","owner",scopePlayer},
    {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}) then return nil end
 if GameInfo.Units[ship:GetType()].UnitType=="UNIT_AIRCRAFT_CARRIER" then return ship end
end
"""

LUA_REBASE_CARRIER = _BOUND_CARRIER + """
local function destinationCarrier(plot,owner)
 if not plot.IsWater or not wBool(plot:IsWater(),"WATER_UNKNOWN") or wBool(plot:IsCity(),"CITY_UNKNOWN") then return nil end
 local stack=Units.GetUnitsInPlot(plot)
 assert(_denseLen(stack),"CARRIER_TARGET_UNKNOWN")
 local id
 for _,ship in ipairs(stack) do
  if ship:GetOwner()==owner and GameInfo.Units[ship:GetType()].UnitType=="UNIT_AIRCRAFT_CARRIER" then
   assert(id==nil,"CARRIER_TARGET_AMBIGUOUS")
   id=ship:GetID()
   assert(scopeIndex(id) and id<4294967296,"CARRIER_ID_UNKNOWN")
  end
 end
 return id
end
"""

LUA_LANDING = LUA_CARRIER + _BOUND_CARRIER + """
local function aboardBoundCarrier(r)
 local ship=boundCarrier(r)
 if not ship then return false end
 local manifest=carrierAircraft(ship)
 if not manifest then return false end
 for _,pair in ipairs(manifest) do
  if pair[1]==r.owner and pair[2]==r.id then return true end
 end
 return false
end
"""


def read_carrier(value: dict) -> tuple[int | None, list[tuple[int, int]] | None]:
    if type(value) is not dict or set(value) != {"slots", "aircraft"}:
        raise ValueError("Malformed carrier observation")
    slots, aircraft = value["slots"], value["aircraft"]
    if slots is not None and (type(slots) is not int or slots < 0):
        raise ValueError("Invalid carrier capacity")
    if aircraft is None:
        return slots, None
    if type(aircraft) is not list or any(
        type(pair) is not list or len(pair) != 2
        or type(pair[0]) is not int or not 0 <= pair[0] <= 63
        or type(pair[1]) is not int or not 0 <= pair[1] < 2**32 for pair in aircraft
    ) or len({(owner, uid % 65536) for owner, uid in aircraft}) != len(aircraft):
        raise ValueError("Invalid carried aircraft identities")
    # A host may enumerate its deck in a different order on the next read.
    return slots, sorted(((owner, uid) for owner, uid in aircraft), key=lambda pair: (pair[0], pair[1] % 65536))


def aircraft_notice(owner, uid, turn, notices):
    matches = {n.type_name for n in notices if n.turn == turn and getattr(n, "aircraft_unit_id", None) == uid
               and getattr(n, "aircraft_owner", None) == owner}
    return next(iter(matches)) if len(matches) == 1 else None


def carrier_deck_history(ship, before, after, notices) -> str:
    if (not ship.carried_aircraft or after.turn != before.turn + 1 or before.local_player_id is None
            or before.local_player_id != after.local_player_id):
        return ""

    def outcome(owner, uid):
        prior = before.units.get(uid)
        if owner != before.local_player_id or not prior or prior.air_status is None:
            return "outcome unknown"
        if any(u is not ship and (owner, uid) in (u.carried_aircraft or ()) for u in before.units.values()):
            return "outcome unknown"
        current = after.units.get(uid)
        killed = uid in before.combat_deaths_after
        if uid in before.captured_after or uid in before.plundered_after:
            return "outcome unknown"
        notice = aircraft_notice(owner, uid, after.turn, notices)
        if current is None:
            if not killed and notice == "NOTIFICATION_AIRCRAFT_BASE_OVERRUN":
                return "absent, base overrun notice reports destruction"
            return "killed in combat" if killed else "absent, cause unknown"
        if killed or current.unit_type != prior.unit_type or current.air_status is None:
            return "outcome unknown"
        base = current.air_base
        if base and base.startswith("carrier:"):
            hosts = [u for u in after.units.values() if (owner, uid) in (u.carried_aircraft or ())]
            if (len(hosts) != 1 or base != f"carrier:{hosts[0].unit_id}"
                    or (hosts[0].x, hosts[0].y) != (current.x, current.y)):
                base = None
        forced = ", forced rebase reported" if notice == "NOTIFICATION_AIRCRAFT_FORCED_REBASE" else ""
        return f"present at ({current.x},{current.y}), base {base or 'unknown'}{forced}"

    entries = [f"{owner}:{uid} {outcome(owner, uid)}" for owner, uid in ship.carried_aircraft]
    return (f" Deck at turn {before.turn} (owner:id), turn {after.turn} outcomes: "
            + "; ".join(entries) + ". Ship disappearance and aircraft outcomes: causal link unknown.")
