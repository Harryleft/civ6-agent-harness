"""Exercise CLI arguments, MCP, GameState and actual Lua using an offline city."""
import asyncio
import json

import pytest

from civ_api import GameState, parse_command, patch_runtime, server
from test_item_purchase_confirmation import PurchaseConn
from test_server import make_ctx


@pytest.fixture
def city(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    c = PurchaseConn()
    c.lua.execute("""
local info=GameInfo.Units
info.UNIT_INFANTRY={Hash=101,Index=31,Domain="DOMAIN_LAND",UnitType="UNIT_INFANTRY",PurchaseYield="YIELD_GOLD"}
info.UNIT_FRIGATE={Hash=102,Index=32,Domain="DOMAIN_SEA",UnitType="UNIT_FRIGATE",PurchaseYield="YIELD_GOLD"}
MilitaryFormationTypes={STANDARD_MILITARY_FORMATION=0,CORPS_MILITARY_FORMATION=11,ARMY_MILITARY_FORMATION=12,
 STANDARD_FORMATION=0,CORPS_FORMATION=21,ARMY_FORMATION=22}
CityOperationTypes={BUILD=8,PARAM_UNIT_TYPE="unit",MILITARY_FORMATION_TYPE="level",
 PARAM_INSERT_MODE="insert",VALUE_REPLACE_AT=99,PARAM_QUEUE_DESTINATION_LOCATION="destination"}
CityOperationResults={CAN_TRAIN_CORPS="small",CAN_TRAIN_ARMY="large"}
CityProductionDirectives={TRAIN=0,CONSTRUCT=1}
offer={small=true,large=true}
buildAllowed,buyAllowed,operationAllowed=true,true,true
queue={size=0,hash=0,level=0}
city.GetBuildQueue=function()return queue end
queue.GetSize=function(self)return self.size end
queue.GetCurrentProductionTypeHash=function(self)return self.hash end
queue.GetCurrentProductionTypeModifier=function(self)return self.level end
queue.GetAt=function(self,i)
 if i>0 then return self.tail[i] end
 return {Directive=0,UnitType=self.hash==101 and 31 or 32,MilitaryFormationType=self.level}
end
queue.CanProduce=function(_,p,visible,details)
 if visible then return not hidden end
 assert((p.UnitType==101 or p.UnitType==102) and visible==false and details==true)
 if p.MilitaryFormationType==0 then return true,offer end
 assert(p.MilitaryFormationType==11 or p.MilitaryFormationType==12)
 return buildAllowed,{}
end
queue.GetUnitCorpsCost=function(_,id)assert(id==31 or id==32);return 340 end
queue.GetUnitArmyCost=function(_,id)assert(id==31 or id==32);return 470 end
queue.GetTurnsLeft=function(_,hash,formation)assert(hash==101 or hash==102);return formation==11 and 7 or 10 end
CityManager.CanStartOperation=function(c,op,p,check)
 assert(c==city and op==8 and p.insert==99 and p.destination==0 and check==true)
 assert(p.level==11 or p.level==12)
 return operationAllowed
end
function applyBuild(p)
 assert(p.insert==99 and p.destination==0)
 queue.size=math.max(1,queue.size);queue.hash=p.unit;queue.level=p.level+10
end
CityManager.RequestOperation=function(c,op,p)
 assert(c==city and op==8)
 table.insert(submissions,p)
 if not deferred then applyBuild(p)end
end
function price(yield,formation)
 assert(formation==11 or formation==12)
 return (formation==11 and 201 or 309)+(yield==5 and 11 or 0)
end
city.GetGold=function()return{
 IsUnitFaithPurchaseEnabled=function()return true end,
 GetPurchaseCost=function(_,yield,hash,formation)
 assert(hash==101 or hash==102);return price(yield,formation)
 end}end
CityManager.CanStartCommand=function(c,op,visible,p,check)
 assert(c==city and op==7 and (p.unit==101 or p.unit==102) and (p.yield==0 or p.yield==5))
 if visible then return true end
 assert(check==true)
 if p.formation==nil then return true,offer end
 assert(p.formation==11 or p.formation==12)
 return buyAllowed,{}
end
function applyPurchase(p)
 local u=newUnit(262145,p.unit==101 and 31 or 32,11,10)
 u.level=p.formation+10;u.GetMilitaryFormation=function(self)return self.level end
 if p.yield==0 then gold=gold-price(0,p.formation) else faith=faith-price(5,p.formation) end
end
""")
    return c, GameState(c)


def call(state, line):
    command = parse_command("city " + line)
    return asyncio.run(getattr(server, command.tool)(make_ctx(game=state), **command.arguments))


@pytest.mark.parametrize("unit,forms", [("UNIT_INFANTRY", ["corps", "army"]), ("UNIT_FRIGATE", ["fleet", "armada"])])
def test_exact_native_quotes_through_cli_and_mcp(city, unit, forms):
    conn, state = city
    report = json.loads(call(state, f"formation-production 65537 {unit}"))
    assert report["status"] == "ready"
    assert report["city_id"] == 65537 and report["unit_type"] == unit
    options = report["options"]
    assert set(options) == set(forms)
    assert options[forms[0]]["production"]["cost"] == 340
    assert options[forms[1]]["production"]["turns"] == 10
    assert options[forms[0]]["gold"]["cost"] == 201
    assert options[forms[1]]["faith"]["cost"] == 320
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("unit,formation,level", [
    ("UNIT_INFANTRY", "corps", 11), ("UNIT_INFANTRY", "army", 12),
    ("UNIT_FRIGATE", "fleet", 11), ("UNIT_FRIGATE", "armada", 12)])
@pytest.mark.parametrize("method", ["production", "gold", "faith"])
def test_request_and_readback_through_cli_and_mcp(city, unit, formation, level, method):
    conn, state = city
    result = call(state, f"train-formation 65537 {unit} {formation} {method}")
    assert result.outcome["status"] == "confirmed", result
    assert unit in result and formation in result and method in result
    assert conn.lua.eval("#submissions") == 1
    if method == "production":
        assert result.startswith("FORMATION_QUEUED|")
        assert conn.lua.eval("queue.level") == level + 10
        assert conn.lua.eval("gold==600.5 and faith==500.5 and units[262145]==nil")
    else:
        assert result.startswith("FORMATION_PURCHASED|") and "unit:262145" in result
        assert conn.lua.eval("submissions[1].formation") == level
        assert conn.lua.eval("submissions[1].yield") == (0 if method == "gold" else 5)


@pytest.mark.parametrize("method,change", [
    ("production", "hidden=true"), ("production", "GameInfo.Units.UNIT_INFANTRY.MustPurchase=1"),
    ("production", "offer.small=false"), ("gold", "offer.small=false"),
    ("gold", "offer.small=nil"), ("production", "operationAllowed=false"),
    ("production", "buildAllowed=false"), ("production", "queue.GetUnitCorpsCost=nil"),
    ("production", "queue.size=1;queue.hash=101;queue.level=21"),
    ("production", "MilitaryFormationTypes.CORPS_MILITARY_FORMATION=nil"),
    ("production", "CityOperationTypes.VALUE_EXCLUSIVE=CityOperationTypes.VALUE_REPLACE_AT"),
    ("production", "CityManager.CanStartOperation=function() queue.size=2;queue.hash=102;queue.tail={{Directive=0,UnitType=32,MilitaryFormationType=0}};return true end"),
    ("faith", "buyAllowed=nil"), ("faith", "buyAllowed=false"), ("faith", "faith=10"),
    ("gold", "gold=5"), ("gold", "city.id=131073"), ("production", "city.owner=1"),
    ("gold", "busy=true"), ("production", "Players[0].IsTurnActive=function()return false end"),
    ("production", "GameInfo.Units.UNIT_INFANTRY.Domain='DOMAIN_SEA'"),
    ("gold", "GameInfo.Units.UNIT_INFANTRY.Domain='DOMAIN_AIR'"),
    ("gold", "local p=price;local n=0;price=function(...)n=n+1;return p(...)+n end"),
])
def test_unavailable_or_changed_order_never_dispatched(city, method, change):
    conn, state = city
    conn.lua.execute(change)
    result = asyncio.run(state.train_formation(65537, "UNIT_INFANTRY", "corps", method))
    assert result.outcome["status"] == "not_submitted", result
    assert conn.lua.eval("#submissions") == 0 and state.pending_action_summary is None


def test_unreadable_permission_is_partial_not_denied(city):
    conn, state = city
    conn.lua.execute("operationAllowed=nil;offer.large=false;gold=7")
    report = asyncio.run(state.get_formation_production(65537, "UNIT_INFANTRY"))
    assert report["status"] == "partial"
    options = report["options"]
    assert options["corps"]["production"]["allowed"] is None
    assert options["corps"]["faith"]["allowed"] is True
    assert options["corps"]["gold"]["allowed"] is False
    assert options["army"]["production"]["allowed"] is False
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("method,damage", [
    ("production", "queue.level=0"), ("production", "queue.hash=102"),
    ("production", "queue.GetAt=function()return {Directive=0,UnitType=31,MilitaryFormationType=21}end"),
    ("production", "queue.GetAt=function()return {Directive=1,UnitType=31,MilitaryFormationType=22}end"),
    ("production", "queue.GetAt=function()return {Directive=0,UnitType=32,MilitaryFormationType=22}end"),
    ("production", "queue.GetAt=nil"),
    ("production", "queue.size=0"), ("production", "queue.GetCurrentProductionTypeModifier=nil"),
    ("gold", "newUnit(262146,31,10,10).GetMilitaryFormation=function()return 22 end"),
    ("gold", "units[262145].level=21"), ("gold", "units[262145].kind=32"),
    ("gold", "units[262145].x=16"), ("gold", "units[262145].owner=1"),
    ("gold", "units[262145].id=196608"), ("gold", "gold=600.5"),
    ("faith", "faith=500.5;gold=280.5"), ("faith", "turn=turn+1"),
    ("faith", "city.id=131073"), ("production", "seed=42"),
])
def test_receipt_alone_or_wrong_effect_cannot_confirm(city, method, damage):
    conn, state = city
    args = (65537, "UNIT_INFANTRY", "army", method)
    conn.lua.execute("deferred=true")
    first = asyncio.run(state.train_formation(*args))
    assert first.outcome["status"] == "unknown" and first.outcome["data"]["submitted"] is True
    apply = "applyBuild" if method == "production" else "applyPurchase"
    conn.lua.execute(f"{apply}(submissions[1]);" + damage)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.train_formation(*args))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("method", ["production", "gold", "faith"])
