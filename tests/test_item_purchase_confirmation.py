"""Real MCP/GameState and generated Lua; native purchase/transport adapter only."""
from civ_api import patch_runtime
import asyncio

import pytest
from civ_api import GameState
from test_unit_readiness import ReadyConn


class PurchaseConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.lua.execute('''
GameConfiguration.IsPaused=function() return false end
Players[0].IsTurnActive=function() return true end
gold,faith,cost,allowed=600.5,500.5,100.25,true
built={};units={}
GameInfo.Units={UNIT_WARRIOR={Hash=1001,Index=11,UnitType='UNIT_WARRIOR',PurchaseYield='YIELD_GOLD'},
 UNIT_ARCHER={Hash=1002,Index=12,UnitType='UNIT_ARCHER',PurchaseYield='YIELD_GOLD'}}
GameInfo.Buildings={BUILDING_MONUMENT={Hash=2001,Index=21,BuildingType='BUILDING_MONUMENT',PurchaseYield='YIELD_GOLD'}}
GameInfo.Yields={YIELD_GOLD={Index=0,YieldType='YIELD_GOLD'},YIELD_FAITH={Index=5,YieldType='YIELD_FAITH'}}
MilitaryFormationTypes={STANDARD_MILITARY_FORMATION=0,STANDARD_FORMATION=0}
CityCommandTypes={PURCHASE=7,PARAM_UNIT_TYPE='unit',PARAM_BUILDING_TYPE='building',
 PARAM_YIELD_TYPE='yield',PARAM_MILITARY_FORMATION_TYPE='formation'}
city={id=65537,owner=0,x=10,y=10}
city.GetID=function(self) return self.id end
city.GetOwner=function(self) return self.owner end
city.GetX=function(self) return self.x end
city.GetY=function(self) return self.y end
city.GetGold=function() return {
 IsUnitFaithPurchaseEnabled=function() return true end,
 IsBuildingFaithPurchaseEnabled=function() return true end,
 GetPurchaseCost=function(_,yield,hash,formation)
 assert(yield==0 or yield==5);assert(hash==1001 or hash==1002 or hash==2001)
 if hash==2001 then assert(formation==nil) else assert(formation==0) end
 return cost end} end
city.GetBuildings=function() return {HasBuilding=function(_,index) return built[index]==true end} end
Players[0].GetTreasury=function() return {GetGoldBalance=function() return gold end} end
Players[0].GetReligion=function() return {GetFaithBalance=function() return faith end} end
Players[0].GetUnits=function() return {Members=function() return pairs(units) end} end
function newUnit(id,kind,x,y)
 local u={id=id,kind=kind,x=x,y=y,owner=0}
 u.GetID=function(self) return self.id end
 u.GetType=function(self) return self.kind end
 u.GetMilitaryFormation=function() return 0 end
 u.GetX=function(self) return self.x end
 u.GetY=function(self) return self.y end
 u.GetOwner=function(self) return self.owner end
 units[id]=u;return u
end
newUnit(196608,11,20,20)
Map={GetPlot=function(x,y) return {x=x,y=y} end,
 GetUnitsAt=function() return {GetCount=function() return 0 end} end}
Cities={GetPlotPurchaseCity=function(plot) if plot.x<15 then return city end end}
function applyPurchase(params)
 if params.yield==0 then gold=gold-cost else faith=faith-cost end
 if params.unit then newUnit(262144,params.unit==1001 and 11 or 12,10,10)
 else built[21]=true end
end
CityManager={GetCity=function(owner,id) if id==city.id%65536 then return city end end,
 CanStartCommand=function(c,command,visibility,params,failures)
  assert(c==city and command==7 and visibility==false and failures==true)
  return allowed
 end,
 RequestCommand=function(c,command,params)
  assert(c==city and command==7);table.insert(submissions,params)
  if not deferred then applyPurchase(params) end
  if fail_request then error('purchase entered then native failure') end
 end}
''')

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions') > before:
            self.lose_reply = False
            raise OSError('purchase executed; response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


def test_building_and_faith_changes_can_arrive_separately():
    conn=PurchaseConn(); state=GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.purchase_item(65537,'BUILDING','BUILDING_MONUMENT','YIELD_FAITH'))
    conn.lua.execute('built[21]=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.purchase_item(65537,'BUILDING','BUILDING_MONUMENT','YIELD_FAITH'))
    conn.lua.execute('faith=400.25')
    assert 'building:21' in asyncio.run(state.purchase_item(65537,'BUILDING','BUILDING_MONUMENT','YIELD_FAITH'))
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('setup', [
    'allowed=false', 'allowed=nil', 'gold=1', 'gold=nil', 'cost=-1', 'cost=nil',
    'city.id=131073', 'city.owner=1', 'busy=true', 'GameInfo.Units.UNIT_WARRIOR=nil',
    'CityManager.RequestCommand=nil', 'CityManager.CanStartCommand=nil',
])
def test_native_rejection_is_pre_entry_and_retires_pending(setup):
    conn=PurchaseConn(); state=GameState(conn); conn.lua.execute(setup)
    assert asyncio.run(state.purchase_item(65537,'UNIT','UNIT_WARRIOR')).startswith('Error: ITEM_PURCHASE_REFUSED|')
    assert conn.lua.eval('#submissions')==0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('args', [
    (65537,'DISTRICT','DISTRICT_CAMPUS','YIELD_GOLD'),
    (65537,'UNIT','UNIT_WARRIOR','YIELD_CULTURE'),
    (True,'UNIT','UNIT_WARRIOR','YIELD_GOLD'),
    (65537,'UNIT','UNIT_WARRIOR\";error(1)','YIELD_GOLD'),
])
def test_invalid_intent_never_submits(args):
    conn=PurchaseConn(); state=GameState(conn)
    assert 'INVALID_PURCHASE' in asyncio.run(state.purchase_item(*args))
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('change', [
    'seed=99', 'turn=42', 'city.id=131073', 'city.x=20',
    '__civmcpItemPurchase=nil', '__civmcpItemPurchase.token="other"',
    '__civmcpItemPurchase.returned=false', 'GameInfo.Units.UNIT_WARRIOR.Hash=999',
])
def test_original_scope_receipt_and_product_identity_are_required(change):
    conn=PurchaseConn(); state=GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.purchase_item(65537,'UNIT','UNIT_WARRIOR'))
    conn.lua.execute('applyPurchase(submissions[1]);'+change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.purchase_item(65537,'UNIT','UNIT_WARRIOR'))
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('change', [
    lambda row: row.replace('building:21', 'unit:21'),
    lambda row: row.replace('building:21', 'building:'),
    lambda row: row.replace('cost:100.25', 'cost:1'),
    lambda row: row.replace('500.5->400.25', '5->-95.25'),
    lambda row: row.replace('500.5->400.25', '500.5->nan'),
    lambda row: row + '\nITEM_PURCHASE_OBSERVED|other|PRODUCT_UNCONFIRMED',
])
def test_damaged_purchase_receipt_keeps_original_until_exact_effect_arrives(change):
    class ReceiptConn(PurchaseConn):
        damaged = True
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            return [part for row in rows for part in (
                change(row).splitlines() if self.damaged and row.startswith('ITEM_PURCHASE_CONFIRMED|') else [row])]

    conn = ReceiptConn()
    state = GameState(conn)
    args = (65537, 'BUILDING', 'BUILDING_MONUMENT', 'YIELD_FAITH')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.purchase_item(*args))
    assert state.pending_action_summary is not None
    conn.damaged = False
    assert 'building:21' in asyncio.run(state.purchase_item(*args))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize("tool,code,kind,name", [
    ("purchase_item", "ITEM_PURCHASE_REFUSED", "UNIT", "UNIT_APOSTLE"),
    ("set_city_production", "CANNOT_PRODUCE", "BUILDING", "BUILDING_WATER_MILL"),
])
def test_rejected_hidden_product_can_be_inspected_without_another_purchase(tool, code, kind, name):
    from civ_api import command_disposition, parse_command
    args = dict(city_id=65536, item_type=kind, item_name=name)
    guidance = command_disposition(tool, args, {}, {"code": code, "message": "unavailable"}, readonly=False)
    query = parse_command(guidance["next_command"])
    assert query.tool == "get_city_production" and query.arguments == args
    args["item_name"] = name + " --view structured"
    assert command_disposition(tool, args, {}, {"code": code, "message": ""}, readonly=False)["next_command"] == "city production 65536"


