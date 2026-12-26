"""Warrior capture and casualty evidence through GameState and Lua 5.1."""

import asyncio
import json

import pytest

from test_attack_mode_lua import state_for
from test_unit_attack_city import city_roster_conn, terminal_capture_conn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def warrior(conn):
    conn.lua.execute("""
unitInfo.UnitType='UNIT_WARRIOR';unitInfo.Domain='DOMAIN_LAND'
unitInfo.Combat=20;unitInfo.Range=0;unitInfo.RangedCombat=0;unitInfo.Bombard=0
unit.GetName=function() return 'Warrior' end
damage,dead,delayed=0,false,false
unit.GetDamage=function() return damage end
unit.IsDead=function() return dead end
unit.IsDelayedDeath=function() return delayed end
""")
    return state_for(conn)


@pytest.mark.parametrize("loss", ["damage=100", "dead=true", "delayed=true", "delayed=nil"])
def test_dying_warrior_on_captured_tile_does_not_prove_occupation(loss):
    conn = terminal_capture_conn()
    state = warrior(conn)
    conn.lua.execute("capture_change=function() winner=-1;x=19;y=16;" + loss + " end")
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "unknown", result
    assert state.pending_action_summary is not None and len(conn.operations) == 1


def test_warrior_in_delayed_death_cannot_prove_adjacent_terminal_capture():
    conn = terminal_capture_conn()
    state = warrior(conn)
    conn.lua.execute("capture_change=function() delayed=true end")
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "unknown", result
    assert "completion:terminal_conquest" not in result


def test_dying_warrior_waits_for_exact_removal_before_reporting_casualty():
    conn = city_roster_conn()
    state = warrior(conn)
    conn.lua.execute("""
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 request(...);delayed=true;damage=100
end
""")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    conn.lua.execute("UnitManager.GetUnit=function() return nil end;Events.UnitRemovedFromMap.Fire(0,8)")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.confirm_pending_action(wait=False))
    conn.lua.execute("Events.UnitRemovedFromMap.Fire(0,1245192)")
    result = asyncio.run(state.confirm_pending_action(wait=False))
    assert "attacker_hp:100->0" in result and "owner:2->2" in result
    assert state.pending_action_summary is None and len(conn.operations) == 1


def test_warrior_can_target_depleted_city_and_wait_for_actual_entry():
    conn = city_roster_conn()
    state = warrior(conn)
    conn.lua.execute("""
wallHP=0;cityHP=0
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);moves=0;attacks=0;damage=35
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=2,playerID=2,componentID=7}})
 cityOwner=0;cityID=262144
end
""")
    before, = asyncio.run(state.get_units())
    assert (before.unit_type, before.unit_id) == ("UNIT_WARRIOR", 1245192)
    assert before.targets == ["DISTRICT_CITY_CENTER@19,16(wall:0,garrison:0,owner:2,id:65536)"]
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    conn.lua.execute("x=19;y=16")
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert "owner:2->0" in result and "attacker_hp:100->65" in result
    assert "terminal_conquest" not in result
    assert conn.operations == [(1, {"x": 19, "y": 16, "modifiers": 7})]
    after, = asyncio.run(state.get_units())
    assert (after.unit_id, after.x, after.y, after.moves_remaining, after.health) == (1245192, 19, 16, 0, 65)


def test_living_warrior_can_end_game_adjacent_without_claiming_entry():
    conn = terminal_capture_conn()
    state = warrior(conn)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert "completion:terminal_conquest" in result and "owner:2->0" in result
    assert conn.lua.eval("x") == 20 and len(conn.operations) == 1


def test_warrior_waits_for_current_turn_path_and_cannot_reuse_pending_attack_next_turn():
    conn = city_roster_conn()
    state = warrior(conn)
    conn.lua.execute("arrivalTurn=2")
    assert not asyncio.run(state.get_units())[0].targets
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert result.outcome["status"] == "not_submitted" and not conn.operations
    conn.lua.execute("""
Game.GetCurrentGameTurn=function() return 114 end
arrivalTurn=1
UnitManager.RequestOperation=function(_,op,params) record_operation(op,params) end
""")
    assert asyncio.run(state.get_units())[0].targets
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 115 end;wallHP=0")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    assert len(conn.operations) == 1


def test_delayed_death_stops_an_otherwise_eligible_warrior_assault():
    conn = city_roster_conn()
    state = warrior(conn)
    conn.lua.execute("delayed=true")
    assert not asyncio.run(state.get_units())[0].targets
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert result.outcome["status"] == "not_submitted" and not conn.operations


@pytest.mark.parametrize("phase", ["before", "during", "alive"])
def test_city_preview_requires_a_living_warrior_through_simulation(phase):
    conn = city_roster_conn()
    state = warrior(conn)
    conn.lua.globals().phase = phase
    conn.lua.execute("""
delayed=phase=="before"
CombatManager.SimulateAttackInto=function(actor)
 record_preview("city")
 if phase=="during" then delayed=true end
 return {attacker={id=actor,strength=20,modifier=0,damage=12},
         defender={id=center:GetComponentID(),strength=21,modifier=0,damage=25}}
end
""")
    preview = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert preview["status"] == ("estimated" if phase == "alive" else "unknown")
    assert conn.previews == ([] if phase == "before" else ["city"])
    assert not conn.operations
