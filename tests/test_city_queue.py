import asyncio
import json

import pytest

from civ_api import CommandError, GameState, parse_command, patch_runtime, server
from test_item_purchase_confirmation import PurchaseConn
from test_server import make_ctx


@pytest.fixture
def queue(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    c = PurchaseConn()
    c.lua.execute("""
CityProductionDirectives={TRAIN=0,CONSTRUCT=1,ZONE=2,PROJECT=3}
MilitaryFormationTypes={STANDARD_FORMATION=0,CORPS_FORMATION=1,ARMY_FORMATION=2,
 STANDARD_MILITARY_FORMATION=0,CORPS_MILITARY_FORMATION=1,ARMY_MILITARY_FORMATION=2}
CityOperationTypes={BUILD=7,PARAM_UNIT_TYPE="unit",PARAM_BUILDING_TYPE="building",PARAM_DISTRICT_TYPE="district",
 PARAM_PROJECT_TYPE="project",PARAM_X="x",PARAM_Y="y",PARAM_INSERT_MODE="mode",PARAM_QUEUE_LOCATION="at",
 PARAM_QUEUE_SOURCE_LOCATION="src",PARAM_QUEUE_DESTINATION_LOCATION="dst",VALUE_APPEND=11,VALUE_REPLACE_AT=12,
 VALUE_REMOVE_AT=13,VALUE_MOVE_TO=14,VALUE_SWAP=15,MILITARY_FORMATION_TYPE="formation"}
CityOperationResults={PLOTS="plots",FAILURE_REASONS="reasons"}
local kinds={"UnitType","BuildingType","DistrictType","ProjectType"}
GameInfo.Districts={};GameInfo.Projects={}
local tables={GameInfo.Units,GameInfo.Buildings,GameInfo.Districts,GameInfo.Projects}
local catalog={}
local function register(d,index,hash,name,place)
 local t=tables[d+1]
 local row={Index=index,Hash=hash,[kinds[d+1]]=name,RequiresPlacement=place==true,IsWonder=place==true and d==1}
 t[name],t[index],t[hash]=row,row,row
 catalog[hash]={directive=d,index=index}
end
register(0,1,101,"UNIT_WARRIOR")
register(0,2,102,"UNIT_BUILDER")
register(0,3,103,"UNIT_SCOUT")
register(0,4,104,"UNIT_ARCHER")
register(1,5,105,"BUILDING_MONUMENT")
register(2,6,106,"DISTRICT_CAMPUS",true)
register(3,7,107,"PROJECT_REPAIR_OUTER_DEFENSES")
register(1,8,108,"BUILDING_PYRAMIDS",true)
function entry(hash,x,y)
 local info=catalog[hash]
 local d=info.directive
 local item={Directive=d,[kinds[d+1]]=info.index,Modifiers=0,Location={x=x or -9999,y=y or -9999}}
 if d==0 then item.MilitaryFormationType=0 end
 return item
end
orders={entry(101),entry(103),entry(104)}
q={}
city.GetBuildQueue=function()return q end
q.GetSize=function()return #orders end
q.GetAt=function(_,i)return orders[i+1] end
q.GetCurrentProductionTypeHash=function()
 if not orders[1] then return 0 end
 local head=orders[1]
 return tables[head.Directive+1][head[kinds[head.Directive+1]]].Hash
end
q.GetCurrentProductionTypeModifier=function()return orders[1] and orders[1].MilitaryFormationType or -1 end
q.HasBeenPlaced=function()return false end
canProduce=true
q.CanProduce=function(_,hash)assert(catalog[hash]);return canProduce end
Map.GetPlot=function(x,y)return {x=x,y=y,GetX=function()return x end,GetY=function()return y end,
 GetIndex=function()return y*100+x end,GetOwner=function()return 0 end,GetDistrictType=function()return -1 end} end
city.GetDistricts=function()return {Members=function()return ipairs({}) end} end
CityManager.GetOperationTargets=function()return {plots={1011}} end
CityManager.CanStartOperation=function(c,op,p,details)
 assert(c==city and op==7 and details==true and p.mode)
 if inspectOrder then inspectOrder(p) end
 return allowed,{}
end
function applyOrder(p)
 local hash=p.unit or p.building or p.district or p.project
 if p.mode==11 then table.insert(orders,entry(hash,p.x,p.y))
 elseif p.mode==12 then orders[p.dst+1]=entry(hash,p.x,p.y)
 elseif p.mode==13 then table.remove(orders,p.at+1)
 elseif p.mode==14 then table.insert(orders,p.dst+1,table.remove(orders,p.src+1))
 elseif p.mode==15 then orders[p.src+1],orders[p.dst+1]=orders[p.dst+1],orders[p.src+1]
 else error("unexpected queue mode") end
end
CityManager.RequestOperation=function(c,op,p)
 assert(c==city and op==7)
 table.insert(submissions,p)
 if not deferred then applyOrder(p) end
end
""")
    return c, GameState(c)


def call(game, line):
    command = parse_command("city queue" + line)
    return asyncio.run(getattr(server, command.tool)(make_ctx(game=game), **command.arguments))


def read(game):
    view = json.loads(call(game, " 65537"))
    assert view["status"] == "ready" and view["city_id"] == 65537 and view["capacity"] == 8, view
    assert [item["position"] for item in view["items"]] == list(range(1, len(view["items"]) + 1))
    return view["revision"], [item["item_name"] for item in view["items"]]


def edit(game, revision, order):
    action, args = order.split(" ", 1)
    return call(game, f"-{action} 65537 {args} --expect {revision}")


@pytest.mark.parametrize("order,expected,native", [
    ("append UNIT_BUILDER", "WARRIOR SCOUT ARCHER BUILDER", "p.mode==11 and p.unit==102"),
    ("replace 2 UNIT_BUILDER", "WARRIOR BUILDER ARCHER", "p.mode==12 and p.dst==1 and p.unit==102"),
    ("remove 2", "WARRIOR ARCHER", "p.mode==13 and p.at==1"),
    ("move 1 3", "SCOUT ARCHER WARRIOR", "p.mode==14 and p.src==0 and p.dst==2"),
    ("move 3 1", "ARCHER WARRIOR SCOUT", "p.mode==14 and p.src==2 and p.dst==0"),
    ("swap 1 3", "ARCHER SCOUT WARRIOR", "p.mode==15 and p.src==0 and p.dst==2"),
])
def test_full_order_and_native_indices(queue, order, expected, native):
    c, game = queue
    revision, before = read(game)
    assert before == ["UNIT_WARRIOR", "UNIT_SCOUT", "UNIT_ARCHER"]
    assert read(game)[0] == revision and c.lua.eval("#submissions") == 0
    result = edit(game, revision, order)
    assert result.outcome["status"] == "confirmed", result
    new, after = read(game)
    assert new != revision and after == ["UNIT_" + n for n in expected.split()]
    assert c.lua.eval("#submissions") == 1
    c.lua.execute("local p=submissions[1];assert(" + native + ")")
    assert edit(game, revision, order).outcome["status"] == "not_submitted"
    assert c.lua.eval("#submissions") == 1


def test_empty_queue_after_last_removal(queue):
    c, game = queue
    c.lua.execute("orders={entry(101)}")
    assert edit(game, read(game)[0], "remove 1").outcome["status"] == "confirmed"
    empty, items = read(game)
    assert items == []
    assert edit(game, empty, "append UNIT_BUILDER").outcome["status"] == "confirmed"
    assert read(game)[1] == ["UNIT_BUILDER"]


def test_nonunit_head_and_mixed_queue(queue):
    c, game = queue
    c.lua.execute("orders={entry(105),entry(106,11,10),entry(107),entry(101)}")
    assert read(game)[1] == ["BUILDING_MONUMENT", "DISTRICT_CAMPUS", "PROJECT_REPAIR_OUTER_DEFENSES", "UNIT_WARRIOR"]
    assert c.lua.eval("#submissions") == 0


@pytest.mark.parametrize("order,change", [
    ("move 2 2", ""), ("swap 3 3", ""), ("replace 1 UNIT_WARRIOR", ""), ("remove 4", ""),
    ("append UNIT_BUILDER", "allowed=false"), ("append UNIT_BUILDER", "canProduce=false"),
    ("append UNIT_BUILDER", "busy=true"), ("append UNIT_BUILDER", "city.id=131073"),
    ("append UNIT_BUILDER", "orders[3]=entry(101)"),
    ("append UNIT_BUILDER", "orders[3].MilitaryFormationType=1"),
    ("append UNIT_BUILDER", "inspectOrder=function()orders[3]=entry(101)end"),
    ("append UNIT_BUILDER", "inspectOrder=function(p)p.unit=103 end"),
    ("append DISTRICT_CAMPUS", ""), ("append BUILDING_PYRAMIDS", ""),
    ("append UNIT_BUILDER --x 11 --y 10", ""),
])
def test_refusal_or_stale_revision_never_submits(queue, order, change):
    c, game = queue
    revision, _ = read(game)
    c.lua.execute(change)
    result = edit(game, revision, order)
    assert result.outcome["status"] == "not_submitted", result
    assert c.lua.eval("#submissions") == 0 and game.pending_action_summary is None


def test_full_queue_does_not_displace_the_last_item(queue):
    c, game = queue
    c.lua.execute("for i=4,8 do orders[i]=entry(101) end")
    revision, items = read(game)
    assert len(items) == 8
    assert edit(game, revision, "append UNIT_BUILDER").outcome["status"] == "not_submitted"
    assert c.lua.eval("#submissions") == 0 and read(game)[1] == items


@pytest.mark.parametrize("action", ["append 65537 UNIT_BUILDER", "replace 65537 1 UNIT_BUILDER", "move 65537 2 1",
                                    "swap 65537 1 2", "remove 65537 2"])
def test_queue_edits_require_an_explicit_revision(action):
    with pytest.raises(CommandError):
        parse_command("city queue-" + action)


@pytest.mark.parametrize("damage", ["orders[3]=entry(103)", "orders[3].MilitaryFormationType=1", "orders[4]=entry(101)"])
def test_unknown_tail_never_reissues_after_lost_ack(queue, damage):
    c, game = queue
    revision, _ = read(game)
    c.lose_reply = True
    request = "replace 1 UNIT_BUILDER"
    assert "OUTCOME_UNKNOWN" in edit(game, revision, request)
    c.lua.execute(damage)
    assert "OUTCOME_UNKNOWN" in edit(game, revision, request)
    assert game.pending_action_summary and c.lua.eval("#submissions") == 1
    c.lua.execute("orders={entry(102),entry(103),entry(104)}")
    assert edit(game, revision, request).outcome["status"] == "confirmed"
    assert c.lua.eval("#submissions") == 1


@pytest.mark.parametrize("name", ["DISTRICT_CAMPUS", "BUILDING_PYRAMIDS"])
def test_new_site_is_part_of_the_order(queue, name):
    c, game = queue
    revision, _ = read(game)
    request = f"append {name} --x 11 --y 10"
    c.lose_reply = True
    assert "OUTCOME_UNKNOWN" in edit(game, revision, request)
    assert c.lua.eval("#submissions==1 and submissions[1].x==11 and submissions[1].y==10")
    c.lua.execute("orders[4].Location.x=12")
    assert "OUTCOME_UNKNOWN" in edit(game, revision, request)
    c.lua.execute("orders[4].Location.x=11")
    assert edit(game, revision, request).outcome["status"] == "confirmed"
    assert read(game)[1][-1] == name and c.lua.eval("#submissions") == 1


def test_duplicate_units_are_preserved_by_position(queue):
    c, game = queue
    c.lua.execute("orders={entry(101),entry(103),entry(101)}")
    revision, items = read(game)
    assert items == ["UNIT_WARRIOR", "UNIT_SCOUT", "UNIT_WARRIOR"]
    assert edit(game, revision, "remove 3").outcome["status"] == "confirmed"
    assert read(game)[1] == items[:2]
    assert c.lua.eval("#submissions==1 and submissions[1].at==2")


@pytest.mark.parametrize("change", [
    "inspectOrder=function()Cities.GetPlotPurchaseCity=function()return nil end end",
    "CityManager.GetOperationTargets=function()return {plots={1012}} end",
    "Cities.GetPlotPurchaseCity=function()return {GetID=function()return 131073 end,GetOwner=function()return 0 end} end",
])
def test_wrong_city_or_missing_target_never_submits(queue, change):
    c, game = queue
    revision, _ = read(game)
    c.lua.execute(change)
    result = edit(game, revision, "append DISTRICT_CAMPUS --x 11 --y 10")
    assert result.outcome["status"] == "not_submitted" and c.lua.eval("#submissions") == 0


def test_site_lost_after_request_is_not_confirmed(queue):
    c, game = queue
    revision, _ = read(game)
    c.lua.execute("local request=CityManager.RequestOperation;CityManager.RequestOperation=function(...)request(...); Cities.GetPlotPurchaseCity=function()return nil end end")
    request = "append BUILDING_PYRAMIDS --x 11 --y 10"
    assert "OUTCOME_UNKNOWN" in edit(game, revision, request)
    assert "OUTCOME_UNKNOWN" in edit(game, revision, request)
    assert c.lua.eval("#submissions") == 1


def test_placed_wonder_replacement_is_not_a_new_order(queue):
    c, game = queue
    c.lua.execute("orders={entry(108,11,10),entry(101)};q.HasBeenPlaced=function()return true end")
    assert edit(game, read(game)[0], "replace 1 BUILDING_PYRAMIDS").outcome["status"] == "not_submitted"
    assert c.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change,confirmed", [("", True), ("damaged=false", False), ("allowed=false", False),
                                              ("inspectOrder=function()damaged=false end", False)])
