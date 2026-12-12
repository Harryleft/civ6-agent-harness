from __future__ import annotations

import json

from civ_mcp.lua._helpers import SENTINEL, _int
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows
from civ_mcp.lua._query_lib import LUA_NOTIFICATION_IDS
from civ_mcp.lua.models import CapturedSpy, SpyInfo
from civ_mcp.lua.spy_roster import SPY_ROSTER
from civ_mcp.operations import SPY_ESCAPE_DISTRICTS

SPY_OPERATIONS = {
    name: "UNITOPERATION_SPY_" + ("TRAVEL_NEW_CITY" if name == "TRAVEL" else name)
    for name in (
        "TRAVEL", "COUNTERSPY", "GAIN_SOURCES", "SIPHON_FUNDS", "STEAL_TECH_BOOST",
        "SABOTAGE_PRODUCTION", "DISRUPT_ROCKETRY", "GREAT_WORK_HEIST", "RECRUIT_PARTISANS",
        "NEUTRALIZE_GOVERNOR", "FABRICATE_SCANDAL", "LISTENING_POST", "FOMENT_UNREST", "BREACH_DAM", "ZOMBIFY",
    )
}

_RANK_NAMES = {1: "Recruit", 2: "Agent", 3: "Special Agent", 4: "Senior Agent"}


def _spy_escape_context() -> str:
    routes = ",".join(json.dumps(name) for name in SPY_ESCAPE_DISTRICTS)
    return LUA_NOTIFICATION_IDS + r'''
local me=Game.GetLocalPlayer()
local escapeGate={status="UNKNOWN"}
local gateOK,gate=pcall(function()
 local escapeType=EndTurnBlockingTypes and EndTurnBlockingTypes.ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE
 if type(escapeType)~="number" or escapeType==0 then error("escape blocker enum unknown") end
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
   if type(blocking)~="number" then error("notification blocker unknown") end
   if blocking==escapeType then active=true end
  end
 end
 if not active then return {status="NONE"} end
 local id=Players[me]:GetDiplomacy():GetNextEscapingSpyID()
 if type(id)~="number" or id<0 or id%1~=0 then error("escaping identity unknown") end
 return {status="ACTIVE",id=id}
end)
if gateOK then escapeGate=gate end
local function verifiedSpy(id)
 local spy=Players[me]:GetUnits():FindID(id)
 if not spy or spy:GetID()~=id or spy:GetOwner()~=me then error("full spy identity unavailable") end
 local info=GameInfo.Units[spy:GetType()]
 if not info or info.UnitType~="UNIT_SPY" then error("not a spy") end
 return spy
end
local function escapeScope()
 local owner=Game.GetLocalPlayer()
 return {owner,PlayerConfigurations[owner]:GetCivilizationTypeName(),
         GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),Game.GetCurrentGameTurn()}
end
local function sameEscapeScope(expected)
 local ok,current=pcall(escapeScope)
 return ok and expected and current[1]==expected[1] and current[2]==expected[2]
        and current[3]==expected[3] and current[4]==expected[4]
end
local function escapeRoutes(spy)
 local x,y=spy:GetX(),spy:GetY()
 if type(x)~="number" or type(y)~="number" or x<0 or y<0 then error("spy city unavailable") end
 local city=Cities.GetPlotPurchaseCity(x,y)
 if not city then error("spy city unavailable") end
 local districts=city:GetDistricts()
 local names={__ESCAPE_DISTRICTS__}
 local routes={}
 for _,name in ipairs(names) do
  local row=GameInfo.Districts[name]
  if not row or type(row.Index)~="number" then error("escape district definition unavailable") end
  local available=name=="DISTRICT_CITY_CENTER" or districts:HasDistrict(row.Index,true,true)
  if type(available)~="boolean" then error("escape route availability unknown") end
  if available then table.insert(routes,name) end
 end
 return routes
end
'''.replace("__ESCAPE_DISTRICTS__", routes)


_CAPTIVES = """
if Game.GetPlayers then
 local count=0
 local ours=Players[me]:GetDiplomacy()
 for _,p in ipairs(Game.GetPlayers()) do
  local holder=p:GetID()
  if holder==me or (p:IsMajor()==true and ours:HasMet(holder)==true) then
   local dip=p:GetDiplomacy()
   local n=dip:GetNumSpiesCaptured()
   assert(n>=0 and n==math.floor(n))
   for j=0,n-1 do
    local s=dip:GetNthCapturedSpy(holder,j)
    if holder==me or s.OwningPlayer==me then
     emit("CAPTIVE",s.OwningPlayer,holder,Locale.Lookup(s.Name),s.NameIndex,s.Level)
     count=count+1
    end
   end
  end
 end
 emit("CAPTIVE_COUNT",count)
end
"""


