"""Read native citizen-management arrays, never assign citizens or alter UI."""
import asyncio

import pytest

from civ_api import read_context
from civ_api import GameState
from test_public_reports import engine


class WorkforceConn:
    def __init__(self, extra=''):
        self.lua,self.output=engine('''
turn=200;native_writes=0
function noWrite()native_writes=native_writes+1;error('no query writes')end
UI={RequestPlayerOperation=noWrite,SetInterfaceMode=noWrite,SetInterfaceModeParameter=noWrite}
Game.GetCurrentGameTurn=function()return turn end
GameInfo.Yields={};for i,k in ipairs({'FOOD','PRODUCTION','GOLD','SCIENCE','CULTURE','FAITH'})do GameInfo.Yields['YIELD_'..k]={Index=i-1}end
CityCommandTypes={MANAGE=1,PARAM_MANAGE_CITIZEN=8};CityCommandResults={PLOTS=2,CITIZENS=3,MAX_CITIZENS=4,LOCKED_CITIZENS=5}
nativeTargets={[2]={[0]=10,[7]=11,[9]=12},[3]={[0]=1,[7]=0,[9]=2},[4]={[0]=1,[7]=1,[9]=3},[5]={[0]=1,[7]=0,[9]=1}}
local citizens={IsFavoredYield=function(_,i)return i==0 end,IsDisfavoredYield=function(_,i)return i==3 end,
 IsPlotWorked=function(_,x,y)return x==10 or x==12 end}
city={GetID=function()return 131073 end,GetOwner=function()return 0 end,GetName=function()return '埃利都|100%\\n本城'end,
 GetX=function()return 10 end,GetY=function()return 0 end,GetPopulation=function()return 14 end,
 GetGrowth=function()return{GetFoodSurplus=function()return 0 end}end,GetCitizens=function()return citizens end}
Players[0].GetCities=function()return{Members=function()return ipairs({city})end}end
CityManager={RequestCommand=noWrite,GetCommandTargets=function(c,command,params)
 assert(c==city and command==1);manage_parameter=params[8]
 for key in pairs(params)do assert(key==8)end
 if params[8]==true then return nativeTargets end
 return {[2]=nativeTargets[2]} end}
Map={GetCityPlots=function()return{GetPurchasedPlots=function(_,c)assert(c==city);return{10,11,12,99}end}end,
 GetPlotByIndex=function(index)return{GetIndex=function()return index end,GetX=function()return index end,GetY=function()return 0 end,
 GetOwner=function()return 0 end,GetYield=function(_,i)if index==11 then return i==0 and 4.125 or 0 end;return i==0 and 2 or 1 end}end}
PlayersVisibility[0].IsVisible=function()return true end
'''+extra)
        self.calls=0

    async def execute_write(self,code,**options):
        self.calls+=1;self.output.clear();self.lua.execute(code);return list(self.output)


def read(conn,city_id=131073,view='structured'):
    return asyncio.run(read_context(GameState(conn),city_id,view))


@pytest.mark.parametrize('change',[
    'nativeTargets[3][7]=nil',
    'nativeTargets[5][42]=0',
    'nativeTargets[2][7]=10',
    'nativeTargets[2]=nil',
    'CityManager.GetCommandTargets=function()return nil end',
])
def test_unpaired_or_missing_native_targets_never_become_empty_success(change):
    d=read(WorkforceConn(change))
    assert d['status']=='unknown' and d['scan_complete'] is False and d['plots'] is None
    assert d['unknown_fields']


def test_missing_purchased_plot_scan_does_not_invent_city_assignment():
    d=read(WorkforceConn('Map.GetCityPlots=nil'))
    assert d['status']=='partial' and d['plots'][0]['purchased_by_city'] is None
    assert d['purchased_plot_scan_complete'] is False


def test_wrong_or_unknown_world_or_city_identity_discards_plots():
    assert read(WorkforceConn(),city_id=196609)['plots'] is None
    assert read(WorkforceConn('city.GetOwner=function()return 1 end'))['plots'] is None
    for change in ('GameConfiguration.GetValue=function()return nil end',"city.GetPopulation=function()turn=201;return 14 end"):
        d=read(WorkforceConn(change));assert d['status']=='unknown' and d['plots'] is None


@pytest.mark.parametrize(('native_value','expected'),[('false','no'),('nil','unknown')])
def test_brief_retains_false_and_unknown_current_plot_visibility(native_value,expected):
    d=read(WorkforceConn(f'PlayersVisibility[0].IsVisible=function()return {native_value} end'),view='brief')
    plot_rows=[line for line in d['report'].splitlines()if '[plot:'in line]
    assert len(plot_rows)==3
    assert all(f'visible now {expected};'in row for row in plot_rows)


@pytest.mark.parametrize("change", [
    "nativeTargets={[2]={},[3]={},[4]={},[5]={}}",
    "nativeTargets[5][9]=3", "nativeTargets[3][7]=1", "nativeTargets[3][9]=0;nativeTargets[5][9]=0",
    "nativeTargets[3][9]=17;nativeTargets[4][9]=20",
    "city.GetPopulation=function()return 1.5 end",
    "city.GetCitizens().IsDisfavoredYield=function()return true end",
    "GameInfo.Yields.YIELD_FOOD.Index=1",
    """local old=Map.GetPlotByIndex;Map.GetPlotByIndex=function(i)
       local p=old(i);p.GetX=function()return 10 end;return p end""",
    """local old=Map.GetPlotByIndex;Map.GetPlotByIndex=function(i)
       local p=old(i);p.GetY=function()return -1 end;return p end""",
])
def test_contradictory_or_missing_workforce_cannot_be_ready(change):
    d = read(WorkforceConn(change), view="evidence")
    assert d["status"] != "ready" and d["unknown_fields"]
    assert not d["scan_complete"] and d["plots"] is None


@pytest.mark.parametrize("change", [
    "city.GetOwner=function()return 1 end",
    "city.GetID=function()return 196609 end",
    "city.GetX=function()return 11 end",
    "city.GetPopulation=function()return 20 end",
    "Players[0].GetCities=function()return {Members=function()return ipairs({})end}end",
])
def test_workforce_change_during_manage_discards_stale_city_and_plot_evidence(change):
    d = read(WorkforceConn(f"""local get=CityManager.GetCommandTargets
    CityManager.GetCommandTargets=function(...) {change};return get(...) end"""), view="evidence")
    assert d["status"] == "unknown" and d["plots"] is None
    assert d["city"] is None and d["purchased_plot_ids"] is None and not d["purchased_plot_scan_complete"]


def test_worker_on_center_with_zero_max_and_district_with_two_workers_are_valid():
    value = read(WorkforceConn("nativeTargets[4][0]=0;nativeTargets[5][0]=0"))
    assert value["status"] == "ready" and [p["citizens"] for p in value["plots"]] == [1, 0, 2]


def test_stale_workforce_target_names_the_recovery_even_in_brief_view():
    for view in ("brief", "structured"):
        d = read(WorkforceConn(), city_id=196609, view=view)
        assert d["status"] == "unknown" and d["error"] and d["next_command"] == "city list"
