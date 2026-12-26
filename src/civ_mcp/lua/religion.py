from __future__ import annotations

from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua._witness import W_CORE
from civ_mcp.lua.religion_plan import BELIEF_FACTS
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows
from civ_mcp.lua._query_lib import LUA_RELIGION_NAME
from civ_mcp.lua.models import (
    BeliefInfo,
    CityReligionInfo,
    PantheonStatus,
    ReligionBeliefOption,
    ReligionFoundingStatus,
    ReligionStatus,
    ReligionSummary,
)


def build_pantheon_status_query() -> str:
    return LUA_JSON + r"""
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local pReligion = Players[me]:GetReligion()
local currentPantheon = pReligion:GetPantheon()
local faith = pReligion:GetFaithBalance()
local hasPantheon = currentPantheon >= 0
local beliefName = "None"
local beliefType = "None"
if hasPantheon then
    local entry = GameInfo.Beliefs[currentPantheon]
    if entry then
        beliefType = entry.BeliefType
        beliefName = Locale.Lookup(entry.Name)
    end
end
emit("STATUS", hasPantheon, beliefType, beliefName, faith)
if not hasPantheon then
    local gameReligion=Game.GetReligion()
    for belief in GameInfo.Beliefs() do
        if belief.BeliefClassType == "BELIEF_CLASS_PANTHEON"
           and gameReligion:IsInSomePantheon(belief.Index)==false
           and gameReligion:IsInSomeReligion(belief.Index)==false
           and gameReligion:IsTooManyForReligion(belief.Index,pReligion:GetReligionTypeCreated())==false then
            emit("BELIEF", belief.BeliefType, Locale.Lookup(belief.Name), Locale.Lookup(belief.Description))
        end
    end
end
print("PANTHEON_JSON|"..encode({schema_version=1,rows=rows}))
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_religion_beliefs_query() -> str:
    return LUA_JSON + W_CORE + BELIEF_FACTS + LUA_RELIGION_NAME + r"""
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local pRel = Players[me]:GetReligion()
local relCreated = pRel:GetReligionTypeCreated()
local faith = pRel:GetFaithBalance()
local pantheon = pRel:GetPantheon()

if relCreated >= 0 then
    local ok,slots=pcall(beliefSlots,me,relCreated)
    if ok then emit("UNSPENT",slots) end
    local rRow = GameInfo.Religions[relCreated]
    if rRow then
        emit("MYRELIGION", rRow.ReligionType, foundedReligionName(relCreated))
    end
end
local ok,earned=pcall(function() return pRel:GetNumBeliefsEarned() end)
if not ok or type(earned)~="number" or earned<0 or earned%1~=0 then earned=nil end
local held
if relCreated<0 and earned==0 then
    local known,value=pcall(function() return pRel:HasReligiousFoundingUnit() end)
    if known and type(value)=="boolean" then held=value end
end
emit("STATUS", relCreated, pantheon, faith, earned, held)

local gameReligion = Game.GetReligion()
local function beliefAvailable(index)
    local inPantheon = gameReligion:IsInSomePantheon(index)
    local inReligion = gameReligion:IsInSomeReligion(index)
    local tooMany = gameReligion:IsTooManyForReligion(index, relCreated)
    assert(type(inPantheon)=="boolean" and type(inReligion)=="boolean" and type(tooMany)=="boolean", "BELIEF_AVAILABILITY_UNKNOWN")
    return not inPantheon and not inReligion and not tooMany
end

for row in GameInfo.Religions() do
    if row.Pantheon==false and gameReligion:HasBeenFounded(row.Index)==false then
        if row.RequiresCustomName==false then
            emit("RELIGION", row.ReligionType, Locale.Lookup(row.Name))
        elseif row.RequiresCustomName==true then
            local known,rename=pcall(function() return GameCapabilities.HasCapability("CAPABILITY_RENAME") end)
            if known and type(rename)=="boolean" then
                emit("RELIGION", row.ReligionType, Locale.Lookup(row.Name), rename)
            end
        end
    end
end

local classes = {"BELIEF_CLASS_FOLLOWER", "BELIEF_CLASS_FOUNDER", "BELIEF_CLASS_ENHANCER", "BELIEF_CLASS_WORSHIP"}
for _, cls in ipairs(classes) do
    for belief in GameInfo.Beliefs() do
        if belief.BeliefClassType == cls and beliefAvailable(belief.Index) then
            emit("BELIEF", cls, belief.BeliefType, Locale.Lookup(belief.Name), Locale.Lookup(belief.Description))
        end
    end
