"""Horseman road raids through the public unit action and native Lua 5.1 fake."""
import asyncio

import pytest

from civ_api import GameState, parse_command, patch_runtime, server
from test_pillage import PillageConn
from test_server import make_ctx


UID = 196608


@pytest.fixture
def raid(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    conn = PillageConn()
    conn.lua.execute("""
u=units[196608];u.moves=4
Players[0].IsTurnActive=function()return true end
GameConfiguration.IsPaused=function()return false end
local handlers={}
Events={UnitOperationStarted={
 Add=function(f)handlers[f]=true end, Remove=function(f)handlers[f]=nil end,
 Fire=function(...)for f in pairs(handlers)do f(...)end end}}

GameInfo.Units={[1]={UnitType='UNIT_HORSEMAN',PromotionClass='PROMOTION_CLASS_LIGHT_CAVALRY'}}
GameInfo.UnitOperations.UNITOPERATION_PILLAGE_ROUTE={OperationType='UNITOPERATION_PILLAGE_ROUTE',Hash=-19}
improvement=-1;route=0;broken=false;cost=3
plot.GetRouteType=function() return route end
plot.IsRoutePillaged=function() return broken end
UnitManager.CanStartOperation=function(actor,op,exclude,visible,details)
 assert(actor==u and op==-19 and exclude==nil and visible==false and details==true)
 local allowed=pillage_allowed and actor.moves>=cost
 if duringCheck then duringCheck() end
 return allowed
end
UnitManager.RequestOperation=function(actor,op)
 table.insert(submissions,{id=actor:GetID(),op=op})
 assert(actor==u and op==-19)
 if not skipEvent then Events.UnitOperationStarted.Fire(0,actor:GetID(),badEvent and 13 or op) end
 if not deferred then actor.moves=actor.moves-cost;broken=true end
 if fail_request then error('lost reply') end
 if refused then return false end
end
""")
    return conn, GameState(conn)


def test_road_only_is_a_distinct_horseman_action(raid):
    conn, game = raid
    ctx = make_ctx(game=game)
    assert 'PILLAGE_REFUSED' in asyncio.run(game.pillage_unit(UID))
    result = asyncio.run(server.unit_action(ctx, UID, "pillage_route"))
    assert result.startswith('ROUTE_PILLAGED|unit:196608|at:19,17|route:0'), result
    assert result.outcome['status'] == 'confirmed'
    assert 'moves_remaining:1' in result
    assert conn.lua.eval('#submissions==1 and submissions[1].op==-19 and broken')
    assert game.pending_action_summary is None
    intent = parse_command('unit pillage-route 196608')
    assert intent.tool == 'unit_action' and intent.arguments == {'unit_id': UID, 'action': 'pillage_route'}


@pytest.mark.parametrize("status,expected_cost", [("true", 4), ("false", 1), ("nil", None)])
def test_map_distinguishes_road_damage_from_improvement_damage(status, expected_cost):
    from civ_api import narrate
    from test_map_json_wire import MapAreaConn

    conn = MapAreaConn()
    conn.lua.execute(f"""
visiblePlot.route=0;visiblePlot.pillaged=false
visiblePlot.IsRoutePillaged=function() return {status} end
fogPlot.IsRoutePillaged=function() error('hidden road') end
""")
    tiles = asyncio.run(GameState(conn).get_map_area(4, 5, radius=1))
    road = next(t for t in tiles if t.y == 5)
    fog = next(t for t in tiles if t.y == 4)
    assert road.movement_cost == expected_cost
    assert road.is_route_pillaged is {'true': True, 'false': False, 'nil': None}[status]
    assert road.is_pillaged is False and fog.is_route_pillaged is None
    report = narrate.narrate_map(tiles)
    assert ('Road PILLAGED' in report) == (status == 'true')
    assert ('Road damage unknown' in report) == (status == 'nil')


@pytest.mark.parametrize("change", [
    "Events.UnitOperationStarted=nil", "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "route=-1", "route=nil", "broken=true", "broken=nil", "at_war=false", "at_war=nil",
    "plot_owner=0", "busy=true", "pillage_allowed=nil", "u.moves=2",
    "GameInfo.UnitOperations.UNITOPERATION_PILLAGE_ROUTE=nil",
    "duringCheck=function() route=1 end", "duringCheck=function() broken=true end",
    "duringCheck=function() u.id=262144 end", "duringCheck=function() at_war=false end",
    "duringCheck=function() turn=42 end",
])
def test_road_pillage_rejects_ineligible_or_changed_target_before_submission(raid, change):
    conn, game = raid
    conn.lua.execute(change)
    result = asyncio.run(game.pillage_route(UID))
    assert result.outcome['status'] == 'not_submitted' and 'PILLAGE_ROUTE_REFUSED' in result
    assert conn.lua.eval('#submissions') == 0 and game.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "route=1", "plot_owner=2", "turn=42", "units[196608]=nil", "u.GetType=function() return 9 end",
    "u.id=262144", "u.x=20", "broken=nil", "broken=false;improvement_pillaged=true;u.moves=0",
])
def test_unconfirmed_damage_never_replays_or_uses_another_layer_or_actor(raid, change):
    conn, game = raid
    conn.lua.execute("improvement=4;deferred=true")
    assert asyncio.run(game.pillage_route(0)).outcome["status"] == "unknown"
    conn.lua.execute("broken=true;" + change)
    assert asyncio.run(game.pillage_route(0)).outcome["status"] == "unknown"
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.end_turn())
    assert game.pending_action_summary and conn.lua.eval('#submissions') == 1


