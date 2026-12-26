"""Mulan's native stats, ranged combat and city transfer in offline Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, narrate_units
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_trader_confirmation import TraderConn


def test_mulan_refreshes_lifespan_fortification_and_strength_without_commands():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_HERO_MULAN'
UnitPropertyKeys={LifespanRemaining=7}
life,fort,turn=11,0,113
Game.GetCurrentGameTurn=function() return turn end
unit.GetProperty=function(_,key) assert(key==7);return life end
unit.GetFortifyTurns=function() return fort end
unit.GetCombat=function() return cs end
unit.GetRangedCombat=function() return rs end
cs,rs=52,61
""")
    state = state_for(conn)
    first, = asyncio.run(state.get_units())
    assert (first.lifespan_remaining, first.fortify_turns, first.combat_strength) == (11, 0, 52)
    conn.lua.execute("turn,life,fort,cs,rs=114,10,2,53,62")
    current, = asyncio.run(state.get_units())
    assert (current.lifespan_remaining, current.fortify_turns, current.ranged_strength) == (10, 2, 62)
    assert "fortify turns:2" in narrate_units([current], compact=True)
    conn.lua.execute("life=0;unit.GetFortifyTurns=function() error('unknown') end")
    text = narrate_units(asyncio.run(state.get_units()))
    assert "lifespan:0" in text and "fortify turns:unknown" in text
    conn.lua.execute("UnitPropertyKeys=nil")
    assert "lifespan:unknown" in narrate_units(asyncio.run(state.get_units()))
    assert not conn.operations


def test_mulan_shoots_only_when_eligible_and_reads_damage():
    conn = CandidateAttackConn()
    conn.lua.execute("unitInfo.UnitType='UNIT_HERO_MULAN'")
    state = state_for(conn)
    assert not asyncio.run(state.get_units())[0].targets
    assert asyncio.run(state.attack_unit(1245192, 19, 16)).outcome["status"] == "not_submitted"
    conn.lua.execute("allowed.range=true")
    assert asyncio.run(state.get_units())[0].targets
    assert "damage dealt:5" in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert not asyncio.run(state.get_units())[0].targets
    assert conn.operations == [("range", {"x": 19, "y": 16})]


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("expired", [False, True])
def test_mulan_transfers_without_trade_and_rechecks_original_unit(expired):
    conn = TraderConn()
    conn.lua.execute("GameInfo.Units[5]={UnitType='UNIT_HERO_MULAN'};deferred=true")
    conn.lua.execute("""
GameInfo.HeroClasses={[7]=GameInfo.Units[5]}
Players[0].GetTrade=nil
origin.GetTrade=nil
units[196608].GetHeroClassType=function() return 7 end""")
    state = GameState(conn)
    assert "NOT_A_TRADER" in asyncio.run(state.make_trade_route(196608, 30, 30))
    assert "DESTINATION_NOT_OWNED" in asyncio.run(state.teleport_to_city(196608, 30, 30))
    conn.lua.execute("allowed=false")
    assert "CANNOT_START_OPERATION" in asyncio.run(state.teleport_to_city(196608, 20, 20))
    conn.lua.execute("allowed=true")
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.teleport_to_city(196608, 20, 20))
    if expired:
        conn.lua.execute("units[196608]=nil")
    else:
        conn.lua.execute("applyTrader(submissions[1].op,submissions[1].params)")
    result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert ("OUTCOME_UNKNOWN" if expired else "TELEPORTED|unit:196608|0:65537->0:65538|at:20,20") in result
    if not expired:
        assert "hero:UNIT_HERO_MULAN" in result and "route_eligibility" not in result
    assert conn.lua.eval("#submissions==1 and submissions[1].op==20 and activeCount()==0")
