from __future__ import annotations

import math
import re

from civ_mcp.lua._helpers import (
    LUA_GAME_TERMINAL,
    SENTINEL,
    _LUA_FMT_FLAT,
    _LUA_FMT_Y,
    _LUA_YIELD_LABELS,
    _lua_get_unit,
)
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, decode_versioned_rows, valid_cells
from civ_mcp.lua._query_lib import LUA_DENSE_LEN, LUA_INT, LUA_RELIGION_NAME, LUA_TRADE_PATH, LUA_TRADER_ROUTES
from civ_mcp.lua.models import TradeDestination, TraderInfo, TradeRouteStatus


_TRADE_CONTEXT = LUA_RELIGION_NAME + r"""
local tm = Game.GetTradeManager()
local function routeFlag(fn)
    local ok,flag=pcall(fn)
    if ok and type(flag)=="boolean" then return flag end
end
local function routeFacts(player, city)
    local domestic = player == me
    local owner, cityState, quest = "Domestic", false, false
    if not domestic then
        owner = "Player " .. player
        local ok, name = pcall(function()
            return Locale.Lookup(PlayerConfigurations[player]:GetCivilizationShortDescription())
        end)
        if ok and type(name) == "string" and name ~= "" then owner = name end
    end
    if not domestic then
        cityState=routeFlag(function() return Players[player]:GetInfluence():CanReceiveInfluence() end)
        if cityState==nil then quest=nil
        elseif cityState then
            quest=routeFlag(function()
                local index=GameInfo.Quests["QUEST_SEND_TRADE_ROUTE"].Index
                assert(integer(index) and index>=0)
                return Game.GetQuestsManager():HasActiveQuestFromPlayer(me,player,index)
            end)
        end
    end
    local tradingPost=routeFlag(function() return city:GetTrade():HasActiveTradingPost(me) end)
    return domestic, owner, cityState, quest, tradingPost
end
local function routeReligion(city)
    local ok, id = pcall(function() return city:GetReligion():GetMajorityReligion() end)
    if not ok or not integer(id) or id < -1 then return nil, "" end
    local name = ""
    if id >= 0 then name = foundedReligionName(id) end
    return id, name
end
local function routePressure(side, originPlayer, originID, player, destinationID, religion)
    if religion == nil then return nil end
    if religion < 0 then return 0 end
    local ok, value = pcall(function()
        local method = tm["Calculate" .. side .. "ReligiousPressureFromPotentialRoute"]
        if type(destinationID) == "function" then destinationID = destinationID() end
        return method(tm, originPlayer, originID, player, destinationID, religion)
    end)
    if ok and type(value) == "number" then return value end
    return nil
end
"""


