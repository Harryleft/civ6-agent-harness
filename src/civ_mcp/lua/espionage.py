from __future__ import annotations

import json

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, SENTINEL, _int
from civ_mcp.lua._witness import W_CORE
from civ_mcp.lua._json_wire import LUA_JSON, decode_versioned_rows
from civ_mcp.lua._query_lib import LUA_NOTIFICATION_IDS, LUA_PROMOTION_AVAILABLE, LUA_READ_SAFE
from civ_mcp.lua.models import CapturedSpy, SpyInfo
from civ_mcp.lua.spy_roster import SPY_ROSTER, SPY_TARGETS
from civ_mcp.operations import SPY_ESCAPE_DISTRICTS

SPY_OPERATIONS = {
    name: "UNITOPERATION_SPY_" + ("TRAVEL_NEW_CITY" if name == "TRAVEL" else name)
    for name in (
        "TRAVEL", "COUNTERSPY", "GAIN_SOURCES", "SIPHON_FUNDS", "STEAL_TECH_BOOST",
        "SABOTAGE_PRODUCTION", "DISRUPT_ROCKETRY", "GREAT_WORK_HEIST", "RECRUIT_PARTISANS",
        "NEUTRALIZE_GOVERNOR", "FABRICATE_SCANDAL", "LISTENING_POST", "FOMENT_UNREST", "BREACH_DAM", "ZOMBIFY",
    )
}

# GP47–79: neutralizing a governor excludes another attempt, not unrest.
EXCLUSIVE_SPY_OPERATIONS = ("COUNTERSPY", "LISTENING_POST", "NEUTRALIZE_GOVERNOR")
_RANK_NAMES = {1: "Recruit", 2: "Agent", 3: "Special Agent", 4: "Senior Agent"}


_ESCAPE_GATE = LUA_NOTIFICATION_IDS + r'''
local me=Game.GetLocalPlayer()
local function readEscapeGate()
 local escapeType=EndTurnBlockingTypes and EndTurnBlockingTypes.ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE
 if type(escapeType)~="number" or escapeType%1~=0 or escapeType==0 then error("escape blocker enum unknown") end
 local list=NotificationManager.GetList(me)
 assert(validNotificationIDs(list),"notification roster unknown")
 local active=false
 for _,id in ipairs(list) do
  local entry=NotificationManager.Find(me,id)
  if not entry then error("notification unknown") end
  local dismissed=entry:IsDismissed()
  if type(dismissed)~="boolean" then error("notification dismissal unknown") end
  if not dismissed then
   local blocking=entry:GetEndTurnBlocking()
   if type(blocking)~="number" or blocking%1~=0 then error("notification blocker unknown") end
   if blocking==escapeType then active=true end
  end
 end
 if not active then return {status="NONE"} end
 local id=Players[me]:GetDiplomacy():GetNextEscapingSpyID()
 if type(id)~="number" or id<0 or id%1~=0 then error("escaping identity unknown") end
 return {status="ACTIVE",id=id}
end
'''


def _spy_escape_context() -> str:
    routes = ",".join(json.dumps(name) for name in SPY_ESCAPE_DISTRICTS)
    return _ESCAPE_GATE + r'''
local gateOK,gate=pcall(readEscapeGate)
local escapeGate=gateOK and gate or {status="UNKNOWN"}
local function checkedSpy(spy,id)
 if not spy or spy:GetID()~=id or spy:GetOwner()~=me then error("full spy identity unavailable") end
 local info=GameInfo.Units[spy:GetType()]
 if not info or info.UnitType~="UNIT_SPY" then error("not a spy") end
 return spy
end
local function verifiedSpy(id)
 return checkedSpy(Players[me]:GetUnits():FindID(id),id)
end
local function escapeRoutes(spy)
 local x,y=spy:GetX(),spy:GetY()
 if type(x)~="number" or type(y)~="number" or x%1~=0 or y%1~=0 or x<0 or y<0 then error("spy city unavailable") end
 local city=Cities.GetPlotPurchaseCity(x,y)
 if not city then error("spy city unavailable") end
 local districts=city:GetDistricts()
 local names={__ESCAPE_DISTRICTS__}
 local routes,indices={},{}
 for _,name in ipairs(names) do
  local row=GameInfo.Districts[name]
  if not row or type(row.Index)~="number" or row.Index%1~=0 or row.Index<0 or indices[row.Index]
   or (row.DistrictType and row.DistrictType~=name) then error("escape district definition unavailable") end
  indices[row.Index]=true
  local available=name=="DISTRICT_CITY_CENTER" or districts:HasDistrict(row.Index,true,true)
  if type(available)~="boolean" then error("escape route availability unknown") end
  if available then table.insert(routes,name) end
 end
 return routes,city,x,y
end
'''.replace("__ESCAPE_DISTRICTS__", routes)


