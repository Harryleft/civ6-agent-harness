"""Native current production is not a static Cost row or an invented zero."""
import asyncio

import pytest
from civ_api import GameState, lua, narrate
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


def test_paused_building_preserves_progress_and_native_operation_reason():
    conn = QuoteConn()
    conn.lua.execute("""
local q=city:GetBuildQueue()
q.GetBuildingProgress=function()return 76 end
q.GetBuildingCost=function()return 101 end
city.GetBuildQueue=function()return q end
CityOperationResults={FAILURE_REASONS="reasons"}
CityManager.CanStartOperation=function(_,_,params)
 if params.building then return false,{reasons={"所需区域被敌人占领。","LOC_NEEDS_TEMPLE"}} end
 return true
end
""")
    for args in [(), ("BUILDING","BUILDING_MONUMENT")]:
        options = asyncio.run(GameState(conn).list_city_production(65537, *args))
        building, = [o for o in options if o.item_name == "BUILDING_MONUMENT"]
        assert not building.can_produce and building.turns is None
        text = narrate.narrate_city_production([building])
        assert "invested 76" in text and "cost 101" in text
        assert "所需区域被敌人占领。" in text and "需要寺庙|未建造;100%" in text
        assert all("被敌人" not in str(q.reasons) for q in building.purchases)


def test_item_filter_cannot_receive_a_valid_response_for_another_order():
    conn = QuoteConn()
    rows = asyncio.run(conn.execute_write(lua.build_city_production_query(
        65537, "UNIT", "UNIT_WARRIOR")))
    async def stale(*args, **kwargs):
        return rows
    conn.execute_write = stale
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).list_city_production(65537, "BUILDING", "BUILDING_MONUMENT"))


def test_invalid_building_flags_do_not_convert_repair_to_normal_production():
    for bad in ("HasBuilding", "IsPillaged"):
        conn = QuoteConn()
        conn.lua.execute("""
local b=city:GetBuildings()
b.HasBuilding=function()return true end
b.BAD=function()return 0 end
city.GetBuildings=function() return b end
""".replace("BAD",bad))
        with pytest.raises(ValueError):
            asyncio.run(GameState(conn).list_city_production(65537, "BUILDING", "BUILDING_MONUMENT"))


@pytest.mark.parametrize("unique,allowed", [(True, True), (True, False), (False, False)])
def test_district_repair_is_scoped_to_its_tile_without_inventing_a_second_site(unique, allowed):
    conn = QuoteConn()
    conn.lua.globals().unique = unique
    conn.lua.globals().allowedRepair = allowed
    conn.lua.execute("""
local d={Index=9, Hash=9001, DistrictType=unique and 'DISTRICT_HARBOR' or 'DISTRICT_NEIGHBORHOOD',
         OnePerCity=unique, Cost=54}
GameInfo.Districts=rows({d});GameInfo.Districts[9]=d
CityOperationTypes.PARAM_DISTRICT_TYPE='district';CityOperationTypes.PARAM_X='x';CityOperationTypes.PARAM_Y='y'
city.GetDistricts=function() return {Members=function() return ipairs({{
 IsPillaged=function() return true end, GetType=function() return 9 end,
 GetX=function() return 38 end, GetY=function() return 6 end}}) end} end
CityManager.CanStartOperation=function(_,_,params)
 if not params.district then return true end
 assert(params.district==9001 and params.x==38 and params.y==6)
 return allowedRepair
end
""")
    items = asyncio.run(GameState(conn).list_city_production(65537))
    districts = [o for o in items if o.category == "DISTRICT"]
    assert len(districts) == (1 if unique else 2)
    repair, = (o for o in districts if o.is_repair)
    assert (repair.repair_x, repair.repair_y, repair.can_produce) == (38, 6, allowed)
    assert (repair.turns is not None) == allowed
    if not unique:
        new, = (o for o in districts if not o.is_repair)
        assert new.can_produce and new.turns == 3


@pytest.mark.parametrize("row", [
    "DISTRICT|DISTRICT_HARBOR|1|1|-1|REPAIR|-1,6",
    "PROJECT|PROJECT_TEST|10|1|-1|REPAIR",
    "UNIT|UNIT_TEST|20|1|-1|extra",
])
def test_production_suffix_cannot_relabel_normal_orders(row):
    kind, name = row.split("|")[:2]
    rows = [row, f"PRODUCTION_FACTS|{kind}|{name}|40|0", f"PRODUCIBLE|{kind}|{name}|true"]
    if kind == "UNIT":
        rows += [f"PURCHASE|{kind}|{name}|YIELD_{c}|nil|nil|false|false|" for c in ("GOLD", "FAITH")]
    with pytest.raises(ValueError):
        lua.parse_city_production_response(rows + ["PRODUCTION_COUNT|7|1"], expected_city=7)


