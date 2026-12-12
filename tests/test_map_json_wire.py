"""Map-area JSON rows through GameState and an isolated Lua 5.1 runtime."""

import asyncio
from lupa.lua51 import LuaRuntime

from civ_api import GameState
from civ_api import lua as lq


class MapAreaConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.calls = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute(r'''
plots, plotsByIndex = {}, {}
local nextIndex = 0
local function addPlot(x, y, isVisible)
    local plot = {
        x=x, y=y, index=nextIndex, visible=isVisible, owner=-1,
        terrain=0, feature=-1, resource=-1, improvement=-1, district=-1,
        hills=false, river=false, coastal=false, pillaged=false, route=-1,
        yields={4.75,2.5,-0.75,0.125,-0.5,0},
    }
    nextIndex = nextIndex + 1
    function plot:GetIndex() return self.index end
    function plot:GetX() return self.x end
    function plot:GetY() return self.y end
    function plot:GetTerrainType() return self.terrain end
    function plot:IsHills() return self.hills end
    function plot:IsRiver() return self.river end
    function plot:IsCoastalLand() return self.coastal end
    function plot:GetOwner() return self.owner end
    function plot:GetFeatureType() return self.feature end
    function plot:GetResourceType() return self.resource end
    function plot:GetImprovementType() return self.improvement end
    function plot:IsImprovementPillaged() return self.pillaged end
    function plot:IsFreshWater()
        assert(self.visible, "fogged fresh water must not be read")
        return true
    end
    function plot:GetYield(kind)
        assert(self.visible, "fogged yields must not be read")
        return self.yields[kind + 1]
    end
    function plot:GetDistrictType() return self.district end
    function plot:GetRouteType() return self.route end
    plots[x..","..y], plotsByIndex[nextIndex - 1] = plot, plot
    return plot
end
visiblePlot = addPlot(4, 5, true)
visiblePlot.owner = 1
visiblePlot.feature = 1
visiblePlot.resource = 2
visiblePlot.improvement = 3
visiblePlot.district = 4
visiblePlot.hills = true
visiblePlot.river = true
visiblePlot.pillaged = true
visiblePlot.route = 4
fogPlot = addPlot(4, 4, false)
Game = {GetLocalPlayer=function() return 0 end,GetCurrentGameTurn=function() return 13 end}
GameConfiguration={GetValue=function()return 555 end}
Locale = {Lookup=function(value) return value end}
GameInfo = {
    Terrains={[0]={TerrainType="TERRAIN_GRASSLAND"}},
    Features={[1]={FeatureType="FEATURE_FOREST",MovementChange=2}},
    Resources={[2]={ResourceType="RESOURCE_IRON",ResourceClassType="RESOURCECLASS_STRATEGIC"}},
    Improvements={[3]={ImprovementType="IMPROVEMENT_MINE"}},
    Districts={[4]={DistrictType="DISTRICT_CAMPUS"}},
    Units={[5]={UnitType="UNIT_WARRIOR"},[6]={UnitType="UNIT_SCOUT"}},
    Technologies={},
}
GameInfo.Resources[2].Index=2
setmetatable(GameInfo.Resources,{__call=function(rows)
 local done=false;return function()if not done then done=true;return rows[2]end end end})
local ownUnit = {GetX=function() return 4 end,GetY=function() return 5 end,GetType=function() return 5 end}
local rivalUnit = {GetID=function() return 14 end,GetX=function() return 4 end,GetY=function() return 5 end,GetType=function() return 6 end}
local function units(rows)
    return {Members=function() return ipairs(rows) end}
end
Players = {
    [0]={
        IsAlive=function() return true end,IsMajor=function() return true end,
        GetResources=function() return {IsResourceVisible=function() return true end} end,
        GetUnits=function() return units({ownUnit}) end,
    },
    [1]={
        IsAlive=function() return true end,IsMajor=function() return false end,
        GetUnits=function() return units({rivalUnit}) end,
    },
}
ownerName = "Rome|\"Quoted\"\nRome"
PlayerConfigurations = {
    [0]={GetCivilizationTypeName=function()return "CIVILIZATION_TEST" end},
    [1]={GetCivilizationShortDescription=function() return ownerName end},
}
PlayersVisibility = {[0]={
    IsUnitVisible=function()return true end,
    IsRevealed=function(_, index) return plotsByIndex[index] ~= nil end,
    IsVisible=function(_, index, y) if y then local p=plots[index..","..y];return p and p.visible end;return plotsByIndex[index].visible end,
}}
Map = {GetPlot=function(x, y) return plots[x..","..y] end}
function Map.GetPlotXYWithRangeCheck(x,y,dq,dr,r)
    if math.max(math.abs(dq),math.abs(dr),math.abs(dq+dr))>r then return nil end
    local newY=y+dr
    return Map.GetPlot(x+dq+math.floor(newY/2)-math.floor(y/2),newY)
end
''')

    async def execute_write(self, source):
        return await self.execute_read(source)

    async def execute_read(self, source):
        self.calls.append(source)
        self.rows.clear()
        self.lua.execute(source)
        return [row for row in self.rows if row != lq.SENTINEL]


