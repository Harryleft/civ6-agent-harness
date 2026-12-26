"""Exercise the public unit actions against Babylon-style native Lua 5.1 state."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_server import make_ctx
from test_trader_confirmation import TraderConn


@pytest.fixture
def hero(fast_action_confirmation):
    conn = TraderConn()
    conn.lua.execute("""
u=units[196608]
GameInfo.Units[5]={UnitType="UNIT_HERO_HERCULES"}
GameInfo.UnitCommands={UNITCOMMAND_COMPLETE_DISTRICT={Hash=-81},UNITCOMMAND_DESTROY_DEVELOPMENT={Hash=92}}
UnitPropertyKeys={LifespanRemaining=27}
charges,life=5,9
u.GetProperty=function(_,key) assert(key==27);return life end
u.GetActionCharges=function()return charges end
district={id=101,owner=0,complete=false,pillaged=false}
district.GetID=function(self)return self.id end
district.GetType=function()return 8 end
district.GetOwner=function(self)return self.owner end
district.IsComplete=function(self)return self.complete end
district.IsPillaged=function(self)return self.pillaged end
CityManager.GetDistrictAt=function(x,y) if x==10 and y==10 then return district end end
local plot={GetIndex=function() return 210 end,GetDistrictType=district.GetType,
 GetOwner=function()return district.owner end}
Map.GetPlot=function(x,y) if x==10 and y==10 then return plot end end
buildings={12,17}
city={GetID=function()return 71000 end,GetOwner=plot.GetOwner,
 GetBuildings=function()return {GetBuildingsAtLocation=function(_,index)
  assert(index==210);return buildings end} end}
Cities={GetPlotPurchaseCity=function(p)assert(p==plot);return city end}
war=true
Players[0].GetDiplomacy=function()return {IsAtWarWith=function(_,id)return war and id==1 end} end
function enemy() district.owner=1;district.complete=true end
UnitManager.CanStartCommand=function(unit,hash,visible,check)
 assert(unit==u and visible==false and check==true)
 return allowed and (hash==-81 and charges>=2 or hash==92 and charges>=1)
end
function applyPower(hash)
 if hash==-81 then district.complete=true;charges=charges-2
 else assert(hash==92);district.pillaged=true;buildings={};charges=charges-1 end
 u.moves=0
end
Events=Events or {}
Events.UnitCommandStarted={Add=function(f) onStart=f end,Remove=function(f) if f==onStart then onStart=nil end end}
UnitManager.RequestCommand=function(unit,hash,...)
 if not skipStart then onStart(unit:GetOwner(),unit:GetID(),hash) end
 assert(unit==u and select('#',...)==0)
 table.insert(submissions,hash)
 if not deferred then applyPower(hash) end
 return response
