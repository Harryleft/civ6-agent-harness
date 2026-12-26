"""Carrier observations from UnitFlagManager.UpdateAircraftCounter."""

import re

from civ_mcp.lua._helpers import native_integer
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import one_row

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


def carrier_receipts(rows, token, owner, before):
    removals, notices = {}, {}
    if before.local_player_id != owner:
        return removals, notices
    for line in rows:
        if not line.startswith(("DECK_REMOVED|", "DECK_NOTICE|")):
            continue
        parts = line.split("|")
        removed = parts[0] == "DECK_REMOVED"
        if len(parts) != (7 if removed else 8) or parts[1:3] != [token, str(owner)]:
            continue
        try:
            ship_id, x, y, uid = (native_integer(v, minimum=0, maximum=2**32 - 1) for v in parts[3:7])
        except ValueError:
            continue
        ship, plane = before.units.get(ship_id), before.units.get(uid)
        if (not ship or ship.unit_type != "UNIT_AIRCRAFT_CARRIER" or (ship.x, ship.y) != (x, y)
                or not plane or plane.air_status is None or (owner, uid) not in (ship.carried_aircraft or ())
                or any(u is not ship and (owner, uid) in (u.carried_aircraft or ()) for u in before.units.values())):
            continue
        if not removed:
            if parts[7] in {"NOTIFICATION_AIRCRAFT_FORCED_REBASE", "NOTIFICATION_AIRCRAFT_BASE_OVERRUN"}:
                notices.setdefault(uid, set()).add(parts[7])
        elif (ship_id in before.combat_deaths_after and uid not in before.combat_deaths_after
              and (plane.x, plane.y) == (x, y) and plane.air_base in (None, f"carrier:{ship_id}")
              and plane.air_status.get("intercept_activity") is False
              and not any(i in before.captured_after or i in before.plundered_after for i in (ship_id, uid))):
            removals[uid] = ship_id
    return removals, notices


def aircraft_evidence(before, after, uid, notices):
    if (before.local_player_id is None or before.local_player_id != after.local_player_id
            or before.turn + 1 != after.turn):
        return None, None
    matches = {n.type_name for n in notices if n.turn == after.turn and getattr(n, "aircraft_unit_id", None) == uid
               and getattr(n, "aircraft_owner", None) == before.local_player_id}
    matches.update(before.deck_notices_after.get(uid, ()))
    if matches:
        return None, next(iter(matches)) if len(matches) == 1 else None
    ship_id = before.deck_removals_after.get(uid)
    if ship_id is not None and not any(i % 65536 in (ship_id % 65536, uid % 65536) for i in after.units):
        return ship_id, None
    return None, None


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
        lost_ship, notice = aircraft_evidence(before, after, uid, notices)
        if lost_ship == ship.unit_id:
            return "removed_with_carrier"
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

    results = [(owner, uid, outcome(owner, uid)) for owner, uid in ship.carried_aircraft]
    entries = [f"{owner}:{uid} {status}" for owner, uid, status in results]
    uncertain = [f"{owner}:{uid}" for owner, uid, status in results if status != "removed_with_carrier"]
    note = f" Ship disappearance: causal link unknown for {', '.join(uncertain)}." if uncertain else ""
    return (f" Deck at turn {before.turn} (owner:id), turn {after.turn} outcomes: "
            + "; ".join(entries) + "." + note)


