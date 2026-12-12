"""Native Lua behavior for a city shot rejected before command submission."""

from lupa.lua51 import LuaRuntime
from civ_api import build_city_attack


def _city_runtime():
    lua = LuaRuntime()
    rows = []
    lua.globals().print = lambda value: rows.append(str(value))
    lua.execute('''
Game = {GetLocalPlayer=function() return 0 end}
PlayersVisibility={[0]={IsUnitVisible=function() return true end}}
CityCommandTypes = {RANGE_ATTACK=1, PARAM_X=2, PARAM_Y=3}
CityCommandResults={PLOTS=1,MODIFIERS=2,MODIFIER_IS_TARGET=9}
DefenseTypes = {DISTRICT_OUTER=1}
GameInfo = {Districts={DISTRICT_CITY_CENTER={Index=0}}, Units={[1]={UnitType="UNIT_CATAPULT"}}}
local center = {GetType=function() return 0 end, GetMaxDamage=function() return 100 end}
local city = {
  GetID=function() return 131073 end, GetX=function() return 35 end, GetY=function() return 22 end,
  GetName=function() return "Eridu" end,
  GetDistricts=function() return {Members=function() return ipairs({center}) end} end,
}
CityManager = {
  GetCity=function() return city end,
  GetCommandTargets=function() return {{1233, 1235},{9,9}} end,
  CanStartCommand=function() return true end,
  RequestCommand=function() error("unexpected command submission") end,
}
local enemy = {GetOwner=function() return 1 end, GetID=function() return 6422531 end,
  GetType=function() return 1 end, GetDamage=function() return 0 end, GetMaxDamage=function() return 100 end}
Map = {GetPlotDistance=function() return 2 end, GetGridSize=function() return 60 end,
  GetUnitsAt=function() return {Units=function()
    local sent = false
    return function() if sent then return nil end; sent = true; return enemy end
  end} end}
''')
    return lua, rows


def test_unrelated_native_array_cannot_authorize_a_city_shot():
    lua, rows = _city_runtime()
    lua.execute('''
CityCommandResults={PLOTS='plots',MODIFIERS='mods',MODIFIER_IS_TARGET=1}
CityManager.GetCommandTargets=function()return {plots={1233},mods={0},other={1234}}end
''')
    lua.execute(build_city_attack(131073,34,20))
    assert rows[0].startswith('ERR:TARGET_NOT_AVAILABLE|')
    assert lua.globals().__civmcpCityAttack is None


def test_undetected_defender_cannot_supply_city_attack_identity():
    lua, rows = _city_runtime()
    lua.execute("""
PlayersVisibility={[0]={IsUnitVisible=function() return false end}}
CityManager.GetCommandTargets=function() return {{1234},{9}} end
""")
    lua.execute(build_city_attack(131073, 34, 20))
    assert rows[0].startswith("ERR:")
    assert all("UNIT_CATAPULT" not in row for row in rows)