def build_trade_routes_query() -> str:
    return (LUA_JSON + LUA_INT + LUA_DENSE_LEN + LUA_TRADER_ROUTES + _LUA_YIELD_LABELS + "\n" + _LUA_FMT_Y + r"""
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local pTrade = Players[me]:GetTrade()
local cap = pTrade:GetOutgoingRouteCapacity()
""" + _TRADE_CONTEXT + r"""
local function movesAvailable(unit)
    local moves=unit:GetMovesRemaining()
    if type(moves)=="number" and moves>=0 and moves<math.huge then return moves>0 end
    return nil
end
-- The grant belongs to the trader. Proximity alone cannot establish immunity.
local function plunderProtection(unit,x,y)
    local ok,value=pcall(function()
        local abilities=unit:GetAbility():GetAbilities()
        assert(_denseLen(abilities))
        local land,sea=false,false
        for _,id in ipairs(abilities) do
            assert(integer(id))
            local name=GameInfo.UnitAbilities[id].UnitAbilityType
            assert(type(name)=="string" and name~="")
            if name=="ABILITY_TRADER_PROTECTED_BY_MANDEKALU" then land=true end
            if name=="ABILITY_TRADER_PROTECTED_BY_BIREME" then sea=true end
        end
        if not land and not sea then return "none" end
        local water=Map.GetPlot(x,y):IsWater()
        assert(type(water)=="boolean" and unit:GetX()==x and unit:GetY()==y)
        if water and sea then return "bireme_sea" end
        if not water and land then return "mandekalu_land" end
        return "none"
    end)
    if ok then return value end
end
-- Take one census. Two enumerations can disagree even at equal counts.
local traderUIDs,order = {},{}
local rosterKnown=pcall(function()
    for _,unit in Players[me]:GetUnits():Members() do
        local info = GameInfo.Units[unit:GetType()]
        assert(info and type(info.MakeTradeRoute)=="boolean")
        if info.MakeTradeRoute then
            local tid,x,y=unit:GetID(),unit:GetX(),unit:GetY()
            assert(unit:GetOwner()==me and integer(tid) and tid>=0 and not traderUIDs[tid])
            assert(integer(x) and integer(y) and x>=0 and y>=0)
            traderUIDs[tid]={x=x,y=y,moves=movesAvailable(unit),protected=plunderProtection(unit,x,y)}
            order[#order+1]=tid
        end
    end
end)
local routedTraders,seenGhosts = {},{}
local activeCount = 0
local ghostCount = 0
local function recordRoute(city,r)
    assert(city:GetOwner()==me)
    checkRoute(me,city,r)
    local tid = r.TraderUnitID
    local trader = traderUIDs[tid]
    if not trader then
        local key = tid .. "_" .. r.DestinationCityPlayer .. "_" .. r.DestinationCityID
        if seenGhosts[key] then return end
        seenGhosts[key] = true
        ghostCount = ghostCount + 1
    else
        local previous = routedTraders[tid]
        if previous then
            assert(previous.OriginCityID==r.OriginCityID and previous.DestinationCityPlayer==r.DestinationCityPlayer
                   and previous.DestinationCityID==r.DestinationCityID)
            return
        end
        routedTraders[tid] = r
        activeCount = activeCount + 1
        local origName = Locale.Lookup(city:GetName())
        local destCity = Players[r.DestinationCityPlayer]:GetCities():FindID(r.DestinationCityID)
        assert(destCity and destCity:GetID()==r.DestinationCityID and destCity:GetOwner()==r.DestinationCityPlayer)
        local destName = Locale.Lookup(destCity:GetName())
        local isDom, ownerName, isCS, hasQ, hasTP = routeFacts(r.DestinationCityPlayer, destCity)
        local majRel, relOut = routeReligion(city)
        local pOut = routePressure("Destination", r.OriginCityPlayer, r.OriginCityID, r.DestinationCityPlayer, r.DestinationCityID, majRel)
        local destRel, relIn = routeReligion(destCity)
        local pIn = routePressure("Origin", r.OriginCityPlayer, r.OriginCityID, r.DestinationCityPlayer, r.DestinationCityID, destRel)
        local oy = fmtY(r.OriginYields)
        local dy = fmtY(r.DestinationYields)
        emit("ROUTE", tid, origName, destName, ownerName, isDom, isCS, hasQ, hasTP, pOut, relOut, pIn, relIn, oy, dy, trader.x, trader.y, trader.moves, trader.protected)
    end
end
for _, city in Players[me]:GetCities():Members() do
    local ok=pcall(function()
        local routes = city:GetTrade():GetOutgoingRoutes()
        assert(type(routes)=="table")
        for _, route in pairs(routes) do recordRoute(city,route) end
    end)
    if not ok then rosterKnown=false end
end
for _,uid in ipairs(order) do
    local trader=traderUIDs[uid]
    if not routedTraders[uid] then emit("IDLE_TRADER",uid,trader.x..","..trader.y,trader.moves,trader.protected) end
end
emit("TRADE_STATUS", cap, activeCount, ghostCount, rosterKnown, pTrade:GetNumOutgoingRoutes(), #order)
print("TRADE_ROUTES_JSON|"..encode({schema_version=2,row_count=#rows,rows=rows}))
print("{SENTINEL}")
""").replace("{SENTINEL}", SENTINEL)