@pytest.mark.parametrize("change,expected", [
    ("city.id=131073", "city list"),
    ("GameInfo.Units.UNIT_WARRIOR=nil", "city production 65537"),
    ("gold=0", "city production 65537 --item-type UNIT --item UNIT_WARRIOR"),
])
def test_purchase_refusal_suggests_a_readable_scope(change, expected):
    from civ_api import command_disposition
    conn = PurchaseConn()
    conn.lua.execute(change)
    args = dict(city_id=65537, item_type="UNIT", item_name="UNIT_WARRIOR")
    result = asyncio.run(GameState(conn).purchase_item(**args))
    payload = {"structuredContent": {"outcome": result.outcome}}
    error = {"code": result.outcome["code"], "message": "localized"}
    guidance = command_disposition("purchase_item", args, payload, error, readonly=False)
    assert guidance["submitted"] is False and guidance["next_command"] == expected


def refuse_before_entry(setup):
    conn = PurchaseConn()
    conn.lua.execute(setup)
    game = GameState(conn)
    reply = asyncio.run(game.purchase_item(65537, "UNIT", "UNIT_WARRIOR"))
    assert conn.lua.eval("#submissions") == 0, reply
    assert reply.outcome["status"] == "not_submitted" and not game.pending_action_summary


@pytest.mark.parametrize("change", [
    "Game.GetWinningTeam=function()return 2 end",
    "Players[0].IsAlive=function()return false end",
    "busy=true",
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "city.owner=1;Players[1]=Players[0]",
    "city.x=12",
    "CityManager.GetCity=function() return nil end",
    "GameInfo.Units.UNIT_WARRIOR=GameInfo.Units.UNIT_ARCHER",
    "GameInfo.Units.UNIT_WARRIOR.Hash=1002",
    "GameInfo.Yields.YIELD_GOLD.Index=5",
    "MilitaryFormationTypes.STANDARD_MILITARY_FORMATION=2",
    "MilitaryFormationTypes.STANDARD_FORMATION=2",
    "CityCommandTypes.PURCHASE=11",
    "CityCommandTypes.PARAM_UNIT_TYPE='different'",
    "allowed=false",
])
def test_purchase_permission_cannot_change_the_command_or_target(change):
    refuse_before_entry("""
local allowedAtStart=CityManager.CanStartCommand
CityManager.CanStartCommand=function(...)
 local first=allowedAtStart(...)
 """ + change + """
 return first
end""")


