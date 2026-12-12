"""Original route confirmation keeps another native trader's current chooser."""
from civ_api import patch_runtime
import asyncio

import pytest
from civ_api import GameState
from test_trader_confirmation import TraderConn


class ChooserOwnerConn(TraderConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
turn=131;seed=-1896272000;capacity=4
original=units[196608];units[196608]=nil;original.id=1966090;units[original.id]=original
original.kind=2;original.x=37;original.y=28
GameInfo.Units[2]={MakeTradeRoute=true}
ActivityTypes.ACTIVITY_AWAKE=1797587246
origin.id=196610;origin.x=37;origin.y=28
domestic.id=65536;domestic.x=40;domestic.y=25
origin.routes={{TraderUnitPlayer=0,TraderUnitID=1111,OriginCityPlayer=0,OriginCityID=196610,DestinationCityPlayer=0,DestinationCityID=65536},
 {TraderUnitPlayer=0,TraderUnitID=2222,OriginCityPlayer=0,OriginCityID=196610,DestinationCityPlayer=0,DestinationCityID=65536}}
other=addUnit(2883596,true,ActivityTypes.ACTIVITY_AWAKE)
other.owner=0;other.kind=2;other.x=40;other.y=25;other.moves=2
for _,name in ipairs({'GetOwner','GetType','GetX','GetY'}) do other[name]=original[name] end
UnitManager.GetUnit=function(owner,id)
 for _,unit in pairs(units) do if unit.owner==owner and unit.id%65536==id then return unit end end
end
Players[0].GetUnits=function() return {FindID=function(_,id) return units[id] end} end
UI.GetHeadSelectedUnit=function() return selected end
UnitManager.CanStartOperation=function(actor,operation,unused,params)
 assert(actor==original and operation==21 and unused==nil)
 assert(params.ox==37 and params.oy==28 and params.dx==40 and params.dy==25)
 return allowed
end
local nativeApply=applyTrader
function applyTrader(op,params)
 nativeApply(op,params)
 selected=other;mode=InterfaceModeTypes.MAKE_TRADE_ROUTE
end
''')


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize('change',[
    'selected=nil', 'selected=original', 'other.owner=1', 'other.kind=99',
    'GameInfo.Units[2].MakeTradeRoute=false', 'other.moves=0', 'other.moves=nil',
    'other.moves=math.huge', 'other.moves=0/0', 'other.activity=ActivityTypes.ACTIVITY_SLEEP',
    'other.activity=nil', 'ActivityTypes.ACTIVITY_AWAKE=nil', 'other.x=39', 'domestic.owner=1',
    'other.GetType=function() return nil end',
    'Players[0].GetUnits=function() return {FindID=function() return original end} end',
    'UnitManager.GetUnit=function() return original end',
    'origin.routes[1].TraderUnitID=other.id',
    'UI.GetHeadSelectedUnit=nil', 'UI.GetHeadSelectedUnit=function() return nil end',
    "UI.GetHeadSelectedUnit=function() error('unavailable head selection') end",
])
def test_incomplete_or_ineligible_other_selection_cannot_waive_original_chooser(change):
    conn=ChooserOwnerConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.make_trade_route(1966090,40,25))
    conn.lua.execute('applyTrader(submissions[1].op,submissions[1].params);'+change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.make_trade_route(1966090,40,25))
    assert state.pending_action_kind=='trade_route'
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('#modeChanges')==0


def test_unknown_original_chooser_owner_keeps_save_turn_and_other_mutation_gates():
    conn=ChooserOwnerConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.make_trade_route(1966090,40,25))
    conn.lua.execute('applyTrader(submissions[1].op,submissions[1].params);selected=nil')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.make_trade_route(1966090,40,25))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.make_trade_route(2883596,37,28))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.skip_unit(2883596))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.save_game('pending_route'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    conn.lua.execute('selected=other')
    assert asyncio.run(state.make_trade_route(1966090,40,25)).startswith('TRADE_ROUTE_STARTED|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('change',[
    'other.GetType=function() return nil end',
    "other.GetType=function() error('unreadable type') end",
    'other.owner=1', 'other.kind=99', 'selected=nil',
    'other.moves=0', 'other.activity=ActivityTypes.ACTIVITY_SLEEP',
    'origin.routes[1].TraderUnitID=other.id',
    'Players[0].GetUnits=function() return {FindID=function() return original end} end',
])
def test_first_entry_cleanup_keeps_unknown_or_inconsistent_other_chooser_pending(change):
    conn=ChooserOwnerConn();state=GameState(conn)
    conn.lua.execute('''
local apply=applyTrader
function applyTrader(op,params)
 apply(op,params)
 '''+change+'''
end
''')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.make_trade_route(1966090,40,25))
    assert conn.lua.eval('mode')==conn.lua.eval('InterfaceModeTypes.MAKE_TRADE_ROUTE')
    assert conn.lua.eval('#modeChanges')==0
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_kind=='trade_route'


def test_transfer_preserves_another_traders_transfer_chooser():
    conn = ChooserOwnerConn()
    conn.lua.execute("""
UnitManager.CanStartOperation=function(u,op) return u==original and op==20 end
function applyTrader(op,params)
 original.x,original.y=params.x,params.y
 selected=other;mode=InterfaceModeTypes.TELEPORT_TO_CITY
end
""")
    result = asyncio.run(GameState(conn).teleport_to_city(1966090, 40, 25))
    assert result.startswith("TELEPORTED|")
    assert conn.lua.eval("mode == InterfaceModeTypes.TELEPORT_TO_CITY")
    assert conn.lua.eval("#modeChanges") == 0


def test_unavailable_original_roster_lookup_cannot_authorize_chooser_close():
    conn = TraderConn()
    conn.lua.execute("""
local apply=applyTrader
function applyTrader(op,params)
 apply(op,params)
 Players[0].GetUnits=function() return {FindID=function() return nil end} end
 mode=InterfaceModeTypes.MAKE_TRADE_ROUTE
end
""")
    result = asyncio.run(GameState(conn).make_trade_route(196608, 30, 30))
    assert "OUTCOME_UNKNOWN" in result
    assert conn.lua.eval("#modeChanges") == 0
    assert conn.lua.eval("#submissions") == 1
