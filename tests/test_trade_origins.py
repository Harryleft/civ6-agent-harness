"""Read-only trader transfers and the existing route/transfer witness in Lua 5.1."""
import asyncio
import json

import pytest

from civ_api import GameState, parse_command, server
from test_server import make_ctx
from test_trader_confirmation import TraderConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def test_trade_origins_previews_only_permitted_owned_cities_then_rechecks_before_transfer():
    conn = TraderConn()
    conn.lua.execute("""
capacity=0
units[196608].moves=0
local other=newCity(65540,0,42,13)
cities[3]=other
local lookup=CityManager.GetCityAt
CityManager.GetCityAt=function(x,y)
 if x==42 and y==13 then return other end
 return lookup(x,y)
end
other.GetName=function() return 'Town|"北"' end
UnitManager.CanStartOperation=function(u,op,vis,p)
 assert(op==20 and u==units[196608] and vis==nil and p.x~=10)
 return allowed and p.x==42 and p.y==13
end
""")
    state = GameState(conn)
    intent = parse_command("trade origins 196608")
    assert intent.tool == "get_trade_origins" and intent.arguments == {"unit_id": 196608}
    report = asyncio.run(server.get_trade_origins(make_ctx(game=state), **intent.arguments))
    data = json.loads(report)
    assert data["status"] == "observed" and data["unit_id"] == 196608
    assert data["origins"] == [{"city_id": 65540, "name": 'Town|"北"', "x": 42, "y": 13}]
    assert conn.lua.eval("#submissions") == conn.lua.eval("#modeChanges") == 0
    conn.lua.execute("allowed=false")
    refusal = asyncio.run(state.teleport_to_city(196608, 42, 13))
    assert refusal.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("method,target", [("make_trade_route", 30), ("teleport_to_city", 20)])
def test_in_transit_route_precedes_missing_origin_city_and_releases_after_interruption(method, target):
    conn = TraderConn()
    state = GameState(conn)
    assert asyncio.run(state.make_trade_route(196608, 30, 30)).startswith("TRADE_ROUTE_STARTED|")
    result = asyncio.run(getattr(state, method)(196608, target, target))
    assert result.outcome["data"]["reason"] == "TRADER_ALREADY_HAS_ROUTE"
    assert conn.lua.eval("#submissions") == 1
    occupied = asyncio.run(state.get_trade_origins(196608))
    assert occupied["reason"] == "TRADER_ALREADY_HAS_ROUTE" and occupied["origins"] is None
    conn.lua.execute("origin.routes={};units[196608].x=10;turn=turn+1")
    assert asyncio.run(state.get_trade_origins(196608))["origins"][0]["city_id"] == 65538
    result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert result.startswith("TELEPORTED|") and "route_eligibility:unchecked" in result
    assert conn.lua.eval("activeCount()") == 0 and conn.lua.eval("#submissions") == 2


def test_transfer_no_legal_city_is_distinct_from_unknown_or_missing_trader():
    conn = TraderConn()
    state = GameState(conn)
    conn.lua.execute("allowed=false")
    assert asyncio.run(state.get_trade_origins(196608))["origins"] == []
    conn.lua.execute("UnitManager.CanStartOperation=function() return nil end")
    assert asyncio.run(state.get_trade_origins(196608))["status"] == "unknown"
    conn.lua.execute("units[196608].id=262144")
    assert asyncio.run(state.get_trade_origins(196608))["reason"] == "TRADER_ID_CHANGED"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "domestic.owner=1", "domestic.id=131074", "turn=turn+1", "allowed=false",
    "applyTrader(21,{ox=10,oy=10,dx=30,dy=30})",
])
def test_transfer_options_expire_with_eligibility_or_identity(change):
    conn = TraderConn()
    conn.lua.execute("domestic.GetName=function() " + change + ";return 'City' end")
    result = asyncio.run(GameState(conn).get_trade_origins(196608))
    assert result["status"] == "unknown"
    assert not result.get("origins")
    assert conn.lua.eval("#submissions") == 0


def test_transfer_needs_new_city_and_same_owner():
    conn = TraderConn()
    state = GameState(conn)
    for target, reason in [(10, "ALREADY_AT_DESTINATION"), (30, "DESTINATION_NOT_OWNED")]:
        result = asyncio.run(state.teleport_to_city(196608, target, target))
        assert result.outcome["data"]["reason"] == reason
    assert conn.lua.eval("#submissions") == 0
