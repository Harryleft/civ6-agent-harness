"""Issued contracts, consumable stocks, and visible plot facts have different meanings."""
import json

import pytest

from civ_api import lua, narrate
from test_deal_inventory import egypt, read
from test_public_reports import engine


def test_native_lease_is_not_a_new_resource_offer():
    conn = egypt()
    conn.lua.execute("""
Game.GetCurrentGameTurn=function()return 232 end
DealItemSubTypes={NONE=-1};DealItemTypes.GOLD=10
GameInfo.Resources[20]={Index=20,ResourceType="RESOURCE_JADE"}
GameInfo.Resources[29]={Index=29,ResourceType="RESOURCE_TEA"}
local function term(owner,index,duration)
 return {GetType=function()return 3 end,GetFromPlayerID=function()return owner end,
 GetValueType=function()return index end,GetAmount=function()return 1 end,
 GetDuration=function()return duration end,GetEnactedTurn=function()return 231 end}
end
DealManager.GetPlayerDeals=function(me,id)
 assert(me==0 and id==2)
 return {{FindItemsByType=function(_,kind,sub,owner)
  if kind==3 and owner==0 then return {term(0,20,30)} end
  if kind==3 then return {term(2,29,30),term(2,3,0)} end
 end}}
end
""")
    report = narrate.narrate_deal_options(read(conn))
    assert "Import from player 2: RESOURCE_TEA x1 (from T231, 29 turns left)" in report
    assert "Export to player 2: RESOURCE_JADE x1" in report
    assert "Import from player 2: RESOURCE_NITER" not in report
    conn.lua.execute("GameInfo.Resources[29].Index=30")
    assert "Resource contracts unknown" in narrate.narrate_deal_options(read(conn))


STOCK = """
local resource={Index=45,ResourceType='RESOURCE_OIL',ResourceClassType='RESOURCECLASS_STRATEGIC'}
GameInfo.Resources=function()return coroutine.wrap(function()coroutine.yield(resource)end)end
imports=0
res={IsResourceVisible=function()return true end,GetResourceAmount=function()return 25 end,
 GetResourceStockpileCap=function()return 25 end,GetReservedResourceAmount=function()return 1 end,
 GetResourceAccumulationPerTurn=function()return 0 end,GetBonusResourcePerTurn=function()return 0 end,
 GetResourceImportPerTurn=function()imports=imports+1;return imports==1 and 6 or 8 end,
 GetUnitResourceDemandPerTurn=function()return 0 end,GetPowerResourceDemandPerTurn=function()return 0 end}
Players[0].GetResources=function()return res end
Players[0].GetCities=function()return {Members=function()return ipairs({})end}end
Map={GetGridSize=function()return 0,0 end}
"""


def stocks(full, extra=""):
    vm, output = engine(STOCK + extra)
    vm.execute(lua.build_empire_resources_query() if full else lua.build_stockpile_query())
    return lua.parse_empire_resources_response(output)[0] if full else lua.parse_stockpile_response(output)


def test_income_and_import_share_the_same_native_observation():
    stock, = stocks(True)
    assert stock.imported == stock.per_turn == 6


@pytest.mark.parametrize("full", [True, False])
def test_reserve_is_not_demand_or_an_adjustment_to_gross(full):
    stock, = stocks(full)
    assert stock.reserved == 1 and stock.amount == 25 and stock.demand == 0
    assert "reserved for production 1" in narrate.narrate_empire_resources([stock], [], [], {})
    assert stocks(full, "res.GetReservedResourceAmount=nil")[0].reserved is None


@pytest.mark.parametrize("full", [True, False])
def test_lua_numbers_do_not_convert_strings_to_supply(full):
    with pytest.raises(ValueError):
        stocks(full, "res.GetResourceAccumulationPerTurn=function()return '6' end")


def parse(*rows):
    return lua.parse_empire_resources_response(["EMPIRE_JSON|" + json.dumps(dict(schema_version=1, rows=rows))])


OIL = ["STOCKPILE", "OIL", 25, 25, 6, 0, 6]
TILE = ["NEARBY", "TEA", "luxury", 2, 6, "Town", 3]
DETAIL = ["RESOURCE_DETAIL", "nearby", 2, 6, 1, True, "IMPROVEMENT_PLANTATION", False, "UNIT_BUILDER"]


@pytest.mark.parametrize("rows", [
    [OIL[:-1]], [["STOCKPIEL", *OIL[1:]]], [OIL, OIL],
    [["STOCKPILE", "COAL", True, 25, 0, 0, 0]],
    [["LUXURY_OWNED", "TEA", 1.5]], [["LUXURY_OWNED", "TEA", 2], ["LUXURY_OWNED", "TEA", 1]],
    [TILE, DETAIL, DETAIL], [TILE], [DETAIL],
    [TILE, DETAIL, ["OWNED", "OIL", "strategic", False, 2, 6],
     ["RESOURCE_DETAIL", "owned", 2, 6, 0, True, "NONE", False, "UNIT_BUILDER"]],
    [TILE, [*DETAIL[:5], False, *DETAIL[6:]]],
    [TILE, [*DETAIL[:6], "NONE", True, "UNIT_BUILDER"]],
    [TILE, [*DETAIL[:4], 99, *DETAIL[5:]]],
    [[*TILE[:-1], 6], DETAIL],
])
def test_resource_scan_rejects_untrustworthy_facts(rows):
    with pytest.raises(ValueError):
        parse(*rows)


@pytest.mark.parametrize("rows", [[], ["STOCKPILE|OIL|25|25|6|0"], ["unrelated"]])
def test_incomplete_snapshot_cannot_prove_no_resources(rows):
    with pytest.raises(ValueError):
        lua.parse_stockpile_response(rows)


def test_complete_empty_stock_and_truncated_stock_have_distinct_results():
    assert lua.parse_stockpile_response(['STOCKPILE_JSON|{"schema_version":2,"rows":[],"row_count":0}']) == []
    with pytest.raises(ValueError):
        lua.parse_stockpile_response(['STOCKPILE_JSON|{"schema_version":2,"rows":[],"row_count":1}'])