_CAPTIVES = """
local captiveOK=pcall(function()
 local count,seen=0,{}
 local holders=Game.GetPlayers()
 assert(_denseLen(holders))
 local ours=Players[me]:GetDiplomacy()
 for _,p in ipairs(holders) do
  local holder=spyInteger(p:GetID(),0)
  assert(holder<64 and not seen[holder])
  seen[holder]=true
  local inspect=holder==me
  if not inspect then
   local major=p:IsMajor()
   assert(type(major)=="boolean")
   -- Only confirmed contacts belong in the visible foreign roster.
   inspect=major and ours:HasMet(holder)==true
  end
  if inspect then
   local dip=p:GetDiplomacy()
   local n=spyInteger(dip:GetNumSpiesCaptured(),0)
   for j=0,n-1 do
    local s=dip:GetNthCapturedSpy(holder,j)
    local owner=spyInteger(s.OwningPlayer,0)
    assert(owner<64 and owner~=holder)
    if holder==me or owner==me then
     emit("CAPTIVE",owner,holder,Locale.Lookup(s.Name),s.NameIndex,s.Level)
     count=count+1
    end
   end
  end
 end
 assert(seen[me])
 emit("CAPTIVE_COUNT",count)
end)
if not captiveOK then print("SPY_CAPTIVE_QUERY_UNKNOWN") end
"""


_SPY_REPORTS = """
-- Match EspionageOverview.AddMissionHistoryInstance. Do not send an unresolved
-- escape result to the client, even in the raw query frame.
local history=observed(function()
 local codes,missions={},{}
 for _,key in ipairs({"NO_RESULT","KILLED","CAPTURED","FAIL_MUST_ESCAPE","FAIL_UNDETECTED",
                       "SUCCESS_MUST_ESCAPE","SUCCESS_UNDETECTED"}) do
  local code=spyInteger(EspionageResultTypes[key],-1)
  assert(not codes[code])
  codes[code]=key
 end
 for name,key in pairs(SPY_OPS) do missions[key]=name end
 local recent=Players[me]:GetDiplomacy():GetRecentMissions(me,10,0)
 assert(_denseLen(recent)<=10)
 local reports=A()
 for _,m in ipairs(recent) do
  local initial,escape=assert(codes[m.InitialResult]),assert(codes[m.EscapeResult])
  if not ((initial=="SUCCESS_MUST_ESCAPE" or initial=="FAIL_MUST_ESCAPE") and escape=="NO_RESULT") then
   local op=GameInfo.UnitOperations[m.Operation]
   local plot=Map.GetPlotByIndex(m.PlotIndex)
   assert(op.Index==m.Operation and plot:GetIndex()==m.PlotIndex)
   reports[#reports+1]={name=Locale.Lookup(m.Name),city_name=Locale.Lookup(m.CityName),
    mission=assert(missions[op.OperationType]),x=plot:GetX(),y=plot:GetY(),
    turn=m.CompletionTurn,initial=initial,escape=escape}
  end
 end
 return reports
end)
if history then emit("SPY_REPORTS",history) end
"""


