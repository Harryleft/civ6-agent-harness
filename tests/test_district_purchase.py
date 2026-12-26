import asyncio
import json

import pytest

from civ_api import GameState, RuntimeJournal, parse_command, patch_runtime, server
from test_item_purchase_confirmation import PurchaseConn
from test_server import make_ctx


TARGET = "65537 DISTRICT_CAMPUS --x 11 --y 10"


@pytest.fixture
def city(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .012)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    c = PurchaseConn()
    c.is_connected = True
    c.lua.execute("""
CityCommandTypes.PARAM_DISTRICT_TYPE="menu"
CityOperationTypes={BUILD=3,PARAM_X="x",PARAM_Y="y",PARAM_DISTRICT_TYPE="district"}
CityOperationResults={PLOTS="plots"}
CityCommandResults={FAILURE_REASONS="why"}
GameInfo.Districts={DISTRICT_CAMPUS={DistrictType="DISTRICT_CAMPUS",Index=9,Hash=215,
 RequiresPlacement=true,PrereqTech="TECH_WRITING"}}
GameInfo.Technologies={TECH_WRITING={Index=4}}
Players[0].GetTechs=function()return {HasTech=function(_,id) return id==4 end} end
placed,visible,affordable,eligible=true,true,true,true
districts={}
plot={owner=0,index=11,x=11,y=10,district=-1}
for key,field in pairs({GetOwner="owner",GetIndex="index",GetX="x",GetY="y",GetDistrictType="district"}) do
 plot[key]=function(self)return self[field] end
end
Map.GetPlot=function(x,y)return plot end
city.GetBuildQueue=function() return {HasBeenPlaced=function(_,hash)assert(hash==215);return #districts>0 end} end
city.GetDistricts=function() return {Members=function()return ipairs(districts) end} end
function district(complete)
 local d={id=65538,x=11,y=10,owner=0,kind=9,complete=complete}
 for key,field in pairs({GetID="id",GetOwner="owner",GetType="kind",GetX="x",GetY="y",IsComplete="complete"}) do
  d[key]=function(self)return self[field] end
 end
 d.GetCity=function()return city end
 table.insert(districts,d);plot.district=9
end
local function canAfford(_,id,hash)assert(id==65537 and hash==215);return affordable end
Players[0].GetTreasury=function()return {GetGoldBalance=function()return gold end,CanAfford=canAfford} end
Players[0].GetReligion=function()return {GetFaithBalance=function()return faith end,CanAfford=canAfford} end
local function price(yield) if yield==5 then return 80.5 end;return cost end
city.GetGold=function()return {GetPurchaseCost=function(_,yield,hash)assert(hash==215);return price(yield) end} end
CityManager.GetOperationTargets=function(c,cmd,p)
 assert(c==city and cmd==3 and p.district==215);return {plots=placed and {11} or {}}
end
CityManager.CanStartCommand=function(c,cmd,vis,p,details)
 assert(c==city and cmd==7)
 if type(vis)=="table" then
  assert(vis.district==215 and (vis.yield==0 or vis.yield==5) and p==true)
  if #districts>0 then assert(vis.x==nil and vis.y==nil) else assert(vis.x==11 and vis.y==10) end
  if changed then changed(vis) end
  return eligible,{why={"LOC_INVALID_SITE"}}
 end
 assert(p.menu==215 and (p.yield==0 or p.yield==5) and vis~=details)
 if vis then return visible end
 return allowed,{why={"LOC_DISTRICT_DENIED"}}
end
function applyPurchase(p)
 if p.yield==0 then gold=gold-price(0) else faith=faith-price(5) end
 if #districts==0 then district(true) else districts[1].complete=true end
end
""")
    return c, GameState(c)


def call(game, action, target=TARGET):
    command = parse_command(f"city district-{action} {target}")
    return asyncio.run(getattr(server, command.tool)(make_ctx(game=game), **command.arguments))


@pytest.mark.parametrize("suffix,currency,cost,balance", [
    ("", "YIELD_GOLD", 100.25, 600.5), (" --yield YIELD_FAITH", "YIELD_FAITH", 80.5, 500.5)
])
def test_quote_purchase_and_duplicate_prevention(city, suffix, currency, cost, balance):
    c, game = city
    q = json.loads(call(game, "quote", TARGET + suffix))
    assert q["status"] == "ready" and q["can_purchase"] is True
    assert q["yield_type"] == currency and q["balance"] == balance and q["cost"] == cost
    assert q["prereq_tech"] == "TECH_WRITING" and q["has_tech"] is True
    assert c.lua.eval("#submissions") == 0
    result = call(game, "purchase", TARGET + suffix)
    assert result.outcome["status"] == "confirmed", result
    assert f"|target:11,10|{currency}|district:65538|cost:{cost}|balance:{balance}->{balance-cost:.17g}" in result
    assert call(game, "purchase", TARGET + suffix).outcome["status"] == "not_submitted"
    assert c.lua.eval("#submissions") == 1


def test_resume_exact_unfinished_district(city):
    c, game = city
    c.lua.execute("district(false)")
    assert json.loads(call(game, "quote"))["unfinished_district_id"] == 65538
    assert call(game, "purchase").outcome["status"] == "confirmed"
    assert c.lua.eval("#submissions==1 and submissions[1].x==nil and submissions[1].y==nil")