def build_trade_destinations_query(unit_index: int) -> str:
    return (LUA_JSON + LUA_INT + LUA_TRADER_ROUTES + LUA_TRADE_PATH + LUA_GAME_TERMINAL + f"""
local rows,emit=rowSink()
local destRows,emitDest=rowSink()
local function nativeBoolean(value)
    if type(value) ~= "boolean" then error("Native boolean is unknown") end
    return value
end
local function collectDestinations()
local me = Game.GetLocalPlayer()
if gameTerminal(me) then return "UNAVAILABLE", "GAME_OVER" end
local turn = Game.GetCurrentGameTurn()
assert(integer(turn) and turn>=0)
local unit = UnitManager.GetUnit(me, {unit_index % 65536})
if unit == nil then return "UNAVAILABLE", "Trader no longer exists" end
if {unit_index} >= 65536 and unit:GetID() ~= {unit_index} then return "UNAVAILABLE", "Trader identity changed" end
assert(unit:GetOwner()==me and integer(unit:GetID()) and unit:GetID()>=0 and unit:GetID()%65536=={unit_index % 65536})
local uid,unitType = unit:GetID(),unit:GetType()
local unitInfo = GameInfo.Units[unitType]
if not nativeBoolean(unitInfo.MakeTradeRoute) then return "UNAVAILABLE", "Unit is not a trader" end
local moves = unit:GetMovesRemaining()
if type(moves) ~= "number" or moves<0 or moves~=moves or math.abs(moves)==math.huge then error("Trader movement unknown") end
for _,route in ipairs(routesFor(me)) do
    if route.TraderUnitID==unit:GetID() then return "UNAVAILABLE", "Trader already has a trade route" end
end
if moves <= 0 then return "UNAVAILABLE", "Trader has no moves" end
local playerTrade = Players[me]:GetTrade()
local used,cap=playerTrade:GetNumOutgoingRoutes(),playerTrade:GetOutgoingRouteCapacity()
assert(integer(used) and used>=0 and integer(cap) and cap>=0)
if used >= cap then return "UNAVAILABLE", "Trade route capacity is full" end
local opInfo = GameInfo.UnitOperations["UNITOPERATION_MAKE_TRADE_ROUTE"]
if opInfo == nil then error("Trade operation unavailable") end
local opHash = opInfo.Hash
assert(integer(opHash))
local ux, uy = unit:GetX(), unit:GetY()
assert(integer(ux) and ux>=0 and integer(uy) and uy>=0)
{_TRADE_CONTEXT}
{_LUA_YIELD_LABELS}
{_LUA_FMT_FLAT}
local origCity = CityManager.GetCityAt(ux, uy)
if not origCity or origCity:GetOwner() ~= me then return "UNAVAILABLE", "Trader must stand in its own city" end
local origCID = origCity:GetID()
assert(integer(origCID) and origCID>=0 and ux==origCity:GetX() and uy==origCity:GetY())
local majRel, relName = routeReligion(origCity)
local function enrichDest(i, city, cx, cy, repeatRoute)
    local isDom, civ, isCS, hasQ, hasTP = routeFacts(i, city)
    local function destinationID() return city:GetID() end
    local pOut = routePressure("Destination", me, origCID, i, destinationID, majRel)
    local destRel, relIn = routeReligion(city)
    local pIn = routePressure("Origin", me, origCID, i, destinationID, destRel)
    local oy, dy
    pcall(function()
        local y1 = tm:CalculateOriginYieldsFromPotentialRoute(me, origCID, i, city:GetID())
        local y2 = tm:CalculateOriginYieldsFromPath(me, origCID, i, city:GetID())
        local y3 = tm:CalculateOriginYieldsFromModifiers(me, origCID, i, city:GetID())
        oy = fmtFlat(sumFlat(y1, y2, y3, i ~= me and me or nil))
    end)
    pcall(function()
        local d1 = tm:CalculateDestinationYieldsFromPotentialRoute(me, origCID, i, city:GetID())
        local d2 = tm:CalculateDestinationYieldsFromPath(me, origCID, i, city:GetID())
        local d3 = tm:CalculateDestinationYieldsFromModifiers(me, origCID, i, city:GetID())
        dy = fmtFlat(sumFlat(d1, d2, d3, i ~= me and i or nil))
    end)
    emitDest("TDEST", Locale.Lookup(city:GetName()), civ, cx .. "," .. cy, isDom, isCS, hasQ, hasTP, pOut, relName, pIn, relIn, oy, dy, repeatRoute)
end
local diplo = Players[me]:GetDiplomacy()
local visibility = PlayersVisibility[me]
local reviewed = {{}}
for i = 0, 62 do
    local player = Players[i]
    if player and nativeBoolean(player:IsAlive()) and (i == me or nativeBoolean(diplo:HasMet(i))) then
        for _, city in player:GetCities():Members() do
            local cx, cy = city:GetX(), city:GetY()
            assert(integer(cx) and cx>=0 and integer(cy) and cy>=0)
            local cid=city:GetID()
            assert(city:GetOwner()==i and integer(cid) and cid>=0)
            if not (i == me and cid == origCID) and nativeBoolean(visibility:IsRevealed(cx, cy)) then
                local tParams = tradeParams(cx,cy,ux,uy)
                if nativeBoolean(UnitManager.CanStartOperation(unit, opHash, nil, tParams)) then
                    local permitted,repeatRoute=tradeRoutePermission(tm,unit,me,origCID,i,cid)
                    if permitted and tradePath(tm,me,origCID,ux,uy,i,cid,cx,cy) then
                        reviewed[#reviewed+1]={{city=city,owner=i,id=cid,x=cx,y=cy,repeatRoute=repeatRoute}}
                        enrichDest(i, city, cx, cy, repeatRoute)
                    end
                end
            end
        end
    end
end
-- A preview is not a reservation. Re-read the shared facts even for an
-- empty list, so a stale trader is not reported as having no destinations.
for _,d in ipairs(reviewed) do
    -- Later city/yield reads can revoke an earlier candidate without changing
    -- trader identity, movement or route capacity. Do not publish that stale choice.
    assert(nativeBoolean(UnitManager.CanStartOperation(unit, opHash, nil, tradeParams(d.x,d.y,ux,uy))))
    local permitted,repeatRoute=tradeRoutePermission(tm,unit,me,origCID,d.owner,d.id)
    assert(permitted and repeatRoute==d.repeatRoute)
    assert(tradePath(tm,me,origCID,ux,uy,d.owner,d.id,d.x,d.y))
    assert(d.city:GetOwner()==d.owner and d.city:GetID()==d.id and d.city:GetX()==d.x and d.city:GetY()==d.y)
    assert(Players[d.owner]:IsAlive()==true and (d.owner==me or diplo:HasMet(d.owner)==true))
    assert(visibility:IsRevealed(d.x,d.y)==true)
end
local current=UnitManager.GetUnit(me,{unit_index % 65536})
assert(current:GetID()==uid and current:GetOwner()==me and current:GetType()==unitType)
assert(current:GetX()==ux and current:GetY()==uy and current:GetMovesRemaining()==moves)
local origin=CityManager.GetCityAt(ux,uy)
assert(origin:GetOwner()==me and origin:GetID()==origCID and origin:GetX()==ux and origin:GetY()==uy)
local trade=Players[me]:GetTrade()
assert(trade:GetNumOutgoingRoutes()==used and trade:GetOutgoingRouteCapacity()==cap)
for _,route in ipairs(routesFor(me)) do assert(route.TraderUnitID~=uid) end
assert(Game.GetLocalPlayer()==me and Game.GetCurrentGameTurn()==turn and not gameTerminal(me))
return #destRows > 0 and "AVAILABLE" or "EMPTY", ""
end
local ok, status, reason = pcall(collectDestinations)
if not ok then
    emit("TDEST_STATUS", "UNKNOWN", "Native candidate facts could not be read; no destinations returned", 0, {unit_index})
else
    emit("TDEST_STATUS", status, reason, #destRows, {unit_index})
    for _, row in ipairs(destRows) do rows[#rows+1]=row end
end
print("TRADE_DESTINATIONS_JSON|"..encode({{schema_version=1,rows=rows}}))
print("{{SENTINEL}}")
""").replace("{SENTINEL}", SENTINEL)


