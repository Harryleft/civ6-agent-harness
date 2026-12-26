"""Confirm the placed wonder through the public production tool and native Lua."""
import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_mutation_entry_audit import ProductionConn
from test_server import make_ctx


class WonderConn(ProductionConn):
    def __init__(self, *, old_site, fault):
        super().__init__()
        self.fault = fault
        self.lua.globals().site = old_site
        self.lua.execute("""
production = "BUILDING_PYRAMIDS"
local wonder = {Index=4, Hash=19, IsWonder=true, BuildingType=production}
GameInfo.Buildings = {BUILDING_PYRAMIDS=wonder, [4]=wonder, [19]=wonder}
CityOperationTypes.PARAM_BUILDING_TYPE="building"
CityOperationTypes.PARAM_X="x"; CityOperationTypes.PARAM_Y="y"
local queue=city:GetBuildQueue()
CityProductionDirectives.CONSTRUCT=1
queue.HasBeenPlaced=function(_,hash)assert(hash==19);return already==true end
queue.GetAt=function()return {Directive=1,BuildingType=4} end
queue.GetCurrentProductionTypeHash=function() return 19 end
city.GetBuildQueue=function() return queue end
Map={GetPlot=function(x,y) return {GetX=function() return x end, GetY=function() return y end,
    GetOwner=function() return 0 end, GetWonderType=function() return x==site and 4 or -1 end} end}
Cities={GetPlotPurchaseCity=function() return city end}
CityManager.RequestOperation=function(_,_,params)
    table.insert(submissions,params.x)
    if refused then return false end
    if not delay then site=params.x end
end
""")

    async def execute_write(self, code):
        native_build = "CityManager.RequestOperation(pCity," in code
        if native_build and self.fault == "before":
            self.fault = None
            raise ConnectionError("Native command never entered")
        rows = await super().execute_write(code)
        if native_build and self.fault == "after":
            self.fault = None
            raise ConnectionError("Lost the response after native completion")
        return rows


def produce(ctx, x):
    return asyncio.run(server.set_city_production(ctx, 65537, "BUILDING", "BUILDING_PYRAMIDS", x, 15))


@pytest.mark.parametrize("old_site", [10, 11])
def test_old_wonder_queue_cannot_confirm_a_request_that_never_entered(old_site, fast_action_confirmation):
    conn = WonderConn(old_site=old_site, fault="before")
    game = GameState(conn)
    ctx = make_ctx(game=game)
    assert produce(ctx, 11).outcome["status"] == "unknown"
    assert produce(ctx, 11).outcome["status"] == "unknown"
    assert game.pending_action_summary and conn.lua.eval("#submissions") == 0


def test_lost_wonder_ack_requires_exact_plot_and_city_before_retiring(fast_action_confirmation):
    conn = WonderConn(old_site=10, fault="after")
    conn.lua.execute("delay=true")
    game = GameState(conn)
    ctx = make_ctx(game=game)
    assert produce(ctx, 11).outcome["status"] == "unknown"
    assert produce(ctx, 10).outcome["status"] != "confirmed"
    assert produce(ctx, 11).outcome["status"] == "unknown"
    conn.lua.execute("site=11; Cities.GetPlotPurchaseCity=function() return {GetOwner=function() return 0 end,GetID=function() return 131073 end} end")
    assert produce(ctx, 11).outcome["status"] == "unknown"
    conn.lua.execute("Cities.GetPlotPurchaseCity=function() return city end")
    confirmed = produce(ctx, 11)
    assert confirmed.outcome["status"] == "confirmed" and confirmed.outcome["data"]["submitted"] is True
    assert game.pending_action_summary is None and conn.lua.eval("#submissions") == 1


def test_native_false_cannot_confirm_an_existing_wonder_on_same_tile(fast_action_confirmation):
    conn = WonderConn(old_site=11, fault=None)
    conn.lua.execute("refused=true")
    ctx = make_ctx(game=GameState(conn))
    assert produce(ctx, 11).outcome["status"] == "unknown"
    assert produce(ctx, 11).outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions") == 1


def test_in_progress_wonder_can_be_bound_through_its_city_district(fast_action_confirmation):
    conn = WonderConn(old_site=10, fault=None)
    conn.lua.execute('''
Map.GetPlot=function(x,y) return {GetX=function() return x end, GetY=function() return y end,
    GetOwner=function() return 0 end, GetWonderType=function() return x==site and 19 or -1 end} end
Cities.GetPlotPurchaseCity=function() return nil end
GameInfo.Districts={DISTRICT_WONDER={Index=2}}
city.GetDistricts=function() return {Members=function() return ipairs({{
    GetType=function() return 2 end, GetOwner=function() return 0 end,
    GetX=function() return site end, GetY=function() return 15 end,
}}) end} end
''')
    game = GameState(conn)
    assert produce(make_ctx(game=game), 11).outcome["status"] == "confirmed"
    assert game.pending_action_summary is None and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("old_site,expected", [(10, "confirmed"), (11, "unknown")])
