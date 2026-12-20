from __future__ import annotations

import json
import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, SENTINEL, _LUA_ACTION_SCOPE, native_integer
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, valid_cells
from civ_mcp.lua._query_lib import LUA_BOOL_FIELD, LUA_CS_TYPES, LUA_DENSE_LEN, LUA_FINITE_NN, LUA_GOVERNOR_COUNTDOWN, LUA_INT, LUA_READ_SAFE, end_lua
from civ_mcp.lua.models import (
    AppointedGovernor, CityStateInfo, DedicationChoice, DedicationStatus,
    EnvoyStatus, GovernmentStatus, GovernorInfo, GovernorPromotion,
    GovernorStatus, PolicyInfo, PolicySlot,
)

_LUA_POLICY_PAYMENT = LUA_FINITE_NN + """local policyCost, policyCurrency, policyBalance
local costOK, cost = pcall(function() return pCulture:GetCostToUnlockPolicies() end)
if costOK and finiteNonnegative(cost) then policyCost = cost end
local flagOK, flag = pcall(function() return GlobalParameters.GOVERNMENT_UNLOCK_WITH_FAITH end)
if flagOK and finiteNonnegative(flag) then
    policyCurrency = flag ~= 0 and "FAITH" or "GOLD"
    local balanceOK, balance = pcall(function() if policyCurrency == "FAITH" then return Players[me]:GetReligion():GetFaithBalance() end; return Players[me]:GetTreasury():GetGoldBalance() end)
    if balanceOK and finiteNonnegative(balance) then policyBalance = balance end
end
"""


_LUA_POLICY_WINDOW = """
local function policyWindow(me,culture,paid)
 local ok,reason=pcall(function()
  if UI.IsGameCoreBusy()~=false then return "CORE_BUSY_OR_UNKNOWN" end
  if GameConfiguration.IsPaused()~=false or Players[me]:IsTurnActive()~=true then return "INACTIVE_TURN" end
  if Game.IsAllowStrategicCommands(me)~=true then return "STRATEGIC_COMMANDS_DISABLED" end
  if culture:IsInAnarchy()~=false then return "POLICY_ANARCHY_OR_UNKNOWN" end
  if type(culture.RequestPolicyChanges)~="function" then return "POLICY_OPERATION_UNAVAILABLE" end
  if paid then
   local op=PlayerOperations.UNLOCK_POLICIES
   if type(op)~="number" or op%1~=0 or type(UI.RequestPlayerOperation)~="function" then return "UNLOCK_OPERATION_UNAVAILABLE" end
  end
 end)
 if not ok then return "OBSERVATION_UNAVAILABLE" end
 return reason
end
"""