def test_lost_reply_resolves_only_original_intent_without_replay(city, method):
    conn, state = city
    conn.lose_reply = True
    command = f"train-formation 65537 UNIT_FRIGATE armada {method}"
    result = call(state, command)
    assert result.outcome["status"] == "unknown"
    assert result.outcome["data"]["submitted"] is None
    assert state.pending_recovery_facts["action"]["next_command"] == "city " + command
    other_method = "gold" if method != "gold" else "faith"
    for changed in (command.replace("armada", "fleet"), command.replace(method, other_method)):
        assert call(state, changed).outcome["status"] == "not_submitted"
    assert json.loads(call(state, "formation-production 65537 UNIT_FRIGATE"))["city_id"] == 65537
    assert state.pending_action_summary is not None
    assert call(state, command).outcome["status"] == "confirmed"
    assert conn.lua.eval("#submissions") == 1 and state.pending_action_summary is None


def test_strategic_cost_uses_selected_formation_and_requires_actual_debit(city):
    conn, state = city
    conn.lua.execute("""
GameInfo.Units_XP2={}
GameInfo.Units.UNIT_FRIGATE.StrategicResource="RESOURCE_NITER"
GameInfo.Resources={RESOURCE_NITER={Index=9,ResourceType="RESOURCE_NITER"}}
stock=30
queue.GetUnitResourceCost=function(_,idx,level)assert(idx==32);return level==11 and 15 or 35 end
Players[0].GetResources=function()return{GetResourceAmount=function(_,idx)assert(idx==9);return stock end}end
""")
    report = asyncio.run(state.get_formation_production(65537, "UNIT_FRIGATE"))
    options = report["options"]
    assert options["fleet"]["gold"]["resource_cost"] == 15
    assert options["armada"]["gold"]["allowed"] is False
    assert asyncio.run(state.train_formation(65537, "UNIT_FRIGATE", "armada", "gold")).outcome["status"] == "not_submitted"
    args = (65537, "UNIT_FRIGATE", "fleet", "gold")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.train_formation(*args))
    conn.lua.execute("stock=15")
    assert "FORMATION_PURCHASED" in asyncio.run(state.train_formation(*args))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("method", ["gold", "production"])
