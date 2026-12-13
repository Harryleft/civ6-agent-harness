"""Post-victory native candidate arrays are no longer actionable."""
import asyncio

import pytest

from civ_api import GameState
from test_district_advisor_native import DistrictAdvisorConn
from test_resource_hint_visibility import ResourceConn
import test_tile_purchase_advice as tiles
import test_wonder_advisor_native as wonder


@pytest.mark.parametrize("setup", [
    "Game.GetWinningTeam=function()return 1 end",
    "Players[0].IsAlive=function()return false end",
    "Game.GetGameEndTurn=function()return turn end",
])
@pytest.mark.parametrize("kind", ["district", "wonder", "resume", "tiles", "builders"])
def test_only_playable_world_offers_tasks(kind, setup):
    conn = {"district": DistrictAdvisorConn, "wonder": wonder.connection, "resume": wonder.connection,
            "tiles": tiles.connection, "builders": ResourceConn}[kind]()
    if kind == "resume":
        conn.lua.execute("city:GetBuildQueue().HasBeenPlaced=function()return true end;city:GetBuildQueue().CanProduce=function()return true end")
    conn.lua.execute(setup)
    if kind == "builders":
        with pytest.raises(ValueError, match="GAME_OVER|OUTCOME_UNKNOWN"):
            asyncio.run(GameState(conn).get_builder_tasks())
    else:
        value = tiles.read(conn) if kind == "tiles" else conn.advice() if kind == "district" else wonder.read(conn)
        assert isinstance(value, str) and value.startswith(("ERR:GAME_OVER", "ERR:OUTCOME_UNKNOWN"))


@pytest.mark.parametrize("change", [
    "turn=42", "seed=789", "Game.GetWinningTeam=function()return 1 end",
    "city.GetID=function()return 131072 end", "city.GetOwner=function()return 2 end",
])
def test_placement_cannot_survive_a_state_change_during_the_query(change):
    conn = DistrictAdvisorConn()
    conn.lua.execute("CityManager.GetOperationTargets=function() " + change + ";return targets end")
    value = conn.advice()
    assert isinstance(value, str) and value.startswith("ERR:")
    assert conn.lua.eval("native_requests") == 0