def build_get_spies_query() -> str:
    op_entries = ", ".join(
        f"{name}={json.dumps(key)}" for name, key in SPY_OPERATIONS.items()
    )
    sentinel = SENTINEL
    return LUA_JSON + _spy_escape_context() + SPY_ROSTER + f"""
local rows,emit=rowSink()
emit("SPY_OWNER",me)
if escapeGate.status=="UNKNOWN" then print("SPY_ESCAPE_QUERY_UNKNOWN") end
local escapeMatched=false
local SPY_OPS = {{{op_entries}}}
-- A targetless travel probe can be false even when the city-specific request is legal.
local function canTravel(spy, hash, station)
    local diplo = Players[me]:GetDiplomacy()
    for id=0,62 do
        local p = Players[id]
        if id==me or (p and p:IsAlive() and diplo:HasMet(id)==true) then
            for _, city in p:GetCities():Members() do
                local x,y = city:GetX(), city:GetY()
                local here = station and station:GetOwner()==id and station:GetID()==city:GetID()
                if not here and (id==me or PlayersVisibility[me]:IsRevealed(x,y)==true) then
                    local params = {{[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}}
                    if UnitManager.CanStartOperation(spy,hash,Map.GetPlot(x,y),params)==true then return true end
                end
            end
        end
    end
    return false
end
for i, u in Players[me]:GetUnits():Members() do
    local entry = GameInfo.Units[u:GetType()]
    if entry and entry.UnitType == "UNIT_SPY" then
        local ok_spy, err_spy = pcall(function()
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
            local currentOp = "none"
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
                end
                if not (escapeGate.status=="ACTIVE" and uid==escapeGate.id) then
                    local ok_op, opIdx = pcall(function() return u:GetSpyOperation() end)
                    if ok_op and opIdx and opIdx >= 0 then
                        local row = GameInfo.UnitOperations[opIdx]
                        if row and type(row.OperationType)=="string" then
                            currentOp = row.OperationType:gsub("UNITOPERATION_SPY_", ""):gsub("UNITOPERATION_", "")
                        end
                        status = "on_mission"
                    elseif ok_op and opIdx==-1 then
                        for opName, key in pairs(SPY_OPS) do
                            local ok,can=pcall(function()
                                local op=GameInfo.UnitOperations[key]
                                if not op then return false end
                                if opName=="TRAVEL" then return canTravel(u,op.Hash,pCity) end
                                if not pCity or (opName=="COUNTERSPY")~=(cityOwner==me) then return false end
                                local allowed,result=UnitManager.CanStartOperation(u,op.Hash,Map.GetPlot(pCity:GetX(),pCity:GetY()),false,true)
                                if allowed~=true then return allowed end
                                local indices=result and result[UnitOperationResults.PLOTS]
                                local count=0
                                if indices~=nil then count=_denseLen(indices) end
                                if count==nil then return nil end
                                if opName=="COUNTERSPY" and count==0 then return false end
                                -- Only targetless missions use the station center. The spy may stand on another plot.
                                local points,seen=A(),{{}}
                                if count==0 then points[1]=A({{pCity:GetX(),pCity:GetY()}}) end
                                for _,idx in ipairs(indices or {{}}) do
                                    if type(idx)~="number" or idx<0 or idx%1~=0 or seen[idx] then return nil end
                                    seen[idx]=true
                                    local plot=Map.GetPlotByIndex(idx)
                                    local station=plot and Cities.GetPlotPurchaseCity(plot)
                                    if not station or station:GetOwner()~=cityOwner or station:GetID()~=pCity:GetID() then return nil end
                                    points[#points+1]=A({{plot:GetX(),plot:GetY()}})
                                end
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
            emit("SPY", uid, name, x, y, rank, xp, moves, cityName, cityOwner, A(availOps), currentOp, status, A(routeList), A(unknownOps), targets)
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
{_CAPTIVES}print("SPY_JSON|"..encode({{schema_version=2,row_count=#rows,rows=rows}}))
print("{sentinel}")
"""


_SPY_UNKNOWN_MARKERS = {"SPY_ESCAPE_QUERY_UNKNOWN", "SPY_TRAVEL_QUERY_UNKNOWN", "SPY_ONMAP_QUERY_UNKNOWN"}


def _string_list(value):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("Malformed spy string array")
    return value


