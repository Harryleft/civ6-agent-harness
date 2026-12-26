"""The native priority command selects the support unit, even under an escort."""
import asyncio

import pytest

from civ_api import server
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_server import app_of, make_ctx
from test_unit_rebase import RebaseConn, action as rebase


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def fighter():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType="UNIT_FIGHTER";unitInfo.Domain="DOMAIN_AIR";unitInfo.IgnoreMoves=true
unitInfo.CanTargetAir=true;moves=0
unit.GetName=function() return 'Fighter' end
unit.IsReadyToMove=function() return false end
GameInfo.Units[3]={UnitType="UNIT_MEDIC",FormationClass="FORMATION_CLASS_SUPPORT",Combat=0}
hp,uid,visible,allowedCommand=100,196612,true,true
support={
 GetOwner=function() return 2 end,GetID=function() return uid end,
 GetType=function() return 3 end,GetX=function() return 19 end,GetY=function() return 16 end,
 GetMaxDamage=function() return 100 end,GetDamage=function() return 100-hp end,
 GetComponentID=function() return {player=2,id=uid,type=0} end
}
Map.GetUnitsAt=function(px,py)
 if px~=19 or py~=16 then return nil end
 return {Units=function()
  local stack,i={enemy,support},0
  if removed then stack[2]=nil end
  return function() i=i+1;return stack[i] end
 end}
end
PlayersVisibility[0].IsUnitVisible=function(_,u) return u~=support or visible end
UnitManager.GetUnit=function(owner,id)
 if owner==0 and (id==8 or id==1245192) then return unit end
 if owner==2 and (id==4 or id==uid) and not removed then return support end
end
UnitCommandTypes={PRIORITY_TARGET=73,PARAM_X="cx",PARAM_Y="cy"}
CityCommandResults={PLOTS="plots",MODIFIERS="mods",MODIFIER_IS_TARGET=7}
targets={plots={16019},mods={7}}
UnitManager.GetCommandTargets=function(u,cmd) assert(u==unit and cmd==73);return targets end
UnitManager.CanStartCommand=function(u,cmd,p)
 assert(u==unit and cmd==73 and p.cx==19 and p.cy==16);checked=p;return allowedCommand
end
CombatManager.IsAttackChangeWarState=function() return nil end
CombatManager.SimulatePriorityAttackInto=function(actor,mode,px,py)
 assert(actor.id==1245192 and mode==nil and px==19 and py==16)
 return {attacker={id=actor},defender={id=(wrongPreview and enemy or support):GetComponentID()}}
end
Events.UnitRemovedFromMap={Add=function(f) onRemoved=f end,Remove=function(f) onRemoved=nil end}
function resolve()
 attacks=0;hp=64
 if not noEvent then
  onCombat({[0]={componentType=0,playerID=0,componentID=1245192},
            [1]={componentType=0,playerID=2,componentID=wrongEvent and 5111813 or 196612}})
 end
end
UnitManager.RequestCommand=function(u,cmd,p)
 assert(u==unit and cmd==73 and p==checked);record_operation(cmd,p)
 if not deferred then resolve() end
 if interrupted then error('request interrupted') end
