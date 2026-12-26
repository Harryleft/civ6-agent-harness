from __future__ import annotations

import re

SENTINEL = "---END---"

# The UI can keep native permissions true after a score victory.
LUA_GAME_TERMINAL = """
local function gameTerminal(owner)
 local winner,selector=Game.GetWinningTeam()
 local alive=Players[owner]:IsAlive()
 assert(type(alive)=="boolean" and (winner==nil or
  (type(winner)=="number" and winner%1==0 and winner>=-1)),"GAME_OUTCOME_UNKNOWN")
 local finished=not alive or (winner~=nil and winner>=0)
 -- End turn is exclusive. Without a result at that boundary neither
 -- permission to play nor a local defeat has been established.
 if not finished and Game.GetGameEndTurn then
  local stop=Game.GetGameEndTurn()
  if stop~=nil and stop>0 then assert(Game.GetCurrentGameTurn()<stop,"GAME_OUTCOME_UNKNOWN") end
 end
 return finished,winner,selector,alive
end
"""

_LUA_ACTION_SCOPE = '''
local function scopeInteger(value)
 return type(value)=="number" and value==value and math.abs(value)<math.huge and value==math.floor(value)
end
local function scopeIndex(value) return scopeInteger(value) and value>=0 end
local function scopePlayer(value) return scopeIndex(value) and value<=63 end
local function sameScope(r,allowAdvance)
 if r.invalid then return false end
 local known=true
 local function check(read,valid,expected,alternate)
  local ok,value=pcall(read)
  if not ok or not valid(value) then known=false
  elseif value~=expected and value~=alternate then r.invalid=true end
 end
 check(function() return Game.GetLocalPlayer() end,scopePlayer,r.owner)
 check(function() return Game.GetCurrentGameTurn() end,scopeIndex,r.turn,allowAdvance and r.turn+1 or nil)
 check(function() return PlayerConfigurations[r.owner]:GetCivilizationTypeName() end,
  function(value) return type(value)=="string" and value:match("^CIVILIZATION_[A-Z0-9_]+$")~=nil end,r.civ)
 check(function() return GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") end,scopeInteger,r.seed)
 return known and not r.invalid
end
'''

_ITEM_TABLE_MAP: dict[str, str] = {
    "UNIT": "Units",
    "BUILDING": "Buildings",
    "DISTRICT": "Districts",
    "PROJECT": "Projects",
}

_ITEM_PARAM_MAP: dict[str, str] = {
    "UNIT": "PARAM_UNIT_TYPE",
    "BUILDING": "PARAM_BUILDING_TYPE",
    "DISTRICT": "PARAM_DISTRICT_TYPE",
    "PROJECT": "PARAM_PROJECT_TYPE",
}


def _bail(msg: str) -> str:
    return f'print("{msg}"); print("{SENTINEL}"); return'


def _bail_lua(lua_expr: str) -> str:
    return f'print({lua_expr}); print("{SENTINEL}"); return'


def _lua_get_unit(unit_index: int) -> str:
    return (
        f"local me = Game.GetLocalPlayer() "
        f"local unit = UnitManager.GetUnit(me, {unit_index % 65536}) "
        f"if unit == nil then {_bail('ERR:UNIT_NOT_FOUND')} end "
        f"if {unit_index} >= 65536 and unit:GetID() ~= {unit_index} then {_bail('ERR:UNIT_ID_CHANGED')} end"
    )


def _lua_get_city(city_id: int) -> str:
    return (
        f"local me = Game.GetLocalPlayer() "
        f"local pCity = CityManager.GetCity(me, {city_id} % 65536) "
        f"if pCity == nil then {_bail('ERR:CITY_NOT_FOUND')} end "
        f"if pCity:GetID() ~= {city_id} then {_bail('ERR:CITY_ID_CHANGED')} end"
    )


def _int(s: str) -> int:
    return int(float(s))


_LUA_KNOWN_RESOURCE = """\
local function knownResourceIndex(playerId, plot)
    local index = plot:GetResourceType()
    if index < 0 then return -1 end
    local ok, visible = pcall(function()
        return Players[playerId]:GetResources():IsResourceVisible(index)
    end)
    if not ok or type(visible) ~= "boolean" then return nil end
    if visible then return index end
    return -1
end
"""

_LUA_UNIT_OWNER_LABEL = """
local function unitOwnerLabel(id)
 if id==63 then return "Barbarian" end
 local ok,name=pcall(function() return Locale.Lookup(PlayerConfigurations[id]:GetCivilizationShortDescription()) end)
 if ok and type(name)=="string" and name~="" then return name end
 return "player "..id
end
"""


_LUA_VISIBLE_UNIT = """
local function visibleMapUnit(owner,unit,x,y)
 return PlayersVisibility[Game.GetLocalPlayer()]:IsUnitVisible(unit)==true
end
"""

_LUA_YIELD_LABELS = 'local yN = {"F","P","G","S","C","A"}'

_LUA_FMT_Y = """\
local function fmtY(tbl)
    if type(tbl) ~= "table" then return nil end
    local s = ""
    for _, e in pairs(tbl) do
        if type(e) ~= "table" or type(e.Amount) ~= "number" or type(e.YieldIndex) ~= "number" then return nil end
        if e.YieldIndex%1~=0 or e.YieldIndex<0 or e.YieldIndex>=#yN or not (math.abs(e.Amount)<math.huge) then return nil end
        if e.Amount ~= 0 then
            local idx = e.YieldIndex + 1
            s = s .. yN[idx] .. string.format("%.17g",e.Amount)
        end
    end
    return s
end"""

_LUA_FMT_FLAT = """\
local function finiteYield(value)
    assert(type(value)=="number" and math.abs(value)<math.huge)
    return value
end
local function sumFlat(route, path, modifiers, internationalPlayer)
    local totals = {}
    for j = 1, 6 do
        local total = finiteYield(route[j]) + finiteYield(path[j]) + finiteYield(modifiers[j])
        if total > 0 and internationalPlayer ~= nil then
            total = total * finiteYield(Players[internationalPlayer]:GetTrade():GetInternationalYieldModifier(j - 1))
        end
        totals[j] = finiteYield(total)
    end
    return totals
end
local function fmtFlat(arr)
    if not arr then return "" end
    local s = ""
    for j = 1, 6 do
        local v = arr[j]
        if v and v ~= 0 then
            s = s .. yN[j] .. string.format("%.17g", v)
        end
    end
    return s
end"""

def native_civilization(civilization: str) -> str:
    if not re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", civilization):
        raise ValueError("invalid native civilization")
    return civilization.removeprefix("CIVILIZATION_").lower()


def native_integer(value: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if not re.fullmatch(r"-?[0-9]+", value):
        raise ValueError("invalid native integer")
    number = int(value)
    if (minimum is not None and number < minimum) or (maximum is not None and number > maximum):
        raise ValueError("native integer outside valid range")
    return number


def native_game_identity(civilization: str, seed: str) -> tuple[str, int]:
    # A persisted decimal seed must survive its next Lua literal exactly.
    number = native_integer(seed)
    try:
        if float(number) != number:
            raise ValueError("world seed would round in Lua")
    except OverflowError as exc:
        raise ValueError("world seed exceeds Lua numeric range") from exc
    return native_civilization(civilization), number
