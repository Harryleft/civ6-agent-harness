"""Scout observations through the generated Lua and agent-facing reports."""
import asyncio

import pytest

from civ_api import GameState
from test_map_json_wire import MapAreaConn
from test_move_target_lua import TargetMovementConn


class ScoutMoveConn(TargetMovementConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
x,y,can_target=5,5,true
GameInfo.Units[1].UnitType="UNIT_SCOUT"
Map.GetPlotCount=function() return 2 end
local getPlot=Map.GetPlotByIndex
Map.GetPlotByIndex=function(i)
 if i<2 then return Map.GetPlot(4,4+i) end
 return getPlot(i)
end
PlayersVisibility[0].IsRevealed=function(_,px,py) return py==4 end
""")
        self.map = MapAreaConn()
        self.map.lua.execute("""
Game.GetCurrentGameTurn=function() return 54 end
GameConfiguration.GetValue=function() return 719665280 end
PlayerConfigurations[0].GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end
""")

    async def execute_write(self, source):
        if "MAP_RESOURCE_TYPES|" in source:
            return await self.map.execute_write(source)
        return await super().execute_write(source)

    async def execute_read(self, source):
        return await self.map.execute_read(source)


@pytest.mark.parametrize("kind,marker", [
    ("village", "Tribal Village"),
    ("wonder", "Natural Wonder"),
    ("ordinary", None),
])
def test_scout_reports_visible_village_or_wonder_on_otherwise_plain_tile(kind, marker):
    conn = ScoutMoveConn()
    conn.map.lua.globals().kind = kind
    conn.map.lua.execute("""
Map.GetPlot=function(x,y) return plots[(x%6)..","..y] end
PlayersVisibility[0].IsRevealed=function(_,x,y) return Map.GetPlot(x,y)~=nil end
PlayersVisibility[0].IsVisible=function(_,x,y) return Map.GetPlot(x,y).visible end
Players[1].IsAlive=function() return false end
function visiblePlot:IsCity() return false end
visiblePlot.resource=-1
GameInfo.Improvements[3].Goody=kind=="village" and 1 or 0
GameInfo.Features[1]={FeatureType=kind=="wonder" and "FEATURE_CRATER_LAKE" or "FEATURE_FOREST",
 NaturalWonder=kind=="wonder"}
function fogPlot:GetImprovementType() error("fogged improvement read") end
function fogPlot:GetFeatureType() error("fogged feature read") end
""")
    report = asyncio.run(GameState(conn).move_unit(851974, 0, 5))
    assert report.outcome["status"] == "confirmed" and "now_at:0,5" in report
    assert "Revealed 1 new tiles" in report, report
    assert conn.lua.eval("submissions") == 1
    if marker:
        assert marker in report and report.count("(4,5)") == 1, report
        assert "(4,4)" not in report
        if kind == "wonder":
            assert "Crater Lake" in report
    else:
        assert "no notable features" in report
