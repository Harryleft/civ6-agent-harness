from __future__ import annotations

import re

from civ_mcp.observation import Observation
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, SENTINEL, _int
from civ_mcp.lua._query_lib import LUA_CURRENT_RESEARCH, LUA_RELIGION_NAME, LUA_RELIGION_SLOTS
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, valid_cells
from civ_mcp.lua.installments import LUA_INSTALLMENTS, installments
from civ_mcp.lua.models import (
    GameOverStatus,
    GameOverview,
    ReligionInfo,
    ScoreCategory,
    ScoreEntry,
)


def build_overview_query() -> str:
    return LUA_JSON + LUA_INSTALLMENTS + LUA_CURRENT_RESEARCH + LUA_RELIGION_NAME + LUA_RELIGION_SLOTS + r"""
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
local techIdx,civicIdx = currentResearch(te,cu)
local techName = "None"
if techIdx >= 0 then techName = Locale.Lookup(GameInfo.Technologies[techIdx].Name) end
local civicName = "None"
if civicIdx >= 0 then civicName = Locale.Lookup(GameInfo.Civics[civicIdx].Name) end
local nCities = 0; local totalPop = 0; for i, c in p:GetCities():Members() do nCities = nCities + 1; totalPop = totalPop + c:GetPopulation() end
local nUnits = 0
local unitCounts = {}
local unitMaint
pcall(function() unitMaint=tr:GetUnitMaintenance() end)
for i, u in p:GetUnits():Members() do
    nUnits = nUnits + 1
    local entry = GameInfo.Units[u:GetType()]
    if entry then
        local shortName = Locale.Lookup(entry.Name)
        unitCounts[shortName] = (unitCounts[shortName] or 0) + 1
    end
end
local myScore = p:GetScore()
local favor = p:GetFavor()
local favorPerTurn = p:GetFavorPerTurn()
local pDiplo = p:GetDiplomacy()
emit("OVERVIEW", Game.GetCurrentGameTurn(), id, Locale.Lookup(cfg:GetCivilizationShortDescription()), Locale.Lookup(cfg:GetLeaderName()), tr:GetGoldBalance(), tr:GetGoldYield() - tr:GetTotalMaintenance(), tonumber(string.format("%.1f", te:GetScienceYield())), tonumber(string.format("%.1f", cu:GetCultureYield())), re:GetFaithBalance(), techName, civicName, nCities, nUnits, myScore, favor, favorPerTurn, totalPop, tr:GetGoldYield(), tr:GetTotalMaintenance())
emit("IDENTITY", id, civilizationType, leaderType)
pcall(function()
    local capacity = p:GetDiplomacy():GetSpyCapacity()
    if capacity ~= nil then emit("SPY_CAPACITY", capacity) end
end)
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
            emit("SCORECATEGORY", row.CategoryType, tostring(name), row.Multiplier, value)
            categoryCount = categoryCount + 1
        end
    end
end)
emit("GOLD_INSTALLMENTS",activeTerms(id,nil,Game.GetCurrentGameTurn(),false))
emit("SCORECATEGORIES", categoriesOK and categoryCount or nil, Game.GetCurrentGameTurn(), id)
-- Use the same contact observation for scores and religion founders.
local contacts = {}
for i = 0, 62 do
    local other = Players[i]
    if other and other:IsAlive() == true and other:IsMajor() == true and (i == id or pDiplo:HasMet(i) == true) then
        contacts[i] = Locale.Lookup(PlayerConfigurations[i]:GetCivilizationShortDescription())
        if i ~= id then emit("RANK", i, contacts[i], other:GetScore()) end
    end
end
local pVis = PlayersVisibility[id]
local totalPlots = Map.GetPlotCount()
local revLand, totalLand, complete = 0, 0, true
for i = 0, totalPlots - 1 do
    local plot = Map.GetPlotByIndex(i)
    local water = plot:IsWater()
    if type(water) ~= "boolean" then complete = false; break end
    if not water then
        local revealed = pVis:IsRevealed(plot:GetX(), plot:GetY())
        if type(revealed) ~= "boolean" then complete = false; break end
        totalLand = totalLand + 1
        if revealed then revLand = revLand + 1 end
    end
end
if complete then emit("EXPLORE", revLand, totalLand) end
for i = 0, 62 do
    if contacts[i] then
        local rType = Players[i]:GetReligion():GetReligionTypeCreated()
        if rType >= 0 then
            emit("REL", i, contacts[i], foundedReligionName(rType))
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
-- Match the absolute turn returned by GetCurrentGameTurn. End turn is exclusive.
local endKnown, endTurn = pcall(Game.GetGameEndTurn)
if endKnown and type(endTurn) == "number" and endTurn > 0 then
    emit("MAXTURNS", endTurn - 1)
end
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
    local gsIdx = GameConfiguration.GetGameSpeedType()
    local gsRow = GameInfo.GameSpeeds[gsIdx]
    if gsRow then
        local gsName = Locale.Lookup(gsRow.Name)
        local gsMult = gsRow.CostMultiplier or 100
        emit("SPEED", gsRow.GameSpeedType, gsName, gsMult)
    end
end)
local vEnabled = {}
local victoryRead = pcall(function()
    for row in GameInfo.Victories() do
        local enabled = Game.IsVictoryEnabled(row.Index)
        assert(type(enabled) == "boolean")
        if enabled then table.insert(vEnabled, row.VictoryType) end
    end
end)
if victoryRead then emit("VENABLED", A(vEnabled)) end
print("OVERVIEW_JSON|"..encode({schema_version=1,rows=rows}))
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_gameover_check() -> str:
    return LUA_JSON + LUA_GAME_TERMINAL + r'''
local rows,emit=rowSink()
local function done()
    print("GAME_OVER|"..encode({schema_version=1,rows=rows}))
    print("{SENTINEL}")
end
local me = Game.GetLocalPlayer()
local known, finished, winTeam, victorySelector, meAlive = pcall(gameTerminal, me)
local function integer(value)
    return type(value) == "number" and value == value and math.abs(value) < math.huge and value == math.floor(value)
end
if not known then
    emit("GAME_OUTCOME_UNKNOWN")
    done()
    return
end
if not finished then
    emit("GAME_ACTIVE")
    done()
    return
end
if winTeam == nil or winTeam < 0 then
    emit("GAME_OVER", "DEFEAT", "Unknown", "Elimination", "dead", "Unknown", -1)
    done()
    return
end
local localTeam = Players[me]:GetTeam()
if not integer(localTeam) or localTeam < 0 then
    emit("GAME_OUTCOME_UNKNOWN")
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
local isDefeat = localTeam ~= winTeam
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
    selected = [line for line in lines if line == SENTINEL or line.startswith("GAME_OVER|{")]
    return observe_gameover_response(selected).require_complete()


def _valid_gameover(fields: list) -> bool:
    return (len(fields) == 7 and fields[0] == "GAME_OVER"
            and fields[1] in ("VICTORY", "DEFEAT")
            and all(isinstance(fields[i], str) and fields[i].strip() for i in (2, 3, 5))
            and fields[4] in ("alive", "dead")
            and type(fields[6]) is int and -1 <= fields[6] <= 63)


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
    if records[0][0] != "OVERVIEW" or any(p[0] == "OVERVIEW" for p in records[1:]):
        raise ValueError("Overview requires one leading world row")
    parts = records[0][1:]
    if len(parts) != len(_MAIN_FIELDS):
        raise ValueError(f"Overview response has {len(parts)} fields, expected {len(_MAIN_FIELDS)}: {lines[0]}")
    if not valid_cells(parts[:2], "ii") or parts[0] < 0 or not 0 <= parts[1] <= 63:
        raise ValueError("Overview turn or local player ID is invalid")
    if (not valid_cells(parts[2:], "ssnnnnnssiiiiiinn")
            or min(parts[11], parts[12], parts[14], parts[16]) < 0
            or not all(parts[i].strip() for i in (2, 3, 9, 10))):
        raise ValueError("Invalid overview census, economy or labels")
    values = {
        "unit_maintenance": None, "unit_breakdown": None,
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
    ranked, founders, singletons = set(), set(), set()
    for p in records[1:]:
        tag = p[0]
        if tag in {"EXPLORE", "RELSLOTS", "ERA", "MAXTURNS", "SPEED", "VENABLED", "UNITBREAKDOWN", "DIFFICULTY", "SPY_CAPACITY", "GOLD_INSTALLMENTS"}:
            if tag in singletons:
                raise ValueError(f"Duplicate overview observation {tag}")
            singletons.add(tag)
        if tag == "IDENTITY":
            if len(p) > 1 and str(p[1]) == str(player_id):
                identity_count += 1
            if len(p) == 4 and type(p[1]) is int and p[1] == player_id:
                civilization_type = p[2] if isinstance(p[2], str) and re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", p[2]) else None
                leader_type = p[3] if isinstance(p[3], str) and re.fullmatch(r"LEADER_[A-Z0-9_]+", p[3]) else None
        elif tag == "GOLD_INSTALLMENTS":
            if len(p) != 2:
                raise ValueError("Invalid gold installment list")
            values["gold_installments"] = installments(p[1], values["turn"], me=player_id)
        elif tag == "SPY_CAPACITY":
            if not valid_cells(p[1:], "i") or p[1] < 0:
                raise ValueError("Invalid spy capacity")
            values["spy_capacity"] = p[1]
        elif tag == "SCORECATEGORY":
            try:
                if (not valid_cells(p[1:], "ssii") or not p[1].isidentifier()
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
        elif tag == "RANK":
            if (not valid_cells(p[1:], "isi") or not 0 <= p[1] <= 62 or p[1] == player_id
                    or p[1] in ranked or not p[2].strip()):
                raise ValueError("Invalid or duplicate opponent ranking")
            ranked.add(p[1])
            rankings.append(ScoreEntry(*p[1:]))
        elif tag == "EXPLORE":
            if not valid_cells(p[1:], "ii") or not 0 <= p[1] <= p[2]:
                raise ValueError("Invalid explored land")
            values["explored_land"], values["total_land"] = p[1:]
        elif tag == "REL":
            if (not valid_cells(p[1:], "iss") or not 0 <= p[1] <= 62 or p[1] in founders
                    or not p[2].strip() or not p[3].strip()):
                raise ValueError("Invalid or duplicate religion founder")
            founders.add(p[1])
            founded_religions.append(ReligionInfo(*p[1:]))
            if p[1] == player_id:
                values["our_religion"] = p[3]
        elif tag == "RELSLOTS":
            if len(p) != 3 or any(v is not None and (type(v) is not int or v < 0) for v in p[1:]):
                raise ValueError("Invalid religion census")
            values["religions_founded"], values["religions_max"] = p[1:]
        elif tag == "ERA":
            if (len(p) not in (5, 6) or not valid_cells(p[1:5], "siii") or p[3] > p[4]):
                raise ValueError("Invalid era thresholds")
            values.update(era_name=p[1], era_score=p[2], era_dark_threshold=p[3], era_golden_threshold=p[4])
            if len(p) == 6 and p[5] in ("Normal", "Golden", "Heroic", "Dark"):
                values["current_age"] = p[5]
        elif tag == "MAXTURNS":
            if not valid_cells(p[1:], "i") or p[1] < 0:
                raise ValueError("Invalid last turn")
            values["max_turns"] = p[1]
        elif tag == "DIFFICULTY":
            if not valid_cells(p[1:], "s") or not p[1].strip():
                raise ValueError("Invalid difficulty")
            values["difficulty"] = p[1]
        elif tag == "SPEED":
            if not valid_cells(p[1:], "ssi") or p[3] <= 0:
                raise ValueError("Invalid game speed")
            values["game_speed"], values["game_speed_name"], values["speed_cost_multiplier"] = p[1:]
        elif tag == "VENABLED":
            if (len(p) != 2 or not isinstance(p[1], list)
                    or any(not isinstance(v, str) or not v.strip() for v in p[1])):
                raise ValueError("Invalid enabled victories")
            values["enabled_victories"] = set(p[1]) if p[1] else {""}
        elif tag == "UNITBREAKDOWN":
            if len(p) != 3 or not isinstance(p[1], list) or not valid_cells(p[2:], "N"):
                raise ValueError("Invalid unit breakdown")
            counts = {}
            for pair in p[1]:
                name, _, count = pair.rpartition(":") if isinstance(pair, str) else ("", "", "")
                if not name.strip() or name in counts or not count.isdecimal() or int(count) <= 0:
                    raise ValueError("Invalid unit count")
                counts[name] = int(count)
            # Unknown unit definitions are absent from the localized breakdown.
            if sum(counts.values()) > values["num_units"]:
                raise ValueError("Unit breakdown exceeds roster")
            values.update(unit_breakdown=counts, unit_maintenance=p[2])
    try:
        (marker,) = category_markers
        categories_valid = (categories_valid and valid_cells(marker[1:], "iii")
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
