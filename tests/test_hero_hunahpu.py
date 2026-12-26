"""Hero Twins through GameState and Lua 5.1 with offline native observations."""
import asyncio

import pytest

from civ_api import GameState, narrate
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_trader_confirmation import TraderConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def twins():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_HERO_HUNAHPU';unitInfo.RangedCombat=0;unitInfo.Range=0
unit.GetCombat=function() return 76 end
UnitPropertyKeys={LifespanRemaining='remaining'}
unit.GetProperty=function(_,key) if key=='remaining' then return lifespan end end
""")
    return conn


def test_twins_lifespan_is_observed_separately_from_action_charges():
    conn = twins()
    state = state_for(conn)
    for remaining in (9, 1, 0, None, -1, "bad"):
        conn.lua.globals().lifespan = remaining
        hero, = asyncio.run(state.get_units())
        expected = remaining if remaining in (9, 1, 0) else None
        assert hero.lifespan_remaining == expected
        assert hero.action_charges is None
        for compact in (True, False):
            text = narrate.narrate_units([hero], compact=compact)
            assert f'lifespan:{expected if expected is not None else "unknown"}' in text


@pytest.mark.parametrize("strength", [76, None])
def test_twins_melee_receipt_never_substitutes_initial_strength(strength):
    conn = twins()
    if strength is None:
        conn.lua.execute("unit.GetCombat=nil")
    state = state_for(conn)
    hero, = asyncio.run(state.get_units())
    assert hero.targets and hero.combat_strength == strength
    result = asyncio.run(state.attack_unit(hero.unit_id, 19, 16))
    assert f'|your HP:100 CS:{strength or "unknown"}|' in result
    assert "damage dealt:5" in result and len(conn.operations) == 1


def test_disappearance_alone_does_not_prove_a_resurrection():
    conn = twins()
    conn.lua.execute("""
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 send(...);Players[2].GetUnits=function() return {Members=function() return pairs({}) end} end
end
""")
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert "MELEE_ATTACK|" in result and "elimination unconfirmed" in result
    assert len(conn.operations) == 1


def transfer():
    conn = TraderConn()
    conn.lua.execute("""
GameInfo.Units[5]={UnitType='UNIT_HERO_HUNAHPU'}
GameInfo.HeroClasses={[7]=GameInfo.Units[5]}
units[196608].GetHeroClassType=function() return 7 end
""")
    return conn


def test_twins_delayed_transfer_rechecks_without_resubmission():
    conn = transfer()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.teleport_to_city(196608, 20, 20))
    conn.lua.execute("applyTrader(submissions[1].op,submissions[1].params)")
    assert asyncio.run(state.teleport_to_city(196608, 20, 20)).startswith("TELEPORTED|")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "allowed=false", "domestic.owner=1", "GameInfo.HeroClasses=nil",
    "GameInfo.Units[5].UnitType='UNIT_WARRIOR'",
])
def test_twins_transfer_requires_native_eligibility_and_never_allows_trade(change):
    conn = transfer()
    state = GameState(conn)
    assert asyncio.run(state.make_trade_route(196608, 30, 30)).outcome["status"] == "not_submitted"
    conn.lua.execute(change)
    assert asyncio.run(state.teleport_to_city(196608, 20, 20)).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0