def build_policies_query(policy_type: str | None = None) -> str:
    if policy_type is not None and not re.fullmatch(r"POLICY_[A-Z0-9_]+", policy_type):
        raise ValueError("Expected a POLICY_ identifier")
    return LUA_JSON + LUA_BOOL_FIELD + _LUA_POLICY_WINDOW + end_lua(f"""local rows,emit=rowSink(); local me=Game.GetLocalPlayer(); local pCulture=Players[me]:GetCulture()
local turn=Game.GetCurrentGameTurn()
local function fail() print("ERR:POLICY_STATE_UNCONFIRMED");print("{SENTINEL}") end
local wanted={"nil" if policy_type is None else json.dumps(policy_type)}
if wanted and not GameInfo.Policies[wanted] then print("ERR:POLICY_NOT_FOUND|"..wanted);print("{SENTINEL}");return end
local govIdx=pCulture:GetCurrentGovernment(); local govName,govType="None","NONE"
if govIdx~=-1 then
 local g=GameInfo.Governments[govIdx];if not g then fail();return end
 govName,govType=Locale.Lookup(g.Name),g.GovernmentType
end
{_LUA_POLICY_PAYMENT}
emit("POLICY_PAYMENT",policyCost,policyCurrency,policyBalance)
local numSlots=pCulture:GetNumPolicySlots(); emit("GOV",govType,govName,numSlots)
local types,indices,occupied={{}},{{}},{{}}
for s=0,numSlots-1 do
    types[s]=pCulture:GetSlotType(s)
    local st=GameInfo.GovernmentSlots[types[s]]
    if not st then fail();return end
    local pIdx=pCulture:GetSlotPolicy(s); local pType,pName="NONE","Empty"
    indices[s]=pIdx
    if pIdx~=-1 then
        local pe=GameInfo.Policies[pIdx]
        if not pe or pe.Index~=pIdx or occupied[pIdx] then fail();return end
        occupied[pIdx]=true;pType,pName=pe.PolicyType,Locale.Lookup(pe.Name)
    end
    emit("SLOT",s,st.GovernmentSlotType,pType,pName)
end
local denied=policyWindow(me,pCulture,policyCost and policyCost>0)
local changed=bool(function() return pCulture:PolicyChangeMade() end); local plan,reason=nil,"OBSERVATION_UNAVAILABLE"
if numSlots==0 then plan,reason=false,"NO_POLICY_SLOTS"
elseif policyCost==0 and changed==true then plan,reason=false,"POLICIES_ALREADY_CHANGED"
elseif policyCost and policyCost>0 and policyBalance and policyBalance<policyCost then plan,reason=false,"POLICY_UNLOCK_UNAFFORDABLE"
elseif denied then plan,reason=false,denied
elseif policyCost==0 and changed==false then plan,reason=true,"GENERAL_CHECKS_PASSED"
elseif policyCost and policyCost>0 and policyBalance and policyBalance>=policyCost and policyCurrency then plan,reason=true,"PAID_UNLOCK_REQUIRED" end
emit("POLICY_PLAN",plan,reason,changed)
local eligibleCount,shown,obsoleteCount,unslottable,unknown=0,0,0,0,0
for policy in GameInfo.Policies() do
    local unlocked=bool(function() return pCulture:IsPolicyUnlocked(policy.Hash) end)
    if unlocked==true or unlocked==nil or wanted==policy.PolicyType then
        if unlocked==true then eligibleCount=eligibleCount+1 end
        local obsolete=bool(function() return pCulture:IsPolicyObsolete(policy.Hash) end); local slotAllowed=false
        for slot=0,numSlots-1 do
            local can=bool(function() return pCulture:CanSlotPolicy(policy.Index,slot) end)
            if can==true then slotAllowed=true;break elseif can==nil then slotAllowed=nil end
        end
        local canUse,why=nil,"OBSERVATION_UNAVAILABLE"
        if unlocked==false then canUse,why=false,"POLICY_LOCKED"
        elseif obsolete==true then canUse,why=false,"POLICY_OBSOLETE"
        elseif plan==false then canUse,why=false,reason
        elseif slotAllowed==false then canUse,why=false,"NO_CURRENT_ADD_SLOT_OR_ALREADY_SLOTTED"
        elseif unlocked==true and obsolete==false and slotAllowed==true and plan==true then canUse,why=true,"GENERAL_CHECKS_PASSED" end
        if obsolete==true then obsoleteCount=obsoleteCount+1 end
        if slotAllowed==false then unslottable=unslottable+1 end
        if obsolete==nil or unlocked==nil or slotAllowed==nil then unknown=unknown+1 end
        if wanted==policy.PolicyType or (wanted==nil and obsolete~=true and slotAllowed~=false) then
            shown=shown+1; emit("AVAIL",policy.PolicyType,Locale.Lookup(policy.Name),Locale.Lookup(policy.Description),policy.GovernmentSlotType or "SLOT_WILDCARD",obsolete,canUse,why)
        end
    end
end
local firstCost,firstCurrency,firstBalance=policyCost,policyCurrency,policyBalance
{_LUA_POLICY_PAYMENT}
if policyCost~=firstCost or policyCurrency~=firstCurrency or policyBalance~=firstBalance
 or pCulture:GetCurrentGovernment()~=govIdx or pCulture:GetNumPolicySlots()~=numSlots
 or changed~=bool(function()return pCulture:PolicyChangeMade() end)
 or denied~=policyWindow(me,pCulture,policyCost and policyCost>0) then fail();return end
for s=0,numSlots-1 do
 if types[s]~=pCulture:GetSlotType(s) or indices[s]~=pCulture:GetSlotPolicy(s) then fail();return end
end
if Game.GetLocalPlayer()~=me or Game.GetCurrentGameTurn()~=turn then fail();return end
emit("POLICY_COVERAGE",eligibleCount,shown,obsoleteCount,unslottable,unknown)
print("POLICY_JSON|"..encode({{schema_version=1,rows=rows}}))""")


