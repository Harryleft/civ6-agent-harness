"""Follow the same naval melee unit through attack, entry and owned-city queries."""
import asyncio

import pytest

from civ_api import narrate_cities
from test_attack_mode_lua import state_for
from test_terminal_capture_queries import queryable_capture


def galley_capture():
    conn = queryable_capture()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_GALLEY';unitInfo.FormationClass='FORMATION_CLASS_NAVAL'
unit.GetName=function() return 'Galley' end
unit.IsReadyToMove=function() return moves>0 end
enemyInfo.FormationClass='FORMATION_CLASS_LAND_COMBAT'
local land={GetOwner=function() return 0 end,GetType=function() return 2 end}
Map.GetUnitsAt=function(px,py)
 if px~=x or py~=y then return nil end
 local stack=landFirst and {land,unit} or withLand and {unit,land} or {unit}
 return {Units=function() local i=0;return function() i=i+1;return stack[i] end end}
end
""")
    return conn


@pytest.mark.usefixtures('fast_action_confirmation')
def test_coastal_capture_waits_for_galley_entry_then_reports_the_ship_in_city():
    conn = galley_capture()
    game = state_for(conn)
    ship, = asyncio.run(game.get_units())
    assert ship.unit_type == 'UNIT_GALLEY' and ship.ready_to_move
    assert ship.targets == ['DISTRICT_CITY_CENTER@19,16(wall:0,garrison:0,owner:2,id:65536)']
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.attack_unit(ship.unit_id, 19, 16))
    assert game.pending_action_summary is not None
    conn.lua.execute('x,y=19,16')
    result = asyncio.run(game.attack_unit(ship.unit_id, 19, 16))
    assert 'UNIT_CITY_ATTACK_CONFIRMED' in result and 'owner:2->0' in result
    assert game.pending_action_summary is None and len(conn.operations) == 1
    assert conn.operations[0] == (1, {'x': 19, 'y': 16, 'modifiers': 7})
    cities, _ = asyncio.run(game.get_cities())
    assert cities[0].garrison_unit == ship.unit_type, narrate_cities(cities)
    assert 'Gar:GALLEY' in narrate_cities(cities)
    conn.lua.execute('x=20')
    cities, _ = asyncio.run(game.get_cities())
    assert cities[0].garrison_unit == ''


@pytest.mark.parametrize('setup, expected', [
    ('withLand=true', 'UNIT_SWEDEN_CAROLEAN'),
    ('landFirst=true', 'UNIT_SWEDEN_CAROLEAN'),
    ('unit.GetOwner=function() return 2 end', ''),
    ("unitInfo.FormationClass='FORMATION_CLASS_CIVILIAN'", ''),
])
def test_naval_garrison_keeps_land_priority_and_excludes_foreign_or_civilian_units(setup, expected):
    conn = galley_capture()
    conn.lua.execute('cityOwner=0;x=19;' + setup)
    cities, _ = asyncio.run(state_for(conn).get_cities())
    assert cities[0].garrison_unit == expected
    assert conn.operations == []