def _parse_compact_yields(s: str | None) -> str | None:
    if not s:
        return s
    _names = {
        "F": "Food",
        "P": "Prod",
        "G": "Gold",
        "S": "Sci",
        "C": "Cul",
        "A": "Faith",
    }
    totals: dict[str, float] = {}
    cursor = 0
    for match in re.finditer(r"([FPGSCA])([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)", s):
        if match.start() != cursor:
            raise ValueError("Malformed trade yield")
        cursor = match.end()
        letter, num = match.groups()
        totals[letter] = totals.get(letter, 0) + float(num)
        if not math.isfinite(totals[letter]):
            raise ValueError("Invalid trade yield total")
    if cursor != len(s):
        raise ValueError("Malformed trade yield")
    parts = []
    for letter in "FPGSCA":
        if letter in totals:
            val = totals[letter]
            if val == int(val):
                parts.append(f"{_names[letter]}:{int(val)}")
            else:
                parts.append(f"{_names[letter]}:{val}")
    return " ".join(parts)


def _flag(value) -> bool:
    if type(value) is not bool:
        raise ValueError("Malformed native boolean")
    return value


def _pressure(value) -> float | None:
    return float(value) if value not in ("", None) else None


def _xy(value: str) -> tuple[int, int]:
    if not re.fullmatch(r"[0-9]+,[0-9]+", value):
        raise ValueError("Malformed trade coordinates")
    x, y = value.split(",")
    return int(x), int(y)


