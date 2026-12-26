"""Range-one recon fire, movement after firing, and upgrade identity."""
import asyncio

import pytest

from civ_api import GameState
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_upgrade_replacement import ReplacementConn


def skirmisher():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_SKIRMISHER';unitInfo.PromotionClass='PROMOTION_CLASS_RECON'
unitInfo.Range=1;unitInfo.Combat=20;unitInfo.RangedCombat=30
unit.GetName=function() return 'Skirmisher' end
unit.GetMaxMoves=function() return 3 end
unit.IsReadyToMove=function() return moves>0 end
turn=113;Game.GetCurrentGameTurn=function() return turn end
allowed.range=true
""")
    return conn


@pytest.mark.parametrize("after", [0, 1.5])
def test_skirmisher_shot_distinguishes_remaining_movement_from_another_attack(after):
    conn = skirmisher()
    # Simulate the engine's post-shot movement observation with and without Guerrilla.
    conn.lua.globals().moves = after + 1
    conn.lua.execute("unit.GetMovementMovesRemaining=function() return moves end")
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.unit_type == "UNIT_SKIRMISHER" and unit.targets == ["UNIT_SWEDEN_CAROLEAN@19,16(6hp)"]
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert "RANGE_ATTACK|" in result and "damage dealt:5" in result
    assert f"|moves_remaining:{after}|" in result
    assert f"|movement_moves_remaining:{after}|" in result and "|attacks_remaining:0" in result
    spent, = asyncio.run(state.get_units())
    assert spent.moves_remaining == after and spent.ready_to_move is (after > 0)
    assert spent.targets == [] and spent.build_charges == 0
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    conn.lua.execute("turn=114;moves=3;attacks=1")
    refreshed, = asyncio.run(state.get_units())
    assert refreshed.targets == ["UNIT_SWEDEN_CAROLEAN@19,16(1hp)"]
    assert conn.operations == [("range", {"x": 19, "y": 16})]


def test_skirmisher_observes_each_counter_independently_after_attack():
    conn = skirmisher()
    conn.lua.execute("""
attacks=2
local fire=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...) fire(...);moves=0/0 end
""")
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert "damage dealt:5" in result
    assert "|moves_remaining:unknown|" in result and "|attacks_remaining:1" in result


@pytest.mark.usefixtures("fast_action_confirmation")
def test_skirmisher_lost_read_does_not_borrow_replacement_counters():
    conn = skirmisher()
    state = state_for(conn)
    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    conn.stop_ambiguous_read = False
    conn.lua.execute("unit.GetID=function() return 1310728 end")
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert "damage dealt:5" in result
    assert "|moves_remaining:unknown|" in result and "|attacks_remaining:unknown" in result
    assert len(conn.operations) == 1


@pytest.mark.parametrize("source,target", [
    ("UNIT_SCOUT", "UNIT_SKIRMISHER"),
    ("UNIT_SKIRMISHER", "UNIT_RANGER"),
])
def test_recon_upgrade_tracks_new_identity_and_payment(source, target):
    conn = ReplacementConn()
    conn.lua.globals().GameInfo.Units[28].UnitType = source
    conn.lua.globals().GameInfo.Units[47].UnitType = target
    result = asyncio.run(GameState(conn).upgrade_unit(655363))
    assert "UPGRADED|unit:1245193|" in result and "old_unit:655363,replacement:confirmed" in result
    assert conn.lua.eval("units[655363]==nil and units[1245193].type==47 and balance==54.01953125")
    assert conn.lua.eval("#submissions") == 1
