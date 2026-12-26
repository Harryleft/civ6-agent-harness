"""Wonder candidates come only from the native available placement array."""
import asyncio

import pytest

from civ_api import GameState
from civ_api import narrate_wonder_advisor
from test_district_advisor_native import DistrictAdvisorConn


def connection():
    conn = DistrictAdvisorConn()
    conn.lua.execute('''
city.GetOwner=function()return 0 end
city:GetBuildQueue().HasBeenPlaced=function(_,h)assert(h==11);return false end
GameInfo.Buildings={BUILDING_EIFFEL_TOWER={Hash=11,IsWonder=true,BuildingType="BUILDING_EIFFEL_TOWER"}}
GameInfo.Terrains[0].TerrainType="TERRAIN_COAST"
GameInfo.Terrains[1].TerrainType="TERRAIN_PLAINS"
CityOperationTypes.PARAM_BUILDING_TYPE=3
CityOperationTypes.PARAM_INSERT_MODE=4
CityOperationTypes.VALUE_EXCLUSIVE=7
CityManager.CanStartOperation=function(c,op,p,check)
 assert(c==city and op==1 and p[3]==11 and p[4]==7 and check)
 return true
end
CityManager.GetOperationTargets=function(c,op,params)assert(params[3]==11);return targets end
for _,p in pairs(plots)do p.IsCoastalLand=function()return false end end
''')
    return conn


def read(conn):
    return asyncio.run(GameState(conn).get_wonder_advisor(65536, 'BUILDING_EIFFEL_TOWER'))


def test_all_native_candidates_are_unranked_without_fixed_weight_recommendation():
    conn=connection()
    conn.lua.execute('''
local available={}
for i=1,18 do
 local p=plot(i,29,false);p.IsCoastalLand=function()return false end
 plots[1800+i]=p;available[i]=1800+i
end
targets={[1933683541]=available}
''')
    result=read(conn)
    assert len(result)==18
    text=narrate_wonder_advisor(result,'BUILDING_EIFFEL_TOWER')
    assert 'Recommended' not in text and 'score:' not in text
    assert 'unranked' in text
    assert conn.lua.eval('native_requests')==0


def test_empty_site_has_no_displacement_warning():
    text = narrate_wonder_advisor(read(connection()), "BUILDING_EIFFEL_TOWER")
    assert "!!" not in text
    assert text.endswith("coast")


def test_paused_wonder_needs_no_new_placement_even_when_no_new_tiles_exist():
    conn = connection()
    conn.lua.execute("""
targets={}
city:GetBuildQueue().GetCurrentProductionTypeHash=function()return 72 end
city:GetBuildQueue().HasBeenPlaced=function(_,h)assert(h==11);return true end
city:GetBuildQueue().CanProduce=function(_,hash) return hash==11 end
""")
    result = read(conn)
    assert not isinstance(result, str)
    text = narrate_wonder_advisor(result, "BUILDING_EIFFEL_TOWER")
    assert "Resume" in text and "without coordinates" in text
    assert conn.lua.eval("native_requests") == 0


@pytest.mark.parametrize("fault", [
    "city:GetBuildQueue().HasBeenPlaced=function()return 0 end",
    "city.GetOwner=function()return 2 end", "can_produce=0",
    "targets={[1933683541]={[1]=1776,[3]=1659}}",
])
def test_invalid_wonder_facts_never_offer_a_new_site(fault):
    conn = connection()
    conn.lua.execute(fault)
    result = read(conn)
    assert isinstance(result, str) and result.startswith("ERR:")
    assert conn.lua.eval("native_requests") == 0


def test_active_wonder_does_not_ask_for_another_resume():
    conn = connection()
    conn.lua.execute("""
local q=city:GetBuildQueue()
q.HasBeenPlaced=function()return true end
q.CanProduce=function()return true end
q.GetSize=function()return 1 end
q.GetCurrentProductionTypeHash=function()return 11 end
q.GetAt=function()return {Directive=1,BuildingType=7} end
GameInfo.Buildings.BUILDING_EIFFEL_TOWER.Index=7
CityProductionDirectives={CONSTRUCT=1}
""")
    result = read(conn)
    text = narrate_wonder_advisor(result, "BUILDING_EIFFEL_TOWER")
    assert "already" in text and "Resume" not in text
    assert conn.lua.eval("native_requests") == 0


@pytest.mark.parametrize("allowed,expected", [("false", "CANNOT_START"), ("nil", "TARGETS_UNKNOWN")])
def test_wonder_resume_requires_native_exclusive_order_permission(allowed, expected):
    conn = connection()
    conn.lua.execute("""
local q=city:GetBuildQueue()
q.HasBeenPlaced=function()return true end
q.CanProduce=function()return true end
local check=CityManager.CanStartOperation
CityManager.CanStartOperation=function(...)
 assert(check(...))
 return """ + allowed + """
end
""")
    assert expected in read(conn)
    assert conn.lua.eval("native_requests") == 0