def test_native_permission_cannot_rewrite_selected_formation(city, method):
    conn, state = city
    conn.lua.execute("""
local buy,build=CityManager.CanStartCommand,CityManager.CanStartOperation
CityManager.CanStartCommand=function(c,op,v,p,check)
 local ok,res=buy(c,op,v,p,check)
 if p.formation then p.formation=0 end
 return ok,res
end
CityManager.CanStartOperation=function(c,op,p,check)
 local ok=build(c,op,p,check);p.level=0;return ok
end
""")
    result = asyncio.run(state.train_formation(65537, "UNIT_INFANTRY", "army", method))
    assert conn.lua.eval("#submissions") == 0, result
    assert result.outcome["status"] == "not_submitted"


def test_same_queue_head_is_not_a_fresh_training_offer(city):
    conn, state = city
    conn.lua.execute("queue.size=1;queue.hash=101;queue.level=21")
    opts = asyncio.run(state.get_formation_production(65537, "UNIT_INFANTRY"))["options"]
    assert opts["corps"]["production"]["allowed"] is False
    assert opts["army"]["production"]["allowed"] is True
    assert opts["corps"]["gold"]["allowed"] is True
    assert conn.lua.eval("#submissions") == 0


def test_mcp_marks_only_quotes_readonly_and_requires_explicit_method():
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    read, write = tools["get_formation_production"], tools["train_formation"]
    assert read.annotations.readOnlyHint
    assert not write.annotations or not write.annotations.readOnlyHint
    assert set(write.inputSchema["required"]) == {"city_id", "unit_type", "formation", "method"}
    assert set(write.inputSchema["properties"]["method"]["enum"]) == {"production", "gold", "faith"}


