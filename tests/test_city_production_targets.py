import asyncio
import json

import pytest
from civ_api import GameState, server
from civ_mcp.devtools.commands import parse_command
from test_purchase_quotes import QuoteConn
from test_server import make_ctx


def fixture():
    conn = QuoteConn()
    conn.lua.execute("""
local p={Index=8,Hash=8001,ProjectType='PROJECT_ORBITAL_LASER',PrereqDistrict='DISTRICT_SPACEPORT'}
local s={Index=1,Hash=8002,ProjectType='PROJECT_LAUNCH_EARTH_SATELLITE',MaxPlayerInstances=1}
local d={Index=9,Hash=9001,DistrictType='DISTRICT_NEIGHBORHOOD',PrereqCivic='CIVIC_URBANIZATION'}
GameInfo.Projects=rows({p,s})
GameInfo.Projects[p.ProjectType]=p
GameInfo.Projects[s.ProjectType]=s
GameInfo.ProjectPrereqs=rows({{ProjectType=p.ProjectType,PrereqProjectType='PROJECT_LAUNCH_EXOPLANET_EXPEDITION'}})
GameInfo.Project_ResourceCosts=rows({{ProjectType=p.ProjectType,ResourceType='RESOURCE_ALUMINUM',StartProductionCost=30}})
GameInfo.Resources={RESOURCE_ALUMINUM={Index=6}}
Players[0].GetResources=function()return {GetResourceAmount=function(_,id)assert(id==6);return 13 end} end
GameInfo.Districts=rows({d})
GameInfo.Districts[9]=d
GameInfo.Districts[d.DistrictType]=d
local op=CityOperationTypes
op.PARAM_PROJECT_TYPE='project';op.PARAM_DISTRICT_TYPE='district';op.PARAM_X='x';op.PARAM_Y='y'
CityOperationResults={FAILURE_REASONS='why'}
local q=city:GetBuildQueue()
q.CanProduce=function(_,hash,visible)return hash~=8001 or visible and show end
city.GetBuildQueue=function()return q end
local function site(x)
 return {GetType=function()return 9 end,IsPillaged=function()return true end,
         GetX=function()return x end, GetY=function()return 8 end}
end
city.GetDistricts=function()return {Members=function()return ipairs({site(10),site(12)}) end} end
CityManager.CanStartOperation=function(c,op,p,check)
 assert(c==city and op==8 and p.insert==1 and check)
 if p.project==8001 then return false,{why={'铝不足'}} end
 if p.district==9001 then return p.x==10 end
 return true
end
show=false
""")
    return conn


def exact(conn, item, view="structured"):
    command = parse_command(f"city production 65537 --item-type {item.split('_')[0]} --item {item} --view {view}")
    ctx = make_ctx(game=GameState(conn))
    raw = asyncio.run(getattr(server, command.tool)(ctx, **command.arguments))
    assert conn.lua.eval("#submissions") == 0
    return json.loads(raw)["options"] if view == "structured" else str(raw)


def test_project_query_keeps_visibility_distinct_from_permission_and_stock():
    conn = fixture()
    assert all(row.item_name != "PROJECT_ORBITAL_LASER" for row in asyncio.run(GameState(conn).list_city_production(65537)))
    item, = exact(conn, "PROJECT_ORBITAL_LASER")
    assert item["can_produce"] is False and item["turns"] is None
    assert item["strategic_cost"] == dict(resource="RESOURCE_ALUMINUM", amount=30, available=13)
    assert item["production_rules"]["prerequisites"] == ["DISTRICT_SPACEPORT", "PROJECT_LAUNCH_EXOPLANET_EXPEDITION"]
    assert item["production_reasons"] == ["铝不足"]
    assert "project start requires 30 RESOURCE_ALUMINUM (stock 13)" in exact(conn, "PROJECT_ORBITAL_LASER", "brief")
    satellite, = exact(conn, "PROJECT_LAUNCH_EARTH_SATELLITE")
    assert satellite["max_player_instances"] == 1 and satellite["can_produce"] is True
    assert satellite["strategic_cost"] is None and satellite["production_rules"] is None
    conn.lua.execute("CityManager.CanStartOperation=function() error('missing') end")
    assert exact(conn, "PROJECT_LAUNCH_EARTH_SATELLITE")[0]["can_produce"] is None
    with pytest.raises(ValueError, match="ITEM_UNAVAILABLE"):
        asyncio.run(GameState(conn).list_city_production(65537, "PROJECT", "PROJECT_ABSENT"))


def test_district_query_keeps_all_repair_sites_and_the_new_build_separate():
    rows = exact(fixture(), "DISTRICT_NEIGHBORHOOD")
    assert [(r["repair_x"], r["can_produce"]) for r in rows] == [(10, True), (12, False), (None, True)]
    assert all(r["production_rules"]["prerequisites"] == ["CIVIC_URBANIZATION"] for r in rows)



def test_rule_hints_separate_alternatives_exclusions_and_completion_from_permissions():
    conn = fixture()
    conn.lua.execute("""
local item=GameInfo.Buildings.BUILDING_MONUMENT
item.BuildingType="BUILDING_ARMORY"
GameInfo.Buildings.BUILDING_ARMORY=item
GameInfo.BuildingPrereqs=rows({{Building=item.BuildingType,PrereqBuilding='BUILDING_BARRACKS'},
                               {Building=item.BuildingType,PrereqBuilding='BUILDING_STABLE'}})
GameInfo.MutuallyExclusiveDistricts=rows({{District="DISTRICT_NEIGHBORHOOD",MutuallyExclusiveDistrict="DISTRICT_TEST"}})
local p=GameInfo.Projects.PROJECT_LAUNCH_EARTH_SATELLITE
p.ProjectType='PROJECT_TEST'
GameInfo.Projects.PROJECT_TEST=p
p.Description="LOC_NEEDS_TEMPLE"
p.RequiredBuilding="BUILDING_TEST"
GameInfo.Project_BuildingCosts=rows({{ProjectType=p.ProjectType,ConsumedBuildingType="BUILDING_TEST"}})
GameInfo.Project_YieldConversions=rows({{ProjectType=p.ProjectType,YieldType="YIELD_FAITH",PercentOfProductionRate=30}})
""")
    assert "BUILDING_BARRACKS or BUILDING_STABLE" in exact(conn, "BUILDING_ARMORY", "brief")
    assert "mutually exclusive with DISTRICT_TEST" in exact(conn, "DISTRICT_NEIGHBORHOOD", "brief")
    project, = exact(conn, "PROJECT_TEST")
    assert project["production_rules"] == {
        "prerequisites": ["BUILDING_TEST"], "consumes_building": ["BUILDING_TEST"],
        "production_to_yield_percent": {"YIELD_FAITH": 30}, "description": "需要寺庙|未建造;100%[NEWLINE]请核对"
    }
    assert project["can_produce"] is True
    assert "conversion rule 30%" in exact(conn, "PROJECT_TEST", "brief")