def build_governors_query(include_ineligible: bool = False) -> str:
    prelude = LUA_JSON + LUA_BOOL_FIELD + LUA_GOVERNOR_COUNTDOWN + LUA_READ_SAFE + _LUA_ACTION_SCOPE + LUA_GAME_TERMINAL
    return prelude + end_lua(f"""local rows,emit=rowSink(); local me=Game.GetLocalPlayer(); local pGovs=Players[me]:GetGovernors()
local scope={{owner=me,turn=Game.GetCurrentGameTurn(),seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),
             civ=PlayerConfigurations[me]:GetCivilizationTypeName()}}
local final=gameTerminal(me)
local earned,spent=pGovs:GetGovernorPoints(),pGovs:GetGovernorPointsSpent()
local roster={{}}
local expand={str(include_ineligible).lower()}; local omittedPromotions,omittedAppointments=0,0
local canSpendTitle=bool(function() return pGovs:CanAppoint() end)
emit("STATUS",earned,spent,canSpendTitle)
local function emitPromos(govType,govHash,g)
    for promo in GameInfo.GovernorPromotionSets() do
        if promo.GovernorType==govType then
            local pr=GameInfo.GovernorPromotions[promo.GovernorPromotion]
            if not pr or pr.GovernorPromotionType~=promo.GovernorPromotion then emit("GOV_UNKNOWN");return end
            local acquired=false
            if g then acquired=bool(function() return g:HasPromotion(pr.Hash) end) end
            if acquired==nil then emit("GOV_UNKNOWN");return end
            if g then roster[govHash].promotions[pr.Hash]=acquired end
            if acquired then
                if expand then emit("GOV_OWNED",govType,pr.GovernorPromotionType,Locale.Lookup(pr.Name),Locale.Lookup(pr.Description),pr.Level or 0,pr.Column or 0) end
            else
                if g then
                    local allowed=bool(function() return pGovs:CanEarnPromotion(govHash,pr.Hash) end)
                    if expand or allowed~=false then emit("GOV_PROMO",govType,pr.GovernorPromotionType,Locale.Lookup(pr.Name),Locale.Lookup(pr.Description),pr.Level or 0,pr.Column or 0,allowed)
                    else omittedPromotions=omittedPromotions+1 end
                else emit("GOV_PROMO",govType,pr.GovernorPromotionType,Locale.Lookup(pr.Name),Locale.Lookup(pr.Description),pr.Level or 0,pr.Column or 0) end
            end
        end
    end
end
local appointedTypes={{}}
for row in GameInfo.Governors() do
    if row.TransitionStrength and row.TransitionStrength>0 then
        local has=bool(function() return pGovs:HasGovernor(row.Hash) end)
        if has==nil or roster[row.Hash] then emit("GOV_UNKNOWN") end
        local entry={{appointed=has,promotions={{}}}}
        roster[row.Hash]=entry
        if has then
            appointedTypes[row.GovernorType]=true; local g=pGovs:GetGovernor(row.Hash)
            local cityID,cityName,established,turnsLeft,assignedCity=-1,"Unassigned",false,0,g:GetAssignedCity()
            if assignedCity then
                cityID,cityName=assignedCity:GetID(),Locale.Lookup(assignedCity:GetName())
                established=bool(function() return g:IsEstablished() end)
                if established==false then turnsLeft=governorCountdown(g) elseif established==nil then turnsLeft=nil end
            end
            local neutralized=observed(function() return g:GetNeutralizedTurns() end)
            if type(neutralized)~="number" or neutralized<0 or neutralized%1~=0 then neutralized=nil end
            local cannotAssign=observed(function()
                local rule=GameInfo.GovernorsCannotAssign[row.GovernorType]
                return rule~=nil and (rule.CannotAssign==true or rule.CannotAssign==1)
            end)
            entry.city,entry.owner=cityID,assignedCity and assignedCity:GetOwner() or nil
            emit("APPOINTED",row.GovernorType,Locale.Lookup(row.Name),Locale.Lookup(row.Title),cityID,cityName,established,turnsLeft,neutralized,cannotAssign,entry.owner)
            emitPromos(row.GovernorType,row.Hash,g)
        end
    end
end
for gov in GameInfo.Governors() do
    if gov.TransitionStrength and gov.TransitionStrength>0 and not appointedTypes[gov.GovernorType] then
        local ever,now=bool(function() return pGovs:CanEverAppointGovernor(gov.Hash) end),canSpendTitle
        local allowed=nil; if ever==false or now==false then allowed=false elseif ever==true and now==true then allowed=true end
        if expand or allowed~=false then
            emit("AVAILABLE",gov.GovernorType,Locale.Lookup(gov.Name),Locale.Lookup(gov.Title),gov.Description and Locale.Lookup(gov.Description) or "",allowed)
            emitPromos(gov.GovernorType,gov.Hash,nil)
        else omittedAppointments=omittedAppointments+1 end
    end
end
-- Candidate checks run after the appointed roster. Re-read the facts that
-- determine whether those earlier choices still describe the same board.
local function unchanged()
    local pg=Players[me]:GetGovernors()
    for hash,entry in pairs(roster) do
        if pg:HasGovernor(hash)~=entry.appointed then return false end
        if entry.appointed then
            local g=pg:GetGovernor(hash)
            for promotion,owned in pairs(entry.promotions) do
                if g:HasPromotion(promotion)~=owned then return false end
            end
            local city=g:GetAssignedCity()
            if city==nil then
                if entry.city~=-1 then return false end
            elseif city:GetID()~=entry.city or city:GetOwner()~=entry.owner then return false end
        end
    end
    return pg:GetGovernorPoints()==earned and pg:GetGovernorPointsSpent()==spent
        and gameTerminal(me)==final and sameScope(scope)
end
local ok,current=pcall(unchanged)
if not ok or not current then emit("GOV_UNKNOWN") end
emit("GOV_COVERAGE",omittedPromotions,omittedAppointments); print("GOVERNOR_JSON|"..encode({{schema_version=2,row_count=#rows,rows=rows}}))""")


