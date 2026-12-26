"""Aircraft rebasing through the public action and real Lua; isolated native APIs."""

import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_action_lua_execution import MovementConn
from test_server import app_of, make_ctx


pytestmark = pytest.mark.usefixtures('fast_action_confirmation')


class RebaseConn(MovementConn):
    def __init__(self):
        super().__init__()
        self.lose_observation = False
        self.lose_reply = False
        self.lua.execute('''
moves, allowed, deferred, fail_request = 10, true, false, false
unit.GetOwner=function() return 0 end
unit.GetMovesRemaining=function() return moves end
GameInfo.Units[1].Domain='DOMAIN_AIR'
UnitOperationTypes.REBASE=9
UnitOperationResults={PLOTS='plots'}
targets={18018}
UnitManager.GetOperationTargets=function(u,operation)
 assert(u==unit and operation==9)
 return {plots=targets}
end
UnitManager.CanStartOperation=function(u,operation,exclusions,params)
 assert(u==unit and operation==9 and exclusions==nil)
 assert(params[2]==18 and params[3]==18 and params[4]==nil)
 checked=params
 return allowed
end
function applyRebase() x,y,moves=18,18,0 end
UnitManager.RequestOperation=function(u,operation,params)
 assert(u==unit and operation==9 and params==checked)
 submissions=submissions+1
 if not deferred then applyRebase() end
 if fail_request then error('native threw after entry') end
end
''')

    async def execute_write(self, code):
        before = self.lua.eval('submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('submissions') > before:
            self.lose_reply = False
            raise OSError('rebase reply lost')
        return rows


def action(state, x=18, y=18):
    ctx = make_ctx()
    app_of(ctx).game = state
    return asyncio.run(server.unit_action(ctx, 851974, 'rebase', x, y))


@pytest.mark.parametrize("setup,reason", [
    ("allowed=nil", "REBASE_ELIGIBILITY_UNKNOWN"),
    ("allowed=1", "REBASE_ELIGIBILITY_UNKNOWN"),
    ("allowed=false", "CANNOT_REBASE"),
    ("targets={[2]=18018}", "TARGETS_UNKNOWN"),
    ("targets={fake=18018}", "TARGETS_UNKNOWN"),
])
def test_rebase_requires_a_complete_target_list_and_explicit_permission(setup, reason):
    conn = RebaseConn()
    conn.lua.execute(setup)
    state = GameState(conn)
    assert reason in action(state)
    assert conn.lua.eval("submissions") == 0 and state.pending_action_summary is None


@pytest.mark.parametrize("ignore,allowed,confirmed", [(1, True, True), (0, True, False), (1, False, False)])
def test_aircraft_ignoring_moves_still_require_native_rebase_permission(ignore, allowed, confirmed):
    conn = RebaseConn()
    conn.lua.globals().allowed = allowed
    conn.lua.execute(f"GameInfo.Units[1].IgnoreMoves={ignore};moves=0")
    result = action(GameState(conn))
    assert result.startswith("REBASED|") == confirmed, result
    assert conn.lua.eval("submissions") == int(confirmed)


def test_rebase_identity_conflict_cannot_be_erased_by_a_later_read():
    conn = RebaseConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in action(state)
    conn.lua.execute("applyRebase();old=unit.GetID;unit.GetID=function() return 917510 end")
    assert "OUTCOME_UNKNOWN" in action(state)
    conn.lua.execute("unit.GetID=old")
    assert "OUTCOME_UNKNOWN" in action(state)
    assert conn.lua.eval("submissions") == 1


def test_lost_reply_confirms_original_without_replaying():
    conn = RebaseConn()
    state = GameState(conn)
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in action(state)
    assert action(state).startswith('REBASED|')
    assert conn.lua.eval('submissions') == 1


def test_aircraft_lookup_uses_slot_but_transfer_is_bound_to_full_id():
    conn = RebaseConn()
    conn.lua.execute('UnitManager.GetUnit=function(owner,slot) if owner==0 and slot==6 then return unit end end')
    assert action(GameState(conn)).startswith('REBASED|unit:851974|')
    assert conn.lua.eval('submissions') == 1


@pytest.mark.parametrize('change', [
    'unit.GetID=function() return 917510 end',
    'unit.GetType=function() return 2 end', 'x=22', 'moves=0',
])
def test_rebase_does_not_dispatch_to_a_changed_aircraft_after_target_check(change):
    conn = RebaseConn()
    conn.lua.execute('''
local check=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(...)
 local ok=check(...)
 ''' + change + '''
 return ok
end''')
    result = action(GameState(conn))
    assert conn.lua.eval('submissions') == 0
    assert 'REBASE_REFUSED' in result


@pytest.mark.parametrize('change', [
    'unit.GetID=function() return 917510 end',
    'turn=55', 'seed=1', 'moves=10', 'x=17',
])
def test_rebase_does_not_confirm_wrong_scope_unit_position_or_moves(change):
    conn = RebaseConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in action(state)
    conn.lua.execute('applyRebase();' + change)
    assert 'OUTCOME_UNKNOWN' in action(state)
    assert conn.lua.eval('submissions') == 1