def _trade_facts(parts: list, start: int) -> dict:
    domestic, city_state, quest = parts[start:start + 3]
    labels = parts[2:5] if start == 5 else parts[1:3]
    if not all(v.strip() for v in labels):
        raise ValueError("Missing trade endpoint or owner")
    if not domestic and labels[-1] == "Domestic":
        raise ValueError("Conflicting international route owner")
    if (domestic and city_state) or (quest and city_state is not True):
        raise ValueError("Inconsistent trade quest or city-state identity")
    return {
        "is_domestic": _flag(parts[start]),
        "is_city_state": parts[start + 1],
        "has_quest": parts[start + 2],
        "has_trading_post": parts[start + 3],
        "pressure_out": _pressure(parts[start + 4]),
        "religion_out": parts[start + 5],
        "pressure_in": _pressure(parts[start + 6]),
        "religion_in": parts[start + 7],
        "origin_yields": _parse_compact_yields(parts[start + 8]),
        "dest_yields": _parse_compact_yields(parts[start + 9]),
    }


def _destination(parts: list) -> TradeDestination:
    if not valid_cells(parts, "ssssbBBBNsNsSS") and not valid_cells(parts, "ssssbBBBNsNsSSb"):
        raise ValueError("Malformed destination row")
    x, y = _xy(parts[3])
    base = {"city_name": parts[1], "owner_name": parts[2], "x": x, "y": y}
    return TradeDestination(
        **base, **_trade_facts(parts, 4), repeat_route=parts[14] if len(parts) == 15 else None
    )


