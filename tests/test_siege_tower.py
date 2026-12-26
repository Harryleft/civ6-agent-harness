"""Siege tower pathing and visible city checks through GameState and Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState
from test_move_target_lua import TargetMovementConn


pytestmark = pytest.mark.usefixtures('fast_action_confirmation')


def test_tower_cannot_enter_enemy_city_and_is_not_directed_to_attack():
    conn = TargetMovementConn()
    conn.lua.execute("""
war=true;can_target=true
GameInfo.Units[1]={UnitType='UNIT_SIEGE_TOWER',Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_SUPPORT'}
CityManager={GetCityAt=function() return {GetOwner=function() return 2 end} end}
""")
    state = GameState(conn)
    result = asyncio.run(state.move_unit(6, 20, 17))
    assert 'ENEMY_CITY_MOVE' in result and 'use unit attack' not in result
    assert 'adjacent' in result
    assert conn.lua.eval('submissions') == 0 and state.pending_action_summary is None

    async def preview(source):
        conn.rows.clear()
        conn.lua.execute(source)
        return [line for line in conn.rows if line != '---END---']

    conn.execute_write = preview
    with pytest.raises(ValueError, match='ENEMY_CITY_MOVE'):
        asyncio.run(state.get_pathing_estimate(6, 20, 17))
    conn.lua.execute('CityManager.GetCityAt=function() error("unavailable") end')
    with pytest.raises(ValueError, match='MOVE_TARGET_UNKNOWN'):
        asyncio.run(state.get_pathing_estimate(6, 20, 17))
    assert conn.lua.eval('submissions') == 0


@pytest.mark.parametrize('visible', [True, False])
def test_guard_keeps_friendly_city_entry_and_does_not_inspect_hidden_cities(visible):
    conn = TargetMovementConn()
    conn.lua.globals().visible = visible
    conn.lua.execute("""
can_target=true;cityReads=0
GameInfo.Units[1]={UnitType='UNIT_SIEGE_TOWER',Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_SUPPORT'}
PlayersVisibility[0].IsVisible=function() return visible end
CityManager={GetCityAt=function()
 cityReads=cityReads+1
 return {GetOwner=function() return 0 end}
end}
""")
    assert 'now_at:20,17' in asyncio.run(GameState(conn).move_unit(6, 20, 17))
    assert conn.lua.eval('cityReads') == int(visible)
    assert conn.lua.eval('submissions') == 1