end
""")
    return conn


@pytest.mark.parametrize("action,setup,hash_,effect,remaining", [
    ("complete_district", "", -81, "DISTRICT_COMPLETED", 3),
    ("destroy_development", "enemy();charges=1", 92, "DEVELOPMENT_DESTROYED", 0),
])
def test_hercules_native_actions(hero, action, setup, hash_, effect, remaining):
    hero.lua.execute(setup)
    command = parse_command(f"unit {action.replace('_', '-')} 196608 --execute")
    result = asyncio.run(server.unit_action(make_ctx(game=GameState(hero)), **command.arguments))
    assert result.outcome["status"] == "confirmed", result
    assert result.startswith(f"{effect}|unit:196608|at:10,10|")
    assert f"charges_remaining:{remaining}" in result and "lifespan:9" in result
    assert hero.lua.eval("#submissions") == 1 and hero.lua.eval("submissions[1]") == hash_


@pytest.mark.parametrize("setup", [
    "u.kind=6;GameInfo.Units[6]={UnitType='UNIT_WARRIOR'}", "u.id=262144", "u.moves=0",
    "life=0", "life=nil", "charges=0", "charges=1", "charges=nil", "allowed=nil", "district.owner=1", "district.complete=true",
    "CityManager.GetDistrictAt=function()return nil end", "GameInfo.UnitCommands=nil",
    "UnitManager.CanStartCommand=function()district.id=102;return true end",
])
def test_labor_refused_before_submission(hero, setup):
    hero.lua.execute(setup)
    result = asyncio.run(GameState(hero).mode_action(196608, "complete_district"))
    assert result.outcome["status"] == "not_submitted"
    assert hero.lua.eval("#submissions") == 0


@pytest.mark.parametrize("setup", ["", "enemy();war=false", "enemy();buildings=nil",
                                   "enemy();UnitManager.CanStartCommand=function()war=false;return true end"])
def test_rage_requires_known_hostile_site(hero, setup):
    hero.lua.execute(setup)
    result = asyncio.run(GameState(hero).mode_action(196608, "destroy_development"))
    assert result.outcome["status"] == "not_submitted"
    assert hero.lua.eval("#submissions") == 0


@pytest.mark.parametrize("incomplete", [
    "district.pillaged=false", "buildings={17}", "buildings=nil", "charges=5", "u.moves=1",
    "district.id=102", "units[196608]=nil", "u.id=262144", "turn=turn+1", "u.x=11",
])
def test_rage_incomplete_evidence_never_resubmits(hero, incomplete):
    hero.lua.execute("enemy();deferred=true")
    game = GameState(hero)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.mode_action(196608, "destroy_development"))
    hero.lua.execute("applyPower(92);" + incomplete)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.mode_action(196608, "destroy_development"))
    assert hero.lua.eval("#submissions") == 1


def test_labor_lost_reply_waits_for_same_district_then_allows_new_turn(hero):
    hero.lose_reply = True
    hero.lua.execute("deferred=true")
    game = GameState(hero)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.mode_action(196608, "complete_district"))
    hero.lua.execute("charges=3;u.moves=0")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.mode_action(196608, "complete_district"))
    hero.lua.execute("district.complete=true")
    assert asyncio.run(game.mode_action(196608, "complete_district")).startswith("DISTRICT_COMPLETED|")
    assert hero.lua.eval("#submissions") == 1
    hero.lua.execute("turn=turn+1;life=life-1;u.moves=3;deferred=false;enemy();district.id=109")
    assert asyncio.run(game.mode_action(196608, "destroy_development")).startswith("DEVELOPMENT_DESTROYED|")
    assert hero.lua.eval("#submissions") == 2


def test_negative_native_reply_cannot_confirm_even_with_matching_changes(hero):
    hero.lua.execute("response=false")
    game = GameState(hero)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.mode_action(196608, "complete_district"))
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.mode_action(196608, "complete_district"))
    assert hero.lua.eval("#submissions") == 1


def test_labor_checks_native_permission_for_non_hostile_foreign_district(hero):
    game = GameState(hero)
    hero.lua.execute("district.owner=1;war=false;allowed=false")
    assert asyncio.run(game.mode_action(196608, "complete_district")).outcome["status"] == "not_submitted"
    hero.lua.execute("allowed=true")
    assert asyncio.run(game.mode_action(196608, "complete_district")).startswith("DISTRICT_COMPLETED|")
    assert hero.lua.eval("#submissions") == 1


def test_devotion_confirms_project_queue_only(fast_action_confirmation):
    from test_set_city_production import production_engine

    conn = production_engine()
    conn.lua.execute("""
local project={Hash=98,Index=6,ProjectType="PROJECT_CREATE_HERO_HERCULES"}
GameInfo.Projects={[project.ProjectType]=project}
CityOperationTypes.PARAM_PROJECT_TYPE="project"
CityManager.RequestOperation=function(_,op,params)
 assert(op==CityOperationTypes.BUILD and params.project==project.Hash)
 table.insert(submissions,params)
 local queue=city:GetBuildQueue()
 queue.GetCurrentProductionTypeHash=function()return project.Hash end
 queue.GetAt=function()return {Directive=CityProductionDirectives.PROJECT,ProjectType=project.Index} end
end
""")
    result = asyncio.run(GameState(conn).set_city_production(65537, "PROJECT", "PROJECT_CREATE_HERO_HERCULES"))
    assert result.startswith("PRODUCING|PROJECT_CREATE_HERO_HERCULES|"), result
    assert conn.lua.eval("#submissions") == 1


def test_recall_requires_native_permission_then_confirms_new_unit_and_faith(fast_action_confirmation):
    from test_item_purchase_confirmation import PurchaseConn

    conn = PurchaseConn()
    conn.lua.execute("""
GameInfo.Units.UNIT_ARCHER=nil
GameInfo.Units.UNIT_HERO_HERCULES={Hash=1002,Index=12,UnitType="UNIT_HERO_HERCULES",PurchaseYield="YIELD_FAITH"}
allowed=false
""")
    game = GameState(conn)
    recall = (65537, "UNIT", "UNIT_HERO_HERCULES", "YIELD_FAITH")
    assert asyncio.run(game.purchase_item(*recall)).outcome["status"] == "not_submitted"
    conn.lua.execute("allowed=true")
    result = asyncio.run(game.purchase_item(*recall))
    assert "PURCHASED|UNIT_HERO_HERCULES|city:65537|YIELD_FAITH|unit:262144" in result
    assert conn.lua.eval("#submissions==1 and faith==400.25 and gold==600.5")
