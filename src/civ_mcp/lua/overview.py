from __future__ import annotations

import re

from civ_mcp.observation import Observation
from civ_mcp.lua._helpers import SENTINEL, _int
from civ_mcp.lua._query_lib import LUA_RELIGION_SLOTS
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows
from civ_mcp.lua.models import (
    GameOverStatus,
    GameOverview,
    ReligionInfo,
    ScoreCategory,
    ScoreEntry,
)


def build_overview_query() -> str:
    return LUA_JSON + LUA_RELIGION_SLOTS + r"""
local rows,emit=rowSink()
local id = Game.GetLocalPlayer()
local p = Players[id]
local cfg = PlayerConfigurations[id]
local civilizationType, leaderType = "", ""
pcall(function()
    local value = cfg:GetCivilizationTypeName()
    if type(value) == "string" and value:match("^CIVILIZATION_[A-Z0-9_]+$") then civilizationType = value end
end)
pcall(function()
    local value = cfg:GetLeaderTypeName()
    if type(value) == "string" and value:match("^LEADER_[A-Z0-9_]+$") then leaderType = value end
end)
local tr = p:GetTreasury()
local te = p:GetTechs()
local cu = p:GetCulture()
local re = p:GetReligion()
local techIdx = te:GetResearchingTech()
local civicIdx = cu:GetProgressingCivic()
local techName = "None"
if techIdx >= 0 then techName = Locale.Lookup(GameInfo.Technologies[techIdx].Name) end
local civicName = "None"
if civicIdx >= 0 then civicName = Locale.Lookup(GameInfo.Civics[civicIdx].Name) end
local nCities = 0; local totalPop = 0; for i, c in p:GetCities():Members() do nCities = nCities + 1; totalPop = totalPop + c:GetPopulation() end
local nUnits = 0
local unitCounts = {}
local unitMaint = 0
for i, u in p:GetUnits():Members() do
    nUnits = nUnits + 1
    local entry = GameInfo.Units[u:GetType()]
    if entry then
        local shortName = Locale.Lookup(entry.Name)
        unitCounts[shortName] = (unitCounts[shortName] or 0) + 1
        unitMaint = unitMaint + (entry.Maintenance or 0)
    end
end
local myScore = p:GetScore()
local favor = p:GetFavor()
local favorPerTurn = p:GetFavorPerTurn()
local pDiplo = p:GetDiplomacy()
emit("OVERVIEW", Game.GetCurrentGameTurn(), id, Locale.Lookup(cfg:GetCivilizationShortDescription()):gsub("|", "/"), Locale.Lookup(cfg:GetLeaderName()):gsub("|", "/"), tonumber(string.format("%.1f", tr:GetGoldBalance())), tonumber(string.format("%.1f", tr:GetGoldYield() - tr:GetTotalMaintenance())), tonumber(string.format("%.1f", te:GetScienceYield())), tonumber(string.format("%.1f", cu:GetCultureYield())), tonumber(string.format("%.1f", re:GetFaithBalance())), techName, civicName, nCities, nUnits, myScore, favor, favorPerTurn, totalPop, tonumber(string.format("%.1f", tr:GetGoldYield())), tonumber(string.format("%.1f", tr:GetTotalMaintenance())))
emit("IDENTITY", id, civilizationType, leaderType)
local categoryCount = 0
local categoriesOK = pcall(function()
    for row in GameInfo.ScoringCategories() do
        assert(type(row.CategoryType) == "string" and row.CategoryType ~= "")
        assert(type(row.Multiplier) == "number" and row.Multiplier % 1 == 0)
        if row.Multiplier > 0 then
            local value = p:GetCategoryScore(row.Index)
            assert(type(value) == "number" and value >= 0 and value % 1 == 0)
            local name = row.CategoryType
            pcall(function() name = Locale.Lookup(row.Name or row.CategoryType) end)
            emit("SCORECATEGORY", row.CategoryType, tostring(name):gsub("[|\\r\\n]", "/"), row.Multiplier, value)
            categoryCount = categoryCount + 1
        end
    end
end)
emit("SCORECATEGORIES", categoriesOK and categoryCount or nil, Game.GetCurrentGameTurn(), id)
for i = 0, 62 do
    if i ~= id and Players[i] and Players[i]:IsAlive() and Players[i]:IsMajor() and pDiplo:HasMet(i) then
        local oCfg = PlayerConfigurations[i]
        emit("RANK", i, Locale.Lookup(oCfg:GetCivilizationShortDescription()):gsub("|", "/"), Players[i]:GetScore())
    end
end
local pVis = PlayersVisibility[id]
local totalPlots = Map.GetPlotCount()
local revLand, totalLand = 0, 0
for i = 0, totalPlots - 1 do
    local plot = Map.GetPlotByIndex(i)
    if not plot:IsWater() then
        totalLand = totalLand + 1
        if pVis:IsRevealed(plot:GetX(), plot:GetY()) then revLand = revLand + 1 end
    end
end
emit("EXPLORE", revLand, totalLand)
for i = 0, 62 do
    if Players[i] and Players[i]:IsMajor() and Players[i]:IsAlive() then
        local rType = Players[i]:GetReligion():GetReligionTypeCreated()
        if rType >= 0 then
            if i == id or pDiplo:HasMet(i) then
                local rName = "Unknown"
                local rEntry = GameInfo.Religions[rType]
                if rEntry then rName = Locale.Lookup(rEntry.Name) end
                local oCfg = PlayerConfigurations[i]
                local civName = Locale.Lookup(oCfg:GetCivilizationShortDescription())
                emit("REL", i, civName, rName)
            end
        end
    end
end
emit("RELSLOTS", religionSlots())
local eraManager = Game.GetEras()
local eraIdx = eraManager:GetCurrentEra()
local eraEntry = GameInfo.Eras[eraIdx]
local eraName = eraEntry and Locale.Lookup(eraEntry.Name) or "Unknown"
local eraScore = eraManager:GetPlayerCurrentScore(id)
local darkThresh = eraManager:GetPlayerDarkAgeThreshold(id)
local goldenThresh = eraManager:GetPlayerGoldenAgeThreshold(id)
local age = "unknown"
pcall(function()
    local heroic = eraManager:HasHeroicGoldenAge(id)
    local golden = eraManager:HasGoldenAge(id)
    local dark = eraManager:HasDarkAge(id)
    if type(heroic) == "boolean" and type(golden) == "boolean" and type(dark) == "boolean"
        and not (dark and (heroic or golden)) then
        if heroic then age = "Heroic"
        elseif golden then age = "Golden"
        elseif dark then age = "Dark"
        else age = "Normal" end
    end
end)
emit("ERA", eraName, eraScore, darkThresh, goldenThresh, age)
local maxTurns = GameConfiguration.GetValue("GAME_MAX_TURNS") or 0
emit("MAXTURNS", maxTurns)
local diffName = "Unknown"
pcall(function()
    local diffHash = PlayerConfigurations[id]:GetHandicapTypeID()
    for d in GameInfo.Difficulties() do
        if GameConfiguration.MakeHash(d.DifficultyType) == diffHash then
            diffName = Locale.Lookup(d.Name)
            break
        end
    end
end)
emit("DIFFICULTY", diffName)
local ubParts = {}
for name, count in pairs(unitCounts) do
    table.insert(ubParts, name .. ":" .. count)
end
table.sort(ubParts, function(a, b)
    return tonumber(a:match(":(%d+)$")) > tonumber(b:match(":(%d+)$"))
end)
emit("UNITBREAKDOWN", A(ubParts), unitMaint)
pcall(function()
    local gsIdx = Game.GetGameSpeedType()
    local gsRow = GameInfo.GameSpeeds[gsIdx]
    if gsRow then
        local gsName = Locale.Lookup(gsRow.Name)
        local gsMult = gsRow.CostMultiplier or 100
        emit("SPEED", gsRow.GameSpeedType, gsName, gsMult)
    end
end)
local vtypes = {"VICTORY_TECHNOLOGY", "VICTORY_CONQUEST", "VICTORY_CULTURE", "VICTORY_RELIGIOUS", "VICTORY_DIPLOMATIC"}
local vEnabled = {}
for _, vt in ipairs(vtypes) do
    local row = GameInfo.Victories[vt]
    if row then
        local ok, en = pcall(function() return Game.IsVictoryEnabled(row.Index) end)
        if ok and en then table.insert(vEnabled, vt) end
    end
end
if #vEnabled < #vtypes then
    emit("VENABLED", A(vEnabled))
end
print("OVERVIEW_JSON|"..encode({schema_version=1,rows=rows}))
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_gameover_check() -> str:
    return LUA_JSON + r'''
local rows,emit=rowSink()
local function done()
    print("GAME_OVER|"..encode({schema_version=1,rows=rows}))
    print("{SENTINEL}")
end
local winTeam, victorySelector = nil, nil
pcall(function() winTeam, victorySelector = Game.GetWinningTeam() end)
local me = Game.GetLocalPlayer()
local meAlive = true
pcall(function()
    local value = Players[me]:IsAlive()
    if type(value) == "boolean" then meAlive = value end
end)
local function integer(value)
    return type(value) == "number" and value == value and math.abs(value) < math.huge and value == math.floor(value)
end
if not integer(winTeam) or winTeam < 0 then
    if not meAlive then
        emit("GAME_OVER", "DEFEAT", "Unknown", "Elimination", "dead", "Unknown", -1)
    else
        local curTurn, maxTurns = Game.GetCurrentGameTurn(), 0
        pcall(function() maxTurns = Game.GetMaxTurns() or 0 end)
        if maxTurns > 0 and curTurn >= maxTurns then
            emit("GAME_OVER", "DEFEAT", "Unknown", "TurnLimit", "alive", "Unknown", -1)
        else
            emit("GAME_ACTIVE")
        end
    end
    done()
    return
end
local victoryType = "Unknown"
pcall(function()
    if not integer(victorySelector) and type(victorySelector) ~= "string" then return end
    local row = GameInfo.Victories[victorySelector]
    if row and type(row.VictoryType) == "string" and row.VictoryType:match("^VICTORY_[A-Z0-9_]+$") then
        victoryType = row.VictoryType
    end
end)
local winnerId, winnerName, winnerLeader = -1, "Unknown", "Unknown"
for i = 0, 62 do
    local p = Players[i]
    if p and p:IsMajor() and p:IsAlive() and p:GetTeam() == winTeam then
        winnerId = i
        pcall(function()
            local cfg = PlayerConfigurations[i]
            winnerName = Locale.Lookup(cfg:GetCivilizationShortDescription())
            winnerLeader = Locale.Lookup(cfg:GetLeaderName())
        end)
        break
    end
end
local isDefeat = Players[me]:GetTeam() ~= winTeam
emit("GAME_OVER", isDefeat and "DEFEAT" or "VICTORY", winnerName, victoryType, meAlive and "alive" or "dead", winnerLeader, winnerId)
done()
'''.replace("{SENTINEL}", SENTINEL)


build_gameover_check_gamecore = build_gameover_check


def _gameover_rows(lines: list[str], *, strict: bool = False) -> list[list]:
    selected = lines if strict else [
        line for line in lines if line == SENTINEL or line.startswith("GAME_OVER|{")
    ]
    return decode_rows(selected, "GAME_OVER")


def _gameover_status(fields: list) -> GameOverStatus:
    return GameOverStatus(
        is_game_over=True, is_defeat=fields[1] == "DEFEAT", winner_name=fields[2],
        winner_leader=fields[5], victory_type=fields[3], player_alive=fields[4] == "alive",
    )


def parse_gameover_response(lines: list[str]) -> GameOverStatus | None:
    game_over = None
    for fields in _gameover_rows(lines):
        if fields == ["GAME_ACTIVE"]:
            return None
        if fields and fields[0] == "GAME_OVER":
            game_over = fields
    return _gameover_status(game_over) if game_over else None


def _valid_gameover(fields: list) -> bool:
    valid = (len(fields) == 7 and fields[0] == "GAME_OVER"
             and fields[1] in {"VICTORY", "DEFEAT"} and bool(fields[2])
             and bool(fields[3]) and fields[4] in {"alive", "dead"} and bool(fields[5]))
    if valid:
        try:
            valid = -1 <= int(fields[6]) <= 63
        except (ValueError, TypeError):
            valid = False
    return valid


def observe_gameover_response(lines: list[str]) -> Observation[GameOverStatus | None]:
    unknown = Observation(None, ("Game outcome unknown: missing, malformed or conflicting native outcome",))
    try:
        rows = _gameover_rows(lines, strict=True)
    except (TypeError, ValueError):
        return unknown
    if rows == [["GAME_ACTIVE"]]:
        return Observation(None)
    if len(rows) != 1 or not _valid_gameover(rows[0]):
        return unknown
    return Observation(_gameover_status(rows[0]))


_MAIN_FIELDS = (
    ("turn", int), ("player_id", int), ("civ_name", lambda value: value),
    ("leader_name", lambda value: value), ("gold", float), ("gold_per_turn", float),
    ("science_yield", float), ("culture_yield", float), ("faith", float),
    ("current_research", lambda value: value), ("current_civic", lambda value: value),
    ("num_cities", int), ("num_units", int), ("score", int),
    ("diplomatic_favor", int), ("favor_per_turn", _int), ("total_population", int),
    ("gold_income", float), ("total_maintenance", float),
)


def parse_overview_response(lines: list[str]) -> GameOverview:
    records = decode_rows(lines, "OVERVIEW_JSON")
    if not records:
        raise ValueError("Empty overview response")
    parts = records[0][1:]
    if len(parts) != len(_MAIN_FIELDS):
        raise ValueError(f"Overview response has {len(parts)} fields, expected {len(_MAIN_FIELDS)}: {lines[0]}")
    values = {
        "unit_maintenance": 0, "unit_breakdown": None,
        "explored_land": 0, "total_land": 0, "religions_founded": None,
        "religions_max": None, "our_religion": None, "era_name": "",
        "current_age": None, "era_score": 0, "era_dark_threshold": 0,
        "era_golden_threshold": 0, "max_turns": 0, "difficulty": "",
        "game_speed": "", "game_speed_name": "", "speed_cost_multiplier": 100,
        "enabled_victories": set(),
    }
    values.update({name: convert(parts[index]) for index, (name, convert) in enumerate(_MAIN_FIELDS)})
    player_id = values["player_id"]
    rankings, founded_religions, score_categories = [], [], []
    category_markers, identity_count = [], 0
    categories_valid = True
    civilization_type = leader_type = None
    for p in records[1:]:
        tag = p[0]
        if tag == "IDENTITY":
            if len(p) > 1 and str(p[1]) == str(player_id):
                identity_count += 1
            if len(p) == 4 and str(p[1]) == str(player_id):
                civilization_type = p[2] if isinstance(p[2], str) and re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", p[2]) else None
                leader_type = p[3] if isinstance(p[3], str) and re.fullmatch(r"LEADER_[A-Z0-9_]+", p[3]) else None
        elif tag == "SCORECATEGORY":
            try:
                if (len(p) != 5 or not isinstance(p[1], str) or not p[1].isidentifier()
                        or not isinstance(p[2], str) or not p[2].strip()):
                    raise ValueError("Malformed category")
                category = ScoreCategory(p[1], p[2], int(p[3]), int(p[4]))
                if (category.multiplier <= 0 or category.score < 0
                        or any(c.category_type == category.category_type for c in score_categories)):
                    raise ValueError("Invalid or duplicate category")
                score_categories.append(category)
            except (TypeError, ValueError):
                categories_valid = False
        elif tag == "SCORECATEGORIES":
            category_markers.append(p)
        elif tag == "RANK" and len(p) >= 4:
            rankings.append(ScoreEntry(int(p[1]), p[2], int(p[3])))
        elif tag == "EXPLORE" and len(p) >= 3:
            values["explored_land"], values["total_land"] = int(p[1]), int(p[2])
        elif tag == "REL" and len(p) >= 4:
            founded_religions.append(ReligionInfo(int(p[1]), p[2], p[3]))
            if int(p[1]) == player_id:
                values["our_religion"] = p[3]
        elif tag == "RELSLOTS" and len(p) >= 3:
            values["religions_founded"], values["religions_max"] = p[1:3]
        elif tag == "ERA" and len(p) >= 5:
            values.update(era_name=p[1], era_score=int(p[2]), era_dark_threshold=int(p[3]),
                          era_golden_threshold=int(p[4]))
            if len(p) >= 6 and p[5] in {"Normal", "Golden", "Heroic", "Dark"}:
                values["current_age"] = p[5]
        elif tag == "MAXTURNS" and len(p) >= 2:
            values["max_turns"] = int(p[1])
        elif tag == "DIFFICULTY" and len(p) == 2:
            values["difficulty"] = p[1]
        elif tag == "SPEED" and len(p) >= 4:
            values["game_speed"], values["game_speed_name"] = p[1], p[2]
            try:
                values["speed_cost_multiplier"] = int(p[3])
            except (TypeError, ValueError):
                pass
        elif tag == "VENABLED":
            enabled = p[1]
            values["enabled_victories"] = set(enabled) if enabled else {""}
        elif tag == "UNITBREAKDOWN" and len(p) >= 3:
            values["unit_breakdown"] = {}
            pairs = p[1]
            for pair in pairs:
                if ":" in pair:
                    name, count = pair.rsplit(":", 1)
                    try:
                        values["unit_breakdown"][name] = int(count)
                    except ValueError:
                        pass
            try:
                values["unit_maintenance"] = int(p[2])
            except (TypeError, ValueError):
                pass
    try:
        (marker,) = category_markers
        categories_valid = (categories_valid and len(marker) == 4
                            and int(marker[1]) == len(score_categories) > 0
                            and int(marker[2]) == values["turn"] and int(marker[3]) == player_id)
    except (TypeError, ValueError):
        categories_valid = False
    if identity_count != 1:
        civilization_type = leader_type = None
    return GameOverview(**values, rankings=rankings or None,
                        founded_religions=founded_religions or None,
                        score_categories=score_categories if categories_valid else None,
                        civilization_type=civilization_type, leader_type=leader_type)
