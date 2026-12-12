from __future__ import annotations

from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows
from civ_mcp.lua._query_lib import LUA_CURRENT_RESEARCH
from civ_mcp.lua.models import (
    CivicOption,
    LockedCivic,
    LockedTech,
    TechCivicStatus,
    TechOption,
)


def build_tech_civics_query() -> str:
    return (LUA_JSON + LUA_CURRENT_RESEARCH + r"""
local rows,emit=rowSink()
local function finish()
    print("TECH_JSON|"..encode({schema_version=1,rows=rows}))
    print("{SENTINEL}")
end
local id = Game.GetLocalPlayer()
local te = Players[id]:GetTechs()
local cu = Players[id]:GetCulture()
local techIdx,civicIdx = currentResearch(te,cu)
local techName = "None"
local techTurns = -1
if techIdx >= 0 then
    techName = Locale.Lookup(GameInfo.Technologies[techIdx].Name)
    techTurns = te:GetTurnsToResearch(techIdx)
end
local function readNumber(fn)
    local ok, value = pcall(fn)
    if ok and type(value) == "number" and value == value
        and value ~= math.huge and value ~= -math.huge and value >= 0 then
        return value
    end
    return nil
end
local cultureYield = readNumber(function() return cu:GetCultureYield() end)
local civicFacts = {}
local function readCivic(index)
    if civicFacts[index] then return civicFacts[index] end
    local cost = readNumber(function() return cu:GetCultureCost(index) end)
    local progress = readNumber(function() return cu:GetCulturalProgress(index) end)
    local pct, turns, turnsSource = nil, nil, "unknown"
    if cost and cost > 0 and progress then
        pct = math.floor(progress * 100 / cost)
        if cultureYield and cultureYield > 0 then
            if index == civicIdx then
                turns = readNumber(function() return cu:GetTurnsLeft() end)
                if turns ~= nil then turnsSource = "native_current" end
            end
            if turns == nil then
                turns = readNumber(function() return cu:GetTurnsToProgressCivic(index) end)
                if turns ~= nil then turnsSource = "native_civic" end
            end
            if turns == nil then
                turns = math.ceil(math.max(0, cost - progress) / cultureYield)
                turnsSource = "remaining_cost_estimate"
            end
        end
    end
    local facts = {cost=cost, progress=progress, pct=pct, turns=turns, turnsSource=turnsSource}
    civicFacts[index] = facts
    return facts
end
local civicName = "None"
local civicTurns, civicPct, civicTurnsSource = nil, nil, "unknown"
if civicIdx >= 0 then
    civicName = Locale.Lookup(GameInfo.Civics[civicIdx].Name)
    local facts = readCivic(civicIdx)
    civicTurns, civicPct, civicTurnsSource = facts.turns, facts.pct, facts.turnsSource
end
emit("CURRENT", techName, techTurns, civicName, civicTurns, civicPct, civicTurnsSource)
local boostsByTech = {}
local boostsByCivic = {}
for b in GameInfo.Boosts() do
    if b.TechnologyType then boostsByTech[b.TechnologyType] = b end
    if b.CivicType then boostsByCivic[b.CivicType] = b end
end
local function collectPrereqs(index, tableName, target, prereq)
    for row in GameInfo[tableName]() do
        local key = row[target]
        if not index[key] then index[key] = {} end
        table.insert(index[key], row[prereq])
    end
end
local function boostDescription(boost)
    if boost and boost.TriggerDescription then return Locale.Lookup(boost.TriggerDescription) end
    return ""
end
local techPrereqs = {}
pcall(collectPrereqs, techPrereqs, "TechnologyPrereqs", "Technology", "PrereqTech")
-- Restrict to the local player before grouping by tech. A replacement may be
-- unlocked by a different tech, or even a civic, from the item it replaces.
local traits, included, excluded, candidates, byTech = {}, {}, {}, {}, {}
local cfg = PlayerConfigurations and PlayerConfigurations[id]
local function readTraits(source, key, value)
    if source and value then
        for row in source() do if row[key] == value then traits[row.TraitType] = true end end
    end
end
readTraits(GameInfo.CivilizationTraits, "CivilizationType", cfg and cfg:GetCivilizationTypeName())
readTraits(GameInfo.LeaderTraits, "LeaderType", cfg and cfg.GetLeaderTypeName and cfg:GetLeaderTypeName())
local function collect(source, key, prefix)
    if not source then return end
    for row in source() do
        if not row.TraitType or (row.TraitType ~= "TRAIT_BARBARIAN" and traits[row.TraitType]) then
            local item = row[key]
            if item then included[item] = true end
            local tech = row.PrereqTech or row.InitiatorPrereqTech
            if tech and row.Name then candidates[#candidates+1] = {item,tech,row.Name,prefix or ""} end
        end
    end
end
collect(GameInfo.Units, "UnitType")
collect(GameInfo.Buildings, "BuildingType")
collect(GameInfo.Districts, "DistrictType")
collect(GameInfo.Improvements, "ImprovementType")
collect(GameInfo.Resources, "ResourceType", "Reveals ")
collect(GameInfo.Projects, "ProjectType", "Project: ")
collect(GameInfo.Governments, "GovernmentType")
collect(GameInfo.Policies, "PolicyType")
collect(GameInfo.DiplomaticActions, "DiplomaticActionType")
for _,kind in ipairs({"Unit","Building","District"}) do
    local source = GameInfo[kind.."Replaces"]
    if source then
        for row in source() do
            if included[row["CivUnique"..kind.."Type"]] then excluded[row["Replaces"..kind.."Type"]] = true end
        end
    end
end
if GameInfo.ExcludedDistricts then
    for row in GameInfo.ExcludedDistricts() do
        if traits[row.TraitType] then excluded[row.DistrictType] = true end
    end
end
for _,entry in ipairs(candidates) do
    local key, tech = entry[1], entry[2]
    if not excluded[key] then
        byTech[tech] = byTech[tech] or {}
        table.insert(byTech[tech], entry[4]..Locale.Lookup(entry[3]))
    end
end
local techEligibility = {}
for tech in GameInfo.Technologies() do
    if tech.Repeatable==true or not te:HasTech(tech.Index) then
        local checked, allowed = pcall(function() return te:CanResearch(tech.Index) end)
        if not checked or type(allowed) ~= "boolean" then
            emit("ERR:ELIGIBILITY_UNKNOWN", tech.TechnologyType)
            finish()
            return
        end
        techEligibility[tech.Index] = allowed
    end
    if techEligibility[tech.Index] == true then
        local cost = te:GetResearchCost(tech.Index)
        local progress = te:GetResearchProgress(tech.Index)
        local turns = te:GetTurnsToResearch(tech.Index)
        local pct = cost > 0 and math.floor(progress * 100 / cost) or 0
        local boosted = te:HasBoostBeenTriggered(tech.Index)
        local boostDesc = boostDescription(boostsByTech[tech.TechnologyType])
        local unlocks = byTech[tech.TechnologyType] or {}
        emit("TECH", Locale.Lookup(tech.Name), tech.TechnologyType, cost, pct, turns, boosted, boostDesc,
            table.concat(unlocks, ", "), table.concat(techPrereqs[tech.TechnologyType] or {}, ","), tech.EraType or "")
    end
end
local completedTechs = 0
for tech in GameInfo.Technologies() do
    if te:HasTech(tech.Index) then completedTechs = completedTechs + 1 end
end
local completedCivics = 0
for civic in GameInfo.Civics() do
    if cu:HasCivic(civic.Index) then completedCivics = completedCivics + 1 end
end
emit("COMPLETED", completedTechs, completedCivics)
local curEra = Game.GetEras():GetCurrentEra()
local prereqs = {}
collectPrereqs(prereqs, "CivicPrereqs", "Civic", "PrereqCivic")
local eraLookup = {}
for e in GameInfo.Eras() do eraLookup[e.EraType] = e.Index end
local civicEligibility = {}
for civic in GameInfo.Civics() do
    if civic.Repeatable==true or not cu:HasCivic(civic.Index) then
        local checked, canProgress = pcall(function() return cu:CanProgress(civic.Index) end)
        if not checked or type(canProgress) ~= "boolean" then
            emit("ERR:ELIGIBILITY_UNKNOWN", civic.CivicType)
            finish()
            return
        end
        civicEligibility[civic.Index] = canProgress
        if canProgress == true then
            local facts = readCivic(civic.Index)
            local boosted = cu:HasBoostBeenTriggered(civic.Index)
            local boostDesc = boostDescription(boostsByCivic[civic.CivicType])
            emit("CIVIC", Locale.Lookup(civic.Name), civic.CivicType, facts.cost, facts.pct, facts.turns,
                boosted, boostDesc, table.concat(prereqs[civic.CivicType] or {}, ","), civic.EraType or "", facts.turnsSource)
        end
    end
end
local function reportLocked(tag, entries, typeField, eligibility, prereqIndex, boosts, player, hasCompleted)
    for row in entries() do
        if eligibility[row.Index] == false and (eraLookup[row.EraType] or 99) <= curEra + 2 then
            local key, missing = row[typeField], A()
            for _, prereqType in ipairs(prereqIndex[key] or {}) do
                local prereq = entries[prereqType]
                if prereq and not player[hasCompleted](player, prereq.Index) then
                    table.insert(missing, Locale.Lookup(prereq.Name))
                end
            end
            if #missing > 0 then
                local boostDesc = boostDescription(boosts[key])
                local boosted = player:HasBoostBeenTriggered(row.Index)
                emit(tag, Locale.Lookup(row.Name), key, missing, row.EraType or "", boosted, boostDesc)
            end
        end
    end
end
reportLocked("LOCKED_CIVIC", GameInfo.Civics, "CivicType", civicEligibility, prereqs, boostsByCivic, cu, "HasCivic")
reportLocked("LOCKED_TECH", GameInfo.Technologies, "TechnologyType", techEligibility, techPrereqs, boostsByTech, te, "HasTech")
finish()
""").replace("{SENTINEL}", SENTINEL)