@pytest.mark.parametrize("change", [
    "CityCommandTypes.PARAM_UNIT_TYPE=CityCommandTypes.PARAM_YIELD_TYPE",
    "CityCommandTypes.PARAM_MILITARY_FORMATION_TYPE=CityCommandTypes.PARAM_UNIT_TYPE",
    "GameInfo.Yields.YIELD_GOLD=GameInfo.Yields.YIELD_FAITH",
    "GameInfo.Units.UNIT_WARRIOR=GameInfo.Units.UNIT_ARCHER",
    "GameInfo.Units.UNIT_WARRIOR.Index=11.5",
    "units[196608].id=-5",
    "newUnit(300000,11,10,10).id=196608",
    "units[196608].owner=1",
])
def test_ambiguous_item_or_unit_baseline_cannot_authorize_payment(change):
    refuse_before_entry(change)


@pytest.mark.parametrize("change", ["cost=cost+25", "gold=gold-25"])
def test_sufficient_but_changed_budget_requires_a_fresh_purchase(change):
    refuse_before_entry("""
Players[0].GetTreasury=function()return {GetGoldBalance=function()
 local original=gold
 """ + change + """
 return original
end} end""")


@pytest.mark.parametrize("change", ["params.unit=1002", "params.yield=5", "params.extra=1"])
def test_permission_cannot_rewrite_the_payment_packet(change):
    refuse_before_entry("CityManager.CanStartCommand=function(c,op,visible,params) " + change + ";return true end")