@pytest.mark.parametrize("change", ["busy=true", "Game.GetWinningTeam=function()return 2 end"])
def test_unavailable_city_control_never_reports_live_offers(city, change):
    conn, state = city
    conn.lua.execute(change)
    report = call(state, "formation-production 65537 UNIT_INFANTRY")
    assert json.loads(report)["status"] == "unknown"
    assert report.outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("method", ["production", "faith"])
def test_declined_return_cannot_be_confirmed_by_lookalike_effect(city, method):
    conn, state = city
    conn.lua.execute("""
local build,buy=CityManager.RequestOperation,CityManager.RequestCommand
CityManager.RequestOperation=function(...)build(...);return false end
CityManager.RequestCommand=function(...)buy(...);return false end
""")
    args = (65537, "UNIT_FRIGATE", "fleet", method)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.train_formation(*args))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.train_formation(*args))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("offer", ["nil", "{}", "{small=false,large=false}"])
def test_native_missing_training_offers_are_not_permission_or_query_errors(city, offer):
    conn, state = city
    conn.lua.execute("offer=" + offer)
    report = asyncio.run(state.get_formation_production(65537, "UNIT_INFANTRY"))
    assert report["status"] == "ready"
    for methods in report["options"].values():
        for result in methods.values():
            assert result == {"allowed": False, "reason": "FORMATION_NOT_OFFERED"}
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("offer", ["42", "{small=0}", "{small='true'}"])
def test_invalid_native_training_offer_stays_unknown(city, offer):
    conn, state = city
    conn.lua.execute("offer=" + offer)
    report = asyncio.run(state.get_formation_production(65537, "UNIT_INFANTRY"))
    assert report["status"] == "partial"
    assert report["options"]["corps"]["production"]["allowed"] is None
    assert conn.lua.eval("#submissions") == 0


def test_conflicting_training_head_is_neither_a_fresh_offer_nor_a_confirmed_order(city):
    conn, state = city
    conn.lua.execute("""
queue.size=1;queue.hash=102;queue.level=21
queue.GetAt=function()return {Directive=0,UnitType=32,MilitaryFormationType=22}end
""")
    report = asyncio.run(state.get_formation_production(65537, "UNIT_FRIGATE"))
    assert report["status"] == "partial"
    for form in ("fleet", "armada"):
        assert report["options"][form]["production"]["allowed"] is None
        assert report["options"][form]["gold"]["allowed"] is True
        result = asyncio.run(state.train_formation(65537, "UNIT_FRIGATE", form, "production"))
        assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", ["", "queue.size=1", "queue.tail[1].BuildingType=5", "queue.tail[2].MilitaryFormationType=0"])
def test_replace_head_keeps_tail_and_does_not_replay_if_other_orders_changed(city, change):
    conn, state = city
    conn.lua.execute("""
queue.size=3;queue.hash=101;queue.level=0
queue.tail={{Directive=1,BuildingType=4},{Directive=0,UnitType=31,MilitaryFormationType=21}}
local apply=applyBuild
function applyBuild(p)
 apply(p)
 """ + change + """
end
""")
    command = "train-formation 65537 UNIT_FRIGATE fleet production"
    assert call(state, command).outcome["status"] == ("unknown" if change else "confirmed")
    if change:
        assert call(state, command).outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions") == 1