def _optional_int(value) -> int | None:
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def parse_tech_civics_response(lines: list[str]) -> TechCivicStatus:
    current_research = "None"
    current_research_turns = -1
    current_civic = "None"
    current_civic_turns: int | None = -1
    current_civic_progress_pct: int | None = None
    current_civic_turns_source: str | None = None
    available_techs: list[TechOption] = []
    available_civics: list[CivicOption] = []
    completed_tech_count = 0
    completed_civic_count = 0
    locked_civics: list[LockedCivic] = []
    locked_techs: list[LockedTech] = []

    for parts in decode_rows(lines, "TECH_JSON"):
        tag = parts[0]
        if tag.startswith("ERR:"):
            raise ValueError("|".join(str(value) for value in parts))
        if tag == "COMPLETED":
            completed_tech_count = int(parts[1]) if len(parts) > 1 else 0
            completed_civic_count = int(parts[2]) if len(parts) > 2 else 0
        elif tag == "CURRENT":
            current_research = parts[1]
            current_research_turns = int(parts[2])
            current_civic = parts[3]
            current_civic_turns = _optional_int(parts[4])
            current_civic_progress_pct = _optional_int(parts[5])
            current_civic_turns_source = parts[6]
        elif tag == "TECH" and len(parts) == 11:
            available_techs.append(TechOption(
                name=parts[1], tech_type=parts[2], cost=int(parts[3]),
                progress_pct=int(parts[4]), turns=int(parts[5]),
                boosted=parts[6] is True, boost_desc=parts[7], unlocks=parts[8],
                prereqs=parts[9], era=parts[10],
            ))
        elif tag == "CIVIC" and len(parts) == 11:
            available_civics.append(CivicOption(
                name=parts[1], civic_type=parts[2], cost=_optional_int(parts[3]),
                progress_pct=_optional_int(parts[4]), turns=_optional_int(parts[5]),
                boosted=parts[6] is True, boost_desc=parts[7],
                prereqs=parts[8], era=parts[9], turns_source=parts[10],
            ))
        elif tag in ("LOCKED_CIVIC", "LOCKED_TECH") and len(parts) == 7:
            fields = (parts[1], parts[2], parts[3], parts[4], parts[5] is True, parts[6])
            if tag == "LOCKED_CIVIC":
                locked_civics.append(LockedCivic(*fields))
            else:
                locked_techs.append(LockedTech(*fields))

    return TechCivicStatus(
        current_research=current_research,
        current_research_turns=current_research_turns,
        current_civic=current_civic,
        current_civic_turns=current_civic_turns,
        current_civic_progress_pct=current_civic_progress_pct,
        current_civic_turns_source=current_civic_turns_source,
        available_techs=available_techs,
        available_civics=available_civics,
        completed_tech_count=completed_tech_count,
        completed_civic_count=completed_civic_count,
        locked_civics=locked_civics or None,
        locked_techs=locked_techs or None,
    )
