"""Read advice must not expose nearby units as legal city shots."""
import asyncio

from civ_api import GameState
from test_resource_hint_visibility import ResourceConn


def attack_conn():
    conn = ResourceConn()
    conn.lua.execute('''
DefenseTypes={DISTRICT_GARRISON=0,DISTRICT_OUTER=1}
local center={GetType=function()return 0 end,GetDefenseStrength=function()return 20 end,
 GetMaxDamage=function(_,kind)return kind==1 and 100 or 200 end,GetDamage=function()return 0 end,
 IsPillaged=function()return false end}
city.GetDistricts=function()return {Members=function()return ipairs({center})end}end
GameInfo.Units[1]={UnitType="UNIT_WARRIOR"}
local unit={GetOwner=function()return 1 end,GetType=function()return 1 end,
 GetMaxDamage=function()return 100 end,GetDamage=function()return 0 end}
Map.GetUnitsAt=function(x,y)
 if x==1 and y==0 then return {Units=function()local done=false;return function()if not done then done=true;return unit end end end}end
end
Map.GetPlotByIndex=function(index)return {GetX=function()return index end,GetY=function()return 0 end,GetIndex=function()return index end}end
CityCommandTypes={RANGE_ATTACK=1,PARAM_X='x',PARAM_Y='y',PARAM_RANGED_ATTACK='attack'}
CityCommandResults={PLOTS='plots',MODIFIERS='modifiers',MODIFIER_IS_TARGET=1}
CityManager.GetCommandTargets=function()return {plots={1},modifiers={1},unrelated={2}}end
allowed,visible,war=true,true,true
CityManager.CanStartCommand=function(_,command,params)assert(command==1);return allowed end
Players[0].GetDiplomacy=function()return {IsAtWarWith=function(_,other)assert(other==1);return war end}end
PlayersVisibility={[0]={IsVisible=function(_,index)return visible end,IsUnitVisible=function()return true end}}
''')
    return conn


def read(conn):
    return asyncio.run(GameState(conn).get_cities())[0][0]


def test_only_visible_hostile_native_target_with_current_command_permission_is_a_shot():
    for change in ['visible=false', 'war=false', 'allowed=false',
                   "CityManager.GetCommandTargets=function()return {plots={1},modifiers={0},unrelated={1}}end"]:
        conn = attack_conn();conn.lua.execute(change)
        assert read(conn).attack_targets == [], change
        assert conn.lua.eval('native_requests') == 0
    city = read(attack_conn())
    assert city.attack_targets == ['UNIT_WARRIOR@1,0(100hp)']


def test_unknown_individual_visibility_marks_the_target_board_incomplete():
    conn=attack_conn()
    conn.lua.execute('PlayersVisibility[0].IsUnitVisible=function()return nil end')
    city=read(conn)
    assert city.attack_targets==[] and city.attack_targets_known is False


def test_city_shot_offers_one_tile_when_a_civilian_shares_a_defenders_plot():
    from civ_api import narrate_cities

    conn = attack_conn()
    conn.lua.execute('''
local defender = Map.GetUnitsAt(1,0):Units()()
GameInfo.Units[2] = {UnitType="UNIT_BUILDER"}
local builder = setmetatable({GetType=function() return 2 end}, {__index=defender})
Map.GetUnitsAt = function() return {Units=function()
 local stack, i = {builder, defender}, 0
 return function() i=i+1; return stack[i] end
end} end
''')
    city = read(conn)
    assert len(city.attack_targets) == 1
    report = narrate_cities([city])
    assert "RANGED TARGET TILE" in report
    assert "UNIT_BUILDER" in report and "UNIT_WARRIOR" in report


def test_finished_city_keeps_history_but_has_no_ranged_target_or_repair_prompt():
    from civ_api import narrate_cities

    conn = attack_conn()
    assert read(conn).attack_targets
    conn.lua.execute("Game.GetWinningTeam=function()return 1 end")
    city = read(conn)
    assert not city.attack_targets
    city.pillaged_improvements = ["FARM@1,0"]
    for compact in (True, False):
        report = narrate_cities([city], compact=compact)
        assert "GAME OVER" in report and "FARM" in report
        assert "TARGET TILE" not in report and "check builder" not in report
