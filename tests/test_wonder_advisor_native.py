"""Wonder candidates come only from the native available placement array."""
import asyncio

from civ_api import GameState
from civ_api import narrate_wonder_advisor
from test_district_advisor_native import DistrictAdvisorConn


def connection():
    conn = DistrictAdvisorConn()
    conn.lua.execute('''
GameInfo.Buildings={BUILDING_EIFFEL_TOWER={Hash=11,IsWonder=true}}
GameInfo.Terrains[0].TerrainType="TERRAIN_COAST"
GameInfo.Terrains[1].TerrainType="TERRAIN_PLAINS"
CityOperationTypes.PARAM_BUILDING_TYPE=3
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
