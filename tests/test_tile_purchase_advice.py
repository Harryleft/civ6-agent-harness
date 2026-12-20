"""Tile quote precision, native eligibility and exact purchase receipts."""
import asyncio

import pytest

from civ_api import GameState
from civ_api import narrate_purchasable_tiles
from test_tile_purchase_confirmation import TileConn


def connection():
    conn = TileConn()
    conn.lua.execute('''
Locale={Lookup=function(v)return v end}
GameInfo.Terrains={[0]={Name='Grass'}}
GameInfo.Resources={};GameInfo.Features={};GameInfo.Technologies={}
Players[0].GetTechs=function()return {}end
for _,p in pairs(plots)do
 p.GetTerrainType=function()return 0 end;p.IsHills=function()return false end
 p.GetResourceType=function()return -1 end
end
''')
    return conn


def read(conn):
    return asyncio.run(GameState(conn).get_purchasable_tiles(65537))


def test_unaffordable_and_native_refused_quotes_show_distinct_reasons():
    conn=connection();conn.lua.execute('balance=10;commandAllowed=false')
    tile=read(conn)[0]
    assert tile.can_purchase is False
    assert tile.reason=='INSUFFICIENT_GOLD'
    assert 'short 25.25' in narrate_purchasable_tiles([tile])
    conn.lua.execute('balance=120.5')
    tile=read(conn)[0]
    assert tile.reason=='NATIVE_INELIGIBLE'


def test_verified_empty_target_set_differs_from_loss_of_all_tiles():

    conn = connection()
    conn.lua.execute("eligible=false")
    assert read(conn) == []
    conn.lua.execute("eligible=true")
    execute = conn.execute_write

    async def lose_tiles(source):
        return [r for r in await execute(source) if not r.startswith("PTILE|")]

    conn.execute_write = lose_tiles
    with pytest.raises(ValueError):
        read(conn)


@pytest.mark.parametrize("field,bad", [
    (1, "12,10"), (1, "-1,10"), (2, "nan"), (2, "-1"), (2, "121"), (2, "?"),
    (6, "inf"), (6, "200"), (7, "false"), (7, "1"), (8, "INSUFFICIENT_GOLD"),
    (8, "OTHER"), (8, "ELIGIBLE|extra"),
])
def test_corrupted_tile_quote_cannot_certify_purchase(field, bad):
    conn = connection()
    execute = conn.execute_write

    async def corrupt(source):
        rows = await execute(source)
        fields = rows[0].split("|")
        fields[field] = bad
        rows[0] = "|".join(fields)
        return rows

    conn.execute_write = corrupt
    with pytest.raises(ValueError):
        read(conn)


@pytest.mark.parametrize("change", [
    "plots[11].owner=1", "plots[11].index=12", "plots[11].x=10",
])
def test_native_tile_target_requires_matching_unowned_plot(change):
    conn = connection()
    conn.lua.execute(change)
    assert str(read(conn)).startswith("ERR:TARGETS_UNKNOWN")


@pytest.mark.parametrize("setup,reason", [
    ("cost=nil", "OBSERVATION_UNAVAILABLE"), ("commandAllowed=nil", "OBSERVATION_UNAVAILABLE"),
    ("balance=cost", "ELIGIBLE"), ("balance=0", "INSUFFICIENT_GOLD"),
])
def test_uncertain_native_tile_price_is_distinct_from_insufficient_gold(setup, reason):
    conn = connection()
    conn.lua.execute(setup)
    assert {q.reason for q in read(conn)} == {reason}


@pytest.mark.parametrize("damage", [
    "eligible=false", "cost=90", "balance=50", "plots[11].owner=2", "city.x=9",
    "commandAllowed=false", "busy=true",
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "Game.IsAllowStrategicCommands=function()return false end",
])
def test_tile_batch_does_not_advertise_permission_after_late_change(damage):
    conn = connection()
    conn.lua.execute("""
local checks=0
CityManager.CanStartCommand=function()
 checks=checks+1
 local allowed=commandAllowed
 if checks==2 then """+damage+""" end
 return allowed
end
""")
    result = read(conn)
    assert isinstance(result, str) and result.startswith("ERR:"), result
    assert conn.lua.eval("#submissions")==0


def test_coordinate_lookup_cannot_alias_another_tile_with_the_same_index():
    conn = connection()
    conn.lua.execute("""
local lookup=Map.GetPlot
Map.GetPlot=function(x,y)
 if x~=11 then return lookup(x,y) end
 return setmetatable({x=13},{__index=plots[11]})
end
""")
    assert str(read(conn)).startswith("ERR:TARGETS_UNKNOWN")


@pytest.mark.parametrize("second", ["{12,11}", "{12,12}", "{12,13}"])
def test_membership_comparison_ignores_order_but_not_duplicates_or_replacement(second):
    conn = connection()
    conn.lua.execute("""
local calls=0
CityManager.GetCommandTargets=function()
 calls=calls+1
 return {plots=calls==1 and {11,12} or """ + second + """}
end
""")
    result = read(conn)
    if second == "{12,11}":
        assert [(t.x,t.y) for t in result] == [(11,10),(12,10)]
    else:
        assert str(result).startswith("ERR:TARGETS_UNKNOWN")
