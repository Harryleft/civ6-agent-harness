"""Admiral lifecycle through GameState and generated Lua, with native engine fakes."""
import asyncio
import pytest
from civ_api import GameState
from test_trader_confirmation import TraderConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class AdmiralConn(TraderConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
admiral=units[196608];admiral.kind=6;admiral.individual=42;admiral.class=4
GameInfo.Units[6]={UnitType='UNIT_GREAT_ADMIRAL',Domain='DOMAIN_SEA',MakeTradeRoute=false}
admiral.GetGreatPerson=function(self)return {
 GetIndividual=function()return self.individual end,GetClass=function()return self.class end}end
''')


def test_admiral_native_city_transfer_is_not_limited_to_trade_units():
    conn = AdmiralConn()
    conn.lua.execute('mode=InterfaceModeTypes.TELEPORT_TO_CITY')
    result = asyncio.run(GameState(conn).teleport_to_city(196608, 20, 20))
    assert result.startswith('TELEPORTED|'), result
    assert 'Trader relocated' not in result
    assert conn.lua.eval('#submissions') == 1
    assert conn.lua.eval('submissions[1].op') == 20
    assert conn.lua.eval('submissions[1].params.x') == 20
    assert conn.lua.eval('submissions[1].params.y') == 20
    assert conn.lua.eval('admiral.x==20 and admiral.y==20')
    assert conn.lua.eval('mode') == 1


@pytest.mark.parametrize('change', [
    'allowed=false', 'domestic.owner=1', 'admiral.owner=1',
    'admiral.individual=nil', 'admiral.class=nil',
    "GameInfo.Units[6].UnitType='UNIT_WARRIOR'",
])
def test_ineligible_or_unknown_admiral_transfer_never_submits(change):
    conn = AdmiralConn()
    conn.lua.execute(change)
    result = asyncio.run(GameState(conn).teleport_to_city(196608, 20, 20))
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0


def test_admiral_cannot_start_a_trade_route():
    conn = AdmiralConn()
    result = asyncio.run(GameState(conn).make_trade_route(196608, 30, 30))
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0


def test_pending_transfer_rechecks_without_resubmitting():
    conn = AdmiralConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    conn.lua.execute('applyTrader(submissions[1].op,submissions[1].params)')
    assert asyncio.run(state.teleport_to_city(196608, 20, 20)).startswith('TELEPORTED|')
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'admiral.individual=43', 'admiral.class=5', 'admiral.id=262144',
    'admiral.owner=1', 'admiral.kind=5', 'turn=turn+1',
    'units[196608]=nil', 'domestic.id=131074',
])
def test_transfer_cannot_confirm_changed_identity_scope_or_destination(change):
    conn = AdmiralConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.teleport_to_city(196608, 20, 20))
    conn.lua.execute('applyTrader(submissions[1].op,submissions[1].params);' + change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert conn.lua.eval('#submissions') == 1


def test_lost_transfer_response_is_confirmed_by_position_without_retry():
    conn = AdmiralConn()
    conn.lose_reply = True
    state = GameState(conn)
    result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    if 'OUTCOME_UNKNOWN' in result:
        result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert result.startswith('TELEPORTED|'), result
    assert conn.lua.eval('#submissions') == 1


def test_new_turn_admiral_can_transfer_with_a_fresh_scope():
    conn = AdmiralConn()
    conn.lua.execute('turn=turn+1')
    assert asyncio.run(GameState(conn).teleport_to_city(196608, 20, 20)).startswith('TELEPORTED|')
    assert conn.lua.eval('#submissions') == 1


def test_transfer_keeps_another_admirals_active_chooser():
    conn = AdmiralConn()
    conn.lua.execute('''
other=addUnit(196609,true,ActivityTypes.ACTIVITY_AWAKE)
other.owner=0;other.kind=6;other.x=10;other.y=10;other.individual=43;other.class=4
for _,name in ipairs({'GetOwner','GetType','GetX','GetY','GetGreatPerson'})do other[name]=admiral[name] end
UI.GetHeadSelectedUnit=function()return selected end
local apply=applyTrader
function applyTrader(op,p)
 apply(op,p);selected=other;mode=InterfaceModeTypes.TELEPORT_TO_CITY
end
''')
    result = asyncio.run(GameState(conn).teleport_to_city(196608, 20, 20))
    assert result.startswith('TELEPORTED|'), result
    assert conn.lua.eval('mode') == 3
    assert conn.lua.eval('#modeChanges') == 0


@pytest.mark.parametrize('change', [
    'admiral.individual=43', 'admiral.class=5', 'busy=true', 'turn=turn+1',
])
def test_native_transfer_preflight_cannot_change_reviewed_identity_or_scope(change):
    conn = AdmiralConn()
    conn.lua.execute('UnitManager.CanStartOperation=function() ' + change + ';return true end')
    result = asyncio.run(GameState(conn).teleport_to_city(196608, 20, 20))
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0
