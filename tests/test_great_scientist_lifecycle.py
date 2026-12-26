"""Scientist activation lifecycle through public GameState and real offline Lua."""
import asyncio
import pytest
from civ_api import GameState
from test_unit_effect_confirmation import EffectConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('change', [
    'u.individual=43', 'u.class=4', 'u.charges=0', 'u.charges=3',
    'u.x=20', 'u.kind=2', 'u.owner=1', 'u.id=262144',
    'u.allowed=false', 'turn=turn+1', 'seed=seed+1', 'busy=true',
])
def test_changed_scientist_after_observer_registration_is_not_submitted(change):
    conn = EffectConn()
    conn.lua.execute('''
local add=Events.UnitGreatPersonActivated.Add
Events.UnitGreatPersonActivated.Add=function(handler)
 add(handler)
 ''' + change + '''
end
''')
    state = GameState(conn)
    result = asyncio.run(state.activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 0, result
    assert result.startswith('Error: UNIT_EFFECT_REFUSED|')
    assert state.pending_action_summary is None
    assert conn.lua.eval('Events.UnitGreatPersonActivated.Count()') == 0
    assert conn.lua.eval('Events.UnitRemovedFromMap.Count()') == 0


@pytest.mark.parametrize('change', ['u.individual=43', 'u.charges=3', 'u.x=20'])
def test_scientist_change_during_final_permission_check_is_not_submitted(change):
    conn = EffectConn()
    conn.lua.execute('''
local check=UnitManager.CanStartCommand
local calls=0
UnitManager.CanStartCommand=function(...)
 calls=calls+1
 if calls==2 then ''' + change + ''' end
 return check(...)
end
''')
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 0, result
    assert result.startswith('Error: UNIT_EFFECT_REFUSED|')


@pytest.mark.parametrize('change,restore', [
    ('u.individual=43', 'u.individual=42'),
    ('u.class=4', 'u.class=3'),
    ('u.x=20', 'u.x=19'),
    ('u.kind=2', 'u.kind=1'),
    ('u.owner=1', 'u.owner=0'),
    ('u.id=262144', 'u.id=196608'),
])
def test_observed_scientist_identity_conflict_cannot_be_erased(change, restore):
    conn = EffectConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute(restore + ';applyEffect(30)')
    result = asyncio.run(state.activate_great_person(196608))
    assert 'OUTCOME_UNKNOWN' in result, result
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('field', ['GetIndividual', 'GetClass'])
def test_temporarily_unreadable_scientist_identity_can_recover_without_resubmission(field):
    conn = EffectConn()
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('''
local original=u.GetGreatPerson
u.GetGreatPerson=function(self)
 local gp=original(self)
 gp.''' + field + '''=function() error('temporarily unreadable') end
 return gp
end
savedGetGreatPerson=original
''')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('u.GetGreatPerson=savedGetGreatPerson;applyEffect(30)')
    assert asyncio.run(state.activate_great_person(196608)).startswith('GP_ACTIVATED|')
    assert conn.lua.eval('#submissions') == 1
