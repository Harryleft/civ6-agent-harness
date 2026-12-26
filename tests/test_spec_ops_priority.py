"""Spec Ops use a separate native command for support units on escorted tiles."""
import asyncio

import pytest

from civ_api import narrate, parse_command, server
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_server import app_of, make_ctx


pytestmark = pytest.mark.usefixtures('fast_action_confirmation')


class SpecOpsConn(CandidateAttackConn):
    def __init__(self):
        super().__init__()
        self.lose_ack = False
        self.lua.execute('''
turn=113
Game.GetCurrentGameTurn=function() return turn end
unitInfo.UnitType='UNIT_SPEC_OPS';unitInfo.Combat=60;unitInfo.RangedCombat=65
unit.GetName=function() return 'Spec Ops' end
unit.IsReadyToMove=function() return moves>0 end
allowed.range=true
GameInfo.Units[3]={UnitType='UNIT_MEDIC',Combat=0,FormationClass='FORMATION_CLASS_SUPPORT'}
medicHP,medicID,permitted=90,131073,true
medic=setmetatable({
 GetID=function() return medicID end,GetType=function() return 3 end,
 GetDamage=function() return 100-medicHP end,
 GetComponentID=function() return {player=2,type=0,id=medicID} end
},{__index=enemy})
Map.GetUnitsAt=function(tx,ty)
 if tx~=19 or ty~=16 then return nil end
 return {Units=function()
  local stack={enemy,medic};local i=0
  return function() i=i+1;return stack[i] end
 end}
end
Players[2].GetUnits=function() return {
 FindID=function(_,id) if id==medicID then return medic end end,
 Members=function() return ipairs({enemy,medic}) end} end
UnitManager.GetUnit=function(owner,id)
 if owner==0 and id==8 then return unit end
 if owner==2 and id==1 then return medic end
end
UnitCommandTypes={PRIORITY_TARGET=93,PARAM_X='cx',PARAM_Y='cy'}
CityCommandResults={PLOTS='plots',MODIFIERS='mods',MODIFIER_IS_TARGET=7}
choices={plots={16019},mods={7}}
UnitManager.GetCommandTargets=function(u,cmd)
 assert(u==unit and cmd==93)
 return choices
end
UnitManager.CanStartCommand=function(u,cmd,p)
 assert(u==unit and cmd==93 and p.cx==19 and p.cy==16)
 return permitted
end
CombatManager.IsAttackChangeWarState=function() return nil end
CombatManager.SimulatePriorityAttackInto=function(actor,kind,tx,ty)
 assert(actor.id==unit:GetID() and kind==nil and tx==19 and ty==16)
 return {attacker={id=actor},defender={id=(previewTarget or medic):GetComponentID()}}
end
Events.UnitRemovedFromMap={Add=function(f) onRemoval=f end,Remove=function(f) if onRemoval==f then onRemoval=nil end end}
function resolveShot()
 attacks=0
 if not noCombat then
  onCombat({[0]={componentType=0,playerID=0,componentID=1245192},
            [1]={componentType=0,playerID=2,componentID=actualTarget or medicID}})
 end
 if removed then
  if not noRemoval then onRemoval(2,medicID) end
  medic=nil
 elseif not noDamage then medicHP=58 end
end
UnitManager.RequestCommand=function(u,cmd,p)
 assert(u==unit)
 record_operation(cmd,p)
 if not deferred then resolveShot() end
 if throwAfter then error('native command interrupted') end
end
''')

    async def execute_write(self, code):
        count = len(self.operations)
        result = await super().execute_write(code)
        if self.lose_ack and len(self.operations) > count:
            self.lose_ack = False
            raise OSError('reply lost')
        return result


def shoot(state, x=19):
    ctx = make_ctx()
    app_of(ctx).game = state
    return asyncio.run(server.unit_action(ctx, 1245192, 'priority_target', x, 16))


def test_priority_target_distinguishes_escort_and_medic():
    conn = SpecOpsConn()
    state = state_for(conn)
    result = shoot(state)
    assert 'PRIORITY_TARGET_CONFIRMED|' in result, result
    assert 'target:2:131073' in result and 'defender_hp:90->58' in result
    assert conn.operations == [(93, {'cx': 19, 'cy': 16})]
    assert state.pending_action_summary is None


def test_spec_ops_roster_and_dedicated_command():
    conn = SpecOpsConn()
    state = state_for(conn)
    roster = asyncio.run(state.get_units())
    assert roster[0].unit_type == 'UNIT_SPEC_OPS' and roster[0].unit_id == 1245192
    assert 'unit priority-target 1245192 19 16' in narrate.narrate_units(roster)
    assert roster[0].priority_targets[0]['unit_type'] == 'UNIT_MEDIC' and conn.operations == []
    intent = parse_command('unit priority-target 1245192 19 16 --dry-run')
    assert intent.dry_run and intent.tool == 'unit_action'
    assert intent.arguments == dict(unit_id=1245192, action='priority_target', target_x=19, target_y=16)
    assert 'RANGE_ATTACK|target:UNIT_SWEDEN_CAROLEAN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert conn.operations == [('range', {'x': 19, 'y': 16})]