def parse_trade_routes_response(lines: list[str]) -> TradeRouteStatus:
    traders: list[TraderInfo] = []
    try:
        version, records = decode_versioned_rows(lines, "TRADE_ROUTES_JSON")
    except ValueError as exc:
        raise ValueError(f"Malformed trade route roster: {exc}") from exc
    protection = "S" if version == 2 else ""
    receipts = [row for row in records if row[0] == "TRADE_STATUS"]
    if len(receipts) != 1 or not valid_cells(receipts[0], "siiibii") or receipts[0][4] is not True:
        raise ValueError("Native trade route roster incomplete")
    _, capacity, active, ghost, _, occupied, total = receipts[0]
    if min(capacity, active, ghost, occupied, total) < 0 or occupied < active or len(records) != total + 1:
        raise ValueError("Native trade route roster count mismatch")
    for parts in records:
        tag = parts[0]
        if tag == "TRADE_STATUS":
            continue
        if version == 2 and parts[-1] not in (None, "mandekalu_land", "bireme_sea", "none"):
            raise ValueError("Malformed trade route roster protection")
        if tag == "ROUTE" and valid_cells(parts, "sisssbBBBNsNsSSiib" + protection):
            traders.append(TraderInfo(
                unit_id=parts[1], x=parts[15], y=parts[16], has_moves=_flag(parts[17]), on_route=True,
                plunder_protection=parts[18] if version == 2 else None,
                route_origin=parts[2], route_dest=parts[3], route_owner=parts[4],
                **_trade_facts(parts, 5),
            ))
        elif tag == "IDLE_TRADER" and valid_cells(parts, "sisb" + protection):
            x, y = _xy(parts[2])
            traders.append(TraderInfo(
                unit_id=parts[1], x=x, y=y, has_moves=_flag(parts[3]), on_route=False,
                plunder_protection=parts[4] if version == 2 else None,
            ))
        else:
            raise ValueError("Malformed trade route roster row")
    if (len({t.unit_id % 65536 for t in traders}) != total or sum(t.on_route for t in traders) != active
            or any(min(t.unit_id, t.x, t.y) < 0 for t in traders)):
        raise ValueError("Inconsistent trade route roster")
    return TradeRouteStatus(
        capacity=capacity, active_count=active, traders=traders, ghost_count=ghost, occupied_slots=occupied
    )


def parse_trade_destinations_response(lines: list[str], *, expected_unit: int) -> list[TradeDestination]:
    try:
        records = decode_rows(lines, "TRADE_DESTINATIONS_JSON")
    except ValueError as exc:
        raise ValueError(f"TRADE_DESTINATIONS_UNKNOWN|{exc}") from exc
    receipts = [parts for parts in records if parts[0] == "TDEST_STATUS"]
    if len(receipts) != 1 or not valid_cells(receipts[0], "sssii"):
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Expected one native query receipt")
    _, status, reason, count, trader = receipts[0]
    if trader != expected_unit:
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Mismatched trader receipt")
    if len(records) != count + 1 or (status != "AVAILABLE" and count != 0):
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Inconsistent native candidate count")
    if ((status in {"AVAILABLE", "EMPTY"} and reason) or (status == "UNAVAILABLE" and not reason.strip())):
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Inconsistent destination status and reason")
    if status == "UNAVAILABLE":
        raise ValueError("TRADE_DESTINATIONS_UNAVAILABLE|" + reason)
    if status not in {"AVAILABLE", "EMPTY"}:
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|" + reason)
    results: list[TradeDestination] = []
    try:
        results = [_destination(parts) for parts in records if parts[0] == "TDEST"]
    except (ValueError, IndexError, TypeError) as exc:
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Malformed native destination row") from exc
    if len(results) != count or len({(d.x, d.y) for d in results}) != count:
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Incomplete or duplicate destination rows")
    if not results and status != "EMPTY":
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Native candidate response is incomplete")
    return results