def test_wonder_type_unavailable_requires_new_district_on_exact_tile(old_site, expected, fast_action_confirmation):
    conn = WonderConn(old_site=old_site, fault=None)
    conn.lua.execute('''
Map.GetPlot=function(x,y) return {GetX=function() return x end, GetY=function() return y end,
    GetOwner=function() return 0 end, GetDistrictType=function() return x==site and 2 or -1 end,
    GetWonderType=function() return -1 end} end
GameInfo.Districts={DISTRICT_WONDER={Index=2}}
city.GetDistricts=function() return {Members=function() return ipairs({{
    GetType=function() return 2 end, GetOwner=function() return 0 end,
    GetX=function() return site end, GetY=function() return 15 end,
}}) end} end
''')
    game = GameState(conn)
    assert produce(make_ctx(game=game), 11).outcome["status"] == expected
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "city:GetBuildQueue().GetSize=function()return 0 end",
    "city:GetBuildQueue().GetAt=function()return {Directive=1,BuildingType=9} end",
    "city:GetBuildQueue().GetAt=function()return {Directive=0,BuildingType=4} end",
])
def test_wonder_plot_and_hash_cannot_override_a_different_head(change, fast_action_confirmation):
    conn = WonderConn(old_site=10, fault=None)
    conn.lua.execute("CityProductionDirectives.CONSTRUCT=1;" + change)
    state = GameState(conn)
    result = produce(make_ctx(game=state), 11)
    assert result.outcome["status"] == "unknown" and state.pending_action_summary
    assert conn.lua.eval("#submissions==1")


def test_resume_preplaced_wonder_uses_native_order_without_a_second_plot(fast_action_confirmation):
    conn = WonderConn(old_site=11, fault="after")
    conn.lua.execute("""
already=true
CityManager.RequestOperation=function(_,_,p)
 assert(p.x==nil and p.y==nil and p.building==19)
 table.insert(submissions,p.building)
end
""")
    state = GameState(conn)
    ctx = make_ctx(game=state)
    def resume():
        return asyncio.run(server.set_city_production(ctx, 65537, "BUILDING", "BUILDING_PYRAMIDS"))

    assert resume().outcome["status"] == "unknown"
    assert resume().outcome["status"] == "confirmed"
    assert not state.pending_action_summary
    assert conn.lua.eval("#submissions==1")


@pytest.mark.parametrize("change", [
    "already=true",
    "city:GetBuildQueue().HasBeenPlaced=function()return 1 end",
    "GameInfo.Buildings[4].IsWonder=false",
    "CityOperationTypes.PARAM_X=CityOperationTypes.PARAM_BUILDING_TYPE",
    "CityOperationTypes.PARAM_Y=CityOperationTypes.PARAM_X",
])
def test_invalid_or_redundant_position_never_reaches_native_build(change, fast_action_confirmation):
    conn = WonderConn(old_site=10, fault=None)
    conn.lua.execute(change)
    state = GameState(conn)
    result = produce(make_ctx(game=state), 11)
    assert result.outcome["status"] != "confirmed" and not state.pending_action_summary
    assert conn.lua.eval("#submissions==0")


def test_wonder_queue_on_another_plot_cannot_confirm_placement(fast_action_confirmation):
    conn = WonderConn(old_site=10, fault=None)
    conn.lua.execute("city:GetBuildQueue().GetAt=function()return {Directive=1,BuildingType=4,Location={x=10,y=15}} end")
    state = GameState(conn)
    assert produce(make_ctx(game=state), 11).outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions==1") and state.pending_action_summary


def test_wonder_relocated_during_eta_cannot_confirm_previous_plot(fast_action_confirmation):
    conn = WonderConn(old_site=10, fault=None)
    conn.lua.execute("city:GetBuildQueue().GetTurnsLeft=function()site=10;return 3 end")
    game = GameState(conn)
    ctx = make_ctx(game=game)
    for _ in range(2):
        assert produce(ctx, 11).outcome["status"] == "unknown" and game.pending_action_summary
    assert conn.lua.eval("#submissions") == 1