def test_lua51_wrapped_area_returns_native_coordinates_and_units():
    conn = MapAreaConn()
    conn.lua.execute('Map.GetPlot=function(x, y) return plots[(x % 6)..","..y] end')

    fog, visible = asyncio.run(GameState(conn).get_map_area(0, 4, radius=2))

    assert (fog.x, fog.y) == (4, 4)
    assert (visible.x, visible.y) == (4, 5)
    assert visible.units == ['Rome|"Quoted"\nRome SCOUT']
    assert visible.own_units == ["WARRIOR"]


def test_lua51_wrapped_move_visibility_matches_native_tile_keys():
    conn = MapAreaConn()
    conn.lua.execute('''
Map.GetPlot=function(x, y) return plots[(x % 6)..","..y] end
function visiblePlot:IsCity() return false end
function fogPlot:IsCity() return false end
PlayersVisibility[0].IsRevealed=function(_, x, y) return Map.GetPlot(x, y) ~= nil end
PlayersVisibility[0].IsVisible=function(_, x, y) return Map.GetPlot(x, y).visible end
PlayerConfigurations[1].GetCivilizationShortDescription=function() return "Rome" end
''')
    source = lq.build_post_move_visibility_query(0, 5, radius=2)
    tiles = lq.parse_post_move_visibility(asyncio.run(conn.execute_read(source)))

    assert [(x, y) for x, y, _ in tiles] == [(4, 4), (4, 5)]
    assert tiles[1][2]["units"] == ["Rome SCOUT"]


def test_native_resource_visibility_overrides_prerequisite_tech_for_both_maps():
    conn = MapAreaConn()
    conn.lua.execute("""
GameInfo.Resources[2]={Index=2,ResourceType='RESOURCE_ANTIQUITY_SITE',ResourceClassType='RESOURCECLASS_ARTIFACT'}
Players[0].GetResources=function()return {IsResourceVisible=function()return canSee end}end
canSee=false
function visiblePlot:IsCity() return false end
function fogPlot:IsCity() return false end
PlayersVisibility[0].IsRevealed=function()return true end
PlayersVisibility[0].IsVisible=function()return true end
function fogPlot:IsFreshWater()return false end
function fogPlot:GetYield()return 0 end
PlayerConfigurations[1].GetCivilizationShortDescription=function()return 'Rome' end
""")
    for reveal, resource in ((False, None), (True, 'RESOURCE_ANTIQUITY_SITE')):
        conn.lua.globals().canSee = reveal
        tiles = asyncio.run(GameState(conn).get_map_area(4, 5, radius=1))
        tile = next(t for t in tiles if t.y == 5)
        assert tile.resource == resource
        assert tile.resource_class == ("artifact" if reveal else None)
        rows = asyncio.run(conn.execute_read(lq.build_post_move_visibility_query(4, 5, radius=1)))
        assert next(t for _, y, t in lq.parse_post_move_visibility(rows) if y == 5)['resource'] == resource


