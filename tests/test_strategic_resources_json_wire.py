"""Strategic-map and empire-resource JSON rows through Lua 5.1."""

from lupa.lua51 import LuaRuntime

from civ_api import lua as lq


def test_strategic_json_rows_escape_names_and_keep_fog_and_resource_filters():
    lua = LuaRuntime()
    output = []
    lua.globals().print = lambda value: output.append(str(value))
    lua.execute(r'''
Game={GetLocalPlayer=function()return 0 end}
Locale={Lookup=function(value)return value end}
local city={GetX=function()return 0 end,GetY=function()return 0 end,
 GetName=function()return "Kish|\"North\"\nCity"end}
Players={[0]={GetCities=function()return{Members=function()return ipairs({city})end}end,
 GetResources=function()return{IsResourceVisible=function(_,r)return r~=3 end}end}}
GameInfo={Resources={
 [1]={ResourceType="RESOURCE_IRON",ResourceClassType="RESOURCECLASS_STRATEGIC"},
 [2]={ResourceType="RESOURCE_BANANAS",ResourceClassType="RESOURCECLASS_BONUS"},
 [3]={ResourceType="RESOURCE_ANTIQUITY_SITE",ResourceClassType="RESOURCECLASS_ARTIFACT"},
},Technologies={}}
local function plot(resource,x)
 return{GetX=function()return x end,GetY=function()return 0 end,GetIndex=function()return x end,GetOwner=function()return -1 end,
  GetResourceType=function()return resource end}
end
local plots={["0,0"]=plot(1,0),["1,0"]=plot(2,1),["2,0"]=plot(3,2)}
Map={GetGridSize=function()return 3,1 end,GetPlot=function(x,y)return plots[x..","..y]end}
DirectionTypes={DIRECTION_NORTHEAST=0,DIRECTION_EAST=1,DIRECTION_SOUTHEAST=2,
 DIRECTION_SOUTHWEST=3,DIRECTION_WEST=4,DIRECTION_NORTHWEST=5}
Map.GetAdjacentPlot=function(x,y,d)
 if d==DirectionTypes.DIRECTION_EAST then return Map.GetPlot(x+1,y) end
 if d==DirectionTypes.DIRECTION_WEST then return Map.GetPlot(x-1,y) end
end
PlayersVisibility={[0]={IsRevealed=function(_,idx)return idx~=1 end,IsVisible=function(_,idx)return idx==0 end}}
''')
    lua.execute(lq.build_strategic_map_query())
    result = lq.parse_strategic_map_response(output)
    assert len(result.fog_boundaries) == 1
    fog = result.fog_boundaries[0]
    assert fog.city_name == 'Kish|"North"\nCity'
    assert (fog.city_x, fog.city_y) == (0, 0)
    assert fog.fog_distances == [-2, 1, -2, -2, -2, -2]
    assert result.unclaimed_resources == [
        lq.UnclaimedResource("RESOURCE_IRON", 0, 0, "RESOURCECLASS_STRATEGIC")
    ]
    assert output[-2].startswith("STRATEGIC_JSON|")
