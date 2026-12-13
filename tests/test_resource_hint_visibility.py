"""Resource advice through public queries against a native Lua 5.1 boundary."""

import asyncio

from lupa.lua51 import LuaRuntime

from civ_api import GameState


class ResourceConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
function rows(items)
    local lookup={}
    for _,row in ipairs(items) do
        if row.Index then lookup[row.Index]=row end
        for _,key in ipairs({"ResourceType","ImprovementType","DistrictType"}) do
            if row[key] then lookup[row[key]]=row end
        end
    end
    return setmetatable(lookup,{__call=function()
        local i=0
        return function() i=i+1; return items[i] end
    end})
end
local function members(items)
    return {Members=function() local i=0; return function() i=i+1; if items[i] then return i,items[i] end end end}
end
native_requests=0
function native_request() native_requests=native_requests+1; error("query attempted a native write") end
CityManager={RequestCommand=native_request}
UnitManager={RequestOperation=native_request,RequestCommand=native_request}
Game={GetLocalPlayer=function() return 0 end, GetWinningTeam=function() return -1 end}
turn,seed=41,123
Game.GetCurrentGameTurn=function()return turn end
GameConfiguration={GetValue=function()return seed end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function()return "CIVILIZATION_EGYPT" end}}
Locale={Lookup=function(text) return text end}
GameInfo={
    Units=rows({}),Buildings=rows({}),Projects=rows({}),
    Districts=rows({{Index=0,Hash=100,DistrictType="DISTRICT_CITY_CENTER"}}),
    Resources=rows({{Index=7,ResourceType="RESOURCE_OIL",ResourceClassType="RESOURCECLASS_STRATEGIC"}}),
    Improvements=rows({{Index=1,ImprovementType="IMPROVEMENT_MINE"},{Index=2,ImprovementType="IMPROVEMENT_OIL_WELL",Domain="DOMAIN_LAND"}}),
    Improvement_ValidResources=rows({{ResourceType="RESOURCE_OIL",ImprovementType="IMPROVEMENT_OIL_WELL"}}),
    Improvement_ValidBuildUnits=rows({{UnitType="UNIT_BUILDER",ImprovementType="IMPROVEMENT_OIL_WELL"}}),
    Technologies=rows({}),Features=rows({}),
    Terrains={[0]={TerrainType="TERRAIN_GRASS"}}
}
visible=false
resource_read={IsResourceVisible=function(_,idx) assert(idx==7); return visible end}
local growth={GetAmenitiesNeeded=function() return 1 end,GetAmenities=function() return 0 end,
    GetHousing=function() return 5 end,GetTurnsUntilGrowth=function() return 3 end,
    GetFoodSurplus=function() return 2 end,GetFood=function() return 4 end,GetGrowthThreshold=function() return 10 end}
city={GetID=function() return 65536 end,GetName=function() return "Kish" end,
    GetX=function() return 0 end,GetY=function() return 0 end,
    GetOwner=function() return 0 end,GetPopulation=function() return 3 end,
    GetYield=function() return 2 end,GetGrowth=function() return growth end,
    GetBuildQueue=function() return {GetSize=function() return 0 end} end,
    GetDistricts=function() return members({}) end,
    GetBuildings=function() return {HasBuilding=function() return false end} end,
    GetCulturalIdentity=function() return nil end}
Players={[0]={IsAlive=function()return true end,GetResources=function() return resource_read end,
    GetCities=function() return members({city}) end,GetUnits=function() return members({}) end,
    GetTechs=function() return {HasTech=function() return true end} end}}
local function plot(x,resource,improvement)
    return {GetX=function()return x end,GetY=function()return 0 end,GetIndex=function()return x end,
        GetOwner=function() return 0 end,GetResourceType=function() return resource end,
        GetImprovementType=function() return improvement end,IsImprovementPillaged=function() return true end,
        IsWater=function() return false end,IsMountain=function() return false end,
        GetDistrictType=function() return -1 end,GetTerrainType=function() return 0 end,
        GetFeatureType=function() return -1 end,IsHills=function() return x==1 end}