def _validate_spies(records, owner):
    ids = set()
    for row in records:
        if row[0] == "SPY_OWNER":
            continue
        if row[0] == "OFFMAP_SPY":
            # The native reader omits ReturnTurn=-1 (not travelling).
            if (len(row) != 8 or any(type(row[i]) is not int for i in (2, 3, 4, 5, 7))
                    or not isinstance(row[1], str) or not row[1].strip()
                    or not isinstance(row[6], str) or row[4] < 1 or row[5] < 0 or not -1 <= row[7] <= 62):
                raise ValueError("Malformed travelling spy")
            continue
        if (row[0] != "SPY" or len(row) not in (13, 14, 15, 16)
                or any(type(row[i]) is not int for i in (1, 3, 4, 9))
                or not isinstance(row[2], str) or not row[2].strip() or not isinstance(row[8], str)
                or row[1] < 0 or row[1] in ids
                or type(row[7]) not in (int, float) or not isinstance(row[11], str)):
            raise ValueError("Malformed or duplicate spy")
        if ((row[5] is not None and (type(row[5]) is not int or row[5] < 1))
                or (row[6] is not None and (type(row[6]) is not int or row[6] < 0))
                or row[7] < 0 or not -1 <= row[9] <= 62
                or (row[12] != "in_transit" and min(row[3:5]) < 0)):
            raise ValueError("Invalid spy progress or host")
        if ((row[12] != "on_mission" and row[11] != "none")
                or (row[11] == "COUNTERSPY" and row[9] not in (-1, owner))
                or (row[9] == owner and row[11] in SPY_OPERATIONS and row[11] not in ("COUNTERSPY", "TRAVEL"))):
            raise ValueError("Spy mission conflicts with status or host")
        ids.add(row[1])
        ops = _string_list(row[10])
        routes = _string_list(row[13]) if len(row) >= 14 else []
        unknown = _string_list(row[14]) if len(row) >= 15 else []
        if (row[12] not in ("idle", "escaping", "in_transit", "on_mission", "unknown")
                or (row[12] != "idle" and (ops or unknown)) or (routes and row[12] != "escaping")
                or len(set(routes)) != len(routes) or not set(routes).issubset(SPY_ESCAPE_DISTRICTS)
                or len(set(ops + unknown)) != len(ops) + len(unknown)):
            raise ValueError("Conflicting spy operations")
        if len(row) == 16:
            targets = row[15]
            if (not isinstance(targets, dict) or targets.keys() != set(ops) - {"TRAVEL"}
                    or not targets.keys() <= SPY_OPERATIONS.keys()
                    or any(row[9] < 0 or (op == "COUNTERSPY") != (row[9] == owner) for op in targets)):
                raise ValueError("Unbound spy mission targets")
            for points in targets.values():
                if (not isinstance(points, list) or not points
                        or any(not isinstance(p, list) or len(p) != 2 or
                               any(type(v) is not int or v < 0 for v in p) for p in points)
                        or len(set(map(tuple, points))) != len(points)):
                    raise ValueError("Malformed spy mission targets")


def parse_spies_response(lines: list[str]) -> list[SpyInfo | CapturedSpy]:
    spies = []
    records = decode_rows([line for line in lines if line not in _SPY_UNKNOWN_MARKERS], "SPY_JSON")
    owners = [r[1] for r in records if len(r) == 2 and r[0] == "SPY_OWNER"]
    owner = owners[0] if len(owners) == 1 and type(owners[0]) is int and 0 <= owners[0] < 64 else None
    captives = [r for r in records if r[0] == "CAPTIVE"]
    counts = [r for r in records if r[0] == "CAPTIVE_COUNT"]
    if counts or captives:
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
    if any(r[0] == "SPY_OWNER" or (r[0] == "SPY" and len(r) == 16) for r in records):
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
        if len(parts) not in (12, 13, 14, 15):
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
                mission_targets=parts[14] if len(parts) == 15 and owner is not None else {},
            ))
        except (ValueError, TypeError, IndexError, AttributeError):
            continue
    return spies


