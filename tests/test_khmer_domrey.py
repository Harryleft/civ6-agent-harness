"""Domrey can move into bombard range and fire on the same turn."""

import asyncio

import pytest

from test_unit_attack_city import city_roster_conn, state_for


@pytest.mark.usefixtures("fast_action_confirmation")
def test_domrey_moves_into_range_and_confirms_delayed_bombard_once():
    conn = city_roster_conn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_KHMER_DOMREY'
unit.GetName=function() return 'Domrey' end
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_KHMER' end
x=22
Map.GetPlotDistance=function(sx,sy,tx,ty)
 if tx==19 and ty==16 then return sx-tx end
 return 99
end
genericAllowed=true
UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION=16384
Events.UnitOperationSegmentComplete={Add=function(f) segment=f end,Remove=function() segment=nil end}
local attack=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,p)
 if op==UnitOperationTypes.MOVE_TO then
  record_operation(op,p)
  x,y,moves=p.x,p.y,moves-1
  segment(0,u:GetID())
 else attack(u,op,p) end
end
local preview=CombatManager.SimulateAttackInto
CombatManager.SimulateAttackInto=function(actor,mode,px,py)
 record_preview(mode)
 return preview(actor,mode,px,py)
end
local fire=Events.CombatVisEnd.Fire
Events.CombatVisEnd.Fire=function(data) deliver=function() fire(data) end end
""")
    state = state_for(conn)
    (actor,) = asyncio.run(state.get_units())
    assert actor.unit_type == "UNIT_KHMER_DOMREY" and not actor.targets
    assert "now_at:21,16" in asyncio.run(state.move_unit(actor.unit_id, 21, 16))
    (moved,) = asyncio.run(state.get_units())
    assert 0 < moved.moves_remaining < moved.max_moves
    assert moved.targets[0].startswith("DISTRICT_CITY_CENTER@19,16")

    # A target seen just after movement can lose native permission before firing.
    conn.lua.execute("allowed[UnitOperationTypes.RANGE_ATTACK]=false")
    assert "NATIVE_TARGET_REFUSED" in asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert len(conn.operations) == 1
    conn.lua.execute("allowed[UnitOperationTypes.RANGE_ATTACK]=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    conn.lua.execute("deliver()")
    result = asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert "wall:100->70|garrison:200->200|owner:2->2" in result
    assert set(conn.previews) == {"Bombard"}
    ops = conn.lua.globals().UnitOperationTypes
    assert [op for op, _ in conn.operations] == [ops.MOVE_TO, ops.RANGE_ATTACK]
    assert not asyncio.run(state.get_units())[0].targets

    conn.lua.execute("""
local nextTurn=Game.GetCurrentGameTurn()+1
Game.GetCurrentGameTurn=function() return nextTurn end
moves=unit:GetMaxMoves();attacks=1
""")
    assert "wall:70" in asyncio.run(state.get_units())[0].targets[0]
