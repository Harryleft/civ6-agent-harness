"""Quote, display and purchase through GameState with a native Lua 5.1 adapter."""
import asyncio

import pytest

from civ_api import narrate, server
from civ_api import GameState
from test_item_purchase_confirmation import PurchaseConn
from test_server import make_ctx


class QuoteConn(PurchaseConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
Map.GetPlot=function(x,y)
 return {x=x,y=y,GetX=function()return x end,GetY=function()return y end,GetOwner=function()return city:GetOwner() end}
end
local warrior=GameInfo.Units.UNIT_WARRIOR
warrior.Cost=40;warrior.PurchaseYield='YIELD_GOLD'
local apostle={Hash=1003,Index=13,UnitType='UNIT_APOSTLE',Cost=200,MustPurchase=1,PurchaseYield='YIELD_FAITH'}
GameInfo.Units.UNIT_APOSTLE=apostle
local monument=GameInfo.Buildings.BUILDING_MONUMENT;monument.Cost=60;monument.PurchaseYield='YIELD_GOLD'
function rows(values)
 return setmetatable(values,{__call=function()
  local i=0;return function() i=i+1;return values[i] end
 end})
end
GameInfo.Units=rows({warrior,apostle})
GameInfo.Units.UNIT_WARRIOR=warrior;GameInfo.Units.UNIT_APOSTLE=apostle
GameInfo.Units[11]=warrior;GameInfo.Units[13]=apostle
GameInfo.Buildings=rows({monument});GameInfo.Buildings.BUILDING_MONUMENT=monument
GameInfo.Buildings.BUILDING_TEMPLE={Index=23,BuildingType='BUILDING_TEMPLE'}
GameInfo.Unit_BuildingPrereqs=rows({{Unit='UNIT_APOSTLE',PrereqBuilding='BUILDING_TEMPLE'}})
GameInfo.Districts=rows({});GameInfo.Projects=rows({})
Locale={Lookup=function(value) return ({LOC_NEEDS_TEMPLE='需要寺庙|未建造;100%[NEWLINE]请核对'})[value] or value end}
CityCommandResults={FAILURE_REASONS='failures'}
CityOperationTypes={BUILD=8,PARAM_UNIT_TYPE='unit',PARAM_BUILDING_TYPE='building',PARAM_INSERT_MODE='insert',VALUE_EXCLUSIVE=1}
purchaseOnly=false;hasTemple=true;faithWarrior=false;nativeUnknown=false;priceUnknown=false
city.GetBuildQueue=function() return {
 GetSize=function()return 0 end, CanProduce=function(_,hash) return not (purchaseOnly and hash==1003) end,
 GetTurnsLeft=function() return 3 end,GetProductionCost=function() return 60 end} end
city.GetDistricts=function() return {Members=function() return pairs({}) end} end
city.GetBuildings=function() return {HasBuilding=function(_,index) if index==23 then return hasTemple end;return built[index]==true end,
 IsPillaged=function() return false end} end
city.GetGold=function() return {
 IsUnitFaithPurchaseEnabled=function() return faithWarrior end,
 IsBuildingFaithPurchaseEnabled=function() return faithWarrior end,
 GetPurchaseCost=function(_,yield,hash,formation)
 if hash==2001 then assert(formation==nil) else assert(formation==0) end
 if priceUnknown then error('price unavailable') end
 if yield==5 then return 115 end
 if hash==1003 then return 775 end
 return 100.25 end} end
Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function() return 4 end} end
CityManager.CanStartOperation=function() return true end
CityManager.CanStartCommand=function(c,command,visibility,params,failures)
 if nativeUnknown then error('native eligibility unavailable') end
 local supported=(params.unit==1003 and params.yield==5) or
    (params.unit~=1003 and (params.yield==0 or faithWarrior))
 if visibility then return supported end
 if params.unit==1003 and not hasTemple then return false,{failures={'LOC_NEEDS_TEMPLE'}} end
 return supported and allowed