def build_get_spies_query() -> str:
    op_entries = ", ".join(
        f"{name}={json.dumps(key)}" for name, key in SPY_OPERATIONS.items()
    )
    sentinel = SENTINEL
    return LUA_JSON + LUA_READ_SAFE + LUA_PROMOTION_AVAILABLE + _spy_escape_context() + SPY_ROSTER + SPY_TARGETS + f"""
local rows,emit=rowSink()
emit("SPY_OWNER",me)
if escapeGate.status=="UNKNOWN" then print("SPY_ESCAPE_QUERY_UNKNOWN") end
local escapeMatched=false
local SPY_OPS = {{{op_entries}}}
-- A targetless travel probe can be false even when the city-specific request is legal.
local function canTravel(spy, hash, station, targets)
    local points,unknown=A(),false
    for id=0,62 do
        local ok,contact=pcall(travelContact,me,id)
        if not ok or type(contact)~="boolean" then unknown=true
        elseif contact then
            for _,city in Players[id]:GetCities():Members() do
                local checked,allowed=pcall(travelAllowed,me,spy,hash,city,station)
                if not checked or type(allowed)~="boolean" or city:GetOwner()~=id then unknown=true
                elseif allowed then points[#points+1]=A({{city:GetX(),city:GetY()}}) end
            end
        end
    end
    if #points>0 then targets.TRAVEL=points;return true end
    if not unknown then return false end
end
for i, u in Players[me]:GetUnits():Members() do
    local entry = GameInfo.Units[u:GetType()]
    if not entry or type(entry.UnitType)~="string" or entry.UnitType=="" then
        print("SPY_ONMAP_QUERY_UNKNOWN")
    elseif entry.UnitType == "UNIT_SPY" then
        local ok_spy, err_spy = pcall(function()
            assert(u:GetOwner()==me)
            local x, y = u:GetX(), u:GetY()
            local name = Locale.Lookup(u:GetName())
            local uid = u:GetID()
            local rank,xp
            local ok_exp,exp = pcall(function() return u:GetExperience() end)
            if ok_exp and exp then
                local ok_r, lv = pcall(function() return exp:GetLevel() end)
                if ok_r and type(lv)=="number" then rank = lv end
                local ok_x, ep = pcall(function() return exp:GetExperiencePoints() end)
                if ok_x and type(ep)=="number" then xp = ep end
            end
            local moves = u:GetMovesRemaining()
            local cityName = "none"
            local cityOwner = -1
            local availOps, unknownOps, targets = {{}}, {{}}, {{}}
            local currentOp,missionEnd = "none",nil
            local status = "idle"
            if x == -9999 then
                status = "in_transit"
            else
                local pCity = CityManager.GetCityAt(x, y)
                if not pCity then
                    local plot=Map.GetPlot(x,y);pCity=plot and Cities.GetPlotPurchaseCity(plot)
                end
                if pCity then
                    cityName = Locale.Lookup(pCity:GetName())
                    cityOwner = pCity:GetOwner()
                    pcall(function()
                        local turns=Players[me]:GetDiplomacy():GetSourceTurnsRemaining(pCity)
                        emit("SPY_SOURCE",uid,spyInteger(pCity:GetID(),0),spyInteger(turns,0))
                    end)
                end
                if not (escapeGate.status=="ACTIVE" and uid==escapeGate.id) then
                    local ok_op, opIdx = pcall(function() return u:GetSpyOperation() end)
                    if ok_op and type(opIdx)=="number" and opIdx>=0 and opIdx%1==0 then
                        local row = GameInfo.UnitOperations[opIdx]
                        status = "unknown"
                        if row and row.Index==opIdx and type(row.OperationType)=="string" then
                            for name,key in pairs(SPY_OPS) do
                                if row.OperationType==key then
                                    currentOp,status=name,"on_mission"
                                    local known,finish=pcall(function() return spyInteger(u:GetSpyOperationEndTurn(),0) end)
                                    if known then missionEnd=finish end
                                    break
                                end
                            end
                        end
                    elseif ok_op and opIdx==-1 then
                        for opName, key in pairs(SPY_OPS) do
                            local ok,can=pcall(function()
                                local op=GameInfo.UnitOperations[key]
                                if not op then return false end
                                assert(op.OperationType==key and type(op.Hash)=="number" and op.Hash%1==0)
                                if opName=="TRAVEL" then return canTravel(u,op.Hash,pCity,targets) end
                                if not pCity or (opName=="COUNTERSPY")~=(cityOwner==me) then return false end
                                local allowed,plots=missionPlots(u,op.Hash,pCity,opName=="COUNTERSPY")
                                if allowed~=true then return allowed end
                                local points=A()
                                for i,plot in ipairs(plots) do points[i]=A({{plot:GetX(),plot:GetY()}}) end
                                targets[opName]=points
                                return true
                            end)
                            if not ok or type(can)~="boolean" then table.insert(unknownOps,opName)
                            elseif can then table.insert(availOps,opName) end
                        end
                        table.sort(availOps)
                        table.sort(unknownOps)
                    else
                        status="unknown"
                    end
                end
            end
            local routeList={{}}
            if escapeGate.status=="ACTIVE" and uid==escapeGate.id then
                verifiedSpy(uid)
                escapeMatched=true
                routeList=escapeRoutes(u)
                status="escaping";currentOp="none";availOps={{}}
            end
            local promotion=observed(function() return promotionAvailable(u) end)
            emit("SPY", uid, name, x, y, rank, xp, moves, cityName, cityOwner, A(availOps), currentOp, status, A(routeList), A(unknownOps), targets, missionEnd, promotion)
        end)
        if not ok_spy then
            if escapeGate.status=="ACTIVE" then print("SPY_ESCAPE_QUERY_UNKNOWN") end
            print("SPY_ONMAP_QUERY_UNKNOWN")
        end
    end
end
if escapeGate.status=="ACTIVE" and not escapeMatched then print("SPY_ESCAPE_QUERY_UNKNOWN") end
local offmapOK,offmap=pcall(function() return offMapSpyRoster(me) end)
if not offmapOK then print("SPY_TRAVEL_QUERY_UNKNOWN")
else
 for _,row in pairs(offmap) do
  if row.finish~=-1 then
   local cityName,cityOwner="none",-1
   local plot=Map.GetPlot(row.x,row.y)
   local city=plot and Cities.GetPlotPurchaseCity(plot)
   if city then cityName=Locale.Lookup(city:GetName());cityOwner=city:GetOwner() end
   emit("OFFMAP_SPY", Locale.Lookup(row.name), row.x, row.y, row.level, row.finish, cityName, cityOwner)
  end
 end
end
{_CAPTIVES}{_SPY_REPORTS}print("SPY_JSON|"..encode({{schema_version=2,row_count=#rows,rows=rows}}))
print("{sentinel}")
"""


