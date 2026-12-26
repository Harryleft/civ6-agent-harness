"""Exercise public actions with a recon unit at the horizontal map boundary."""
import asyncio
import json
from functools import cache
from pathlib import Path

import pytest

from civ_api import GameState
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_upgrade_replacement import ReplacementConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")
run = asyncio.run


@cache
def ranger_facts():
    rules = Path(__file__).resolve().parents[1] / "civ6_knowledge/rules/combat.json"
    cards = json.loads(rules.read_text(encoding="utf-8"))["cards"]
    return next(c["rule"]["facts"] for c in cards if c["id"] == "UNIT_RANGER")


def ranger_at_border():
    conn = CandidateAttackConn()
    conn.lua.globals().unitInfo = conn.lua.table_from(ranger_facts())
    conn.lua.execute("""
GameInfo.Units[1]=unitInfo
unit.GetName=function() return 'Ranger' end
unit.GetMaxMoves=function() return unitInfo.BaseMoves end
unit.IsReadyToMove=function() return moves>0 end
x,y,moves,turn=1,16,unit:GetMaxMoves(),113
Game.GetCurrentGameTurn=function() return turn end
-- Enemy remains at (19,16). The west neighbor of (0,16) wraps to (19,16).
local plot=Map.GetPlot
Map.GetPlotXYWithRangeCheck=function(cx,cy,dq,dr,r)
 if math.max(math.abs(dq),math.abs(dr),math.abs(dq+dr))>r then return nil end
 local px=cx+dq+math.floor((cy+dr)/2)-math.floor(cy/2)
 if not wraps and (px<0 or px>=20) then return nil end
 return plot(px%20,cy+dr)
end
wraps=true
Map.GetPlotDistance=function(cx,cy,tx,ty)
 if ty~=cy then return 1 end
 local d=math.abs(tx-cx);return wraps and math.min(d,20-d) or d
end
UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION=16384
Events.UnitOperationSegmentComplete={
 Add=function(h) segment=h end,Remove=function() segment=nil end}
allowed.range=true;genericAllowed=true
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(actor,op,params)
 if op=='move' then
  record_operation(op,params);x,y=params.x,params.y;moves=moves-1
  segment(0,actor:GetID())
 else request(actor,op,params) end
end
""")
    return conn


@pytest.mark.parametrize("wrap", [True, False])
def test_ranger_after_move_uses_native_neighbor_for_attack_hint_and_order(wrap):
    conn = ranger_at_border()
    conn.lua.globals().wraps = wrap
    game = state_for(conn)
    ranger, = run(game.get_units())
    assert ranger.unit_type == "UNIT_RANGER" and not ranger.targets
    uid = ranger.unit_id
    moved = run(game.move_unit(uid, 0, 16))
    assert moved.outcome["status"] == "confirmed", moved
    moved_unit, = run(game.get_units())
    assert (moved_unit.x, moved_unit.y, moved_unit.moves_remaining) == (0, 16, 2)
    shot = run(game.attack_unit(uid, 19, 16))
    if not wrap:
        assert "OUT_OF_RANGE" in shot and not moved_unit.targets
        assert [op for op, _ in conn.operations] == ["move"]
        return
    assert "RANGE_ATTACK|" in shot and "damage dealt:5" in shot
    assert conn.operations[-1] == ("range", {"x": 19, "y": 16})
    assert moved_unit.targets == ["UNIT_SWEDEN_CAROLEAN@19,16(6hp)"]
    spent, = run(game.get_units())
    assert not spent.targets and spent.moves_remaining > 0
    assert "NO_ATTACKS_REMAINING" in run(game.attack_unit(uid, 19, 16))
    assert len(conn.operations) == 2
    # Simulate remaining movement after a shot; the engine controls permission.
    assert run(game.move_unit(uid, 1, 16)).outcome["status"] == "confirmed"
    conn.lua.execute("turn=114;moves=3;attacks=1")
    assert run(game.move_unit(uid, 0, 16)).outcome["status"] == "confirmed"
    assert run(game.get_units())[0].targets == ["UNIT_SWEDEN_CAROLEAN@19,16(1hp)"]


def test_ranger_unknown_shot_confirmation_does_not_replay_or_infer_elimination():
    conn = ranger_at_border()
    conn.lua.execute("x=0;moves=2")
    conn.stop_ambiguous_read = True
    game = state_for(conn)
    assert "OUTCOME_UNKNOWN" in run(game.attack_unit(1245192, 19, 16))
    conn.stop_ambiguous_read = False
    conn.lua.execute("PlayersVisibility[0].IsUnitVisible=function() return false end")
    result = run(game.attack_unit(1245192, 19, 16))
    assert "elimination unconfirmed" in result and "damage dealt:" not in result
    assert len(conn.operations) == 1 and game.pending_action_summary is None


def test_ranger_replacement_upgrade_recovers_once_and_retires_original_identity():
    conn = ReplacementConn()
    conn.lua.execute("""
GameInfo.Units[28].UnitType='UNIT_RANGER';GameInfo.Units[47].UnitType='UNIT_SPEC_OPS'
deferred=true
""")
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in run(game.upgrade_unit(655363))
    assert "OUTCOME_UNKNOWN" in run(game.upgrade_unit(655363))
    conn.lua.execute("applyReplacement()")
    result = run(game.upgrade_unit(655363))
    assert "UPGRADED|unit:1245193|type:28->47,old_unit:655363,replacement:confirmed" in result
    assert conn.lua.eval("units[655363]==nil and GameInfo.Units[replacement.type].UnitType=='UNIT_SPEC_OPS'")
    assert run(game.upgrade_unit(655363)).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions==1 and balance==219.01953125-cost")


@pytest.mark.parametrize("change,reason", [
    ("PlayersVisibility[0].IsUnitVisible=function() return false end", "NO_ENEMY"),
    ("allowed.range=false", "RANGED_TARGET_UNAVAILABLE"),
    ("moves=0", "NO_MOVES"),
])
def test_wrapped_ranger_must_still_see_and_be_allowed_to_shoot(change, reason):
    conn = ranger_at_border()
    conn.lua.execute("x=0;" + change)
    game = state_for(conn)
    assert not run(game.get_units())[0].targets
    result = run(game.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "not_submitted" and reason in result
    assert not conn.operations