def test_road_pillage_obeys_native_cost_after_turn_refresh_and_does_not_damage_mine(raid):
    conn, game = raid
    conn.lua.execute("improvement=4;u.moves=0")
    assert asyncio.run(game.pillage_route(UID)).outcome['status'] == 'not_submitted'
    conn.lua.execute("turn=turn+1;u.moves=2;cost=1")
    result = asyncio.run(game.pillage_route(UID))
    assert 'moves_remaining:1' in result and result.outcome['status'] == 'confirmed'
    assert conn.lua.eval("broken and not improvement_pillaged and units[196608]==u")
    assert asyncio.run(game.pillage_route(UID)).outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 1


def test_road_pillage_delayed_damage_confirms_only_when_observed(raid):
    conn, game = raid
    conn.lua.execute("deferred=true")
    result = asyncio.run(game.pillage_route(UID))
    assert result.outcome['status'] == 'unknown' and result.outcome['data']['acknowledged']
    conn.lua.execute("broken=true;u.GetMovesRemaining=nil")
    result = asyncio.run(game.pillage_route(UID))
    assert result.outcome['status'] == 'confirmed' and 'moves_remaining:unknown' in result
    assert game.pending_action_summary is None and conn.lua.eval('#submissions') == 1


def test_lost_road_reply_recovers_on_same_request_without_resending(raid):
    conn, game = raid
    conn.lua.execute("fail_request=true")
    assert asyncio.run(game.pillage_route(UID)).outcome['status'] == 'unknown'
    assert asyncio.run(game.pillage_route(UID)).outcome['status'] == 'confirmed'
    assert game.pending_action_summary is None and conn.lua.eval('#submissions') == 1


def test_negative_native_reply_cannot_confirm_even_with_damage(raid):
    conn, game = raid
    conn.lua.execute("refused=true")
    for _ in range(2):
        assert asyncio.run(game.pillage_route(UID)).outcome['status'] == 'unknown'
    assert conn.lua.eval('#submissions==1 and broken') and game.pending_action_summary


@pytest.mark.parametrize("patch", ["badEvent=true", "skipEvent=true"])
def test_damage_from_an_unattributed_road_operation_is_unknown(raid, patch):
    conn, game = raid
    conn.lua.execute(patch)
    for _ in range(2):
        assert asyncio.run(game.pillage_route(UID)).outcome['status'] == 'unknown'
    assert conn.lua.eval('broken and #submissions==1')