_SPY_UNKNOWN_MARKERS = {"SPY_ESCAPE_QUERY_UNKNOWN", "SPY_TRAVEL_QUERY_UNKNOWN", "SPY_ONMAP_QUERY_UNKNOWN"}


def _resolved_mission(report, turn):
    if (not isinstance(report, dict) or set(report) != {
            "name", "city_name", "mission", "x", "y", "turn", "initial", "escape"}
            or not all(isinstance(report[k], str) and report[k].strip()
                       for k in ("name", "city_name", "mission", "initial", "escape"))
            or not all(type(report[k]) is int and report[k] >= 0 for k in ("x", "y", "turn"))
            or report["turn"] > turn or report["mission"] not in SPY_OPERATIONS or report["mission"] == "TRAVEL"):
        return False
    if report["initial"] in ("FAIL_MUST_ESCAPE", "SUCCESS_MUST_ESCAPE"):
        return report["escape"] in ("FAIL_MUST_ESCAPE", "CAPTURED", "KILLED")
    return (report["initial"] in ("FAIL_UNDETECTED", "SUCCESS_UNDETECTED", "CAPTURED", "KILLED")
            and report["escape"] == "NO_RESULT")


def _spy_history(records, turn):
    reports = [r for r in records if r[0] == "SPY_REPORTS"]
    if (len(reports) == 1 and len(reports[0]) == 2 and isinstance(reports[0][1], list)
            and len(reports[0][1]) <= 10 and all(_resolved_mission(r, turn) for r in reports[0][1])):
        return reports[0][1]


def _string_list(value):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("Malformed spy string array")
    return value


