"""Missionary lifecycle through GameState and executed offline InGame/GameCore Lua."""
import asyncio
import pytest
from civ_api import GameState
from test_unit_effect_confirmation import EffectConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('change', [
    'u.spreads=0', 'u.spreads=1', 'u.spreads=nil',
    'u.allowed=false', 'u.allowed=nil', 'u.moves=0', 'busy=true',
])
def test_missionary_rechecks_spread_eligibility_and_charges_after_observers_arm(change):
    conn = EffectConn('spread')
    # Native state can advance between the eligibility snapshot and submission.
    # Observer installation is the deterministic pause at that boundary.
    conn.lua.execute('''
local add=Events.UnitOperationStarted.Add
Events.UnitOperationStarted.Add=function(handler)
 add(handler)
 ''' + change + '''
end
''')
    state = GameState(conn)
    result = asyncio.run(state.spread_religion(196608))
    assert result.startswith('Error: UNIT_EFFECT_REFUSED|'), result
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None
    assert conn.lua.eval('Events.UnitOperationStarted.Count()') == 0
    assert conn.lua.eval('Events.UnitRemovedFromMap.Count()') == 0


@pytest.mark.parametrize('change', ['u.spreads=1', 'u.moves=0', 'busy=true', 'city.pressure=200'])
def test_missionary_rechecks_baseline_after_native_eligibility_read(change):
    conn = EffectConn('spread')
    conn.lua.execute('''
local allowed=UnitManager.CanStartOperation
checks=0
UnitManager.CanStartOperation=function(...)
 checks=checks+1
 if checks==2 then ''' + change + ''' end
 return allowed(...)
end
''')
    state = GameState(conn)
    assert asyncio.run(state.spread_religion(196608)).startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None