def build_city_states_query(player_id: int | None = None, eligibility: dict[int, bool | None] | None = None,
                            *, after: str = "") -> str:
    owner = "Game.GetLocalPlayer()" if player_id is None else str(player_id)
    if player_id is None:
        prefix = LUA_BOOL_FIELD + LUA_GAME_TERMINAL + "local finished=gameTerminal(Game.GetLocalPlayer())\n"
        prefix += """local playable=bool(function() return GameConfiguration.IsPaused() end)==false
            and bool(function() return Players[Game.GetLocalPlayer()]:IsTurnActive() end)==true
            and bool(function() return UI.IsGameCoreBusy() end)==false
"""
        review = """
if playable and tokens>0 and not finished then
    local active=bool(function()
        local gate=EndTurnBlockingTypes.ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN
        local current=NotificationManager.GetFirstEndTurnBlocking(me)
        if not integer(gate) or not integer(current) or gate==EndTurnBlockingTypes.NO_ENDTURN_BLOCKING then return nil end
        if current~=gate then return false end
        local done=pInfluence:IsGivingTokensConsidered()
        if type(done)=="boolean" then return not done and type(pInfluence.SetGivingTokensConsidered)=="function" end
    end)
    if active~=nil then keep=active and "1" or "0" end
end"""
        can_send = """local general=bool(function() return pInfluence:CanGiveInfluence() end)
            local target=bool(function() return pInfluence:CanGiveTokensToPlayer(i) end)
            local allowed=nil
            if general==false or target==false then allowed=false
            elseif general==true and target==true then allowed=true end
            if allowed and not playable then allowed=nil end"""
    else:
        values = ",".join(f"[{t}]={str(a).lower()}" for t, a in (eligibility or {}).items() if a is not None)
        prefix = f"local finished=false; local nativeCanSend={{{values}}}\n"
        review = ""
        can_send = "local allowed=nativeCanSend[i]"
    return prefix + LUA_CS_TYPES + LUA_INT + end_lua(f"""local me={owner}; local pInfluence=Players[me]:GetInfluence(); local pDiplo=Players[me]:GetDiplomacy()
local function envoyCount(value)
    assert(integer(value) and value>=0,"ENVOY_COUNT_UNKNOWN")
    return value
end
local tokens,count=envoyCount(pInfluence:GetTokensToGive()),0
local keep=(finished or tokens==0) and "0" or "?"
{review}
print("TOKENS|"..tokens.."|"..(finished and "FINAL" or "OPEN").."|"..keep)
local function identityFlag(v)
    assert(type(v)=="boolean","CITY_STATE_IDENTITY_UNKNOWN")
    return v
end
local function knownRivals(cs)
    local result={{}}
    for id=0,62 do
        local p=Players[id]
        if id~=me and p and identityFlag(p:IsAlive()) and identityFlag(p:IsMajor()) and identityFlag(pDiplo:HasMet(id)) then
            table.insert(result,id..":"..envoyCount(cs:GetTokensReceived(id)))
        end
    end
    return #result>0 and table.concat(result,",") or "-"
end
for i=0,62 do
    if Players[i] and identityFlag(Players[i]:IsAlive()) and not identityFlag(Players[i]:IsMajor())
        and not identityFlag(Players[i]:IsBarbarian()) and identityFlag(pDiplo:HasMet(i)) then
        local csInf=Players[i]:GetInfluence(); local canReceive=csInf:CanReceiveInfluence()
        assert(type(canReceive)=="boolean","CITY_STATE_IDENTITY_UNKNOWN")
        if canReceive then
            local cfg=PlayerConfigurations[i]; local name=Locale.Lookup(cfg:GetPlayerName())
            local leader=GameInfo.Leaders[cfg:GetLeaderTypeName() or ""]
            local csType=(leader and leader.InheritFrom) and (csTypeMap[leader.InheritFrom] or leader.InheritFrom) or "Unknown"
            local ok,suzID=pcall(function() return csInf:GetSuzerain() end)
            local suzName="None"
            if not ok or type(suzID)~="number" or suzID%1~=0 or suzID< -1 or suzID>62 or suzID==i then
                suzID,suzName="?","unknown"
            elseif suzID>=0 then
                if suzID~=me and pDiplo:HasMet(suzID)~=true then suzID,suzName="?","Unmet Civilization"
                else
                    local ruler=Players[suzID]
                    if not ruler or ruler:IsAlive()~=true or ruler:IsMajor()~=true then suzID,suzName="?","unknown"
                    elseif PlayerConfigurations[suzID] then suzName=Locale.Lookup(PlayerConfigurations[suzID]:GetCivilizationShortDescription())
                    else suzName="Unknown" end
                end
            end
            count=count+1
            {can_send}
            local canSend,capitalID=(finished or tokens==0 or allowed==false) and "0" or (allowed==true and "1" or "?"),""
            pcall(function()
                local cap,vis=Players[i]:GetCities():GetCapitalCity(),PlayersVisibility[me]
                if cap and vis and vis:IsRevealed(cap:GetX(),cap:GetY())==true and cap:GetOwner()==i then
                    local id=cap:GetID(); if type(id)=="number" and id>=0 and id==math.floor(id) then capitalID=tostring(id) end
                end
            end)
            local known,rivals=pcall(knownRivals,csInf)
            local verified,war=pcall(function()
                local ours=identityFlag(pDiplo:IsAtWarWith(i))
                if Players[i]:GetDiplomacy():IsAtWarWith(me)~=ours then return "?" end
                return ours and "1" or "0"
            end)
            print("CS|"..i.."|"..name:gsub("|","/").."|"..csType.."|"..envoyCount(csInf:GetTokensReceived(me)).."|"..suzID.."|"..suzName:gsub("|","/").."|"..canSend.."|"..capitalID.."|"..(known and rivals or "?").."|"..(verified and war or "?"))
        end
    end
end
print("CS_COUNT|"..count)
{after}""")