def test_hidden_repair_keeps_tail_and_checks_permission(queue, change, confirmed):
    c, game = queue
    c.lua.execute("""
canProduce=false;damaged=true
city.GetBuildings=function()return {HasBuilding=function(_,id)return id==5 end,IsPillaged=function()return damaged end}end
""" + change)
    result = edit(game, read(game)[0], "replace 1 BUILDING_MONUMENT")
    assert result.outcome["status"] == ("confirmed" if confirmed else "not_submitted")
    assert c.lua.eval("#submissions") == int(confirmed)
    assert read(game)[1][1:] == ["UNIT_SCOUT", "UNIT_ARCHER"]


def test_city_summary_exposes_multiple_orders_before_an_edit():
    from test_city_religion_majority import MajorityConn, read
    from civ_api import narrate

    cities = read(MajorityConn("""
owned[2].GetBuildQueue=function()return {
 GetSize=function()return 3 end,GetTurnsLeft=function()return 7 end,GetCurrentProductionTypeHash=function()return 321 end
}end
"""))
    text = narrate.narrate_cities(cities)
    assert "3 orders (city queue 131073)" in text
    assert text.count("city queue ") == 1


def test_finished_order_waiting_for_queue_refresh_does_not_break_the_next_read(queue):
    c, game = queue
    revision, _ = read(game)
    c.lua.execute("orders={entry(105)};q.GetCurrentProductionTypeHash=function()return 0 end")
    view = json.loads(call(game, " 65537"))
    assert view["status"] == "unknown" and view["error"] == "QUEUE_HEAD_CHANGED"
    assert edit(game, revision, "remove 1").outcome["status"] == "not_submitted"
    assert c.lua.eval("#submissions") == 0
    c.lua.execute("orders={}")
    assert read(game)[1] == []