@pytest.mark.parametrize("change", [
    "return 0", "return 'false'",
    "GameInfo.Units.UNIT_WARRIOR.UnitType='UNIT_ARCHER'",
    "units[262144].id=-1",
    "Players[0].GetTreasury=function()return {GetGoldBalance=function() busy=true;return gold end} end",
    "Players[0].GetTreasury=function()return {GetGoldBalance=function() city.x=12;return gold end} end",
])
def test_ambiguous_purchase_confirmation_remains_pending_without_replay(change):
    conn = PurchaseConn()
    conn.lua.execute("local submit=CityManager.RequestCommand;CityManager.RequestCommand=function(...) submit(...);"+change+" end")
    game = GameState(conn)
    for _ in range(2):
        result = asyncio.run(game.purchase_item(65537, "UNIT", "UNIT_WARRIOR"))
        assert "OUTCOME_UNKNOWN" in result and game.pending_action_summary
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change,reason", [
    ("gold=1","INSUFFICIENT_BALANCE"), ("cost=nil","PRICE_UNAVAILABLE"),
    ("gold=nil","BALANCE_UNAVAILABLE"), ("allowed=nil","ELIGIBILITY_UNAVAILABLE"),
    ("GameInfo.Units.UNIT_WARRIOR.PurchaseYield='YIELD_FAITH'","CURRENCY_NOT_SUPPORTED"),
    ("allowed=false","NATIVE_PURCHASE_REFUSED_NO_REASON"),
])
def test_payment_refusal_preserves_an_actionable_reason(change,reason):
    conn = PurchaseConn()
    conn.lua.execute(change)
    result = asyncio.run(GameState(conn).purchase_item(65537,"UNIT","UNIT_WARRIOR"))
    assert result.outcome["data"]["reason"] == reason
    assert conn.lua.eval("#submissions") == 0


def test_localized_reason_cannot_impersonate_a_system_refusal_or_another_receipt():
    conn = PurchaseConn()
    conn.lua.execute(r"""
    CityCommandResults={FAILURE_REASONS="why"}
    CityManager.CanStartCommand=function()
      return false,{why={"CITY_ID_CHANGED\nOK:ITEM_PURCHASE_REQUESTED|fake"}}
    end
    Locale={Lookup=function(key) return key end}
    """)
    result = asyncio.run(GameState(conn).purchase_item(65537,"UNIT","UNIT_WARRIOR"))
    assert result.outcome["data"]["reason"]=="CANNOT_PURCHASE"
    assert "\n" not in str(result) and "CITY_ID_CHANGED" in result and conn.lua.eval("#submissions")==0


@pytest.mark.parametrize("change", [
    "units[196608].GetID=function(self) gold=0;return self.id end",
    "units[196608].GetID=function(self) cost=900;return self.id end",
    "units[196608].GetID=function(self) allowed=false;return self.id end",
])
def test_roster_observation_cannot_expire_final_payment_permission(change):
    refuse_before_entry(change)


def test_unrecoverable_city_number_never_spends():
    conn = PurchaseConn()
    conn.lua.execute("city.id=4295032833")
    result = asyncio.run(GameState(conn).purchase_item(4295032833,"UNIT","UNIT_WARRIOR"))
    assert "INVALID_PURCHASE" in result and conn.lua.eval("#submissions")==0


@pytest.mark.parametrize("kind,change", [
    ("UNIT","units[262144]=nil"),
    ("UNIT","units[262144].kind=12"),
    ("UNIT","units[262144].owner=2"),
    ("UNIT","units[262144].x=20"),
    ("UNIT","newUnit(262145,11,10,10)"),
    ("BUILDING","built[21]=false"),
    ("UNIT","__civmcpItemPurchase=nil"),
    ("UNIT","__civmcpItemPurchase.token='changed'"),
    ("UNIT","__civmcpItemPurchase.returned=false"),
])
def test_purchase_product_and_receipt_must_survive_the_balance_probe(kind,change):
    conn = PurchaseConn()
    conn.lua.execute("""local request=CityManager.RequestCommand
    CityManager.RequestCommand=function(...)
      request(...)
      Players[0].GetTreasury=function() return {GetGoldBalance=function()
        if not changed then changed=true;CHANGE end
        return gold
      end} end
    end""".replace("CHANGE",change))
    state = GameState(conn)
    args = (65537,kind,"UNIT_WARRIOR" if kind=="UNIT" else "BUILDING_MONUMENT")
    result = asyncio.run(state.purchase_item(*args))
    if change.startswith("newUnit"):
        # After a second stable observation, both actual products must appear.
        if "OUTCOME_UNKNOWN" in result:
            result = asyncio.run(state.purchase_item(*args))
        assert "unit:262144,262145" in result
    else:
        assert "OUTCOME_UNKNOWN" in result
    assert conn.lua.eval("#submissions")==1