end
plots={[1]=plot(1,7,-1),[2]=plot(2,-1,-1),[3]=plot(3,-1,1)}
Map={GetPlot=function(x,y) if y==0 then return plots[x] end end,
    GetCityPlots=function()return{GetPurchasedPlots=function()local ids={};for i in pairs(plots)do ids[#ids+1]=i end;return ids end}end,
    GetPlotByIndex=function(i)return plots[i] end,
    GetUnitsAt=function() return nil end,GetPlotDistance=function() return 1 end}
''')

    async def execute_read(self, source):
        self.rows.clear()
        self.lua.execute(source)
        return [row for row in self.rows if row != "---END---"]

    async def execute_write(self, source):
        # This transport selects InGame; all native mutation entry points trap.
        return await self.execute_read(source)

    async def disconnect(self):
        pass

    def advice(self):
        async def query():
            game = GameState(self)
            cities, _ = await game.get_cities()
            report = await game.get_builder_tasks()
            assert report.resource_visibility_known is True
            return cities[0], report.tasks
        return asyncio.run(query())


def test_hidden_resource_uses_ordinary_terrain_then_native_reveal_changes_both_queries():
    conn = ResourceConn()
    city, tasks = conn.advice()
    assert city.unimproved_resources == []
    assert [(t.x, t.improvement, t.resource, t.priority) for t in tasks] == [
        (1, "IMPROVEMENT_MINE", "", "normal"),
        (2, "IMPROVEMENT_FARM", "", "normal"),
        (3, "REPAIR", "MINE", "urgent"),
    ]
    conn.lua.execute('visible=true')
    city, tasks = conn.advice()
    assert city.unimproved_resources == ["OIL@1,0"]
    assert [(t.x, t.improvement, t.resource, t.priority) for t in tasks] == [
        (1, "IMPROVEMENT_OIL_WELL", "OIL", "urgent"),
        (2, "IMPROVEMENT_FARM", "", "normal"),
        (3, "REPAIR", "MINE", "urgent"),
    ]
    assert conn.lua.globals().native_requests == 0


def builder_tool_text(conn):
    from types import SimpleNamespace
    from civ_api import server

    class Logger:
        async def log_tool_call(self, *_args):
            pass

    app = server.AppContext(game=GameState(conn), logger=Logger())
    ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))
    return asyncio.run(server.get_builder_tasks(ctx))


def test_mcp_empty_partial_advice_never_claims_no_tiles_need_improvement():
    conn = ResourceConn()
    conn.lua.execute('''
resource_read.IsResourceVisible=nil
plots[2]=nil; plots[3]=nil
plots[1].IsHills=function() return false end
plots[1].GetTerrainType=function() return 1 end
GameInfo.Terrains[1]={TerrainType="TERRAIN_DESERT"}
''')
    text = builder_tool_text(conn)
    assert "Resource advice incomplete: native resource visibility unknown" in text
    assert "No confirmed improvement candidates identified; resource advice is incomplete." in text
    assert "No builders with charges available." in text
    assert "No tiles need improvement" not in text
    assert "OIL" not in text
    assert conn.lua.globals().native_requests == 0


def test_city_territories_bind_resource_and_builder_advice_to_one_city_even_beyond_three_hexes():
    conn = ResourceConn()
    conn.lua.execute("""
visible=true
local other=setmetatable({GetID=function()return 65537 end,GetX=function()return 4 end,
 GetName=function()return 'Ur'end},{__index=city})
Players[0].GetCities=function()return {Members=function()return ipairs({city,other})end}end
plots[8]=plots[1]
Map.GetCityPlots=function()return{GetPurchasedPlots=function(_,c)return c==city and {2,3} or {1,8} end}end
Map.GetPlotByIndex=function(i)local base=plots[i];if not base then return nil end
 return setmetatable({GetX=function()return i end,GetY=function()return 0 end,
 GetIndex=function()return i end},{__index=base})end
""")
    state = GameState(conn)
    cities, _ = asyncio.run(state.get_cities())
    assert cities[0].unimproved_resources == []
    assert cities[1].unimproved_resources == ['OIL@1,0', 'OIL@8,0']
    tasks = asyncio.run(state.get_builder_tasks()).tasks
    assert {(t.x, t.city_name) for t in tasks if t.resource == 'OIL'} == {(1, 'Ur'), (8, 'Ur')}