@pytest.mark.parametrize("change,reason", [
    ("visible=false", "NOT_OFFERED"), ("allowed=false", "NATIVE_PURCHASE_REFUSED"),
    ("eligible=false", "TARGET_REFUSED"), ("gold=10", "INSUFFICIENT_BALANCE"),
    ("affordable=false", "INSUFFICIENT_BALANCE"), ("placed=false", "NOT_A_PLACEMENT_TARGET"),
    ("plot.owner=1", "PLOT_NOT_ASSIGNED_TO_CITY"), ("Cities.GetPlotPurchaseCity=function()end", "PLOT_NOT_ASSIGNED_TO_CITY"),
    ("district(true)", "ALREADY_COMPLETE"), ("district(false);districts[1].x=12", "PLACED_ELSEWHERE"),
])
def test_explains_refusal_without_spending(city, change, reason):
    c, game = city
    c.lua.execute(change)
    q = json.loads(call(game, "quote"))
    assert q["can_purchase"] is False and q["reason"] == reason
    assert q["cost"] == 100.25 and q["balance"] >= 0
    if change == "allowed=false":
        assert q["reasons"] == ["LOC_DISTRICT_DENIED"]
    result = call(game, "purchase")
    assert result.outcome["status"] == "not_submitted"
    assert result.outcome["data"]["reason"] == reason
    assert parse_command(result.outcome["data"]["next_command"]).tool == "get_district_purchase_quote"
    assert c.lua.eval("#submissions") == 0 and game.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "busy=true", "GameConfiguration.IsPaused=function() return true end", "city.id=131073", "city.owner=1",
    "plot.x=12", "cost=nil", "cost=-1", "eligible=nil", "gold=nil", "CityManager.RequestCommand=nil",
    "CityOperationTypes.PARAM_Y='district'", "CityManager.GetOperationTargets=nil",
    "changed=function(p) p.x=14 end", "changed=function() city.x=3 end", "changed=function() cost=cost+1 end",
    "changed=function() gold=gold+1 end", "changed=function() district(true) end",
    "changed=function() GameInfo.Yields.YIELD_GOLD.Index=5 end", "changed=function() plot.owner=1 end",
])
def test_ambiguous_payment_or_changed_subject_never_submits(city, change):
    c, game = city
    c.lua.execute(change)
    result = call(game, "purchase")
    assert result.outcome["status"] == "not_submitted", result
    assert c.lua.eval("#submissions") == 0 and game.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "districts[1].GetCity=function()return nil end", "districts[1].complete=false", "districts[1].owner=1", "districts[1].kind=4", "districts[1].x=9",
    "plot.owner=-1", "plot.index=99", "plot.district=-1", "city.id=131073", "city.x=20", "gold=500",
    "turn=42", "seed=0", "__civmcpDistrictPurchase.token='stale'", "__civmcpDistrictPurchase.returned=false",
])
def test_wrong_effect_or_scope_does_not_confirm_or_reissue(city, change):
    c, game = city
    c.lose_reply = True
    assert "OUTCOME_UNKNOWN" in call(game, "purchase")
    c.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in call(game, "purchase")
    assert c.lua.eval("#submissions") == 1 and game.pending_action_summary


def test_both_debit_and_district_required_exact_intent_only(city):
    c, game = city
    c.lua.execute("deferred=true")
    result = call(game, "purchase")
    assert "OUTCOME_UNKNOWN" in result
    pending = game.pending_recovery_facts["action"]
    assert pending["next_command"] == "city district-purchase " + TARGET + " --yield YIELD_GOLD"
    c.lua.execute("district(true)")
    assert "OUTCOME_UNKNOWN" in call(game, "purchase")
    c.lua.execute("gold=gold-cost")
    for change in (TARGET + " --yield YIELD_FAITH", TARGET.replace("11", "12"), TARGET.replace("CAMPUS", "HARBOR")):
        assert "OUTCOME_UNKNOWN" in call(game, "purchase", change)
    assert game.pending_recovery_facts["action"]["request_id"] == pending["request_id"]
    assert call(game, "purchase").outcome["status"] == "confirmed"
    assert c.lua.eval("#submissions") == 1


def test_lost_ack_and_restarted_controller_probe_original_only(city, tmp_path):
    c, _ = city
    c.lose_reply = True

    def controller():
        journal = RuntimeJournal(tmp_path)
        state = GameState(c)
        state.record_native_action = journal.record_native_action
        return make_ctx(game=state, journal=journal), journal

    async def scenario():
        args = (65537, "DISTRICT_CAMPUS", 11, 10)
        ctx, journal = controller()
        try:
            c.lua.execute("deferred=true")
            assert "OUTCOME_UNKNOWN" in await server.purchase_district(ctx, *args)
            original, = journal.requests()
            assert "OUTCOME_UNKNOWN" in await server.purchase_district(ctx, *args)
            assert journal.requests() == [original]
        finally:
            journal.close()
        ctx, journal = controller()
        try:
            assert (await server.purchase_district(ctx, *args)).outcome["data"]["submitted"] is False
            recovery = json.loads(await server.get_runtime_status(ctx))["crash_recovery"]
            assert recovery["next_command"] == f"pending --probe {original['journal_id']}"
            c.lua.execute("applyPurchase(submissions[1])")
            result = await server.probe_runtime_action(ctx, original["journal_id"])
            assert result.outcome["status"] == "confirmed" and result.outcome["data"]["probe_submitted"] is False
            assert result.outcome["data"]["request_id"] == original["action_request_id"]
            assert c.lua.eval("#submissions") == 1
        finally:
            journal.close()

    asyncio.run(scenario())