def build_dedications_query() -> str:
    return LUA_JSON + LUA_DENSE_LEN + end_lua("""local me,e=Game.GetLocalPlayer(),Game.GetEras()
local rows,emit=rowSink()
local heroic,golden,dark=e:HasHeroicGoldenAge(me),e:HasGoldenAge(me),e:HasDarkAge(me)
assert(type(heroic)=="boolean" and type(golden)=="boolean" and type(dark)=="boolean"
 and not (dark and (heroic or golden)), "Dedication age unknown")
local age=heroic and "Heroic" or golden and "Golden" or dark and "Dark" or "Normal"
local era=e:GetCurrentEra(); local entry=GameInfo.Eras[era]
local allowed=e:GetPlayerNumAllowedCommemorations(me)
local active=e:GetPlayerActiveCommemorations(me)
local choices=allowed==0 and {} or e:GetPlayerCommemorateChoices(me)
emit("STATUS",age,era,e:GetPlayerCurrentScore(me),e:GetPlayerDarkAgeThreshold(me),
 e:GetPlayerGoldenAgeThreshold(me),allowed,entry and Locale.Lookup(entry.Name) or "",
 _denseLen(active),_denseLen(choices))
local function info(index)
 local r=GameInfo.CommemorationTypes[index]
 assert(r and r.Index==index,"Dedication index unavailable")
 return r
end
for _,index in ipairs(active or {}) do emit("ACTIVE",index,info(index).CommemorationType) end
local function description(key) return key and Locale.Lookup(key) or "" end
for _,index in ipairs(choices or {}) do
 local r=info(index)
 emit("CHOICE",index,r.CommemorationType,description(r.NormalAgeBonusDescription),
  description(r.GoldenAgeBonusDescription),description(r.DarkAgeBonusDescription))
end
print("DEDICATION_JSON|"..encode({schema_version=1,rows=rows}))""")