_CARRIER_BATTLE = LUA_DENSE_LEN + LUA_CARRIER + """
local function carrierIndex(n)
 return type(n)=="number" and n%1==0 and n>=0 and n<=4294967295
end
local function carrierBattle(owner,id,ship,x,y,enemy,source)
 local defending=enemy==nil
 local damage,maximum=ship:GetDamage(),ship:GetMaxDamage()
 local ok,deck=pcall(carrierAircraft,ship)
 if not ok then deck=nil end
 local b={planes={},deck=deck,phase="ready",adjacent=true}
 for _,pair in ipairs(deck or {}) do
  if pair[1]==owner then b.planes[pair[2]]={} end
 end
 local p=CombatResultParameters
 local function matching(data)
  local a,d=data[CombatVisType.ATTACKER],data[CombatVisType.DEFENDER]
  if defending then a,d=d,a end
  return a.componentType==ComponentType.UNIT and a.playerID==owner and a.componentID==id
    and d.componentType==ComponentType.UNIT and d.playerID==enemy and d.componentID==source
 end
 local function interrupt(player,uid)
  if player~=owner then return end
  if b.planes[uid] then b.planes[uid].conflict=true end
  if defending and uid==id then b.phase="invalid" end
 end
 local h={UnitMoved=interrupt,UnitTeleported=interrupt,UnitOperationAdded=interrupt}
 function h.Combat(data)
  local a,d=data[p.ATTACKER],data[p.DEFENDER]
  if defending and b.phase=="sunk" and (d[p.ID].player~=owner or d[p.ID].id~=id) then return end
  assert(b.phase=="ready")
  if defending then
   a,d=d,a
   if not a or not a[p.ID] or a[p.ID].player~=owner or a[p.ID].id~=id or a[p.ID].type~=ComponentType.UNIT then return end
   if not carrierIndex(a[p.FINAL_DAMAGE_TO]) or a[p.FINAL_DAMAGE_TO]<maximum then return end
   enemy,source=d[p.ID].player,d[p.ID].id
   assert(carrierIndex(enemy) and enemy<=63 and enemy~=owner and carrierIndex(source))
  end
  assert(ComponentType.UNIT~=nil and a[p.ID].type==ComponentType.UNIT and a[p.ID].player==owner and a[p.ID].id==id)
  assert(d[p.ID].type==ComponentType.UNIT and d[p.ID].player==enemy and d[p.ID].id==source)
  assert(carrierIndex(damage) and carrierIndex(maximum) and damage<maximum and a[p.MAX_HIT_POINTS]==maximum)
  assert(carrierIndex(a[p.FINAL_DAMAGE_TO]) and a[p.FINAL_DAMAGE_TO]>=maximum)
  b.phase="combat"
 end
 local function otherBattle(data)
  if not defending then return false end
  if b.phase=="ready" then return true end
  local def=data[CombatVisType.DEFENDER]
  return b.phase=="sunk" and (def.playerID~=owner or def.componentID~=id)
 end
 function h.CombatVisBegin(data)
  if otherBattle(data) then return end
  assert(b.phase=="combat" and data.x==x and data.y==y and matching(data))
  b.phase="began"
 end
 function h.UnitDamageChanged(player,uid,new,old,max)
  if player~=owner or uid~=id then interrupt(player,uid);return end
  assert(old==damage and max==maximum)
  if defending and b.phase=="ready" and carrierIndex(new) and new<maximum then damage=new;return end
  assert(b.phase=="began" and new==maximum)
  b.phase="fatal"
 end
 function h.UnitRemovedFromMap(player,uid)
  if player==owner and uid==id then
   assert(b.phase=="fatal")
   b.phase="removed"
  elseif player==owner and b.planes[uid] then
   local plane=b.planes[uid]
   if b.phase~="fatal" or plane.removed then plane.conflict=true end
   plane.removed=true
   if b.phase=="fatal" then b.removing=true end
  elseif b.phase=="fatal" then b.adjacent=false end
 end
 function h.UnitKilledInCombat(player,uid,killer,attacker)
  if player==owner and uid==id then
   assert(b.phase=="removed" and killer==enemy and attacker==source)
   b.phase="sunk"
  elseif player==owner and b.planes[uid] then
   b.planes[uid].killed=true
   interrupt(player,uid)
  end
 end
 function h.NotificationAdded(player,notice)
  if owner~=player or not carrierIndex(notice) then return end
  local entry=NotificationManager.Find(player,notice)
  if not entry then return end
  local name=entry:GetTypeName()
  if name~="NOTIFICATION_AIRCRAFT_FORCED_REBASE" and name~="NOTIFICATION_AIRCRAFT_BASE_OVERRUN" then return end
  if entry:GetAddedTurn()~=Game.GetCurrentGameTurn() or entry:IsTargetValid()~=true then return end
  local target,uid,kind=entry:GetTarget()
  local plane=target==owner and b.planes[uid]
  if not plane or type(kind)~="number" or kind~=PlayerComponentTypes.UNIT then return end
  plane.notices=plane.notices or {}
  plane.notices[name]=true
 end
 if defending then
  function h.CombatVisEnd(data)
   if otherBattle(data) then return end
   assert(b.phase=="sunk" and matching(data))
   b.phase="done"
  end
 end
 b.handlers=h
 function b.observe(name,...)
  if b.removing and b.phase=="fatal" and name~="UnitRemovedFromMap" then b.adjacent=false end
  if name=="NotificationAdded" then pcall(h[name],...);return end
  if b.phase=="invalid" then return end
  if b.phase=="done" then
   if name~="Combat" and name~="CombatVisBegin" and name~="CombatVisEnd" then interrupt(...) end
   return
  end
  if not pcall(h[name],...) then b.phase="invalid" end
 end
 function b.linked(plane)
  return plane.removed and b.adjacent and not plane.conflict and not plane.notices
 end
 return b
end
"""