def test_blocked_building_repair_matches_focused_quote_and_keeps_investment():
    conn = QuoteConn()
    conn.lua.execute("""
built[21]=true
local b,q=city:GetBuildings(),city:GetBuildQueue()
b.IsPillaged=function(_,index)return index==21 end
city.GetBuildings=function()return b end
q.GetBuildingProgress=function()return 86 end
q.GetBuildingCost=function()return 115 end
city.GetBuildQueue=function()return q end
CityOperationResults={FAILURE_REASONS="reasons"}
CityManager.CanStartOperation=function(_,_,params)
 if params.building then return false,{reasons={"该建筑需要市场建筑。"}} end
 return true
end
""")
    state = GameState(conn)
    exact, = asyncio.run(state.list_city_production(65537, "BUILDING", "BUILDING_MONUMENT"))
    full = asyncio.run(state.list_city_production(65537))
    assert [o for o in full if o.is_repair] == [exact]
    assert exact.can_produce is False and exact.turns is None and exact.production_progress == 86
    assert exact.production_reasons == ["该建筑需要市场建筑。"]


@pytest.mark.parametrize("wonder,placed,expected", [
    ("false", "true", "ordinary"), ("0", "nil", "ordinary"), ("true", "false", "unplaced"),
    ("1", "true", "placed"), ("true", "nil", None), ("nil", "true", None),
])
def test_placement_is_bound_to_the_native_building_quote(wonder, placed, expected):
    conn = QuoteConn()
    conn.lua.execute(f"""
    local b = GameInfo.Buildings.BUILDING_MONUMENT
    b.IsWonder = {wonder}
    local q = city:GetBuildQueue()
    q.HasBeenPlaced = function(_, hash) assert(hash == b.Hash); return {placed} end
    city.GetBuildQueue = function() return q end
    """)
    options = asyncio.run(GameState(conn).list_city_production(65537))
    building, = [o for o in options if o.item_name == "BUILDING_MONUMENT"]
    assert building.building_placement == expected
    assert all(o.building_placement is None for o in options if o.category != "BUILDING")


@pytest.mark.parametrize("allowed", [True, False])
def test_hidden_building_repair_quote_and_order_share_native_permission(allowed):
    conn = QuoteConn()
    conn.lua.globals().allowedRepair = allowed
    conn.lua.execute("""
built[21]=true
local b,q=city:GetBuildings(),city:GetBuildQueue()
b.IsPillaged=function()return true end
city.GetBuildings=function()return b end
q.CanProduce=function()return false end
q.GetSize=function()return #submissions end
q.GetCurrentProductionTypeHash=function()return 2001 end
q.GetAt=function()return {Directive=1,BuildingType=21} end
city.GetBuildQueue=function()return q end
CityProductionDirectives={CONSTRUCT=1}
CityOperationResults={FAILURE_REASONS="reasons"}
CityManager.CanStartOperation=function(c,op,p,check)
 assert(c==city and op==8 and p.building==2001 and p.insert==1 and check)
 return allowedRepair,{reasons={"repair unavailable"}}
end
CityManager.RequestOperation=function(_,_,p)table.insert(submissions,p)end
""")
    game = GameState(conn)
    args = (65537, "BUILDING", "BUILDING_MONUMENT")
    row, = asyncio.run(game.list_city_production(*args))
    assert row.is_repair and row.can_produce is allowed and conn.lua.eval("#submissions") == 0
    result = asyncio.run(game.set_city_production(*args))
    assert result.outcome["status"] == ("confirmed" if allowed else "not_submitted")
    assert conn.lua.eval("#submissions") == int(allowed)


def test_district_repair_exclusive_mode_refusal_is_visible_before_order():
    conn = QuoteConn()
    conn.lua.execute("""
local d={Index=9,Hash=9001,DistrictType="DISTRICT_HARBOR",OnePerCity=true,Cost=54}
GameInfo.Districts=rows({d});GameInfo.Districts[9]=d;GameInfo.Districts.DISTRICT_HARBOR=d
CityOperationTypes.PARAM_DISTRICT_TYPE='district';CityOperationTypes.PARAM_X='x';CityOperationTypes.PARAM_Y='y'
CityOperationResults={FAILURE_REASONS="reasons"}
local site={GetType=function()return 9 end,GetOwner=function()return 0 end,IsPillaged=function()return true end,
 GetX=function()return 38 end,GetY=function()return 6 end}
city.GetDistricts=function()return {Members=function()return ipairs({site})end}end
CityManager.CanStartOperation=function(_,_,p)
 if not p.district then return true end
 assert(p.district==9001 and p.x==38 and p.y==6)
 return p.insert~=1,{reasons={"native repair refusal"}}
end
CityManager.RequestOperation=function(_,_,p)table.insert(submissions,p)end
""")
    game = GameState(conn)
    repair, = [r for r in asyncio.run(game.list_city_production(65537)) if r.is_repair]
    assert repair.can_produce is False and repair.turns is None
    assert repair.production_reasons == ["native repair refusal"]
    result = asyncio.run(game.set_city_production(65537, "DISTRICT", "DISTRICT_HARBOR", 38, 6))
    assert result.outcome["status"] == "not_submitted" and "native repair refusal" in result
    assert conn.lua.eval("#submissions") == 0