def parse_policies_response(lines: list[str]) -> GovernmentStatus:
    schemas = {"GOV": "ssi", "POLICY_PAYMENT": "NSN", "POLICY_PLAN": "BsB",
               "POLICY_COVERAGE": "iiiii", "SLOT": "isss", "AVAIL": "ssssBBs"}
    headers, slots, available = {}, [], []
    for tag, *cells in decode_rows(lines, "POLICY_JSON"):
        if tag not in schemas or not valid_cells(cells, schemas[tag]) or tag in headers:
            raise ValueError(f"Invalid or repeated policy row {tag}")
        if tag == "SLOT":
            index, kind, card, name = cells
            slots.append(PolicySlot(index, kind, None if card == "NONE" else card, None if card == "NONE" else name))
        elif tag == "AVAIL":
            available.append(PolicyInfo(*cells))
        else:
            headers[tag] = cells
    if len(headers) != 4:
        raise ValueError("Incomplete policy headers")
    gov_type, gov_name, slot_count = headers["GOV"]
    slots.sort(key=lambda s: s.slot_index)
    if slot_count != len(slots) or any(s.slot_index != i for i, s in enumerate(slots)):
        raise ValueError("Inconsistent policy slots")
    coverage = dict(zip(("unlocked", "shown", "obsolete", "no_add_slot", "unknown"), headers["POLICY_COVERAGE"]))
    if (min(coverage.values()) < 0 or coverage["shown"] != len(available)
            or len({p.policy_type for p in available}) != len(available)):
        raise ValueError("Inconsistent policy candidates")
    cost, currency, balance = headers["POLICY_PAYMENT"]
    if currency not in (None, "GOLD", "FAITH") or any(v is not None and v < 0 for v in (cost, balance)):
        raise ValueError("Invalid policy payment")
    occupied = [s.current_policy for s in slots if s.current_policy is not None]
    if len(set(occupied)) != len(occupied) or any(not s.slot_type.strip() for s in slots):
        raise ValueError("Invalid occupied policy layout")
    allowed, reason, changed = headers["POLICY_PLAN"]
    if allowed is True:
        free = cost == 0 and changed is False and reason == "GENERAL_CHECKS_PASSED"
        paid = (cost is not None and cost > 0 and currency is not None and balance is not None
                and balance >= cost and reason == "PAID_UNLOCK_REQUIRED")
        if not slots or gov_type == "NONE" or not (free or paid):
            raise ValueError("Policy permission conflicts with payment or layout")
    eligible = [p for p in available if p.can_use_now is True]
    if (len(eligible) > coverage["unlocked"] or (eligible and allowed is not True)
            or any(p.obsolete is not False or p.reason != "GENERAL_CHECKS_PASSED" for p in eligible)):
        raise ValueError("Policy candidate conflicts with eligibility evidence")
    return GovernmentStatus(gov_name, gov_type, slots, available, cost, currency, balance, *headers["POLICY_PLAN"], coverage)