end
print("RELIGION_BELIEFS_JSON|"..encode({schema_version=1,rows=rows}))
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def parse_religion_beliefs_response(lines: list[str]) -> ReligionFoundingStatus:
    status = ReligionFoundingStatus(
        has_religion=False,
        religion_type=None,
        religion_name=None,
        pantheon_index=-1,
        faith_balance=0.0,
    )
    for parts in decode_rows(lines, "RELIGION_BELIEFS_JSON"):
        tag = parts[0]
        if tag == "UNSPENT" and len(parts) == 2 and type(parts[1]) is int and 0 <= parts[1] <= 2:
            status.unspent_slots = parts[1]
        elif tag == "MYRELIGION":
            status.has_religion = True
            status.religion_type = parts[1]
            status.religion_name = parts[2] if len(parts) > 2 else parts[1]
        elif tag == "STATUS":
            if len(parts) >= 4:
                status.has_religion = int(parts[1]) >= 0
                status.pantheon_index = int(parts[2])
                status.faith_balance = float(parts[3])
                if len(parts) > 4 and type(parts[4]) is int and parts[4] >= 0:
                    status.beliefs_earned = parts[4]
                if len(parts) > 5 and type(parts[5]) is bool:
                    status.has_founding_unit = parts[5]
        elif tag == "RELIGION" and len(parts) >= 3:
            status.available_religions.append((parts[1], parts[2]))
            if len(parts) > 3 and parts[3] is True:
                status.custom_name_required.append(parts[1])
        elif tag == "BELIEF" and len(parts) >= 5:
            cls = parts[1]
            opt = ReligionBeliefOption(
                belief_class=cls,
                belief_type=parts[2],
                name=parts[3],
                description=parts[4],
            )
            status.beliefs_by_class.setdefault(cls, []).append(opt)
    return status


def parse_pantheon_status_response(lines: list[str]) -> PantheonStatus:
    has_pantheon = False
    current_belief = None
    current_belief_name = None
    faith_balance = 0.0
    beliefs: list[BeliefInfo] = []

    for parts in decode_rows(lines, "PANTHEON_JSON"):
        if parts[0] == "STATUS" and len(parts) >= 5:
            has_pantheon = parts[1] is True
            current_belief = parts[2] if parts[2] != "None" else None
            current_belief_name = parts[3] if parts[3] != "None" else None
            faith_balance = float(parts[4])
        elif parts[0] == "BELIEF" and len(parts) >= 4:
            beliefs.append(BeliefInfo(
                belief_type=parts[1],
                name=parts[2],
                description=parts[3],
            ))

    return PantheonStatus(
        has_pantheon=has_pantheon,
        current_belief=current_belief,
        current_belief_name=current_belief_name,
        faith_balance=faith_balance,
        available_beliefs=beliefs,
    )


def build_religion_status_query() -> str:
    return LUA_JSON + LUA_RELIGION_NAME + r"""
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local pVis = PlayersVisibility[me]
local pDiplo = Players[me]:GetDiplomacy()
for pid = 0, 62 do
    local p = Players[pid]
    if p and p:IsMajor() and p:IsAlive() then
        if pid == me or pDiplo:HasMet(pid) then
            local cfg = PlayerConfigurations[pid]
            local civName = Locale.Lookup(cfg:GetCivilizationShortDescription())
            for _, c in p:GetCities():Members() do
                local cx, cy = c:GetX(), c:GetY()
                if pid == me or pVis:IsRevealed(cx, cy) then
                    local cityName = Locale.Lookup(c:GetName())
                    local cityRel = c:GetReligion()
                    local majRel = cityRel:GetMajorityReligion()
                    local relName = "none"
                    if majRel >= 0 then relName = foundedReligionName(majRel) end
                    local pop = c:GetPopulation()
                    local followers = A()
                    local rels = cityRel:GetReligionsInCity()
                    if rels then
                        for _, r in ipairs(rels) do
                            if r.Religion >= 0 then
                                local rName = foundedReligionName(r.Religion)
                                followers[#followers+1] = A({rName, r.Followers})
                            end
                        end
                    end
                    emit("RCITY", pid, civName, cityName, relName, pop, followers)
                end
            end
        end
    end
end
local relTotals = {}
local nMajors = 0
for i = 0, 62 do
    local p = Players[i]
    if p and p:IsMajor() and p:IsAlive() then
        nMajors = nMajors + 1
        local majRel = p:GetReligion():GetReligionInMajorityOfCities()
        if majRel >= 0 then
            local rName = foundedReligionName(majRel)
            relTotals[rName] = (relTotals[rName] or 0) + 1
        end
    end
end
for rName, count in pairs(relTotals) do
    emit("RSUMMARY", rName, count, nMajors)
end
print("RELIGION_STATUS_JSON|"..encode({schema_version=1,rows=rows}))
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def parse_religion_status_response(lines: list[str]) -> ReligionStatus:
    cities: list[CityReligionInfo] = []
    summary: list[ReligionSummary] = []
    for parts in decode_rows(lines, "RELIGION_STATUS_JSON"):
        if parts[0] == "RCITY" and len(parts) >= 7:
            followers: dict[str, int] = {}
            if type(parts[6]) is list:
                for entry in parts[6]:
                    if type(entry) is list and len(entry) == 2 and isinstance(entry[0], str):
                        try:
                            followers[entry[0]] = int(entry[1])
                        except (TypeError, ValueError, OverflowError):
                            pass
            cities.append(CityReligionInfo(
                player_id=int(parts[1]),
                civ_name=parts[2],
                city_name=parts[3],
                majority_religion=parts[4],
                population=int(parts[5]),
                followers=followers,
            ))
        elif parts[0] == "RSUMMARY" and len(parts) >= 4:
            summary.append(ReligionSummary(
                religion_name=parts[1],
                civs_with_majority=int(parts[2]),
                total_majors=int(parts[3]),
            ))
    return ReligionStatus(cities=cities, summary=summary)
