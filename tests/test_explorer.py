"""AustraliaScenario exploration through GameState with Lua 5.1 and a fake map."""
import asyncio

import pytest

from civ_api import GameState
from test_move_target_lua import TargetMovementConn


class ExplorerConn(TargetMovementConn):
    async def execute_write(self, code):
        if "MAP_RESOURCE_TYPES|" in code:
            return await self.execute_read(code)
        return await super().execute_write(code)

    async def execute_read(self, code):
        self.rows.clear()
        self.lua.execute(code)
        return [row for row in self.rows if row != "---END---"]


@pytest.mark.parametrize("visible,known,wonder", [
    (True, False, True), (False, False, True), (True, True, True), (True, False, False),
])
def test_explorer_reports_only_new_visible_natural_wonders(visible, known, wonder):
    conn = ExplorerConn()
    env = conn.lua.globals()
    env.visible, env.known, env.wonder = visible, known, wonder
    conn.lua.execute("""
turn,can_target=4,true
PlayerConfigurations[0].GetCivilizationTypeName=function() return "CIVILIZATION_QUEENSLAND" end
GameInfo.Units[1]={UnitType="UNIT_EXPLORER",Domain="DOMAIN_LAND",FormationClass="FORMATION_CLASS_CIVILIAN"}
unit.GetID=function() return 65536 end
unit.GetOwner=function() return 0 end
Players[0].GetResources=function() return {} end
GameInfo.Resources=function() return ipairs({}) end
GameInfo.Terrains={[0]={TerrainType="TERRAIN_COAST"}}
GameInfo.Features={[1]={FeatureType="FEATURE_BARRIER_REEF",NaturalWonder=wonder}}
local reef=Map.GetPlot(21,17)
reef.GetTerrainType=function() return 0 end
reef.GetFeatureType=function() assert(visible); return 1 end
reef.GetResourceType=function() return -1 end
reef.GetImprovementType=function() return -1 end
reef.IsHills=function() return false end
Map.GetPlotCount=function() return 1 end
local byIndex,byXY=Map.GetPlotByIndex,Map.GetPlot
Map.GetPlotByIndex=function(i) return i==0 and reef or byIndex(i) end
Map.GetPlot=function(px,py) if px==21 and py==17 then return reef end; return byXY(px,py) end
PlayersVisibility[0].IsRevealed=function(_,px,py) return px==21 and py==17 and (known or submissions>0) end
PlayersVisibility[0].IsVisible=function() return visible end
""")
    result = asyncio.run(GameState(conn).move_unit(65536, 20, 17))
    assert "now_at:20,17" in result and env.submissions == 1
    expected = visible and not known and wonder
    assert ("Barrier Reef" in result) == expected, result
    assert ("Natural Wonder" in result) == expected
