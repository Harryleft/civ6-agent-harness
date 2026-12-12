"""Native current production is not a static Cost row or an invented zero."""
import asyncio

from civ_api import GameState
from test_purchase_quotes import QuoteConn


def test_native_category_cost_and_progress_are_used_for_district_project_and_repair():
    conn=QuoteConn();conn.lua.execute('''
local district={Index=9,Hash=9001,DistrictType='DISTRICT_CAMPUS',Cost=80}
local project={Index=8,Hash=8001,ProjectType='PROJECT_TEST',Cost=100}
GameInfo.Districts=rows({district});GameInfo.Districts[9]=district
GameInfo.Projects=rows({project});GameInfo.Projects[8]=project
CityOperationTypes.PARAM_DISTRICT_TYPE='district';CityOperationTypes.PARAM_X='x';CityOperationTypes.PARAM_Y='y'
city.GetBuildQueue=function()return{
 CanProduce=function()return true end,GetProductionCost=function()error('wrong API')end,GetTurnsLeft=function()return 2 end,
 GetUnitCost=function()return 60 end,GetUnitProgress=function()return 0 end,
 GetBuildingCost=function(_,i)assert(i==21);return 75.5 end,GetBuildingProgress=function()return 3.25 end,
 GetDistrictCost=function(_,i)assert(i==9);return 140.75 end,GetDistrictProgress=function()return 120.125 end,
 GetProjectCost=function(_,i)assert(i==8);return 500.25 end,GetProjectProgress=function()return 15.125 end}end
city.GetDistricts=function()return{Members=function()return ipairs({{IsPillaged=function()return true end,GetType=function()return 9 end,GetX=function()return 11 end,GetY=function()return 12 end}})end}end
''')
    options=asyncio.run(GameState(conn).list_city_production(65537))
    district=next(o for o in options if o.category=='DISTRICT'and not o.is_repair)
    repair=next(o for o in options if o.category=='DISTRICT'and o.is_repair)
    project=next(o for o in options if o.category=='PROJECT')
    building=next(o for o in options if o.category=='BUILDING')
    assert district.cost==repair.cost==140.75 and repair.production_progress==120.125
    assert (repair.repair_x,repair.repair_y)==(11,12) and repair.base_cost==80
    assert project.cost==500.25 and project.production_progress==15.125 and project.base_cost==100
    assert building.cost==75.5 and building.production_progress==3.25
    assert conn.lua.eval('#submissions')==0


def test_listed_district_and_project_require_current_production_permission():
    conn = QuoteConn()
    conn.lua.execute("""
GameInfo.Districts=rows({{Index=9,Hash=9001,DistrictType='DISTRICT_GOVERNMENT'}})
GameInfo.Projects=rows({{Index=8,Hash=8001,ProjectType='PROJECT_TEST'}})
local queue=city:GetBuildQueue()
queue.CanProduce=function(_,hash,visible)
 if visible then return true end
 if hash==9001 then return false end
 if hash==8001 then error('eligibility unknown') end
 return true
end
city.GetBuildQueue=function()return queue end
""")
    options = asyncio.run(GameState(conn).list_city_production(65537))
    district, project = [o for o in options if o.category in ('DISTRICT', 'PROJECT')]
    assert (district.can_produce, district.turns) == (False, None)
    assert (project.can_produce, project.turns) == (None, None)