CARRIER_WITNESS = _CARRIER_BATTLE + """
local function watchCarrier(r,actor)
 local b=carrierBattle(r.owner,r.actor,actor,r.x,r.y,r.targetOwner,r.defender)
 local function event(name)
  wCheckEv({name})
  local function handle(...)
   if __civmcpUnitAttack~=r or not r.entered or r.combat then return end
   if sameScope(r) then b.observe(name,...) else b.phase="invalid" end
  end
  r.handlers[name]=handle
  assert(Events[name].Add(handle)~=false)
 end
 for name in pairs(b.handlers) do
  if name=="NotificationAdded" then pcall(event,name)
  elseif name=="UnitMoved" or name=="UnitTeleported" or name=="UnitOperationAdded" then
   if next(b.planes) and not pcall(event,name) then b.adjacent=false end
  else event(name) end
 end
 local function outcome(units,owner,id)
  local plane=owner==r.owner and b.planes[id]
  if not plane or plane.killed then return "unknown" end
  local u=units:FindID(id)
  local notices=plane.notices or {}
  local forced,overrun=notices.NOTIFICATION_AIRCRAFT_FORCED_REBASE,notices.NOTIFICATION_AIRCRAFT_BASE_OVERRUN
  if u==nil then
   if plane.conflict or UnitManager.GetUnit(owner,id%65536)~=nil then return "unknown" end
   if b.linked(plane) then return "removed_with_carrier" end
   if overrun and not forced then return "absent:base_overrun_reported" end
   return "absent_cause_unknown"
  end
  if not plane.removed and u:GetOwner()==owner and u:GetID()==id and GameInfo.Units[u:GetType()].Domain=="DOMAIN_AIR" then
   local x,y=u:GetX(),u:GetY()
   if not carrierIndex(x) or not carrierIndex(y) then return "present" end
   return "present:"..x..":"..y..(forced and not overrun and ":forced_rebase_reported" or "")
  end
  return "unknown"
 end
 r.carrierLoss=function()
  if b.phase~="sunk" or not r.combat or not r.armed or not r.returned or not sameScope(r) or UI.IsGameCoreBusy()~=false then return end
  local units=Players[r.owner]:GetUnits()
  if units:FindID(r.actor)~=nil or UnitManager.GetUnit(r.owner,r.actor%65536)~=nil then return end
  local outcomes={}
  for _,pair in ipairs(b.deck or {}) do
   local read,status=pcall(outcome,units,pair[1],pair[2])
   outcomes[#outcomes+1]=pair[1]..":"..pair[2]..":"..(read and status or "unknown")
  end
  if __civmcpUnitAttack~=r or not sameScope(r) or UI.IsGameCoreBusy()~=false then return end
  return table.concat({"CARRIER_LOSS",r.token,r.owner,r.actor,r.x,r.y,r.targetOwner,r.defender,
   not b.deck and "unknown" or #b.deck==0 and "empty" or table.concat(outcomes,",")},"|")
 end
end
"""


LUA_CARRIER_TURN = _CARRIER_BATTLE + """
local carriers,assigned={},{}
local function trackCarrier(u)
 local id,x,y=u:GetID(),u:GetX(),u:GetY()
 if u:GetOwner()~=me or not carrierIndex(id) or not carrierIndex(x) or not carrierIndex(y) then return end
 local b=carrierBattle(me,id,u,x,y)
 if next(b.planes) then
  for uid,plane in pairs(b.planes) do
   local prior=assigned[uid%65536]
   if prior then prior.conflict=true;plane.conflict=true end
   assigned[uid%65536]=plane
  end
  b.x,b.y=x,y
  carriers[id]=b
 end
end
local function watchCarriers(handlers,production,active)
 local _,sample=next(carriers)
 if not sample then return end
 local function hook(name)
  local prior=handlers[name]
  handlers[name]=function(...)
   if active() then
    for _,b in pairs(carriers) do b.observe(name,...) end
   end
   if prior then prior(...) end
  end
 end
 for name in pairs(sample.handlers) do hook(name) end
 production.carrierReceipts=function(emit)
  local armed=true
  for name in pairs(sample.handlers) do
   if not production.handlers[name] then armed=false end
  end
  for id,b in pairs(carriers) do
   for uid,plane in pairs(b.planes) do
    local prefix=table.concat({production.token,me,id,b.x,b.y,uid},"|")
    if armed and b.phase=="done" and b.linked(plane) and production.combatDeaths[id] then
     emit("DECK_REMOVED|"..prefix)
    end
    for notice in pairs(plane.notices or {}) do emit("DECK_NOTICE|"..prefix.."|"..notice) end
   end
  end
 end
end
"""


def carrier_loss(rows, token, owner, actor, target, victim=None):
    row = one_row(rows, "CARRIER_LOSS|", 9)
    if not row or row[1] != token or not all(v.isdecimal() for v in row[2:8]):
        return None
    source, uid, x, y, enemy, defender = map(int, row[2:8])
    if (source != owner or uid >= 2**32 or defender >= 2**32 or uid % 65536 != actor % 65536 or (actor >= 65536 and uid != actor)
            or (x, y) != target or enemy == owner or enemy > 63
            or (victim is not None and victim != (enemy, defender))):
        return None
    deck = row[8]
    if deck not in {"empty", "unknown"}:
        seen = set()
        for item in deck.split(","):
            parts = item.split(":", 2)
            if (len(parts) != 3 or not all(v.isdecimal() for v in parts[:2])
                    or not re.fullmatch(r"removed_with_carrier|absent_cause_unknown|absent:base_overrun_reported|unknown|"
                                        r"present(?::[0-9]+:[0-9]+(?::forced_rebase_reported)?)?", parts[2])):
                return None
            player, plane = map(int, parts[:2])
            key = player, plane % 65536
            if (key in seen or player > 63 or plane >= 2**32 or key == (owner, uid % 65536)
                    or (player != owner and parts[2] != "unknown")):
                return None
            seen.add(key)
    return f"carrier_sunk:{owner}:{uid}|deck:{deck}"
