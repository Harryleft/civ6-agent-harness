"""Sun Wukong in Heroes & Legends, using generated Lua in an offline runtime."""
import asyncio

import pytest

from civ_api import GameState, narrate
from test_trader_confirmation import TraderConn
from test_unit_upgrade_hint import UpgradeHintConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def test_wukong_lifespan_is_current_and_separate_from_charges():
    conn = UpgradeHintConn("""
allowed=false
GameInfo.Units[21]={UnitType='UNIT_HERO_WUKONG'}
UnitPropertyKeys={LifespanRemaining='remaining'}
unit.GetProperty=function(_,key) assert(key=='remaining');return life end
""")
    state = GameState(conn)
    for value in (17, 16, 0, None, -1, '17'):
        conn.lua.globals().life = value
        hero, = asyncio.run(state.get_units())
        expected = value if value in (17, 16, 0) else None
        assert hero.lifespan_remaining == expected
        assert hero.action_charges is None and hero.build_charges == 0
        for compact in (False, True):
            line = narrate.narrate_units([hero], compact=compact)
            assert f"lifespan:{expected if expected is not None else 'unknown'}" in line


@pytest.fixture
def wukong():
    conn = TraderConn()
    conn.lua.execute("""
hero=units[196608]
GameInfo.Units[5]={UnitType='UNIT_HERO_WUKONG',MakeTradeRoute=false}
GameInfo.HeroClasses={[7]={UnitType='UNIT_HERO_WUKONG'},[8]={UnitType='UNIT_HERO_ARTHUR'}}
hero.class=7
hero.GetHeroClassType=function(self) return self.class end
mode=InterfaceModeTypes.TELEPORT_TO_CITY
""")
    return conn


@pytest.mark.parametrize("hero", "ANANSI ARTHUR BEOWULF HERCULES HIMIKO HIPPOLYTA HUNAHPU OYA MAUI MULAN SINBAD WUKONG".split())
def test_all_heroes_transfer_without_trade_or_resubmission(wukong, hero):
    wukong.lua.execute(f"GameInfo.Units[5].UnitType='UNIT_HERO_{hero}';GameInfo.HeroClasses[7].UnitType=GameInfo.Units[5].UnitType")
    state = GameState(wukong)
    assert asyncio.run(state.make_trade_route(196608, 30, 30)).outcome["status"] == "not_submitted"
    wukong.lua.execute("deferred=true")
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.teleport_to_city(196608, 20, 20))
    wukong.lua.execute("applyTrader(submissions[1].op,submissions[1].params)")
    result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert result.startswith("TELEPORTED|") and "|at:20,20|" in result
    assert wukong.lua.eval("#submissions==1 and submissions[1].op==20 and activeCount()==0")
    assert wukong.lua.eval("mode==InterfaceModeTypes.SELECTION")


@pytest.mark.parametrize("change", [
    "allowed=false", "domestic.owner=1", "hero.class=8", "hero.GetHeroClassType=nil",
    "UnitManager.CanStartOperation=function() hero.class=8;return true end",
])
def test_wukong_rejects_invalid_transfers(wukong, change):
    wukong.lua.execute(change)
    result = asyncio.run(GameState(wukong).teleport_to_city(196608, 20, 20))
    assert result.outcome["status"] == "not_submitted"
    assert wukong.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "units[196608]=nil", "hero.class=8", "turn=turn+1", "hero.id=262144",
])
def test_wukong_disappearance_or_replacement_cannot_prove_arrival(wukong, change):
    state = GameState(wukong)
    wukong.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.teleport_to_city(196608, 20, 20))
    wukong.lua.execute("applyTrader(submissions[1].op,submissions[1].params);" + change)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert wukong.lua.eval("#submissions") == 1


def test_recall_requires_a_new_wukong_and_faith_spend():
    from test_item_purchase_confirmation import PurchaseConn

    conn = PurchaseConn()
    conn.lua.execute("""
local hero=GameInfo.Units.UNIT_ARCHER
GameInfo.Units.UNIT_ARCHER=nil
hero.UnitType='UNIT_HERO_WUKONG';hero.PurchaseYield='YIELD_FAITH'
GameInfo.Units[hero.UnitType]=hero
deferred=true
""")
    state = GameState(conn)
    args = (65537, "UNIT", "UNIT_HERO_WUKONG", "YIELD_FAITH")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.purchase_item(*args))
    conn.lua.execute("faith=faith-cost")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.purchase_item(*args))
    conn.lua.execute("newUnit(262144,GameInfo.Units.UNIT_HERO_WUKONG.Index,10,10)")
    result = asyncio.run(state.purchase_item(*args))
    assert result.startswith("PURCHASED|UNIT_HERO_WUKONG|") and "unit:262144" in result
    assert conn.lua.eval("#submissions==1 and submissions[1].yield==GameInfo.Yields.YIELD_FAITH.Index")


def test_new_turn_transfer_lost_ack_points_to_unit_readback(wukong):
    state = GameState(wukong)
    wukong.lua.execute("allowed=false")
    assert asyncio.run(state.teleport_to_city(196608, 20, 20)).outcome["status"] == "not_submitted"
    wukong.lua.execute("turn=turn+1;allowed=true")
    wukong.lose_reply = True
    result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    if "OUTCOME_UNKNOWN" in result:
        assert "get_units" in result and "get_trade_routes" not in result
        result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert result.startswith("TELEPORTED|") and wukong.lua.eval("#submissions") == 1