def build_spy_escape_route(unit_id: int, district_type: str, *, witness_token: str) -> str:
    district_type = district_type.strip().upper()
    if district_type not in SPY_ESCAPE_DISTRICTS:
        raise ValueError(f"Unknown spy escape route {district_type!r}; choose {', '.join(SPY_ESCAPE_DISTRICTS)}")
    return _spy_escape_context() + f"""
if escapeGate.status~="ACTIVE" then print("ERR:ESCAPE_GATE_UNAVAILABLE|No verified active escape notification");print("{SENTINEL}");return end
if escapeGate.id~={unit_id} then print("ERR:SPY_NOT_ESCAPING|Requested full identity is not the pending spy");print("{SENTINEL}");return end
local requested={json.dumps(district_type)}
local ok,available=pcall(function()
 local spy=verifiedSpy({unit_id})
 for _,route in ipairs(escapeRoutes(spy)) do if route==requested then return true end end
 return false
end)
if not ok or available~=true then print("ERR:ESCAPE_ROUTE_UNAVAILABLE|Spy identity, city or route changed");print("{SENTINEL}");return end
if not PlayerOperations or PlayerOperations.SET_ESCAPE_ROUTE==nil or PlayerOperations.PARAM_DISTRICT_TYPE==nil or type(UI.RequestPlayerOperation)~="function" then print("ERR:ESCAPE_COMMAND_UNAVAILABLE");print("{SENTINEL}");return end
if __civmcpSpyEscape~=nil and type(__civmcpSpyEscape)~="table" then print("ERR:ESCAPE_RECEIPT_UNAVAILABLE");print("{SENTINEL}");return end
__civmcpSpyEscape=__civmcpSpyEscape or {{}}
local scopeOK,scope=pcall(escapeScope)
if not scopeOK then print("ERR:ESCAPE_SCOPE_UNAVAILABLE");print("{SENTINEL}");return end
local prior=__civmcpSpyEscape[{unit_id}]
if prior and prior.handler then pcall(function() Events.UnitRemovedFromMap.Remove(prior.handler) end) end
local receipt={{token={json.dumps(witness_token)},id={unit_id},owner=me,route=requested,scope=scope,entered=false,complete=false}}
__civmcpSpyEscape[{unit_id}]=receipt
local function retire()
 pcall(function() Events.UnitRemovedFromMap.Remove(receipt.handler) end)
end
receipt.handler=function(owner,id)
 if type(__civmcpSpyEscape)~="table" or __civmcpSpyEscape[{unit_id}]~=receipt or not receipt.entered or owner~=me or id~={unit_id} then return end
 if sameEscapeScope(receipt.scope) then receipt.removed=true else receipt.scope_invalid=true end
 retire()
end
local armed=pcall(function() Events.UnitRemovedFromMap.Add(receipt.handler) end)
if not armed then retire();print("ERR:ESCAPE_OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
local params={{[PlayerOperations.PARAM_DISTRICT_TYPE]=GameInfo.Districts[requested].Index}}
receipt.entered=true
UI.RequestPlayerOperation(me,PlayerOperations.SET_ESCAPE_ROUTE,params)
receipt.complete=true
local popup=ContextPtr:LookUpControl("/InGame/EspionageEscape")
if popup then popup:SetHide(true) end
print("OK:SPY_ESCAPE_REQUESTED|{unit_id}|"..requested)
print("{SENTINEL}")
"""


def build_verify_spy_escape(unit_id: int, district_type: str, witness_token: str) -> str:
    return _spy_escape_context() + f"""
local receipt=type(__civmcpSpyEscape)=="table" and __civmcpSpyEscape[{unit_id}]
local present=pcall(function() verifiedSpy({unit_id}) end)
local lookupOK,current=pcall(function() return Players[me]:GetUnits():FindID({unit_id}) end)
local removed=lookupOK and current==nil and receipt and receipt.removed==true
if not (present or removed) or not receipt or receipt.token~={json.dumps(witness_token)} or receipt.id~={unit_id} or receipt.owner~=me or receipt.route~={json.dumps(district_type)} or receipt.entered~=true or receipt.complete~=true or receipt.scope_invalid or not sameEscapeScope(receipt.scope) then print("SPY_ESCAPE_UNCONFIRMED|IDENTITY_OR_RECEIPT");print("{SENTINEL}");return end
local advanced=false
if escapeGate.status=="ACTIVE" and escapeGate.id~={unit_id} then
 advanced=pcall(function() verifiedSpy(escapeGate.id) end)
end
if escapeGate.status=="NONE" or advanced then
 pcall(function() Events.UnitRemovedFromMap.Remove(receipt.handler) end)
 print("SPY_ESCAPE_CONFIRMED|"..receipt.token.."|{unit_id}|"..receipt.route.."|gate:"..escapeGate.status.."|next:"..(escapeGate.id or "none").."|entity:"..(present and "present" or "removed_event"))
else print("SPY_ESCAPE_UNCONFIRMED|GATE_"..escapeGate.status) end
print("{SENTINEL}")
"""


def confirm_spy_escape(rows: list[str], unit_id: int, route: str, token: str) -> str | None:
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