end
function applyPurchase(params)
 local price=city:GetGold():GetPurchaseCost(params.yield,params.unit or params.building,params.formation)
 if params.yield==0 then gold=gold-price else faith=faith-price end
 if params.unit then newUnit(262144,params.unit==1003 and 13 or 11,10,10)
 else built[21]=true end
end
''')


def options(conn, **kwargs):
    return asyncio.run(GameState(conn).list_city_production(65537, **kwargs))


@pytest.mark.parametrize('kind,name,currency',[
    ('UNIT','UNIT_WARRIOR','YIELD_GOLD'),('UNIT','UNIT_WARRIOR','YIELD_FAITH'),
    ('UNIT','UNIT_APOSTLE','YIELD_FAITH'),('BUILDING','BUILDING_MONUMENT','YIELD_GOLD'),
    ('BUILDING','BUILDING_MONUMENT','YIELD_FAITH'),
])
def test_quote_matches_exact_deduction_and_other_currency_is_unchanged(kind,name,currency):
    conn=QuoteConn();conn.lua.execute('faithWarrior=true')
    game=GameState(conn)
    before=(conn.lua.eval('gold'),conn.lua.eval('faith'))
    item=asyncio.run(game.list_city_production(65537,kind,name))[0]
    quote=next(q for q in item.purchases if q.currency==currency)
    assert quote.can_purchase is True
    assert conn.lua.eval('#submissions')==0
    result=asyncio.run(game.purchase_item(65537,kind,name,currency))
    assert result.startswith('PURCHASED|'),result
    index=0 if currency=='YIELD_GOLD' else 1
    after=(conn.lua.eval('gold'),conn.lua.eval('faith'))
    assert before[index]-after[index]==quote.cost
    assert before[1-index]==after[1-index]
    assert conn.lua.eval('#submissions')==1 and game.pending_action_summary is None


def test_native_reason_survives_delimiters_localization_and_read_only_mcp():
    conn=QuoteConn();conn.lua.execute('hasTemple=false')
    game=GameState(conn)
    result=asyncio.run(server.get_city_production(make_ctx(game=game),65537,'UNIT','UNIT_APOSTLE'))
    assert 'LOC_NEEDS_TEMPLE' in result and '需要寺庙|未建造;100%' in result
    assert 'PREREQUISITE_BUILDINGS_ABSENT: BUILDING_TEMPLE' in result
    assert 'cannot buy' in result and conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('setup',[
    'nativeUnknown=true', 'priceUnknown=true',
    'Players[0].GetReligion=function() return {} end',
])
def test_unavailable_native_facts_never_become_purchase_permission(setup):
    conn=QuoteConn();conn.lua.execute(setup)
    item=options(conn,item_type='UNIT',item_name='UNIT_APOSTLE')[0]
    assert item.purchases[1].can_purchase is None
    assert 'eligibility unknown' in narrate.narrate_city_production([item])
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('kwargs',[{'item_type':'UNIT'}, {'item_name':'UNIT_APOSTLE'},
    {'item_type':'PROJECT','item_name':'P'}, {'item_type':'UNIT','item_name':'bad";lua()'}])
def test_invalid_target_query_is_rejected_before_io(kwargs):
    class NoIO:
        async def execute_write(self,*args):pytest.fail('Invalid query reached game')
    with pytest.raises(ValueError):asyncio.run(GameState(NoIO()).list_city_production(65537,**kwargs))


def test_zero_price_and_negative_balance_are_observed_without_rounding():
    conn=QuoteConn();conn.lua.execute('city.GetGold=function() return {GetPurchaseCost=function() return 0 end} end')
    quote=options(conn,item_type='UNIT',item_name='UNIT_WARRIOR')[0].purchases[0]
    assert quote.cost==0 and quote.can_purchase is True
    assert 'gold 0 [can buy' in narrate.narrate_city_production(options(conn))
    conn.lua.execute('gold=-3.5')
    quote=options(conn,item_type='UNIT',item_name='UNIT_WARRIOR')[0].purchases[0]
    assert quote.balance==-3.5 and quote.can_purchase is False


def test_trader_capacity_is_shared_with_pre_submit_and_never_spends():
    conn=QuoteConn();conn.lua.execute('''
 local trader=GameInfo.Units.UNIT_WARRIOR
 trader.UnitType='UNIT_TRADER';GameInfo.Units.UNIT_TRADER=trader
 Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function() return 1 end} end
 ''')
    item=options(conn,item_type='UNIT',item_name='UNIT_TRADER')[0]
    assert item.can_produce is False
    assert all(q.can_purchase is False for q in item.purchases)
    assert 'TRADER_CAPACITY_REACHED (1/1)' in item.purchases[0].reasons
    assert 'TRADER_CAPACITY_REACHED' in asyncio.run(GameState(conn).purchase_item(65537,'UNIT','UNIT_TRADER'))
    assert conn.lua.eval('#submissions')==0 and conn.lua.eval('gold')==600.5


def test_legacy_price_does_not_claim_eligibility_and_repair_remains_distinct():
    from civ_api import parse_city_production_response
    data=parse_city_production_response(['UNIT|UNIT_WARRIOR|40|2|100',
                                        'BUILDING|BUILDING_MONUMENT|0|1|-1|REPAIR'])
    text=narrate.narrate_city_production(data)
    assert 'legacy price only' in text and 'eligibility unknown' in text
    assert '[REPAIR]' in text and data[1].purchases==[]


def test_failed_default_candidate_scan_is_not_an_empty_available_list():
    conn=QuoteConn();conn.lua.execute('''
 nativeUnknown=true
 city.GetBuildQueue=function() return {CanProduce=function() error('read failed') end} end
 ''')
    with pytest.raises(ValueError,match='PRODUCTION_OPTIONS_INCOMPLETE'):options(conn)
    # A targeted read can still report independently known purchase facts.
    conn.lua.execute('nativeUnknown=false')
    item=options(conn,item_type='UNIT',item_name='UNIT_WARRIOR')[0]
    assert item.can_produce is None and item.purchases[0].can_purchase is True


def test_unit_faith_eligibility_never_consults_building_rules():
    conn = QuoteConn()
    conn.lua.execute("""
local native = city.GetGold
city.GetGold = function(...)
    local gold = native(...)
    gold.IsUnitFaithPurchaseEnabled = function() return false end
    gold.IsBuildingFaithPurchaseEnabled = function() error('unit hash is not a building') end
    return gold
end
""")
    item = asyncio.run(GameState(conn).list_city_production(65537, "UNIT", "UNIT_WARRIOR"))[0]
    quote = next(q for q in item.purchases if q.currency == "YIELD_FAITH")
    assert quote.can_purchase is False
    assert "CURRENCY_NOT_SUPPORTED" in quote.reasons


def test_filtered_pillaged_building_keeps_native_repair_identity():
    conn = QuoteConn()
    conn.lua.execute("""
built[21]=true
local getBuildings=city.GetBuildings
city.GetBuildings=function()
 local b=getBuildings(); b.IsPillaged=function(_,index) return index==21 end; return b
end
""")
    full = [row for row in options(conn) if row.item_name == 'BUILDING_MONUMENT']
    exact, = options(conn, item_type='BUILDING', item_name='BUILDING_MONUMENT')
    assert len(full) == 1 and full[0].is_repair
    assert exact.is_repair and exact.can_produce


@pytest.mark.parametrize('allowed', ['0', '"false"', 'nil', 'false'])
def test_pillaged_does_not_imply_can_queue(allowed):
    conn = QuoteConn()
    conn.lua.execute("""
built[21]=true
local b=city:GetBuildings()
b.IsPillaged=function(_,index) return index==21 end
city.GetBuildings=function() return b end
CityManager.CanStartOperation=function() return """ + allowed + " end")
    if allowed == 'false':
        repair, = [o for o in options(conn) if o.is_repair]
        assert repair.can_produce is False and repair.turns is None
    else:
        with pytest.raises(ValueError, match="PRODUCTION_OPTIONS_INCOMPLETE"):
            options(conn)
    exact, = options(conn, item_type="BUILDING", item_name="BUILDING_MONUMENT")
    assert exact.is_repair and exact.can_produce is (False if allowed == 'false' else None)
    assert "queue to fix" not in narrate.narrate_city_production([exact])


@pytest.mark.parametrize("suffix", [
    "UNIT|UNIT_WARRIOR|40|2|-1|REPAIR", "DISTRICT|DISTRICT_CAMPUS|40|2|-1|REPAIR",
    "DISTRICT|DISTRICT_CAMPUS|40|2|-1|REPAIR|-1,4", "BUILDING|BUILDING_BANK|40|2|-1|REPAIR|2,3",
    "BUILDING|BUILDING_BANK|40|2|110|REPAIR",
])
def test_repair_row_must_match_the_native_repair_kind_tile_and_payment(suffix):
    from civ_api import parse_city_production_response
    kind, name = suffix.split("|")[:2]
    with pytest.raises(ValueError):
        parse_city_production_response(["REPAIRS:", suffix, f"PRODUCTION_FACTS|{kind}|{name}|80|40",
                                        "PRODUCTION_COUNT|65537|1"], expected_city=65537)


def test_blocked_trader_still_reports_live_cost_and_zero_investment():
    conn = QuoteConn()
    conn.lua.execute("""
local trader=GameInfo.Units.UNIT_WARRIOR
trader.UnitType='UNIT_TRADER';GameInfo.Units.UNIT_TRADER=trader
Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function()return 1 end} end
local q=city:GetBuildQueue()
q.GetUnitCost=function()return 57 end
q.GetUnitProgress=function()return 0 end
city.GetBuildQueue=function()return q end
""")
    item, = options(conn, item_type="UNIT", item_name="UNIT_TRADER")
    text = narrate.narrate_city_production([item])
    assert item.can_produce is False and "production unavailable" in text
    assert "current cost 57" in text and "invested 0" in text and "static base 40" in text


@pytest.mark.parametrize("bad", ["1.5", "0/0", "math.huge", "nil", "-1"])
def test_unknown_trade_capacity_never_grants_trader_quotes_or_purchase(bad):
    conn = QuoteConn()
    conn.lua.execute("""
local trader=GameInfo.Units.UNIT_WARRIOR
trader.UnitType='UNIT_TRADER';GameInfo.Units.UNIT_TRADER=trader
Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function()return BAD end} end
""".replace("BAD", bad))
    item, = options(conn, item_type="UNIT", item_name="UNIT_TRADER")
    assert item.can_produce is None and item.turns is None
    assert item.purchases[0].can_purchase is None
    assert "TRADER_CAPACITY_UNAVAILABLE" in asyncio.run(GameState(conn).purchase_item(65537, "UNIT", "UNIT_TRADER"))
    assert conn.lua.eval("#submissions") == 0 and conn.lua.eval("gold") == 600.5


def test_purchase_only_candidate_survives_missing_visibility_when_eligible():
    conn = QuoteConn()
    conn.lua.execute("""
purchaseOnly=true
local command=CityManager.CanStartCommand
CityManager.CanStartCommand=function(c,op,visibility,params,...)
 if visibility and params.unit==1003 then return nil end
 return command(c,op,visibility,params,...)
end
""")
    exact, = options(conn, item_type="UNIT", item_name="UNIT_APOSTLE")
    assert exact.purchases[1].can_purchase and exact.purchases[1].visible is None
    assert exact in options(conn)


@pytest.mark.parametrize("model", ["COST_PROGRESSION_PREVIOUS_COPIES", "NO_COST_PROGRESSION",
                                    "COST_PROGRESSION_GAME_PROGRESS"])
def test_purchase_quote_carries_native_cost_model(model):
    conn = QuoteConn()
    conn.lua.globals().GameInfo.Units.UNIT_WARRIOR.CostProgressionModel = model
    item, = options(conn, item_type="UNIT", item_name="UNIT_WARRIOR")
    assert item.purchase_cost_model == model