@pytest.mark.parametrize(('change', 'reason'), [
    ("unitInfo.UnitType='UNIT_RANGER'", 'NOT_PRIORITY_ACTOR'),
    ('unit.GetID=function() return 1310728 end', 'ACTOR_CHANGED'),
    ('x=-9999', 'ACTOR_OFF_MAP'),
    ('attacks=0', 'NO_ATTACKS_OR_MOVES'),
    ('moves=0', 'NO_ATTACKS_OR_MOVES'),
    ('choices.mods={0}', 'NOT_A_PRIORITY_TARGET'),
    ('choices.mods={}', 'TARGETS_UNKNOWN'),
    ('choices.plots={16019,16019};choices.mods={7,7}', 'TARGETS_UNKNOWN'),
    ('permitted=false', 'CANNOT_PRIORITY_TARGET'),
    ('permitted=0', 'ELIGIBILITY_UNKNOWN'),
    ('atPeace=true', 'NOT_HOSTILE'),
    ('CombatManager.IsAttackChangeWarState=function() return {3} end', 'WAR_CHANGE_OR_UNKNOWN'),
    ('PlayersVisibility[0].IsVisible=function() return false end', 'TARGET_NOT_VISIBLE'),
    ('PlayersVisibility[0].IsUnitVisible=function(_,o) return o~=medic end', 'NO_VISIBLE_SUPPORT'),
    ('previewTarget=enemy', 'PREVIEW_MISMATCH'),
    ('Events.CombatVisEnd=nil', 'OBSERVER_UNAVAILABLE'),
])
def test_priority_preflight_never_falls_back_to_regular_attack(change, reason):
    conn = SpecOpsConn()
    conn.lua.execute(change)
    state = state_for(conn)
    result = shoot(state)
    assert 'PRIORITY_TARGET_REFUSED|' in result and reason in result, result
    assert not conn.operations and state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'noCombat=true', 'noDamage=true', 'removed=true;noRemoval=true', 'throwAfter=true',
    'actualTarget=enemy:GetID()', 'deferred=true',
])
def test_request_or_wrong_defender_is_not_confirmation(change):
    conn = SpecOpsConn()
    conn.lua.execute(change)
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in shoot(state)
    assert 'OUTCOME_UNKNOWN' in shoot(state)
    assert len(conn.operations) == 1 and state.pending_action_summary is not None


def test_lost_reply_and_late_resolution_confirm_original_once():
    conn = SpecOpsConn()
    conn.lose_ack = True
    conn.lua.execute('deferred=true')
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in shoot(state)
    assert 'OUTCOME_UNKNOWN' in shoot(state, x=18)
    conn.lua.execute('resolveShot()')
    assert 'defender_hp:90->58' in shoot(state)
    assert len(conn.operations) == 1 and state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'turn=114', 'unit.GetID=function() return 1310728 end', 'medicID=196609',
    'UI.IsGameCoreBusy=function() return true end',
    'PlayersVisibility[0].IsUnitVisible=function() return false end',
])
def test_late_observation_must_still_match_scope_unit_and_visibility(change):
    conn = SpecOpsConn()
    conn.lua.execute('deferred=true')
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in shoot(state)
    conn.lua.execute('resolveShot();' + change)
    assert 'OUTCOME_UNKNOWN' in shoot(state)
    assert len(conn.operations) == 1


def test_removal_requires_matching_combat_and_native_removal():
    conn = SpecOpsConn()
    conn.lua.execute('removed=true')
    result = shoot(state_for(conn))
    assert 'target:2:131073' in result and 'removed' in result
    assert 'kill' not in result and 'damage dealt:' not in result


def test_priority_advice_tracks_turn_visibility_exhaustion_and_disappearance():
    conn = SpecOpsConn()
    state = state_for(conn)
    conn.lua.execute('permitted=nil')
    assert asyncio.run(state.get_units())[0].priority_targets is None
    conn.lua.execute('permitted=false')
    assert asyncio.run(state.get_units())[0].priority_targets == []
    conn.lua.execute('permitted=true;attacks=0')
    assert asyncio.run(state.get_units())[0].priority_targets == []
    conn.lua.execute('attacks=1;turn=114')
    assert asyncio.run(state.get_units())[0].priority_targets[0]['id'] == 131073
    conn.lua.execute('PlayersVisibility[0].IsUnitVisible=function(_,o) return o~=medic end')
    assert 'UNIT_MEDIC' not in narrate.narrate_units(asyncio.run(state.get_units()))
    conn.lua.execute('x=-9999')
    assert asyncio.run(state.get_units()) == []
    assert conn.operations == []


def test_priority_advice_requires_no_war_change_and_closes_at_game_end():
    conn = SpecOpsConn()
    state = state_for(conn)
    conn.lua.execute('CombatManager.IsAttackChangeWarState=function() return {3} end')
    assert not asyncio.run(state.get_units())[0].priority_targets
    conn.lua.execute('CombatManager.IsAttackChangeWarState=function() end;Game.GetWinningTeam=function() return 0 end')
    roster = asyncio.run(state.get_units())
    assert roster[0].game_over and not roster[0].priority_targets
    assert 'priority-target' not in narrate.narrate_units(roster)


def test_unit_change_during_priority_permission_check_must_not_retarget():
    conn = SpecOpsConn()
    conn.lua.execute('UnitManager.CanStartCommand=function() medicID=196609;return true end')
    result = shoot(state_for(conn))
    assert 'PRIORITY_TARGET_REFUSED' in result and not conn.operations, result