end
""")
    ctx = make_ctx()
    app_of(ctx).game = state_for(conn)
    return conn, ctx


def strike(ctx):
    return asyncio.run(server.unit_action(ctx, 1245192, "priority_target", 19, 16))


def test_fighter_can_hit_visible_support_under_escort_without_spending_moves():
    conn, ctx = fighter()
    result = strike(ctx)
    assert result.outcome["status"] == "confirmed", result
    assert "target:2:196612" in result and "hp:100->64" in result
    assert conn.operations == [(73, {"cx": 19, "cy": 16})]
    assert conn.lua.eval("enemyHP") == 6 and conn.lua.eval("moves") == 0


@pytest.mark.parametrize("change", [
    "visible=false", "wrongPreview=true", "targets.mods={0}", "targets.mods={}",
    "targets.plots={16018}", "atPeace=true", "allowedCommand=false",
    "allowedCommand=nil", "attacks=0", "UnitCommandTypes.PRIORITY_TARGET=nil",
    "CombatManager.IsAttackChangeWarState=function() return {2} end",
    "unit.GetID=function() return 1310728 end",
])
def test_priority_requires_native_permission_and_visible_matching_preview(change):
    conn, ctx = fighter()
    conn.lua.execute(change)
    result = strike(ctx)
    assert result.outcome["status"] == "not_submitted", result
    assert not conn.operations and app_of(ctx).game.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "wrongEvent=true", "noEvent=true", "interrupted=true",
    "local finish=resolve;resolve=function() finish();hp=100 end",
    "local finish=resolve;resolve=function() finish();uid=262148 end",
    "local finish=resolve;resolve=function() finish();removed=true end",
    "local finish=resolve;resolve=function() finish();visible=false end",
])
def test_unproven_priority_effect_never_replays_or_credits_escort_damage(change):
    conn, ctx = fighter()
    conn.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in strike(ctx)
    assert "OUTCOME_UNKNOWN" in strike(ctx)
    assert len(conn.operations) == 1


def test_priority_retries_only_read_back_the_original_command():
    conn, ctx = fighter()
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in strike(ctx)
    conn.lua.execute("resolve()")
    assert "hp:100->64" in strike(ctx)
    assert len(conn.operations) == 1


def test_fighter_rebase_next_turn_requires_a_new_arrival_observation():
    conn = RebaseConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_FIGHTER';GameInfo.Units[1].IgnoreMoves=true;moves=0
""")
    state = state_for(conn)
    assert rebase(state).startswith("REBASED|")
    conn.lua.execute("""
turn=turn+1;deferred=true;targets={17019}
UnitManager.CanStartOperation=function(u,op,unused,p) checked=p;return p[2]==19 and p[3]==17 end
""")
    assert "OUTCOME_UNKNOWN" in rebase(state, 19, 17)
    conn.lua.execute("x,y=19,17")
    assert "from:18,18" in rebase(state, 19, 17)
    assert conn.lua.eval("submissions") == 2


def test_priority_action_requires_both_coordinates_and_maps_the_specific_command():
    from civ_api import parse_command

    intent = parse_command("unit priority-target 1245192 19 16 --dry-run")
    assert intent.tool == "unit_action" and intent.dry_run
    assert intent.arguments == dict(unit_id=1245192, action="priority_target", target_x=19, target_y=16)
    conn, ctx = fighter()
    result = asyncio.run(server.unit_action(ctx, 1245192, "priority_target", 19))
    assert result.outcome["status"] == "not_submitted" and not conn.operations


def test_priority_confirms_native_removal_only_for_original_target():
    conn, ctx = fighter()
    conn.lua.execute("""
local finish=resolve
resolve=function() finish();removed=true;onRemoved(2,196612) end
""")
    result = strike(ctx)
    assert "target_removed" in result and "target:2:196612" in result
    assert "kill" not in result and len(conn.operations) == 1


def test_priority_rechecks_permission_after_preview():
    conn, ctx = fighter()
    conn.lua.execute("""
local preview=CombatManager.SimulatePriorityAttackInto
CombatManager.SimulatePriorityAttackInto=function(...)
 allowedCommand=false
 return preview(...)
end
""")
    result = strike(ctx)
    assert result.outcome["status"] == "not_submitted" and not conn.operations


@pytest.mark.parametrize("change", [
    "Game.GetCurrentGameTurn=function() return 114 end",
    "unit.GetID=function() return 1310728 end",
    "unit.GetType=function() return 2 end",
    "unit.GetAttacksRemaining=function() return 1 end",
])
def test_priority_does_not_confirm_another_turn_or_actor(change):
    conn, ctx = fighter()
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in strike(ctx)
    conn.lua.execute("resolve();" + change)
    assert "OUTCOME_UNKNOWN" in strike(ctx)
    assert len(conn.operations) == 1


def test_intercepted_fighter_cannot_credit_ground_target_with_dogfight_damage():
    conn, ctx = fighter()
    conn.lua.execute("""
allowed.air=true
UnitManager.RequestOperation=function(u,op,p)
 record_operation(op,p);attacks=0
 onCombat({[0]={componentType=0,playerID=0,componentID=1245192},
           [1]={componentType=0,playerID=2,componentID=917515}})
end
""")
    state = app_of(ctx).game
    units = asyncio.run(state.get_units())
    assert units[0].unit_id == 1245192 and units[0].unit_type == "UNIT_FIGHTER"
    assert units[0].ready_to_move is False and units[0].targets
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert "OUTCOME_UNKNOWN" in result and "damage dealt" not in result
    assert conn.operations == [("air", {"x": 19, "y": 16})]
