"""Trader lifecycle at the real GameState/generated Lua boundary, offline only."""
import asyncio

import pytest

from civ_api import GameState, narrate_trade_destinations
from test_trader_confirmation import TraderConn
from test_trade_destinations import TradeConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('change', [
    "allowed['20,20']=false",
    "paths['20,20']={}",
    "paths['20,20']=nil",
    "paths['20,20']={1,3}",
])
def test_preview_rejects_earlier_destination_revoked_while_reading_later_city(change):
    conn = TradeConn()
    conn.lua.execute("""
local check=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(u,op,vis,p)
 if p.dx==21 then """ + change + """ end
 return check(u,op,vis,p)
end
""")
    with pytest.raises(ValueError, match='TRADE_DESTINATIONS_UNKNOWN'):
        conn.query()
    assert conn.lua.eval('writes') == 0


def test_repeat_requires_last_endpoint_pair_and_current_route_permission():
    conn = TradeConn()
    conn.lua.execute("""
local previous={player=0,id=10}
unit.GetTrade=function()return {
 GetLastOriginTradeCityComponentID=function()return previous end,
 GetLastDestinationTradeCityComponentID=function()return {player=1,id=20} end}end
tradeManager.CanStartRoute=function(_,owner,origin,target,dest)
 assert(owner==0 and origin==10 and target==1 and dest==20)
 return repeatAllowed
end
repeatAllowed=false
function changeOrigin() previous.id=12 end
""")
    assert [d.x for d in conn.query()] == [21]
    conn.lua.execute("repeatAllowed=nil")
    with pytest.raises(ValueError, match="TRADE_DESTINATIONS_UNKNOWN"):
        conn.query()
    conn.lua.execute("repeatAllowed=true")
    choices = conn.query()
    assert [d.x for d in choices if d.repeat_route] == [20]
    assert "Repeat previous route" in narrate_trade_destinations(choices)
    conn.lua.execute("changeOrigin();repeatAllowed=false")
    choices = conn.query()
    assert {d.x for d in choices} == {20, 21}
    assert not any(d.repeat_route for d in choices)
    assert conn.lua.eval("writes") == 0


@pytest.mark.parametrize("permission", ["false", "nil", "true"])
def test_repeat_direct_submission_obeys_route_manager_even_with_valid_path(permission):
    conn = TraderConn()
    conn.lua.execute("""
units[196608].GetTrade=function()return {
 GetLastOriginTradeCityComponentID=function()return {player=0,id=origin.id} end,
 GetLastDestinationTradeCityComponentID=function()return {player=1,id=foreign.id} end}end
local manager=Game.GetTradeManager()
Game.GetTradeManager=function() return manager end
manager.CanStartRoute=function(_,owner,source,target,dest)
 assert(owner==0 and source==origin.id and target==1 and dest==foreign.id)
 return """ + permission + """
end
""")
    result = asyncio.run(GameState(conn).make_trade_route(196608, 30, 30))
    if permission == "true":
        assert result.startswith("TRADE_ROUTE_STARTED|")
        assert conn.lua.eval("#submissions") == 1
    else:
        assert result.outcome["status"] == "not_submitted"
        assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("method,xy,confirmed", [
    ("make_trade_route", 30, "TRADE_ROUTE_STARTED|"),
    ("teleport_to_city", 20, "TELEPORTED|"),
])
def test_effect_after_delay_is_observed_once_and_disappearance_is_inconclusive(method, xy, confirmed):
    conn = TraderConn()
    state = GameState(conn)
    issue = getattr(state, method)
    conn.lua.execute("deferred=true")
    assert asyncio.run(issue(196608, xy, xy)).outcome["status"] == "unknown"
    conn.lua.execute("applyTrader(submissions[1].op,submissions[1].params)")
    assert asyncio.run(issue(196608, xy, xy)).startswith(confirmed)
    assert conn.lua.eval("#submissions") == 1
    assert state.pending_action_summary is None

    conn = TraderConn()
    state = GameState(conn)
    issue = getattr(state, method)
    conn.lose_reply = True
    assert asyncio.run(issue(196608, xy, xy)).outcome["status"] == "unknown"
    conn.lua.execute("units[196608]=nil")
    assert asyncio.run(issue(196608, xy, xy)).outcome["status"] == "unknown"
    assert state.pending_action_summary is not None
    assert conn.lua.eval("#submissions") == 1


def test_route_release_still_needs_current_moves_and_slot():
    conn = TradeConn()
    conn.lua.execute("""
outgoing=1
routes={{TraderUnitPlayer=0,TraderUnitID=65541,OriginCityPlayer=0,OriginCityID=10,
 DestinationCityPlayer=1,DestinationCityID=20}}
""")
    for change, reason in [("", "already has a trade route"), ("routes={}", "capacity"),
                           ("outgoing=0;moves=0", "no moves")]:
        conn.lua.execute(change)
        with pytest.raises(ValueError, match="TRADE_DESTINATIONS_UNAVAILABLE.*" + reason):
            conn.query()
    conn.lua.execute("moves=2")
    assert {d.x for d in conn.query()} == {20, 21}
    assert conn.lua.eval("writes") == 0


def test_unknown_previous_trade_endpoints_cannot_skip_the_route_manager():
    conn = TraderConn()
    conn.lua.execute("""
units[196608].GetTrade=function()return {
 GetLastOriginTradeCityComponentID=function()return {player=0,id=origin.id} end,
 GetLastDestinationTradeCityComponentID=function()return {id=foreign.id} end}end
""")
    result = asyncio.run(GameState(conn).make_trade_route(196608, 30, 30))
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0