def parse_governors_response(lines: list[str]) -> GovernorStatus:
    status = coverage = None
    appointed, available, promos_by_gov, owned = [], [], {}, {}
    governors, promotions = set(), set()
    occupied = set()
    for p in decode_rows(lines, "GOVERNOR_JSON"):
        t = p[0]
        if t == "GOV_UNKNOWN":
            raise ValueError("Native governor roster unavailable")
        if t == "GOV_COVERAGE" and coverage is None and valid_cells(p[1:], "ii") and min(p[1:]) >= 0:
            coverage = p[1:]
        elif t == "STATUS" and status is None and valid_cells(p[1:], "iiB") and 0 <= p[2] <= p[1]:
            status = p[1:]
        elif t == "APPOINTED" and len(p) in (8, 9, 10, 11) and valid_cells(p[1:7], "sssisB"):
            city, established, eta = p[4], p[6], p[7]
            neutralized, cannot_assign, owner = p[8:] + [None] * (11 - len(p))
            if (city < -1 or any(v is not None and (type(v) is not int or v < 0) for v in (eta, neutralized))
                    or (established is True and (city < 0 or eta != 0))
                    or (established is None and eta is not None)
                    or (city == -1 and eta not in (None, 0))
                    or (city >= 0 and (cannot_assign is True or (len(p) == 11 and owner is None)))
                    or not valid_cells([cannot_assign], "B")
                    or (owner is not None and (city < 0 or type(owner) is not int or not 0 <= owner <= 62))):
                raise ValueError("Invalid governor assignment")
            if owner is not None:
                if (owner, city) in occupied:
                    raise ValueError("Multiple local governors in the same city")
                occupied.add((owner, city))
            appointed.append(AppointedGovernor(p[1], p[2], city, p[5], established, eta,
                                               neutralized_turns=neutralized, cannot_assign=cannot_assign,
                                               assigned_city_owner=owner))
        elif t in ("GOV_OWNED", "GOV_PROMO") and valid_cells(p[1:7], "ssssii"):
            key = (p[1], p[2])
            if (key in promotions or min(p[5:7]) < 0 or not p[2]
                    or (len(p) != 7 and (t != "GOV_PROMO" or not valid_cells(p[7:], "B")))):
                raise ValueError("Invalid or conflicting governor promotion")
            promotions.add(key)
            target = owned if t == "GOV_OWNED" else promos_by_gov
            target.setdefault(p[1], []).append(GovernorPromotion(*p[2:]))
        elif t == "AVAILABLE" and valid_cells(p[1:], "ssssB"):
            available.append(GovernorInfo(*p[1:5], can_appoint=p[5]))
        else:
            raise ValueError("Malformed or repeated governor row")
        if t in ("APPOINTED", "AVAILABLE"):
            if not p[1] or p[1] in governors:
                raise ValueError("Invalid or repeated governor")
            governors.add(p[1])
    if status is None or coverage is None:
        raise ValueError("Incomplete governor headers")
    if promos_by_gov.keys() - governors or owned.keys() - {g.governor_type for g in appointed}:
        raise ValueError("Unknown governor for promotion")
    earned, pts_spent, allowed = status
    pts_avail, can_appoint = earned - pts_spent, allowed is True
    omitted_p, omitted_a = coverage
    for gov in appointed:
        gov.available_promotions = promos_by_gov.get(gov.governor_type, [])
        gov.acquired_promotions = owned.get(gov.governor_type, [])
        if pts_avail == 0 and any(p.can_earn is True for p in gov.available_promotions):
            raise ValueError("Available promotion conflicts with title budget")
    for gov in available:
        if gov.can_appoint is True and not (can_appoint and pts_avail > 0):
            raise ValueError("Available governor conflicts with appointment budget")
        base_seen = False
        for pr in promos_by_gov.get(gov.governor_type, []):
            if pr.can_earn is not None:
                raise ValueError("Promotion eligibility for unappointed governor")
            if pr.level == 0:
                if base_seen:
                    raise ValueError("Multiple governor base abilities")
                base_seen = True
                gov.base_ability, gov.base_ability_desc = pr.name, pr.description
            else: gov.promotions.append(pr)
    can_appoint = can_appoint and pts_avail > 0 and any(gov.can_appoint is True for gov in available)
    return GovernorStatus(pts_avail, pts_spent, can_appoint, appointed, available, omitted_p, omitted_a)


def _rival_counts(field: str) -> dict[str, int] | None:
    if field == "?":
        return None
    if field == "-":
        return {}
    result = {}
    for item in field.split(","):
        key, count = item.split(":")
        player = str(native_integer(key, minimum=0, maximum=62))
        if player in result:
            raise ValueError("Duplicate rival envoy count")
        result[player] = native_integer(count, minimum=0)
    return result


