"""Read-only permissions must survive the GameCore round trip."""
import asyncio

import pytest

from civ_api import GameState
from test_envoy_confirmation import EnvoyConn


class ChangedDuringRead(EnvoyConn):
    def __init__(self, change):
        super().__init__()
        self.change = change

    async def execute_read(self, code):
        rows = await super().execute_read(code)
        self.lua.execute(self.change)
        return rows


@pytest.mark.parametrize("change", [
    "allowed=false", "met=false", "tokens=2", "received[3]=3",
    "Players[3].IsAlive=function() return false end",
    "PlayerConfigurations[3].GetPlayerName=function()return 'New' end",
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "busy=true",
])
def test_permissions_cannot_survive_a_changed_ui_without_revalidation(change):
    conn = ChangedDuringRead(change)
    status = asyncio.run(GameState(conn).get_city_states())
    city, = [c for c in status.city_states if c.player_id == 3]
    assert city.can_send_envoy is not True
    assert conn.lua.eval("#submissions==0")


def test_engine_rows_cannot_override_negative_ui_permission():
    class ChangedFlag(EnvoyConn):
        async def execute_read(self, code):
            rows = await super().execute_read(code)
            return [r.replace("|None|0|", "|None|1|") for r in rows]
    conn = ChangedFlag()
    conn.lua.execute("allowed=false")
    status = asyncio.run(GameState(conn).get_city_states())
    assert all(c.can_send_envoy is not True for c in status.city_states)


def test_gamecore_world_changes_inside_count_read_are_not_a_valid_snapshot():
    conn = EnvoyConn()
    conn.lua.execute("""
    Players[0]:GetInfluence().GetTokensToGive=function()
        if in_core then core_seed=99 end
        return tokens
    end
    """)
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).get_city_states())


def test_core_and_ui_must_agree_on_the_identity_of_a_known_suzerain():
    conn = EnvoyConn()
    conn.lua.execute("""
    PlayerConfigurations[0].GetCivilizationShortDescription=function()
        if in_core then return 'Different' end
        return 'Sumeria'
    end
    local inf=Players[3]:GetInfluence()
    inf.GetSuzerain=function()return 0 end
    Players[3].GetInfluence=function()return inf end
    """)
    status = asyncio.run(GameState(conn).get_city_states())
    assert status.city_states[0].can_send_envoy is None
    assert status.city_states[1].can_send_envoy is True


def test_last_contact_callback_cannot_leave_actions_live_after_victory():
    conn = ChangedDuringRead("""
    Players[0].GetDiplomacy=function()
        return {HasMet=function() Game.GetWinningTeam=function()return 1 end;return true end}
    end
    """)
    status = asyncio.run(GameState(conn).get_city_states())
    assert status.game_over and not any(c.can_send_envoy for c in status.city_states)


def test_capital_change_across_ui_reads_is_not_hidden_by_unrevealed_engine_tile():
    conn = ChangedDuringRead("capital=131073")
    conn.lua.execute("""
    capital=65536
    PlayersVisibility={[0]={IsRevealed=function()return not in_core end}}
    Players[3].GetCities=function()return {GetCapitalCity=function()
        return {GetID=function()return capital end, GetOwner=function()return 3 end,
                GetX=function()return 0 end, GetY=function()return 0 end}
    end} end
    """)
    status = asyncio.run(GameState(conn).get_city_states())
    assert status.city_states[0].can_send_envoy is None
    assert status.city_states[1].can_send_envoy is True