@pytest.mark.parametrize("change",["newUnit(262145,11,10,10)", "units[196608]=nil", "units[196608].owner=1"])
def test_payment_cannot_use_roster_from_before_last_permission_change(change):
    refuse_before_entry("""local can=CityManager.CanStartCommand
        checks=0
        CityManager.CanStartCommand=function(...)
          checks=checks+1
          if checks==2 then CHANGE end
          return can(...)
        end""".replace("CHANGE",change))


@pytest.mark.parametrize("value,reason", [
    ("true", "BUILDING_ALREADY_PRESENT"),
    ("nil", "BUILDING_PRESENCE_UNAVAILABLE"),
    ("1", "BUILDING_PRESENCE_UNAVAILABLE"),
    ("error('unreadable')", "BUILDING_PRESENCE_UNAVAILABLE"),
])
def test_existing_building_and_unknown_presence_are_distinct(value,reason):
    conn = PurchaseConn()
    conn.lua.execute("city.GetBuildings=function() return {HasBuilding=function() return "+value+" end} end")
    result = asyncio.run(GameState(conn).purchase_item(65537, "BUILDING", "BUILDING_MONUMENT"))
    assert result.outcome["data"]["reason"] == reason
    assert result.outcome["status"]=="not_submitted" and conn.lua.eval("#submissions==0 and gold==600.5")


@pytest.mark.parametrize("damage", ["err", "maybe", "overflow_id", "zero_delta", "underflow"])
def test_item_receipt_requires_consistent_fields_and_observable_payment(damage):
    from civ_api import lua

    token = "b" * 32
    row = f"ITEM_PURCHASE_CONFIRMED|{token}|65537|UNIT_WARRIOR|YIELD_GOLD|unit:262144|cost:1|balance:500->499"
    rows = {"err": [row, "ERR:COMMAND"], "maybe": [row, "MAYBE:COMMAND"],
            "overflow_id": [row.replace("262144", "4294967296")],
            "zero_delta": [row.replace("500->499", "1e20->1e20")],
            "underflow": [row.replace("cost:1", "cost:1e-999").replace("500->499", "500->500")]}[damage]
    assert lua.parse_item_purchase_confirmation(rows, token, 65537, "UNIT", "UNIT_WARRIOR", "YIELD_GOLD") is None


@pytest.mark.parametrize("tile", [True, False])
def test_positive_cost_that_cannot_change_balance_refused_before_submission(tile):
    from test_tile_purchase_confirmation import TileConn

    conn = TileConn() if tile else PurchaseConn()
    conn.lua.execute("cost=1;balance=1e20;gold=1e20")
    state = GameState(conn)
    result = asyncio.run(state.purchase_tile(65537, 11, 10) if tile else
                         state.purchase_item(65537, "UNIT", "UNIT_WARRIOR"))
    assert conn.lua.eval("#submissions") == 0, result
    assert "UNOBSERVABLE_DEBIT" in result


@pytest.mark.parametrize("level", ["1", "2", "nil", "false"])
def test_ordinary_purchase_waits_for_a_verified_standard_unit_without_rebuying(level):
    conn = PurchaseConn()
    conn.lua.execute("""
local apply=applyPurchase
level=""" + level + """
applyPurchase=function(p)
 apply(p)
 units[262144].GetMilitaryFormation=function()return level end
end
""")
    game = GameState(conn)
    for _ in range(2):
        reply = asyncio.run(game.purchase_item(65537, "UNIT", "UNIT_WARRIOR"))
        assert reply.outcome["status"] == "unknown" and game.pending_action_summary
    conn.lua.execute("level=0")
    assert asyncio.run(game.purchase_item(65537, "UNIT", "UNIT_WARRIOR")).outcome["status"] == "confirmed"
    assert conn.lua.eval("#submissions") == 1 and conn.lua.eval("gold") == 500.25