def parse_city_states_response(lines: list[str]) -> EnvoyStatus:
    rows = [line.split("|") for line in lines if line != SENTINEL]
    # Older recorded decisions lack both the review gate and foreign counts.
    extended = bool(rows and len(rows[0]) == 4)
    flags = {"0": False, "1": True, "?": None}
    if (len(rows) < 2 or rows[0][0] != "TOKENS" or len(rows[0]) < 2
            or (extended and (rows[0][2] not in ("OPEN", "FINAL") or rows[0][3] not in flags))
            or (not extended and rows[0][2:] not in ([], ["FINAL"]))
            or rows[-1] != ["CS_COUNT", str(len(rows) - 2)]):
        raise ValueError("Missing or inconsistent city-state count")
    tokens = native_integer(rows[0][1], minimum=0)
    finished = rows[0][2:3] == ["FINAL"]
    keep = flags[rows[0][3]] if extended else None
    if keep and (finished or not tokens):
        raise ValueError("Impossible envoy review")
    city_states, seen, suzerains = [], set(), {}
    for row in rows[1:-1]:
        if (len(row) != (11 if extended else 9) or row[0] != "CS" or row[7] not in flags
                or (extended and row[10] not in flags)):
            raise ValueError("Malformed city-state observation")
        player = native_integer(row[1], minimum=0, maximum=62)
        if player in seen or (not tokens and row[7] == "1") or (finished and row[7] != "0"):
            raise ValueError("Duplicate city-state or impossible envoy eligibility")
        seen.add(player)
        cap = native_integer(row[8], minimum=0, maximum=0xFFFFFFFF) if row[8] else None
        suzerain = None if row[5] == "?" else native_integer(row[5], minimum=-1, maximum=62)
        if ((suzerain == -1) != (row[6] == "None")
                or (suzerain is not None and row[6] in ("unknown", "Unmet Civilization"))
                or (suzerain is None and row[6] not in ("unknown", "Unmet Civilization"))):
            raise ValueError("Invalid suzerain observation")
        if not all(row[i].strip() for i in (2, 3, 6)):
            raise ValueError("Missing city-state identity or type")
        if suzerain is not None and suzerain >= 0 and suzerains.setdefault(suzerain, row[6]) != row[6]:
            raise ValueError("One suzerain has conflicting identities")
        city_states.append(CityStateInfo(player, row[2], row[3], native_integer(row[4], minimum=0),
            suzerain, row[6], flags[row[7]], cap, _rival_counts(row[9]) if extended else None,
            flags[row[10]] if extended else None))
    if any(city.suzerain_id in seen for city in city_states):
        raise ValueError("A city-state cannot be a suzerain")
    if any(int(pid) in seen for city in city_states for pid in city.known_rival_envoys or ()):
        raise ValueError("A city-state cannot be a rival major")
    return EnvoyStatus(tokens, city_states, finished, keep)


def parse_dedications_response(lines: list[str]) -> DedicationStatus:
    try:
        records = decode_rows(lines, "DEDICATION_JSON")
    except ValueError as exc:
        raise ValueError("Dedication response unavailable") from exc
    if not records or records[0][0] != "STATUS" or not valid_cells(records[0][1:], "siiiiisii"):
        raise ValueError("Dedication status missing or malformed")
    _, age, era, score, dark, gold, allowed, name, nactive, nchoices = records[0]
    if age not in {"Normal", "Golden", "Heroic", "Dark"} or min(era, allowed, nactive, nchoices) < 0:
        raise ValueError("Dedication age, era or selection count invalid")
    active, choices = {}, {}
    for tag, *cells in records[1:]:
        if tag not in ("ACTIVE", "CHOICE") or not valid_cells(cells, "is" if tag == "ACTIVE" else "issss"):
            raise ValueError("Dedication entry malformed")
        target = active if tag == "ACTIVE" else choices
        index, key = cells[:2]
        if index < 0 or index in target or not key:
            raise ValueError("Dedication identity invalid or repeated")
        target[index] = key if tag == "ACTIVE" else DedicationChoice(*cells)
    if len(active) != nactive or len(choices) != nchoices:
        raise ValueError("Dedication count mismatch")
    # The native candidate pool can retain selections already used this era.
    identities = dict(active)
    for index, choice in choices.items():
        if identities.setdefault(index, choice.name) != choice.name:
            raise ValueError("Dedication identity changed")
    available = [choice for i, choice in choices.items() if i not in active]
    if len(set(identities.values())) != len(identities) or len(available) < allowed:
        raise ValueError("Dedication choices missing or repeated")
    return DedicationStatus(age, era, score, dark, gold, allowed, list(active.values()), available if allowed else [], name)
