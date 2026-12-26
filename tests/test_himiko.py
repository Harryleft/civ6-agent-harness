"""Himiko through the public unit action and Lua 5.1, without a live game."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_server import app_of, make_ctx
from test_unit_tasks import TaskConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.fixture
def hero():
    conn = TaskConn()
    conn.lua.execute("""
GameInfo.Units={[5]={UnitType="UNIT_HERO_HIMIKO"}}
GameInfo.UnitCommands={UNITCOMMAND_GRANT_ENVOY={Hash=-47},UNITCOMMAND_FORCE_LEVY_MILITARY={Hash=83}}
Events.UnitCommandStarted=event()
UnitPropertyKeys={LifespanRemaining=11}
u.GetType=function() return 5 end
u.GetActionCharges=function(self) return self.charges end
u.GetProperty=function(self,key) assert(key==11);return self.life end
u.charges,u.life=2,13
suzerain,envoys,tokens,levy,gold,faith=-1,2,0,-1,8,12
local influence={
 GetTokensReceived=function(_,owner) assert(owner==0);return envoys end,
 GetSuzerain=function() return suzerain end, GetLevyTurnCounter=function() return levy end,
 CanReceiveInfluence=function() return true end}
Players[7]={IsAlive=function() return true end, IsMajor=function() return false end,
 IsBarbarian=function() return false end,GetInfluence=function() return influence end}
PlayerConfigurations[7]={GetCivilizationTypeName=function() return "CIVILIZATION_KANDY" end}
Players[0].GetReligion=function() return {GetFaithBalance=function() return faith end} end
Players[0].GetTreasury=function() return {GetGoldBalance=function() return gold end} end
Players[0].GetInfluence=function() return {GetTokensToGive=function() return tokens end} end
Players[0].IsTurnActive=function() return true end
GameConfiguration.IsPaused=function() return false end
territory=7
Map={GetPlot=function(x,y) assert(x==19 and y==17);return {GetOwner=function() return territory end} end,
 GetAdjacentPlot=function(x,y,d) return {GetX=function() return x+d+1 end,GetY=function() return y end} end}
DirectionTypes={NUM_DIRECTION_TYPES=6}
CityManager={GetCityAt=function(x,y)
 if x==20 and y==17 then return {GetOwner=function() return 7 end,GetID=function() return 65538 end} end
end}
UnitManager.CanStartCommand=function(actor,cmd,visible,results)
 assert(actor==u and visible==false and results==true)
 return u.allowed
end
function applyHero(cmd)
 Events.UnitCommandStarted.Fire(0,u.id,cmd)
 u.charges,u.moves=u.charges-1,0
 if cmd==-47 then
  envoys=envoys+1
  if suzerain==0 then faith=faith+137 else suzerain=0 end
 elseif cmd==83 then levy=0 end
end
UnitManager.RequestCommand=function(actor,cmd,...)
 assert(actor==u and select("#",...)==0)
 table.insert(submissions,cmd)
 if not deferred then applyHero(cmd) end
end
""")
    ctx = make_ctx()
    app_of(ctx).game = GameState(conn)

    def act(action, unit_id=196608, **kwargs):
        return asyncio.run(server.unit_action(ctx, unit_id, action, **kwargs))

    return conn, act


def test_charm_then_rule_next_turn(hero):
    conn, act = hero
    result = act("grant_envoy", 0)
    assert "GRANT_ENVOY|unit:196608|city_state:7|charges:1|envoys:3|faith_delta:0" in result
    assert act("force_levy_military").outcome["status"] == "not_submitted"
    conn.lua.execute("turn=turn+1;u.moves=3;u.life=12")
    assert "FORCE_LEVY_MILITARY|unit:196608|city_state:7|charges:0|levy_active:true|gold_delta:0" in act("force_levy_military")
    conn.lua.execute("turn=turn+1;u.moves=3")
    assert act("grant_envoy").outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions==2 and submissions[1]==-47 and submissions[2]==83")


def test_existing_suzerain_receives_observed_faith_after_lost_reply(hero):
    conn, act = hero
    conn.lose_reply = True
    conn.lua.execute("suzerain=0")
    assert "OUTCOME_UNKNOWN" in act("grant_envoy")
    assert "faith_delta:137" in act("grant_envoy")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("action,setup", [
    ("grant_envoy", 'GameInfo.Units[5].UnitType="UNIT_HERO_ANANSI"'),
    ("grant_envoy", "u.life=0"),
    ("grant_envoy", "u.allowed=false"),
    ("grant_envoy", "u.allowed=nil"),
    ("grant_envoy", "CityManager.GetCityAt=function() end"),
    ("grant_envoy", "UnitManager.CanStartCommand=function() u.id=262144;return true end"),
    ("force_levy_military", "suzerain=1"),
    ("force_levy_military", "suzerain=0;territory=-1"),
    ("force_levy_military", "suzerain=0;levy=2"),
])
def test_ineligible_or_stale_never_sends(hero, action, setup):
    conn, act = hero
    conn.lua.execute(setup)
    assert act(action).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("action,damage", [
    ("grant_envoy", "faith=12"), ("grant_envoy", "envoys=2"),
    ("grant_envoy", "tokens=1"), ("grant_envoy", "u.charges=2"),
    ("grant_envoy", "u.moves=3"), ("grant_envoy", "u.id=262144"),
    ("grant_envoy", "units={}"), ("grant_envoy", "turn=turn+1"),
    ("force_levy_military", "levy=-1"), ("force_levy_military", "gold=7"),
    ("force_levy_military", "suzerain=-1"),
])
def test_incomplete_effect_stays_pending_without_replay(hero, action, damage):
    conn, act = hero
    conn.lua.execute("suzerain=0;native=applyHero;function applyHero(cmd) native(cmd);" + damage + " end")
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in act(action)
    assert conn.lua.eval("#submissions") == 1


def test_late_effect_needs_matching_command(hero):
    conn, act = hero
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in act("grant_envoy")
    conn.lua.execute("envoys=3;u.charges=1;u.moves=0;Events.UnitCommandStarted.Fire(0,196608,83)")
    assert "OUTCOME_UNKNOWN" in act("grant_envoy")
    conn.lua.execute("Events.UnitCommandStarted.Fire(0,196608,-47)")
    assert "GRANT_ENVOY|" in act("grant_envoy")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("name", ["grant-envoy", "force-levy-military"])
def test_unit_cli(name):
    intent = parse_command(f"unit {name} 196608 --dry-run")
    assert intent.tool == "unit_action" and intent.dry_run
    assert intent.arguments == {"unit_id": 196608, "action": name.replace("-", "_")}


def test_rejects_explicit_target_instead_of_consuming_charge_elsewhere(hero):
    conn, act = hero
    assert "Error:" in act("grant_envoy", target_x=31, target_y=50)
    assert conn.lua.eval("#submissions") == 0


def test_levy_requires_territory_but_no_adjacent_city_or_gold_reserve(hero):
    conn, act = hero
    conn.lua.execute("CityManager.GetCityAt=function() end;gold=0;suzerain=0")
    assert "levy_active:true|gold_delta:0" in act("force_levy_military")
    assert conn.lua.eval("#submissions==1 and submissions[1]==83")
