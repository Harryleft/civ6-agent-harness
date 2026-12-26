"""Read-only optional modes and native command boundaries in Lua 5.1."""
import asyncio
import json

import pytest

from civ_api import GameState, operation, parse_command, server
from test_anansi import HeroConn
from test_hero_beowulf import ChallengeConn, challenge
from test_item_purchase_confirmation import PurchaseConn
from test_server import make_ctx
from test_soothsayer import Apocalypse

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def heroes(conn):
    return json.loads(asyncio.run(server.get_heroes(make_ctx(game=GameState(conn)), 65537)))


def options(conn, state=None):
    return json.loads(asyncio.run(server.get_mode_actions(make_ctx(game=state or GameState(conn)), 196608)))


class HeroCity(PurchaseConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
local row=GameInfo.Units.UNIT_ARCHER
row.UnitType="UNIT_HERO_MULAN";row.PurchaseYield="YIELD_FAITH"
GameInfo.Units[11]=GameInfo.Units.UNIT_WARRIOR
GameInfo.Units.UNIT_HERO_MULAN=row
GameInfo.Units[12]=row
GameInfo.HeroClasses=function()
 local i=0
 return function()
  i=i+1
  local name=({"MULAN","ARTHUR","HIMIKO","HERCULES"})[i]
  if name then return {Index=i,UnitType="UNIT_HERO_"..name,CreationProjectType="PROJECT_CREATE_HERO_"..name} end
 end
end
GameInfo.Projects={PROJECT_DISCOVER_NEXT_HERO={Hash=42},PROJECT_CREATE_HERO_ARTHUR={Hash=43}}
origin=65537
Game.GetHeroesManager=function() return {
 IsHeroDiscovered=function(_,owner,index) assert(owner==0);return index~=3 end,
 GetHeroClaimPlayer=function(_,index) assert(index~=3);return ({0,-1,2,2})[index] end,
 GetHeroOriginCityID=function(_,index) assert(index==1);return {id=origin} end} end
city.GetBuildQueue=function() return {CanProduce=function(_,hash,visible) assert(visible==true);return true end} end
CityOperationTypes={BUILD=13,PARAM_PROJECT_TYPE="project"}
CityManager.CanStartOperation=function(c,op,params,results)
 assert(c==city and op==13 and results==true)
 return params.project==43
end
""")


def test_discovered_only_hero_projects_and_faith_recall_follow_live_city_state():
    cmd = parse_command("city heroes 65537")
    assert cmd.tool == "get_heroes" and operation(cmd.tool).readonly
    conn = HeroCity()
    report = heroes(conn)
    assert report["status"] == "ready", report
    assert report["data"]["discovery_allowed"] is False
    mulan, arthur, hercules = report["data"]["heroes"]
    assert mulan["recall"] == {"cost": 100.25, "balance": 500.5, "allowed": True}
    assert arthur["project"] == "PROJECT_CREATE_HERO_ARTHUR" and arthur["project_allowed"]
    assert hercules == {"unit_type": "UNIT_HERO_HERCULES", "claimed": True, "ours": False}
    assert conn.lua.eval("#submissions") == 0
    purchase = parse_command("city buy 65537 UNIT UNIT_HERO_MULAN --yield YIELD_FAITH --execute")
    state = GameState(conn)
    result = asyncio.run(server.purchase_item(make_ctx(game=state), **purchase.arguments))
    assert result.startswith("PURCHASED|UNIT_HERO_MULAN"), result
    live = heroes(conn)["data"]["heroes"][0]
    assert live["unit_id"] == 262144 and "recall" not in live
    assert conn.lua.eval("#submissions==1 and faith==400.25")


@pytest.mark.parametrize("change", ["origin=65538", "newUnit(262144,12,10,10)"])
def test_no_recall_elsewhere_or_while_alive(change):
    conn = HeroCity()
    conn.lua.execute(change)
    assert "recall" not in heroes(conn)["data"]["heroes"][0]
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", ["busy=true", "city.id=131073", "Game.GetHeroesManager=nil",
                                     "CityManager.CanStartOperation=function() turn=43;return true end"])
def test_unknown_mode_or_changed_scope_never_returns_offers(change):
    conn = HeroCity()
    conn.lua.execute(change)
    report = heroes(conn)
    assert report["status"] == "unknown" and report["data"] is None


def test_unavailable_visibility_or_permission_is_not_denial():
    conn = HeroCity()
    conn.lua.execute("CityManager.CanStartOperation=nil; allowed=nil")
    result = heroes(conn)
    assert result["status"] == "partial"
    assert result["data"]["heroes"][0]["recall"] is None
    assert result["data"]["heroes"][1]["project_allowed"] is None


def test_reading_action_options_does_not_settle_or_replay_pending_unit_action():
    cmd = parse_command("unit mode-actions 196608")
    assert cmd.tool == "get_mode_actions" and operation(cmd.tool).readonly and not operation(cmd.tool).may_confirm_pending
    conn = HeroConn()
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.mode_action(196608, "resource_inspire"))
    conn.lua.execute("applyHero();u.allowed=false")
    assert options(conn, state)["data"]["actions"] == {"resource_inspire": {"native_allowed": False}}
    assert state.pending_action_summary
    assert "consumed=4" in asyncio.run(state.mode_action(196608, "resource_inspire"))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("allowed,status,expected", [("true", "ready", True), ("false", "ready", False), ("nil", "partial", None)])
def test_plot_actions_query_native_command_and_do_not_submit(allowed, status, expected):
    conn = HeroConn("ARTHUR", "TRANSFORM_UNIT")
    conn.lua.execute("""
UnitCommandTypes.TRANSFORM_UNIT=-734
UnitManager.GetCommandTargets=function(unit,hash) assert(unit==u and hash==-734);return {plots={1720}} end
Map.GetPlotByIndex=function(index) assert(index==1720);return Map.GetPlot(20,17) end
UnitManager.CanStartCommand=function(unit,hash,args,...)
 assert(unit==u and hash==-734 and args.x==20 and args.y==17 and select("#",...)==0)
 return unit.allowed
end
u.allowed=""" + allowed)
    result = options(conn)
    assert result["status"] == status, result
    assert result["data"]["actions"]["transform_unit"]["targets"] == [{"x": 20, "y": 17, "native_allowed": expected}]
    assert conn.lua.eval("#submissions") == 0


def test_soothsayer_native_options_distinguish_in_place_and_targeted_operations():
    conn = Apocalypse()
    result = options(conn)
    assert result["data"]["actions"] == {
        "cause_disaster": {"native_allowed": True},
        "soothsayer_sacrifice": {"targets": [{"x": 20, "y": 17, "native_allowed": True}]},
    }, result
    assert conn.lua.eval("#submissions") == 0


def test_removal_and_charge_without_command_start_are_insufficient():
    conn = ChallengeConn()
    conn.lua.execute("skipStart=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in challenge(state)
    conn.lua.execute("onStart(0,851974,7)")
    assert challenge(state).startswith("BEOWULF_CHALLENGED")
    assert conn.lua.eval("submissions==1 and onStart==nil")


@pytest.mark.parametrize("action,args", [("cause_disaster", ()), ("soothsayer_sacrifice", (20,17))])
def test_negative_disaster_response_never_confirms_even_with_matching_changes(action, args):
    conn = Apocalypse()
    conn.lua.execute("local send=UnitManager.RequestOperation;UnitManager.RequestOperation=function(...) send(...);return false end")
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in conn.act(action, *args)
    assert conn.lua.eval("#submissions") == 1