def test_core_cannot_observe_resources_and_stale_ingame_permissions_are_rejected():
    import pytest

    class SplitContexts(MapAreaConn):
        changed_world = False

        async def execute_write(self, source):
            self.lua.execute("Players[0].GetResources=function()return {IsResourceVisible=function()return true end}end")
            return await super().execute_read(source)

        async def execute_read(self, source):
            self.lua.execute("Players[0].GetResources=nil")
            if self.changed_world:
                self.lua.execute("Game.GetCurrentGameTurn=function()return 14 end")
            return await super().execute_read(source)

    conn = SplitContexts()
    tiles = asyncio.run(GameState(conn).get_map_area(4, 5, radius=1))
    assert next(t for t in tiles if t.y == 5).resource == 'RESOURCE_IRON'
    conn.changed_world = True
    with pytest.raises(ValueError, match="World changed"):
        asyncio.run(GameState(conn).get_map_area(4, 5, radius=1))


def test_undetected_rival_on_visible_tile_is_not_revealed_by_the_map():
    conn = MapAreaConn()
    conn.lua.execute("PlayersVisibility[0].IsUnitVisible=function()return false end")
    tiles = asyncio.run(GameState(conn).get_map_area(4, 5, radius=1))
    tile = next(t for t in tiles if t.y == 5)
    assert tile.visibility == 'visible' and tile.own_units == ['WARRIOR']
    assert tile.units is None


def test_fogged_map_does_not_read_current_owner_infrastructure_or_harvested_resources():
    conn = MapAreaConn()
    conn.lua.execute("""
local unavailable=function()error('read current fact inside fog')end
for _,method in ipairs({'GetOwner','GetFeatureType','GetImprovementType','GetDistrictType','GetRouteType','GetResourceType'})do
 fogPlot[method]=unavailable
end
""")
    tiles = asyncio.run(GameState(conn).get_map_area(4, 5, radius=1))
    fog = next(t for t in tiles if t.y == 4)
    assert fog.owner_id is None and fog.route_type is None and fog.movement_cost is None
    assert fog.yields is None and fog.resource is None and fog.terrain == 'TERRAIN_GRASSLAND'


def test_post_move_sightings_preserve_delimiters_in_player_and_city_names():
    conn = MapAreaConn()
    conn.lua.execute("""
function visiblePlot:IsCity()return true end
function fogPlot:IsCity()return false end
PlayersVisibility[0].IsRevealed=function()return true end
Players[1].GetCities=function()
 return {Members=function()return ipairs({{GetX=function()return 4 end,GetY=function()return 5 end,
 GetName=function()return cityName end}})end}
end
""")
    conn.lua.globals().ownerName = 'North;Flag|A\nB'
    conn.lua.globals().cityName = 'Outpost|Snow;field\n1'
    rows = asyncio.run(conn.execute_read(lq.build_post_move_visibility_query(4, 5, radius=1)))
    tile = next(t for _, y, t in lq.parse_post_move_visibility(rows) if y == 5)
    assert tile['units'] == ['North;Flag|A\nB SCOUT']
    assert tile['city'] == 'Outpost|Snow;field\n1'


def test_map_area_radius_excludes_a_nonadjacent_diagonal_across_wrap():
    conn = MapAreaConn()
    conn.lua.execute('Map.GetPlot=function(x, y) return plots[(x % 6)..","..y] end')
    tiles = asyncio.run(GameState(conn).get_map_area(0, 5, radius=2))
    assert [(t.x, t.y) for t in tiles] == [(4, 5)]