def _validate_spies(records, owner):
    slots = set()
    occupied = set()
    offered = set()
    stations = {}
    escaping = False

    def station(x, y, name, host):
        # The two roster sources both resolve the host from the current
        # map. Multiple spies can share a city, but a tile has one host.
        if x >= 0 and stations.setdefault((x, y), (name, host)) != (name, host):
            raise ValueError("Conflicting spy station on the same plot")

    for row in records:
        if row[0] in ("SPY_OWNER", "SPY_REPORTS", "SPY_SOURCE"):
            continue
        if row[0] == "OFFMAP_SPY":
            # The native reader omits ReturnTurn=-1 (not travelling).
            if (len(row) != 8 or any(type(row[i]) is not int for i in (2, 3, 4, 5, 7))
                    or not isinstance(row[1], str) or not row[1].strip()
                    or not isinstance(row[6], str) or not row[6].strip()
                    or (min(row[2:4]) < 0 and (row[2:4] != [-9999, -9999] or row[7] != -1))
                    or row[4] < 1 or row[5] < 0 or not -1 <= row[7] <= 62):
                raise ValueError("Malformed travelling spy")
            station(row[2], row[3], row[6], row[7])
            continue
        if (row[0] != "SPY" or len(row) not in (13, 14, 15, 16, 17, 18)
                or any(type(row[i]) is not int for i in (1, 3, 4, 9))
                or not isinstance(row[2], str) or not row[2].strip() or not isinstance(row[8], str)
                or row[1] < 0 or row[1] % 65536 in slots
                or type(row[7]) is not int or not isinstance(row[11], str)):
            raise ValueError("Malformed or duplicate spy")
        if ((row[5] is not None and (type(row[5]) is not int or row[5] < 1))
                or (row[6] is not None and (type(row[6]) is not int or row[6] < 0))
                or row[7] < 0 or not -1 <= row[9] <= 62 or not row[8].strip()
                or (row[12] == "in_transit" and (row[3:5] != [-9999, -9999] or row[9] != -1))
                or (row[12] != "in_transit" and min(row[3:5]) < 0)):
            raise ValueError("Invalid spy progress or host")
        station(row[3], row[4], row[8], row[9])
        if row[12] == "escaping":
            if escaping:
                raise ValueError("Multiple spies claim the active escape prompt")
            escaping = True
        if row[12] == "on_mission" and row[11] not in SPY_OPERATIONS:
            raise ValueError("Unidentified spy mission")
        if ((row[12] != "on_mission" and row[11] != "none")
                or (row[11] == "COUNTERSPY" and row[9] not in (-1, owner))
                or (row[9] == owner and row[11] in SPY_OPERATIONS and row[11] not in ("COUNTERSPY", "TRAVEL"))):
            raise ValueError("Spy mission conflicts with status or host")
        # Multiple spies may share a city, but two generations cannot
        # occupy the same local unit slot at one instant.
        slots.add(row[1] % 65536)
        if row[11] in EXCLUSIVE_SPY_OPERATIONS:
            assignment = (row[11], row[3], row[4])
            if assignment in occupied:
                raise ValueError("Duplicate exclusive spy mission on one plot")
            occupied.add(assignment)
        ops = _string_list(row[10])
        routes = _string_list(row[13]) if len(row) >= 14 else []
        unknown = _string_list(row[14]) if len(row) >= 15 else []
        if (row[12] not in ("idle", "escaping", "in_transit", "on_mission", "unknown")
                or (row[12] != "idle" and (ops or unknown)) or (routes and row[12] != "escaping")
                or len(set(routes)) != len(routes) or not set(routes).issubset(SPY_ESCAPE_DISTRICTS)
                or not set(ops + unknown) <= SPY_OPERATIONS.keys()
                or len(set(ops + unknown)) != len(ops) + len(unknown)):
            raise ValueError("Conflicting spy operations")
        if len(row) == 18 and row[17] is not None and type(row[17]) is not bool:
            raise ValueError("Invalid spy promotion eligibility")
        if len(row) >= 17:
            if row[16] is not None and (row[12] != "on_mission" or type(row[16]) is not int or row[16] < 0):
                raise ValueError("Invalid active mission end turn")
            if not isinstance(row[15], dict) or row[15].keys() != set(ops):
                raise ValueError("Missing spy destination")
        if len(row) >= 16:
            targets = row[15]
            if (not isinstance(targets, dict) or not set(ops) - {"TRAVEL"} <= targets.keys() <= set(ops)
                    or any(row[9] < 0 or (op == "COUNTERSPY") != (row[9] == owner) for op in targets if op != "TRAVEL")):
                raise ValueError("Unbound spy mission targets")
            for points in targets.values():
                if (not isinstance(points, list) or not points
                        or any(not isinstance(p, list) or len(p) != 2 or
                               any(type(v) is not int or v < 0 for v in p) for p in points)
                        or len(set(map(tuple, points))) != len(points)):
                    raise ValueError("Malformed spy mission targets")
            # Two idle agents may both see a free plot. An agent already
            # assigned there removes it from every other agent's choices.
            # GA133/152: a listening post blocks another listening
            # post at this site, but GAIN_SOURCES remains available.
            for op in EXCLUSIVE_SPY_OPERATIONS:
                offered.update((op, x, y) for x, y in targets.get(op, ()))
    if occupied & offered:
        raise ValueError("Occupied spy assignment still offered")


