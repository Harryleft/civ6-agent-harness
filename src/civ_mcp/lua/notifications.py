from __future__ import annotations

from dataclasses import dataclass
import json
import uuid

from civ_mcp.observation import Observation
from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua.air_damage import LUA_AIR_DAMAGE
from civ_mcp.lua.carrier import LUA_CARRIER_TURN
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows
from civ_mcp.lua.great_engineer import LUA_ENGINEER_TURN
from civ_mcp.lua.icbm import LUA_ICBM
from civ_mcp.lua.models import GameNotification
from civ_mcp.lua.missile_cruiser import LUA_CRUISER_DEFENSE, LUA_NAVAL_ROSTER
from civ_mcp.lua.espionage import SPY_OPERATIONS
from civ_mcp.lua._query_lib import LUA_NOTIFICATION_IDS, LUA_PROMOTION_AVAILABLE
from civ_mcp.lua.turn_readiness import LUA_CITY_RANGE, LUA_TURN_READINESS


LUA_TURN_WORLD = r"""
local function turnField(v)
    if type(v)=="number" and v%1==0 and v>=0 then return string.format("%.0f",v) end
    return ""
end
local function turnWorld()
    local ok, value = pcall(function()
        local me = Game.GetLocalPlayer()
        local civ = PlayerConfigurations[me]:GetCivilizationTypeName()
        local seed = GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
        local turn = Game.GetCurrentGameTurn()
        local function integer(n) return type(n)=="number" and n==n and math.abs(n)<math.huge and n==math.floor(n) end
        if not integer(me) or me<0 or me>63 or type(civ)~="string" or not civ:match("^CIVILIZATION_[A-Z0-9_]+$")
            or not integer(seed) or not integer(turn) or turn<0 then return nil end
        return civ.."|"..string.format("%.0f",seed).."|"..me.."|"..turnField(turn)
    end)
    if ok then return value end
end
local function printTurnWorld(before)
    local after = turnWorld()
    if before then print("TURN_WORLD_SEEN|"..before) end
    if after then print("TURN_WORLD_SEEN|"..after) end
    print("TURN_WORLD|"..(before and after==before and after or "UNKNOWN"))
end
"""

def build_end_turn_blocking_query() -> str:
    return LUA_CITY_RANGE + """
local okList, me, list = pcall(function()
    local player = Game.GetLocalPlayer()
    return player, NotificationManager.GetList(player)
end)
local seen, listed = {}, {}
local found, count = 0, 0
local complete = okList and type(list) == "table"
if complete then
    for index, nid in pairs(list) do
        count = count + 1
        local ok = pcall(function()
            assert(type(index) == "number" and index >= 1 and index <= #list and index == math.floor(index))
            assert(type(nid) == "number" and not listed[nid])
            listed[nid] = true
            local entry = NotificationManager.Find(me, nid)
            assert(entry ~= nil)
            local dismissed = entry:IsDismissed()
            assert(type(dismissed) == "boolean")
            if dismissed then return end
            local bt = entry:GetEndTurnBlocking()
            local none = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING
            assert(type(bt) == "number" and type(none) == "number")
            local typeName
            if bt ~= none then
                for k, v in pairs(EndTurnBlockingTypes) do
                    if v == bt then typeName = k; break end
                end
                assert(typeName ~= nil)
            elseif entry:GetTypeName()=="NOTIFICATION_CITY_RANGE_ATTACK" then
                local required=cityRangeRequired(me)
                assert(required~=nil)
                if required then typeName="CITY_RANGE_ATTACK" end
            end
            if typeName then
                if not seen[typeName] then
                    seen[typeName] = true
                    local msg = (entry:GetMessage() or ""):gsub("|", "/"):gsub("[\\r\\n]", " ")
                    print("BLOCKING|" .. typeName .. "|" .. msg)
                    found = found + 1
                end
            end
        end)
        if not ok then complete = false end
    end
end
if not complete or count ~= #list then print("BLOCKING_READ_INCOMPLETE")
elseif found == 0 then print("NONE") end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_end_turn(expected_turn: int | None = None, expected_world: tuple[str, int, int] | None = None,
                   *, request_token: str | None = None) -> str:
    token = json.dumps(request_token or uuid.uuid4().hex)
    missions = ",".join(f"{op}={json.dumps(action)}" for action, op in SPY_OPERATIONS.items() if action != "TRAVEL")
    expected = "Game.GetCurrentGameTurn()" if expected_turn is None else str(int(expected_turn))
    world = "nil" if expected_world is None else repr("|".join(map(str, expected_world)))
    return (LUA_TURN_WORLD + LUA_TURN_READINESS + LUA_AIR_DAMAGE + LUA_ICBM + """
local expected = EXPECTED_TURN
local expectedWorld = EXPECTED_WORLD
local function scopeReason()
    local world = turnWorld()
    if not expectedWorld or not world then return "WORLD_UNKNOWN" end
    local expectedScope = expectedWorld.."|"..turnField(expected)
    if world ~= expectedScope then
        if world:match("^(.*)|[^|]+$") ~= expectedWorld then return "WORLD_CHANGED" end
        return "TURN_CHANGED"
    end
end
local me = Game.GetLocalPlayer()
local function stop(reason)
    print("END_TURN|NOT_SUBMITTED|" .. reason)
end
local function preflight(final)
    local mismatch = scopeReason()
    if mismatch then return mismatch end
    local p=Players[me]
    if not p or me~=Game.GetLocalPlayer() or p:IsTurnActive() ~= true or p:IsTurnActiveComplete() ~= true then return "NOT_READY" end
    local processing, sent, unready, allowed = UI.IsProcessingMessages(), UI.HasSentTurnComplete(), p:CanUnreadyTurn(), UI.CanEndTurn()
    if type(processing) ~= "boolean" or type(sent) ~= "boolean" or type(unready) ~= "boolean" or type(allowed) ~= "boolean" then return "UNKNOWN" end
    if sent or unready then return "ALREADY_SENT" end
    if processing then return "UI_PROCESSING" end
    local blocker = NotificationManager.GetFirstEndTurnBlocking(me)
    if blocker == nil or EndTurnBlockingTypes.NO_ENDTURN_BLOCKING == nil then return "UNKNOWN" end
    if blocker ~= EndTurnBlockingTypes.NO_ENDTURN_BLOCKING then return "BLOCKED" end
    if not allowed then return "CANNOT_END_TURN" end
    local localReadiness=localTurnReadiness(me)
    if localReadiness.reason~="NONE" then
        for _,detail in ipairs(localReadiness.details) do print("END_TURN_DETAIL|"..detail) end
        return localReadiness.reason
    end
    local mode = UI.GetInterfaceMode()
    if type(mode) ~= "number" or type(InterfaceModeTypes.SELECTION) ~= "number" then return "UNKNOWN" end
    if final and mode~=InterfaceModeTypes.SELECTION then return "UNKNOWN" end
    return nil
