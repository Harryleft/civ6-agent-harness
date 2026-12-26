"""Bireme and Mandekalu protection depend on the current grant and tile."""
import asyncio

import pytest

from civ_api import GameState, lua, narrate
from test_economy_json_wire import RouteConn


def protected_routes():
    conn = RouteConn()
    conn.lua.execute("""
GameInfo.UnitAbilities={
 [0]={UnitAbilityType="ABILITY_TRADER_PROTECTED_BY_MANDEKALU"},
 [8]={UnitAbilityType="ABILITY_TRADER_PROTECTED_BY_BIREME"},
 [9]={UnitAbilityType="ABILITY_OTHER"}
}
abilities={[101]={9,0},[102]={0}}
for _,u in Players[0]:GetUnits():Members() do
    u.GetAbility=function(self)
        return {GetAbilities=function() return abilities[self:GetID()] end}
    end
end
water={[0]=false,[4]=true}
Map={GetPlot=function(x,y) return {IsWater=function() return water[x] end} end}
""")
    return conn


def test_mandekalu_follows_current_trader_ability_and_land_not_the_route():
    conn = protected_routes()
    state = GameState(conn)
    for change, expected, location in [
        ("", [True, False], "(0,0)"),
        ("water[0]=true;water[4]=false", [False, True], "(4,5)"),
        ("abilities[101]={9};water[0]=false", [False, True], "(4,5)"),
        ("abilities[102]={}", [False, False], None),
    ]:
        conn.lua.execute(change)
        status = asyncio.run(state.get_trade_routes())
        assert [t.plunder_protection == "mandekalu_land" for t in status.traders] == expected
        text = narrate.narrate_trade_routes(status)
        assert text.count("Mandekalu") == sum(expected)
        if location:
            assert f"Mandekalu land protection at {location}" in text


@pytest.mark.parametrize("change", [
    "water[0]=nil", "water[0]=0", "abilities[101]=nil", "abilities[101]={[2]=0}",
    "abilities[101]={87}", "Map.GetPlot=function() error('unavailable') end",
])
def test_missing_mandekalu_evidence_leaves_trade_roster_readable(change):
    conn = protected_routes()
    conn.lua.execute(change)
    status = asyncio.run(GameState(conn).get_trade_routes())
    assert status.traders[0].plunder_protection is None
    assert "Mandekalu" not in narrate.narrate_trade_routes(status)
    assert (status.active_count, status.ghost_count) == (1, 1)


def test_legacy_trade_roster_has_unknown_mandekalu_status():
    status = lua.parse_trade_routes_response([
        'TRADE_ROUTES_JSON|{"schema_version":1,"rows":['
        '["IDLE_TRADER",42,"4,5",true],["TRADE_STATUS",1,0,0,true,0,1]]}'
    ])
    assert status.traders[0].plunder_protection is None
    assert "Mandekalu" not in narrate.narrate_trade_routes(status)

def test_bireme_and_mandekalu_apply_on_different_tiles_and_require_current_grant():
    conn = protected_routes()
    state = GameState(conn)
    conn.lua.execute("abilities={[101]={8,0},[102]={8}}")
    status = asyncio.run(state.get_trade_routes())
    assert [t.plunder_protection for t in status.traders] == ["mandekalu_land", "bireme_sea"]
    assert "Bireme sea protection at (4,5)" in narrate.narrate_trade_routes(status)
    conn.lua.execute("water[0]=true; water[4]=false")
    status = asyncio.run(state.get_trade_routes())
    assert [t.plunder_protection for t in status.traders] == ["bireme_sea", "none"]
    assert "Bireme sea protection at (0,0)" in narrate.narrate_trade_routes(status)
    conn.lua.execute("abilities[101]={0}; abilities[102]=nil")
    status = asyncio.run(state.get_trade_routes())
    assert [t.plunder_protection for t in status.traders] == ["none", None]
    assert "protection at" not in narrate.narrate_trade_routes(status)