def parse_spies_response(lines: list[str]) -> list[SpyInfo | CapturedSpy]:
    spies = []
    version, records = decode_versioned_rows([line for line in lines if line not in _SPY_UNKNOWN_MARKERS], "SPY_JSON")
    owners = [r[1] for r in records if len(r) == 2 and r[0] == "SPY_OWNER"]
    owner = owners[0] if len(owners) == 1 and type(owners[0]) is int and 0 <= owners[0] < 64 else None
    captives = [r for r in records if r[0] == "CAPTIVE"]
    counts = [r for r in records if r[0] == "CAPTIVE_COUNT"]
    # Only v1 predates the captive census. A v2 roster must explicitly
    # report zero even when every local agent is travelling.
    if version == 2 or counts or captives:
        if owner is None or counts != [["CAPTIVE_COUNT", len(captives)]] or type(counts[0][1]) is not int:
            raise ValueError("Incomplete captive spy roster")
        seen = set()
        for row in captives:
            if (len(row) != 6 or any(type(row[i]) is not int or row[i] < 0 for i in (1, 2, 4, 5))
                    or max(row[1:3]) >= 64 or owner not in row[1:3] or row[1] == row[2]
                    or not isinstance(row[3], str) or not row[3].strip() or (row[1], row[4]) in seen):
                raise ValueError("Invalid captive spy")
            seen.add((row[1], row[4]))
            spies.append(CapturedSpy(*row[1:], owner))
        records = [r for r in records if r[0] not in ("CAPTIVE", "CAPTIVE_COUNT")]
    if any(r[0] == "SPY_OWNER" or (r[0] == "SPY" and len(r) >= 16) for r in records):
        if owner is None or sum(r[0] == "SPY_OWNER" for r in records) != 1:
            raise ValueError("Invalid or duplicate spy owner")
        _validate_spies(records, owner)
    for parts in records:
        if parts[0] == "OFFMAP_SPY":
            try:
                if len(parts) != 8:
                    continue
                spies.append(SpyInfo(
                    unit_id=None, unit_index=None, name=parts[1], x=int(parts[2]), y=int(parts[3]),
                    rank=int(parts[4]), xp=None, moves=None, city_name=parts[6], city_owner=int(parts[7]), local_player_id=owner,
                    available_ops=[], current_mission="TRAVEL", status="in_transit", return_turn=int(parts[5]),
                ))
            except (ValueError, TypeError, IndexError):
                continue
            continue
        if parts[0] != "SPY":
            continue
        parts = parts[1:]
        if len(parts) not in (12, 13, 14, 15, 16, 17):
            continue
        try:
            uid = int(parts[0])
            available_ops = _string_list(parts[9])
            current_mission = parts[10].strip()
            status_str = parts[11].strip()
            escape_routes = _string_list(parts[12]) if len(parts) >= 13 else []
            unknown_ops = _string_list(parts[13]) if len(parts) >= 14 else []
            spies.append(SpyInfo(
                unit_id=uid, unit_index=uid % 65536, name=parts[1], x=int(parts[2]), y=int(parts[3]),
                rank=None if parts[4] is None else int(parts[4]),
                xp=None if parts[5] is None else int(parts[5]), moves=_int(parts[6]), city_name=parts[7],
                city_owner=int(parts[8]), local_player_id=owner, available_ops=available_ops, current_mission=current_mission,
                is_escaping=status_str == "escaping", status=status_str, escape_routes=escape_routes, unknown_ops=unknown_ops,
                mission_targets=parts[14] if len(parts) >= 15 and owner is not None else {},
                mission_end_turn=parts[15] if len(parts) >= 16 else None,
                needs_promotion=parts[16] if len(parts) == 17 else None,
            ))
        except (ValueError, TypeError, IndexError, AttributeError):
            continue
    return spies