end
local ok, reason = pcall(preflight,false)
if not ok then stop("UNKNOWN"); return end
if reason then stop(reason); return end
reason = scopeReason()
if reason then stop(reason); return end
if UI.GetInterfaceMode() ~= InterfaceModeTypes.SELECTION then
    UI.SetInterfaceMode(InterfaceModeTypes.SELECTION)
end
reason = scopeReason()
if reason then stop(reason); return end
local function retireAttempt(r)
    if r and r.handlers then
        for name,handler in pairs(r.handlers) do pcall(function() Events[name].Remove(handler) end) end
        r.handlers={}
    end
end
local function integer(value)
    return type(value)=="number" and value==value and math.abs(value)<math.huge and value==math.floor(value)
end
retireAttempt(__civmcpTurnAttempt)
retireAttempt(__civmcpAdvance)
local advance={token=REQUEST_TOKEN,original=expectedWorld.."|"..turnField(expected),handlers={},events={}}
__civmcpAdvance=advance
local nextScope=expectedWorld.."|"..turnField(expected+1)
advance.armed=pcall(function()
    for _,name in ipairs({"LocalPlayerTurnEnd","LocalPlayerTurnBegin","LocalPlayerChanged","LocalPlayerTurnUnready"}) do
        local function handler()
            if __civmcpAdvance~=advance or advance.entered~=true then return end
            local scope=turnWorld()
            local where=scope==advance.original and "original" or scope==nextScope and "next_turn" or scope and "different" or "unknown"
            if type(advance.events)=="table" then table.insert(advance.events,name.."@"..where) end
            if not advance.invalid then
                if name=="LocalPlayerTurnEnd" and scope==advance.original and not advance.ended then
                    advance.ended=true
                elseif name=="LocalPlayerTurnBegin" and scope==nextScope and advance.ended and not advance.began then
                    advance.began=true
                else
                    advance.invalid=true
                end
            end
            -- After a conflicting same-turn Begin, only the diagnostic trace stays live for a later Unready.
            if advance.invalid and (scope~=advance.original or name=="LocalPlayerTurnUnready" or name=="LocalPlayerChanged"
                or type(advance.events)~="table" or #advance.events>=8) then
                retireAttempt(advance)
            end
        end
        advance.handlers[name]=handler
        Events[name].Add(handler)
    end
end)
if not advance.armed then retireAttempt(advance) end
local attempt={schema=2,token=REQUEST_TOKEN,scope=expectedWorld.."|"..turnField(expected),owner=me,turn=expected,
    stage="ENTERED",handlers={},capable=true}
__civmcpTurnAttempt=attempt
local readable=pcall(function()
    attempt.op=GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Hash
    attempt.none=EndTurnBlockingTypes.NO_ENDTURN_BLOCKING
    attempt.blocker=EndTurnBlockingTypes.ENDTURN_BLOCKING_UNITS
    assert(integer(attempt.op) and integer(attempt.none) and integer(attempt.blocker) and attempt.none~=attempt.blocker)
end)
attempt.capable=readable
ENGINEER_TURN_WATCH
""" + LUA_NAVAL_ROSTER + LUA_CARRIER_TURN + """
-- A mission can be cancelled by the engine during activation. Travel uses
-- an off-map roster and is not evidence that the original unit has returned.
local missions,spyOps={KNOWN_SPY_MISSIONS},{}
pcall(function()
    for _,u in Players[me]:GetUnits():Members() do
        local info=GameInfo.Units[u:GetType()]
        if info and info.Domain=="DOMAIN_SEA" then pcall(trackShip,u,info) end
        if info and info.UnitType=="UNIT_AIRCRAFT_CARRIER" then pcall(trackCarrier,u) end
        if info and info.UnitType=="UNIT_GREAT_ENGINEER" then pcall(trackEngineer,u) end
        if info and info.UnitType=="UNIT_SPY" and u:GetOwner()==me then
            local index=u:GetSpyOperation()
            local op=integer(index) and index>=0 and GameInfo.UnitOperations[index]
            if op and op.Index==index and missions[op.OperationType] and integer(op.Hash) then
                local seen,finish=pcall(function() return u:GetSpyOperationEndTurn() end)
                spyOps[u:GetID()]={hash=op.Hash,mission=missions[op.OperationType],
                    finish=seen and integer(finish) and finish>=0 and finish<=2147483647 and finish or nil}
            end
        end
    end
end)
for _,name in ipairs({"LocalPlayerTurnEnd","UnitOperationDeactivated","UnitOperationsCleared",
    "LocalPlayerTurnBegin","EndTurnBlockingChanged","GameCoreEventPlaybackComplete",
    "LocalPlayerTurnUnready","LocalPlayerChanged"}) do
    local event=Events and Events[name]
    local function capture(a,b,c,data1)
        if __civmcpTurnAttempt~=attempt or attempt.entered~=true or attempt.invalid then return end
        local stage=attempt.stage
        local scope=turnWorld()
        if not scope then
            if name=="LocalPlayerTurnEnd" or name=="LocalPlayerTurnBegin"
                or name=="LocalPlayerTurnUnready" or name=="LocalPlayerChanged"
                or (name=="EndTurnBlockingChanged" and (stage=="BLOCKED" or stage=="SETTLED")) then
                attempt.uncertain=true
            end
            return
        end
        if scope~=attempt.scope then attempt.invalid=true;retireAttempt(attempt);return end
        if name=="LocalPlayerTurnUnready" or name=="LocalPlayerChanged" then attempt.invalid=true
        elseif name=="LocalPlayerTurnEnd" then
            if stage=="ENTERED" then attempt.stage="ENDED" else attempt.invalid=true end
        elseif name=="UnitOperationDeactivated" and stage=="ENDED" then
            local spy=spyOps[b]
            if a==attempt.owner and integer(b) and b>=0 and (c==attempt.op or (spy and spy.hash==c)) then
                if spy then
                    if spy.hash~=c then attempt.invalid=true end
                    attempt.spyHash,attempt.mission,attempt.finish=spy.hash,spy.mission,spy.finish
                    -- UnitPanel.lua calls this iData1. Its meaning isn't specified.
                    if integer(data1) and data1>=-2147483648 and data1<=2147483647 then attempt.data1=data1 end
                else
                    attempt.explorationStopped=true
                end
                attempt.unit=b;attempt.stage="DEACTIVATED"
            end
        elseif name=="UnitOperationsCleared" and stage=="DEACTIVATED" then
            if a==attempt.owner and b==attempt.unit then attempt.stage="CLEARED" end
        elseif name=="LocalPlayerTurnBegin" then
            if stage=="CLEARED" then attempt.stage="REOPENED" else attempt.invalid=true end
        elseif name=="EndTurnBlockingChanged" then
            if stage=="REOPENED" and a==attempt.none and b==attempt.blocker then attempt.stage="BLOCKED"
            elseif stage=="BLOCKED" or stage=="SETTLED" then attempt.invalid=true end
        elseif name=="GameCoreEventPlaybackComplete" and stage=="BLOCKED" then attempt.stage="SETTLED" end
        if attempt.invalid then retireAttempt(attempt) end
    end
    if event and type(event.Add)=="function" and type(event.Remove)=="function" then
        local function handler(...)
            if not pcall(capture,...) then attempt.invalid=true;retireAttempt(attempt) end
        end
        attempt.handlers[name]=handler
        if not pcall(event.Add,handler) then attempt.capable=false end
    else attempt.capable=false end
end
if not attempt.capable then retireAttempt(attempt) end
-- Order 0 trains units and order 3 runs projects. Firaxis can repeat the
-- same CityProductionCompleted event during playback.
retireAttempt(__civmcpProduction)
local production={token=REQUEST_TOKEN,scope=nextScope,byCity={},captures={},combatDeaths={},airDefense={},airResults={},interceptors={},noticeIds={},handlers={}}
__civmcpProduction=production
watchEngineers(production)
local function onProduction(owner,city,order,item,canceled)
    if __civmcpProduction~=production or not advance.entered or owner~=me or canceled~=false then return end
    if turnWorld()~=nextScope or not integer(city) or not integer(item) then return end
    local name
    if order==0 then local row=GameInfo.Units[item]; name=row and row.UnitType
    elseif order==3 then local row=GameInfo.Projects[item]; name=row and row.ProjectType end
    if name then
        local items=production.byCity[city] or {}
        items[name]=true
        production.byCity[city]=items
    end
end
local function onCapture(owner,id,originalOwner,captor)
    if __civmcpProduction~=production or not advance.entered or owner~=me then return end
    local scope=turnWorld()
    if scope~=advance.original and scope~=nextScope then return end
    if not integer(id) or id<0 or not integer(captor) or captor<0 or captor>63 or captor==me then return end
    local seen=production.captures[id]
    if seen==nil then production.captures[id]=captor
    elseif seen~=captor then production.captures[id]=false end
end
local function inDefenseWindow()
    if __civmcpProduction~=production or __civmcpAdvance~=advance or not advance.entered
        or not advance.ended or advance.began or advance.invalid then return false end
    local scope=turnWorld()
    return scope==advance.original or scope==nextScope
end
local function interceptorConflict(data,id)
    local other=data[CombatVisType.INTERCEPTOR]
    return type(other)=="table" and other.playerID==me and other.componentID==id
end
local function participant(data,role,records)
    local key=CombatVisType[role]
    if key==nil or CombatVisType.ANTI_AIR==CombatVisType.INTERCEPTOR
        or key==CombatVisType.ATTACKER or key==CombatVisType.DEFENDER then return end
    local side=data[key]
    if type(side)~="table" or side.playerID~=me or ComponentType.UNIT==nil or side.componentType~=ComponentType.UNIT then return end
    local id=side.componentID
    if not integer(id) or id<0 or role=="ANTI_AIR" and interceptorConflict(data,id) then return end
    local u=UnitManager.GetUnit(me,id%65536)
    if not u or u:GetOwner()~=me or u:GetID()~=id then return end
    local info=GameInfo.Units[u:GetType()]
    if role=="INTERCEPTOR" and info.Domain~="DOMAIN_AIR" then return end
    local kind=info.UnitType
    if type(kind)~="string" or not kind:match("^UNIT_[A-Z0-9_]+$") then return end
    if records then
        if records[id]==nil then records[id]=kind
        elseif records[id]~=kind then records[id]=false end
    end
    return id,kind,info.Domain
end
local function incoming(data,battery)
    local key=CombatVisType.ATTACKER
    if key==nil or key==CombatVisType.DEFENDER or key==CombatVisType.INTERCEPTOR then return end
    local side=data[key]
    if type(side)~="table" or side.componentType~=ComponentType.UNIT or interceptorConflict(data,battery) then return end
    local owner,id=side.playerID,side.componentID
    if integer(owner) and owner>=0 and owner<=63 and owner~=me and integer(id) and id>=0 then return owner,id end
end
local function visibleAircraft(owner,id)
    local u=UnitManager.GetUnit(owner,id%65536)
    local vis=PlayersVisibility[me]
    if u and vis:IsUnitVisible(u)==true and vis:IsVisible(u:GetX(),u:GetY())==true and u:GetID()==id
        and u:GetOwner()==owner and GameInfo.Units[u:GetType()].Domain=="DOMAIN_AIR" then return u end
end
production.visibleAircraft=visibleAircraft
local raid,aircraft=nil,{}
local function aircraftHistory(owner,id)
    local key=owner..":"..id
    aircraft[key]=aircraft[key] or {}
    return aircraft[key]
end
""" + LUA_CRUISER_DEFENSE + """
local function onCombatResult(data)
    if not inDefenseWindow() then return end
    local ok,result=pcall(airResult,data)
    if not ok then result=nil end
    if raid then
        local actor=result and result.actor
        if not actor and (raid.cruiser or raid.kind=="UNIT_MISSILE_CRUISER") then actor=cruiserAttacker(data) end
        if not actor or actor.player==raid.owner and actor.id==raid.id then
            raid.hit=nil;raid.initial=nil;raid.cruiser=nil;return
        end
        if not result then return end
    end
    local direct
    if hasCruiser then
        local valid,contact=pcall(cruiserCombat,data)
        if valid then direct=contact end
    end
    if not result and not direct then return end
    local owner=result and result.actor.player or direct.owner
    local id=result and result.actor.id or direct.aircraft
    if owner==me then return end
    local history=aircraftHistory(owner,id)
    history.pending=history.pending==nil and {result=result,direct=direct} or false
end
local function takeAirResult(data)
    local side=data[CombatVisType.ATTACKER]
    if type(side)~="table" or side.componentType~=ComponentType.UNIT
        or not integer(side.playerID) or not integer(side.componentID) then return end
    local history=aircraftHistory(side.playerID,side.componentID)
    local pending=history.pending
    history.pending=nil
    return pending
end
local function playbackDefender(data)
    local target=data[CombatVisType.DEFENDER]
    if target==nil then return false end
    if type(target)=="table" and integer(target.playerID) and integer(target.componentType) and integer(target.componentID) then
        return target.playerID.."|"..target.componentType.."|"..target.componentID
    end
end
local function startRaid(data,result,direct)
    local battery,kind=participant(data,"ANTI_AIR")
    local cruiser
    if hasCruiser and CombatTypes and integer(CombatTypes.AIR) and data.combatType==CombatTypes.AIR then
        cruiser=defendingCruiser(data)
    end
    if not battery and not cruiser then return end
    local owner,id=incoming(data,battery or cruiser)
    raid={owner=owner,id=id,cruiser=cruiser,battery=battery,kind=kind,defender=playbackDefender(data)}
    if not owner then return end
    local ok,plane=pcall(visibleAircraft,owner,id)
    if direct and direct.ship==cruiser and direct.owner==owner and direct.aircraft==id then raid.direct=direct end
    if not ok or not plane then return end
    raid.history=aircraftHistory(owner,id)
    if cruiser or kind=="UNIT_MISSILE_CRUISER" then
        local readable,initial=pcall(visibleDamage,plane)
        if readable then raid.initial=initial end
    end
    local hit=matchAirResult(result,data,me)
    if not hit then return end
    if hit.aa~=nil or (kind=="UNIT_MISSILE_CRUISER" and result.aa
        and result.aa.type==ComponentType.UNIT and result.aa.player==me and result.aa.id==battery) then
        raid.result=result;raid.hit=hit
    end
end
local function onCombatBegin(data)
    if not inDefenseWindow() then return end
    local overlap=raid~=nil
    raid=false
    local ok,pending=pcall(takeAirResult,data)
    if not overlap and ok then pcall(startRaid,data,pending and pending.result,pending and pending.direct) end
end
local function onAircraftDamage(owner,id,new,old)
    if not raid or not raid.history or owner~=raid.owner or id~=raid.id or not inDefenseWindow() then return end
    local ok,valid=pcall(function()
        local u=visibleAircraft(owner,id)
        return u and integer(old) and integer(new) and old>=0 and old<new and new<=u:GetMaxDamage()
    end)
    if not ok or not valid or (raid.old and (raid.old~=old or raid.new~=new)) then
        raid.ambiguous=true
    else raid.old,raid.new=old,new end
end
local function onCombatDeath(owner,id,killer,source)
    if __civmcpProduction~=production or not advance.entered or not integer(id) or id<0 then return end
    if owner~=me then
        if not integer(owner) or owner<0 or owner>63 or not inDefenseWindow() then return end
        local history=aircraftHistory(owner,id)
        if killer~=me or not integer(source) or (history.source~=nil and history.source~=source) then
            history.source=false
        else history.source=source end
        if raid and raid.history==history and history.source==raid.battery then raid.kill=true end
        return
    end
    local scope=turnWorld()
    if scope==advance.original or scope==nextScope then production.combatDeaths[id]=true end
end
local function navalDefender(data,id,kind,r)
    local key=CombatVisType.DEFENDER
    if key==nil or key==CombatVisType.ATTACKER or key==CombatVisType.INTERCEPTOR then return end
    local side=data[key]
    if type(side)~="table" or side.playerID~=me or side.componentType~=ComponentType.UNIT then return end
    local target=side.componentID
    local targetType=shipType(target,true)
    if not targetType or shipType(id)~=kind then return end
    production.navalDefense=production.navalDefense or {}
    production.navalDefense[id.."|"..kind.."|"..target.."|"..targetType]=true
    if r and r.old and target==id and kind=="UNIT_MISSILE_CRUISER" then
        r.lostDuringSelfDefense=UnitManager.GetUnit(r.owner,r.id%65536)==nil
    end
end
local function onAirDefense(data)
    local r=raid
    raid=nil
    if not inDefenseWindow() or type(data)~="table" then return end
    if not r then pcall(takeAirResult,data) end
    pcall(participant,data,"INTERCEPTOR",production.interceptors)
    local ok,battery,kind,domain=pcall(participant,data,"ANTI_AIR",production.airDefense)
    if r==false then return end
    if r then
        if not r.owner or r.defender==nil or r.defender~=playbackDefender(data) then return end
        local matched,owner,id=pcall(incoming,data,r.battery or r.cruiser)
        if not matched or owner~=r.owner or id~=r.id then return end
    end
    if ok and battery and domain=="DOMAIN_SEA" and (not r or battery==r.battery and kind==r.kind) then
        pcall(navalDefender,data,battery,kind,r)
    end
    if not r then return end
    if r.cruiser or r.initial then pcall(finishCruiserRaid,r,data,battery,kind) end
    if not ok or not battery or battery~=r.battery or kind~=r.kind then return end
    if r.kill or r.old and not r.ambiguous then
        if r.hit and not r.ambiguous and r.old and r.hit.total==r.new-r.old and r.hit.final==r.new then
            local valid,hit=pcall(matchAirResult,r.result,data,me)
            if valid and hit and hit.aa==r.hit.aa then
                r.aa=hit.aa
                if hit.interceptor==r.hit.interceptor then r.interceptor=hit.interceptor end
                if kind=="UNIT_MISSILE_CRUISER" and hit.defender~=nil and hit.defender==r.hit.defender then
                    pcall(cruiserAircraftDefender,r,hit.defender)
                end
            end
        end
        production.airResults[#production.airResults+1]=r
    end
end
local function explorationEvent(name,owner,id,op,index)
    if __civmcpProduction~=production or __civmcpAdvance~=advance or not advance.entered or not advance.ended
        or advance.invalid or owner~=me or not integer(id) or id<0 then return end
    local prior=production.exploration[id]
    production.exploration[id]=nil
    if advance.began then return end
    local scope=turnWorld()
    if scope~=advance.original and scope~=nextScope then return end
    local event
    if name=="UnitOperationsCleared" then
        if not prior or prior.event~="DEACTIVATED" then return end
        event="CLEARED"
    elseif name=="UnitOperationAdded" then
        local expectedIndex=GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Index
        if not integer(expectedIndex) or expectedIndex<0 or index~=expectedIndex then return end
        event="ADDED"
    elseif op==attempt.op then
        event=name=="UnitOperationStarted" and "STARTED" or "DEACTIVATED"
    else return end
    local u=UnitManager.GetUnit(me,id%65536)
    if not u or u:GetOwner()~=me or u:GetID()~=id then return end
    local kind=GameInfo.Units[u:GetType()].UnitType
    if event~="CLEARED" or prior.kind==kind then production.exploration[id]={kind=kind,event=event} end
end
if advance.armed and integer(attempt.op) and GameInfo.Units then
    production.exploration={}
    for _,name in ipairs({"UnitOperationDeactivated","UnitOperationsCleared","UnitOperationStarted"}) do
        local function handler(...)
            if production.exploration then pcall(explorationEvent,name,...) end
        end
        local ok=pcall(function()
            assert(type(Events[name].Remove)=="function" and Events[name].Add(handler)~=false)
            production.handlers[name]=handler
        end)
        if not ok and (name=="UnitOperationDeactivated" or name=="UnitOperationsCleared") then production.exploration=nil;break end
    end
end
local function onCombatMessage(message,_,kind)
    if production.icbmNotice or type(message)~="string" or not message:find("%S") or not inDefenseWindow() then return end
    local key="LOC_COMBAT_ICBM_DESTROYED"
    local ok,match=pcall(function()
        return integer(kind) and kind==ReportingStatusTypes.DEFAULT and message~=key and message==Locale.Lookup(key)
    end)
    if ok and match then production.icbmNotice=true end
end
local function onDetonation(x,y,owner,weapon)
    if not inDefenseWindow() or not integer(owner) or owner<0 or owner>63 or not integer(weapon) or weapon<0
        or not integer(x) or x<0 or not integer(y) or y<0 then return end
    local ok,visible=pcall(function() return PlayersVisibility[me]:IsVisible(x,y) end)
    if ok and visible==true then
        production.detonations=production.detonations or {}
        production.detonations[turnField(x).."|"..turnField(y)]=true
    end
end
local function onNotice(owner,id)
    if __civmcpProduction~=production or not advance.entered or owner~=me or not integer(id) then return end
    local scope=turnWorld()
    if scope==advance.original or scope==nextScope then
        production.noticeIds[id]=true
        if production.engineerNotice then pcall(production.engineerNotice,owner,id) end
    end
end
local receiptHandlers={CityProductionCompleted=onProduction,UnitCaptured=onCapture,UnitKilledInCombat=onCombatDeath,
    Combat=onCombatResult,CombatVisBegin=onCombatBegin,UnitDamageChanged=onAircraftDamage,CombatVisEnd=onAirDefense,
    StatusMessage=onCombatMessage,WMDDetonated=onDetonation,NotificationAdded=onNotice,UnitTeleported=production.engineerTeleport}
if production.exploration then
    receiptHandlers.UnitOperationAdded=function(...) pcall(explorationEvent,"UnitOperationAdded",...) end
end
production.icbm=watchIcbm(receiptHandlers,me,inDefenseWindow)
watchCarriers(receiptHandlers,production,inDefenseWindow)
for name,handler in pairs(receiptHandlers) do
    pcall(function()
        local event=Events[name]
        if type(event.Remove)=="function" then
            if event.Add(handler)~=false then production.handlers[name]=handler end
        end
    end)
end
-- Changing modes and installing listeners can themselves run callbacks.
-- Check the live guards again before entering either receipt.
ok,reason=pcall(preflight,true)
if not ok then reason="UNKNOWN" end
reason=reason or scopeReason()
if reason then retireAttempt(advance);retireAttempt(attempt);retireAttempt(production);stop(reason);return end
attempt.entered=true
advance.entered=true
advance.returned=UI.RequestAction(ActionTypes.ACTION_ENDTURN)~=false
attempt.returned=advance.returned
if not advance.returned then print("END_TURN|UNKNOWN");return end
print("END_TURN|SUBMITTED")
print("{SENTINEL}")
""").replace("ENGINEER_TURN_WATCH", LUA_ENGINEER_TURN).replace("KNOWN_SPY_MISSIONS", missions).replace("EXPECTED_TURN", expected).replace("EXPECTED_WORLD", world).replace("REQUEST_TOKEN", token).replace("{SENTINEL}", SENTINEL)


def build_interturn_receipts_query(token: str, world: tuple[str, int, int], turn: int) -> str:
    scope = json.dumps("|".join(map(str, (*world, turn))))
    return LUA_TURN_WORLD + f'''local r=__civmcpProduction
if r and r.token=={json.dumps(token)} and r.scope=={scope} and turnWorld()==r.scope then
    for name,handler in pairs(r.handlers) do pcall(function() Events[name].Remove(handler) end) end
    local advance=__civmcpAdvance
    if not advance or advance.token~=r.token or advance.invalid then print("{SENTINEL}");return end
    for id,captor in pairs(r.captures or {{}}) do
        if captor~=false then print("CAPTURED|"..r.token.."|"..id.."|"..captor) end
    end
    for id in pairs(r.combatDeaths or {{}}) do print("COMBAT_DEATH|"..r.token.."|"..id) end
    if advance.began then
        for id,kind in pairs(r.airDefense or {{}}) do if kind then print("AIR_DEFENSE|"..r.token.."|"..id.."|"..kind) end end
        local function aircraftVisible(owner,id)
            local ok,plane=pcall(r.visibleAircraft,owner,id)
            return ok and plane~=nil
        end
        for _,hit in ipairs(r.cruiserDefense or {{}}) do
            local total=hit.total and aircraftVisible(hit.owner,hit.aircraft) and hit.total
            print(table.concat({{"CRUISER_DEFENSE",r.token,hit.ship,total or "?",hit.damage or "?"}},"|"))
        end
        for pair in pairs(r.navalDefense or {{}}) do print("NAVAL_DEFENSE|"..r.token.."|"..pair) end
        for _,raid in ipairs(r.airResults or {{}}) do
            if r.airDefense[raid.battery]==raid.kind then
                local credited=raid.kill and raid.history.source==raid.battery
                local removed=false
                if credited or raid.lostDuringSelfDefense then
                    local ok,unit=pcall(UnitManager.GetUnit,raid.owner,raid.id%65536)
                    removed=ok and unit==nil
                end
                local killed=credited and removed
                local damage=raid.old and not raid.ambiguous
                if damage and raid.kind=="UNIT_MISSILE_CRUISER" and not removed then
                    damage=aircraftVisible(raid.owner,raid.id)
                end
                if killed or damage then
                    local row={{"AIR_RESULT",r.token,raid.battery,raid.kind,raid.owner,raid.id,damage and raid.old or "?",damage and raid.new or "?",killed and "1" or "0",raid.aa or "?",raid.interceptor or "?"}}
                    if raid.airDefender then row[#row+1]=raid.airDefender end
                    print(table.concat(row,"|"))
                end
            end
        end
        for id,kind in pairs(r.interceptors or {{}}) do if kind then print("INTERCEPTOR|"..r.token.."|"..id.."|"..kind) end end
    end
    local turnAttempt=__civmcpAdvance
    if turnAttempt and turnAttempt.token==r.token and turnAttempt.returned and turnAttempt.began and not turnAttempt.invalid then
        if r.carrierReceipts then pcall(r.carrierReceipts,print) end
        if r.icbmNotice then print("ICBM_NOTICE|"..r.token) end
        if r.icbm and r.handlers.WMDDetonated then pcall(r.icbm,function(v)
            print(table.concat({{"SAM_ICBM",r.token,v.id,v.x,v.y,v.device,v.delivery,v.damage,v.fighterDamage}},"|"))
        end) end
        for plot in pairs(r.detonations or {{}}) do print("VISIBLE_WMD|"..r.token.."|"..plot) end
        if r.reportEngineers then pcall(r.reportEngineers,print) end
        for id,record in pairs(r.exploration or {{}}) do
            pcall(function()
                local u=UnitManager.GetUnit({world[2]},id%65536)
                local event=record.event
                if event=="DEACTIVATED" or u:GetID()~=id or u:GetOwner()~={world[2]} or GameInfo.Units[u:GetType()].UnitType~=record.kind then return end
                if event=="CLEARED" then
                    local ready=u:IsReadyToMove()
                    if type(ready)~="boolean" then return end
                    if ready then event="STOPPED" end
                end
                if not turnAttempt.invalid and turnWorld()==r.scope then
                    print("EXPLORE_EVENT|"..r.token.."|"..id.."|"..record.kind.."|"..event)
                end
            end)
        end
    end
    for id in pairs(r.noticeIds or {{}}) do
        pcall(function()
            local e=NotificationManager.Find({world[2]},id)
            if not e or e:GetTypeName()~="NOTIFICATION_TRADE_ROUTE_PLUNDERED" or e:IsTargetValid()~=true then return end
            local added=e:GetAddedTurn()
            if added~={turn-1} and added~={turn} then return end
            local owner,unit,kind=e:GetTarget()
            if owner=={world[2]} and kind~=nil and kind==PlayerComponentTypes.UNIT and type(unit)=="number" and unit>=0 and unit==math.floor(unit) then
                print("PLUNDERED|"..r.token.."|"..unit)
            end
        end)
    end
    for city,items in pairs(r.byCity) do
        for item in pairs(items) do print("COMPLETED|"..city.."|"..item) end
    end
end
print("{SENTINEL}")
'''


def turn_event_history_lua(token: str, world: tuple[str, int, int], turn: int) -> str:
    scope = json.dumps("|".join(map(str, (*world, turn))))
    return f'''local r=__civmcpAdvance
if type(r)=="table" and r.token=={json.dumps(token)} and r.original=={scope}
    and turnWorld()==r.original and type(r.events)=="table" then
    print("TURN_EVENT_HISTORY|"..r.token.."|"..fact(function() return r.armed end)
        .."|"..fact(function() return r.entered end).."|"..fact(function() return r.returned end)
        .."|"..fact(function() return type(r.handlers)=="table" and next(r.handlers)~=nil end)
        .."|"..table.concat(r.events,","))
end
'''


def build_turn_reopened_query(token: str, expected_turn: int, expected_world: tuple[str, int, int]) -> str:
    scope=json.dumps("|".join(map(str, (*expected_world, expected_turn))))
    return LUA_TURN_WORLD + f'''
local r=__civmcpTurnAttempt
local ok,id,detail=pcall(function()
    assert(type(r)=="table" and r.schema==2 and r.token=={json.dumps(token)} and r.scope=={scope}
        and r.owner=={expected_world[2]} and r.turn=={expected_turn})
    local function sameAttemptScope()
        local scope=turnWorld()
        if scope and scope~=r.scope then r.invalid=true end
        return scope==r.scope and not r.invalid
    end
    assert(sameAttemptScope() and not r.uncertain and r.capable==true and r.entered==true and r.returned==true and r.stage=="SETTLED")
    local p=Players[r.owner]
    assert(p:IsTurnActive()==true and p:IsTurnActiveComplete()==true)
    assert(UI.IsProcessingMessages()==false and UI.IsGameCoreBusy()==false
        and UI.HasSentTurnComplete()==false and p:CanUnreadyTurn()==false and UI.CanEndTurn()==true)
    assert(EndTurnBlockingTypes.ENDTURN_BLOCKING_UNITS==r.blocker
        and NotificationManager.GetFirstEndTurnBlocking(r.owner)==r.blocker)
    local uid=r.unit
    assert(type(uid)=="number" and uid>=0 and uid<=4294967295 and uid%1==0)
    local unit=UnitManager.GetUnit(r.owner,uid%65536)
    local first=p:GetUnits():GetFirstReadyUnit()
    assert(unit and first and unit:GetOwner()==r.owner and unit:GetID()==uid
        and first:GetOwner()==r.owner and first:GetID()==uid and unit:IsReadyToMove()==true)
    local x,y=unit:GetX(),unit:GetY()
    assert(type(x)=="number" and x>=0 and x%1==0 and type(y)=="number" and y>=0 and y%1==0)
    local suffix=""
    if r.spyHash then
        local info=GameInfo.Units[unit:GetType()]
        assert(info and info.UnitType=="UNIT_SPY" and unit:GetSpyOperation()==-1)
        if r.mission then
            local finish=r.finish and string.format("%.0f",r.finish) or "?"
            local raw=r.data1 and string.format("%.0f",r.data1) or "?"
            suffix="|SPY|"..r.mission.."|"..finish.."|"..raw
        end
    elseif r.explorationStopped==true then
        suffix="|AUTOMATE_EXPLORE"
    end
    assert(sameAttemptScope() and not r.uncertain and r==__civmcpTurnAttempt
        and r.unit==uid and r.token=={json.dumps(token)} and r.stage=="SETTLED")
    return uid,suffix
end)
if ok then
    print("TURN_REOPENED|{token}|{expected_turn}|ENDTURN_BLOCKING_UNITS|"..id..detail)
else print("TURN_REOPENED|UNKNOWN") end
print("{SENTINEL}")
'''


def build_notifications_query() -> str:
    return LUA_JSON + LUA_NOTIFICATION_IDS + LUA_CITY_RANGE + LUA_PROMOTION_AVAILABLE + r"""
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local nm = NotificationManager
local listed, list = pcall(function() return nm.GetList(me) end)
local total = 0
local emitted = 0
local complete = listed and validNotificationIDs(list)
local function notificationText(value)
    return tostring(Locale.Lookup(value or "") or ""):gsub("|", "/"):gsub("[\r\n]+", " ")
end
if complete then
    total = #list
    for _, nID in ipairs(list) do
        local ok = pcall(function()
            local entry = nm.Find(me, nID)
            if not entry then complete = false; return end
            local dismissed = entry:IsDismissed()
            if type(dismissed) ~= "boolean" then complete = false; return end
            if not dismissed then
                local typeName = entry:GetTypeName() or "UNKNOWN"
                local msg = notificationText(entry:GetMessage())
                local summary = ""
                pcall(function() summary = notificationText(entry:GetSummary()) end)
                local turn = entry:GetAddedTurn() or -1
                local x, y = -1, -1
                pcall(function() x, y = entry:GetLocation() end)
                pcall(function()
                    if entry:IsLocationValid()==false then
                        x,y=-1,-1
                        if entry:IsTargetValid()==true then
                            local owner,id,kind=entry:GetTarget()
                            if owner==me and kind==PlayerComponentTypes.CITY then
                                local city=Players[me]:GetCities():FindID(id)
                                if city then x,y=city:GetX(),city:GetY() end
                            end
                        end
                    end
                end)
                if x == nil then x = -1 end
                if y == nil then y = -1 end
                local blocking
                pcall(function()
                    local kind,none=entry:GetEndTurnBlocking(),EndTurnBlockingTypes.NO_ENDTURN_BLOCKING
                    if type(kind)=="number" and type(none)=="number" then blocking=kind~=none end
                end)
                if typeName=="NOTIFICATION_CITY_RANGE_ATTACK" and blocking~=true then
                    blocking=cityRangeRequired(me)
                    if blocking==nil then complete=false end
                end
                if typeName=="NOTIFICATION_UNIT_PROMOTION_AVAILABLE" then
                    -- A spy's promotion target can remain valid even after its death.
                    local present,available
                    pcall(function()
                        if entry:IsTargetValid()~=true then return end
                        local owner,id,kind=entry:GetTarget()
                        if owner~=me or kind==nil or kind~=PlayerComponentTypes.UNIT then return end
                        if type(id)~="number" or id<0 or id%1~=0 then return end
                        local unit=Players[me]:GetUnits():FindID(id)
                        if unit==nil then present=false
                        elseif unit:GetID()==id and unit:GetOwner()==me then
                            present=true
                            available=promotionAvailable(unit)
                        end
                    end)
                    emit("NOTIF", typeName, msg, turn, x, y, summary, blocking, present, available)
                elseif typeName=="NOTIFICATION_CHOOSE_CITY_PRODUCTION" then
                    -- An occupied wonder site triggers the same notification as a completed build.
                    local target,unknownHead
                    pcall(function()
                        if entry:IsTargetValid()~=true then return end
                        local owner,id,kind=entry:GetTarget()
                        if owner~=me or not kind or kind~=PlayerComponentTypes.CITY then return end
                        if type(id)~="number" or id<0 or id%1~=0 then return end
                        local city=Players[me]:GetCities():FindID(id)
                        if not city or city:GetID()~=id or city:GetOwner()~=me then return end
                        local q=city:GetBuildQueue()
                        local n=q:GetSize()
                        if type(n)~="number" or n<0 or n%1~=0 then return end
                        if n==0 then target,unknownHead=id,false;return end
                        local hash=q:GetCurrentProductionTypeHash()
                        if type(hash)=="number" and hash%1==0 then target,unknownHead=id,hash==0 end
                    end)
                    emit("NOTIF", typeName, msg, turn, x, y, summary, blocking, target, unknownHead)
                elseif typeName=="NOTIFICATION_AIRCRAFT_BASE_OVERRUN" or typeName=="NOTIFICATION_AIRCRAFT_FORCED_REBASE"
                    or (typeName:match("^NOTIFICATION_SPY_") and not typeName:match("^NOTIFICATION_SPY_ENEMY_")) then
                    -- An agent may have left the map by delivery time. Preserve a valid
                    -- original local target, never reconstruct one from a reused unit slot.
                    local ok,id=pcall(function()
                        if entry:IsTargetValid()~=true then return end
                        local owner,target,kind=entry:GetTarget()
                        if type(owner)=="number" and owner==me and owner%1==0 and owner>=0 and owner<=62
                            and type(kind)=="number" and kind==PlayerComponentTypes.UNIT
                            and type(target)=="number" and target>=0 and target<=4294967295 and target%1==0 then
                            return target
                        end
                    end)
                    if ok and id and typeName:match("^NOTIFICATION_AIRCRAFT_") then
                        emit("NOTIF", typeName, msg, turn, x, y, summary, blocking, id, me)
                    elseif ok and id then emit("NOTIF", typeName, msg, turn, x, y, summary, blocking, id)
                    else emit("NOTIF", typeName, msg, turn, x, y, summary, blocking) end
                else
                    emit("NOTIF", typeName, msg, turn, x, y, summary, blocking)
                end
                emitted = emitted + 1
            end
        end)
        if not ok then complete = false end
    end
end
if not complete then emit("NOTIFICATION_READ_INCOMPLETE") end
emit("TOTAL", total, emitted)
print("NOTIF|"..encode({schema_version=1,rows=rows}))
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


@dataclass(kw_only=True)
class _SpyNotification(GameNotification):
    """Only a valid local UNIT target adds an identity to the notification."""
    spy_unit_id: int


@dataclass(kw_only=True)
class _AircraftNotification(GameNotification):
    aircraft_unit_id: int
    aircraft_owner: int


def _notification(parts: list) -> GameNotification:
    if (len(parts) not in (7, 8, 9, 10) or not parts[1]
            or (len(parts) >= 8 and parts[7] is not None and type(parts[7]) is not bool)
            or any(type(parts[index]) is not str for index in (1, 2, 6))
            or any(type(parts[index]) is not int for index in (3, 4, 5))):
        raise ValueError("truncated or unexpected notification fields")
    type_name, message, turn, x, y, summary = parts[1:7]
    blocking = parts[7] if len(parts) >= 8 else None
    present = available = unknown_head = None
    model, target_fields = GameNotification, {}
    hint = NOTIFICATION_TOOL_MAP.get(type_name)
    if type_name == "NOTIFICATION_CITY_RANGE_ATTACK":
        hint = "city list" if blocking else None
    if len(parts) > 8:
        if type_name == "NOTIFICATION_UNIT_PROMOTION_AVAILABLE":
            present = parts[8]
            available = parts[9] if len(parts) == 10 else None
            if (any(v is not None and type(v) is not bool for v in parts[8:])
                    or (available is not None and present is not True)):
                raise ValueError("invalid promotion observation")
            if blocking is False and (present is False or available is False):
                hint = None
        elif type_name == "NOTIFICATION_CHOOSE_CITY_PRODUCTION" and len(parts) == 10:
            target, unknown_head = parts[8:]
            if (target, unknown_head) != (None, None) and (
                    type(target) is not int or not 0 <= target <= 0xFFFFFFFF or type(unknown_head) is not bool):
                raise ValueError("invalid production observation")
            if unknown_head:
                hint = f"city production {target}"
        elif (len(parts) == 9 and type(parts[8]) is int and 0 <= parts[8] <= 0xFFFFFFFF
              and type_name.startswith("NOTIFICATION_SPY_") and not type_name.startswith("NOTIFICATION_SPY_ENEMY_")):
            model, target_fields = _SpyNotification, {"spy_unit_id": parts[8]}
        elif (len(parts) == 10 and type(parts[8]) is int and 0 <= parts[8] <= 0xFFFFFFFF
              and type(parts[9]) is int and 0 <= parts[9] <= 62
              and type_name in {"NOTIFICATION_AIRCRAFT_BASE_OVERRUN", "NOTIFICATION_AIRCRAFT_FORCED_REBASE"}):
            model, target_fields = _AircraftNotification, {"aircraft_unit_id": parts[8], "aircraft_owner": parts[9]}
        else:
            raise ValueError("unexpected notification observation")
    return model(
        type_name=type_name,
        message=message,
        turn=turn,
        x=x,
        y=y,
        is_action_required=blocking if blocking is not None else type_name in _DECISION_NOTIFICATIONS,
        resolution_hint=hint,
        promotion_unit_present=present,
        promotion_available=available,
        production_head_unknown=unknown_head,
        summary=summary,
        **target_fields,
    )


def parse_notifications_response(lines: list[str]) -> list[GameNotification]:
    notifs = []
    for parts in decode_rows(lines, "NOTIF"):
        if parts[0] == "NOTIF":
            notifs.append(_notification(parts))
    return notifs


def parse_end_turn_blocking(lines: list[str]) -> list[tuple[str, str]]:
    blockers: list[tuple[str, str]] = []
    for line in lines:
        if line == "NONE":
            return []
        if line.startswith("BLOCKING|"):
            parts = line.split("|")
            blocking_type = parts[1] if len(parts) > 1 else "UNKNOWN"
            msg = parts[2] if len(parts) > 2 else ""
            blockers.append((blocking_type, msg))
    return blockers


def observe_notifications_response(lines: list[str]) -> Observation[list[GameNotification]]:
    try:
        records = decode_rows(lines, "NOTIF")
    except (ValueError, TypeError, IndexError, OverflowError) as exc:
        return Observation([], (f"Notification completeness unknown: {exc}",))
    value, totals, problems = [], [], []
    for parts in records:
        try:
            if parts[0] == "TOTAL":
                if (len(parts) != 3
                        or any(type(part) is not int or part < 0 for part in parts[1:])):
                    raise ValueError("invalid notification counts")
                total, emitted = parts[1:]
                if emitted > total:
                    raise ValueError("emitted notifications exceed total")
                totals.append((total, emitted))
            elif parts[0] == "NOTIF":
                value.append(_notification(parts))
            elif parts == ["NOTIFICATION_READ_INCOMPLETE"]:
                raise ValueError("native notification entry could not be read")
            else:
                raise ValueError("malformed notification row")
        except (ValueError, TypeError, IndexError, OverflowError) as exc:
            problems.append(f"Notification completeness unknown: {exc}")
    if len(totals) != 1 or totals[0][1] != len(value):
        problems.append("Notification completeness unknown: missing, duplicate or mismatched counts")
    return Observation(value, tuple(problems))


def observe_end_turn_blocking(lines: list[str]) -> Observation[list[tuple[str, str]]]:
    if lines == ["NONE"]:
        return Observation([])
    value, problems, seen = [], [], set()
    for row in lines:
        parts = row.split("|")
        if row == "BLOCKING_READ_INCOMPLETE":
            problems.append("Blocker completeness unknown: native notification list or entry unavailable")
            continue
        if len(parts) != 3 or parts[0] != "BLOCKING" or not parts[1] or parts[1] in seen:
            problems.append("Blocker completeness unknown: malformed, duplicate or conflicting row")
            continue
        seen.add(parts[1])
        value.append((parts[1], parts[2]))
    if not lines:
        problems.append("Blocker completeness unknown")
    return Observation(value, tuple(problems))


NOTIFICATION_TOOL_MAP: dict[str, str] = {
    "NOTIFICATION_CHOOSE_ARTIFACT_PLAYER": "unit artifact-choices",
    "NOTIFICATION_CHOOSE_TECH": "technology status",
    "NOTIFICATION_CHOOSE_CIVIC": "civic status",
    "NOTIFICATION_CHOOSE_CITY_PRODUCTION": "city list",
    "NOTIFICATION_FILL_CIVIC_SLOT": "policy show",
    "NOTIFICATION_CONSIDER_GOVERNMENT_CHANGE": "government list",
    "NOTIFICATION_CHOOSE_PANTHEON": "religion pantheon",
    "NOTIFICATION_CHOOSE_RELIGION": "religion beliefs",
    "NOTIFICATION_CHOOSE_BELIEF": "religion beliefs",
    "NOTIFICATION_DIPLO_ALLIANCE_EXPIRED": "diplomacy list",
    "NOTIFICATION_DIPLOMACY_SESSION": "diplomacy pending",
    "NOTIFICATION_UNIT_PROMOTION_AVAILABLE": "unit list",
    "NOTIFICATION_CLAIM_GREAT_PERSON": "great-person list",
    "NOTIFICATION_GIVE_INFLUENCE_TOKEN": "city-state list",
    "NOTIFICATION_GOVERNOR_APPOINTMENT_AVAILABLE": "governor list",
    "NOTIFICATION_SPY_CHOOSE_ESCAPE_ROUTE": "spy list",
    "NOTIFICATION_GOVERNOR_IDLE": "governor list",
    "NOTIFICATION_GOVERNOR_OPPORTUNITY_AVAILABLE": "governor list",
    "NOTIFICATION_GOVERNOR_PROMOTION_AVAILABLE": "governor list",
    "NOTIFICATION_COMMEMORATION_AVAILABLE": "era dedications",
    "NOTIFICATION_WORLD_CONGRESS_BLOCKING": "congress show",
    "NOTIFICATION_WORLD_CONGRESS_RESULTS": "congress show",
    "NOTIFICATION_WORLD_CONGRESS_SPECIAL_SESSION_BLOCKING": "congress show",
    "NOTIFICATION_COMMAND_UNITS": "unit list",
}


# Older journal frames and game contexts may lack the native blocker value.
_DECISION_NOTIFICATIONS = NOTIFICATION_TOOL_MAP.keys() - {"NOTIFICATION_WORLD_CONGRESS_RESULTS", "NOTIFICATION_DIPLO_ALLIANCE_EXPIRED"}



BLOCKING_TOOL_MAP: dict[str, str] = {
    "CITY_RANGE_ATTACK": "city list",
    "ENDTURN_BLOCKING_ARTIFACT": "unit artifact-choices",
    "ENDTURN_BLOCKING_GOVERNOR_APPOINTMENT": "governor list",
    "ENDTURN_BLOCKING_GOVERNOR_IDLE": "governor list",
    "ENDTURN_BLOCKING_GOVERNOR_OPPORTUNITY": "governor list",
    "ENDTURN_BLOCKING_UNIT_PROMOTION": "unit list",
    "ENDTURN_BLOCKING_FILL_CIVIC_SLOT": "policy show",
    "ENDTURN_BLOCKING_PRODUCTION": "city list",
    "ENDTURN_BLOCKING_RESEARCH": "technology status",
    "ENDTURN_BLOCKING_CIVIC": "civic status",
    "ENDTURN_BLOCKING_UNITS": "unit list",
    "ENDTURN_BLOCKING_PANTHEON": "religion pantheon",
    "ENDTURN_BLOCKING_STACKED_UNITS": "unit list",
    "ENDTURN_BLOCKING_CONSIDER_GOVERNMENT_CHANGE": "government list",
    "ENDTURN_BLOCKING_COMMEMORATION_AVAILABLE": "era dedications",
    "ENDTURN_BLOCKING_WORLD_CONGRESS_SESSION": "congress show",
    "ENDTURN_BLOCKING_WORLD_CONGRESS_LOOK": "congress show",
    "ENDTURN_BLOCKING_WORLD_CONGRESS_SPECIAL_SESSION": "congress show",
    "ENDTURN_BLOCKING_CONSIDER_RAZE_CITY": "city list",
    "ENDTURN_BLOCKING_CONSIDER_DISLOYAL_CITY": "city list",
    "ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN": "city-state list",
    "ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE": "spy list",
}