def build_spy_escape_route(unit_id: int, district_type: str, *, witness_token: str) -> str:
    district_type = district_type.strip().upper()
    if district_type not in SPY_ESCAPE_DISTRICTS:
        raise ValueError(f"Unknown spy escape route {district_type!r}; choose {', '.join(SPY_ESCAPE_DISTRICTS)}")
    return W_CORE + LUA_GAME_TERMINAL + "local scopeOK,scope=pcall(wScope)\n" + _spy_escape_context() + f"""
if not scopeOK or scope.owner~=me or not sameScope(scope) then print("ERR:ESCAPE_SCOPE_UNAVAILABLE");print("{SENTINEL}");return end
if escapeGate.status~="ACTIVE" then print("ERR:ESCAPE_GATE_UNAVAILABLE|No verified active escape notification");print("{SENTINEL}");return end
if escapeGate.id~={unit_id} then print("ERR:SPY_NOT_ESCAPING|Requested full identity is not the pending spy");print("{SENTINEL}");return end
local requested={json.dumps(district_type)}
local function selection()
 local routes,city,x,y=escapeRoutes(verifiedSpy({unit_id}))
 for _,route in ipairs(routes) do if route==requested then
  return {{owner=wInt(city:GetOwner(),0),city=wInt(city:GetID(),0),x=x,y=y,index=GameInfo.Districts[route].Index}}
 end end
end
local ok,chosen=pcall(selection)
if not ok or not chosen then print("ERR:ESCAPE_ROUTE_UNAVAILABLE|Spy identity, city or route changed");print("{SENTINEL}");return end
if not PlayerOperations or PlayerOperations.SET_ESCAPE_ROUTE==nil or PlayerOperations.PARAM_DISTRICT_TYPE==nil or type(UI.RequestPlayerOperation)~="function" then print("ERR:ESCAPE_COMMAND_UNAVAILABLE");print("{SENTINEL}");return end
if __civmcpSpyEscape~=nil and type(__civmcpSpyEscape)~="table" then print("ERR:ESCAPE_RECEIPT_UNAVAILABLE");print("{SENTINEL}");return end
__civmcpSpyEscape=__civmcpSpyEscape or {{}}
local prior=__civmcpSpyEscape[{unit_id}]
if prior and prior.handler then pcall(function() Events.UnitRemovedFromMap.Remove(prior.handler) end) end
local receipt={{token={json.dumps(witness_token)},id={unit_id},owner=me,route=requested,scope=scope,entered=false,complete=false}}
__civmcpSpyEscape[{unit_id}]=receipt
local function retire()
 pcall(function() Events.UnitRemovedFromMap.Remove(receipt.handler) end)
end
receipt.handler=function(owner,id)
 if type(__civmcpSpyEscape)~="table" or __civmcpSpyEscape[{unit_id}]~=receipt or not receipt.entered or owner~=me or id~={unit_id} then return end
 if sameScope(receipt.scope) then receipt.removed=true else receipt.scope_invalid=true end
 retire()
end
local armed=pcall(function() assert(Events.UnitRemovedFromMap.Add(receipt.handler)~=false) end)
if not armed then retire();print("ERR:ESCAPE_OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
-- The native operation carries only a district index. The active spy is implicit.
local valid=pcall(function()
 local now=selection()
 assert(now.owner==chosen.owner and now.city==chosen.city and now.x==chosen.x and now.y==chosen.y and now.index==chosen.index)
 local current=readEscapeGate()
 assert(current.status=="ACTIVE" and current.id==receipt.id and not gameTerminal(me))
 assert(UI.IsGameCoreBusy()==false and sameScope(scope))
end)
if not valid then retire();print("ERR:ESCAPE_CHOICE_CHANGED");print("{SENTINEL}");return end
local params={{[PlayerOperations.PARAM_DISTRICT_TYPE]=chosen.index}}
receipt.entered=true
local returned=UI.RequestPlayerOperation(me,PlayerOperations.SET_ESCAPE_ROUTE,params)
receipt.complete=returned==nil or returned==true
if receipt.complete and sameScope(scope) then
 local popup=ContextPtr:LookUpControl("/InGame/EspionageEscape")
 if popup then popup:SetHide(true) end
else retire() end
print("OK:SPY_ESCAPE_REQUESTED|{unit_id}|"..requested)
print("{SENTINEL}")
"""


def build_verify_spy_escape(unit_id: int, district_type: str, witness_token: str) -> str:
    return W_CORE + _spy_escape_context() + f"""
local receipt=type(__civmcpSpyEscape)=="table" and __civmcpSpyEscape[{unit_id}]
local lookupOK,current=pcall(function() return Players[me]:GetUnits():FindID({unit_id}) end)
local present=lookupOK and pcall(checkedSpy,current,{unit_id})
local removed=lookupOK and current==nil and receipt and receipt.removed==true
if not (present or removed) or not receipt or receipt.token~={json.dumps(witness_token)} or receipt.id~={unit_id} or receipt.owner~=me or receipt.route~={json.dumps(district_type)} or receipt.entered~=true or receipt.complete~=true or receipt.scope_invalid or not sameScope(receipt.scope) then print("SPY_ESCAPE_UNCONFIRMED|IDENTITY_OR_RECEIPT");print("{SENTINEL}");return end
local advanced=false
if escapeGate.status=="ACTIVE" and escapeGate.id~={unit_id} then
 advanced=pcall(function() verifiedSpy(escapeGate.id) end)
end
if (escapeGate.status=="NONE" or advanced) and UI.IsGameCoreBusy()==false and sameScope(receipt.scope) then
 pcall(function() Events.UnitRemovedFromMap.Remove(receipt.handler) end)
 print("SPY_ESCAPE_CONFIRMED|"..receipt.token.."|{unit_id}|"..receipt.route.."|gate:"..escapeGate.status.."|next:"..(escapeGate.id or "none").."|entity:"..(present and "present" or "removed_event"))
else print("SPY_ESCAPE_UNCONFIRMED|GATE_"..escapeGate.status) end
print("{SENTINEL}")
"""


def confirm_spy_escape(rows: list[str], unit_id: int, route: str, token: str) -> str | None:
    if any(s.startswith(("SPY_ESCAPE_UNCONFIRMED|", "ERR:")) for s in rows):
        return None
    rows = [row.split("|") for row in rows if row.startswith("SPY_ESCAPE_CONFIRMED|")]
    if len(rows) == 1 and len(rows[0]) == 7:
        row = rows[0]
        expected = [token, str(unit_id), route]
        next_id = row[5].removeprefix("next:")
        resolved = (row[4:6] == ["gate:NONE", "next:none"] or
                    (row[4] == "gate:ACTIVE" and row[5].startswith("next:") and next_id.isdigit() and int(next_id) != unit_id))
        if row[1:4] == expected and resolved and row[6] in ("entity:present", "entity:removed_event"):
            return f"ESCAPE_ROUTE_CONFIRMED|spy:{row[2]}|{row[3]}|{row[6]}|Escape-choice gate for this spy resolved; travel and survival outcome not measured."
    return None
