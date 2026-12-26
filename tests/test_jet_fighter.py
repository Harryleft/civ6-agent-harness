"""Jet fighter observations through GameState and the Lua 5.1 adapters."""

import asyncio

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_attack_city import SiegeConn


pytestmark = pytest.mark.usefixtures('fast_action_confirmation')


def jet(conn):
    conn.lua.execute("""
unitInfo.UnitType='UNIT_JET_FIGHTER';unitInfo.Domain='DOMAIN_AIR'
unitInfo.Range=6;unitInfo.Combat=110;unitInfo.RangedCombat=110
unitInfo.CanTargetAir=true;unitInfo.IgnoreMoves=true
allowed.air=true
CombatVisType.INTERCEPTOR=2;CombatVisType.ANTI_AIR=3
""")
    return state_for(conn)


@pytest.mark.parametrize('city', [False, True])
@pytest.mark.parametrize('participant,expected', [
    ('[2]={componentType=0,playerID=2,componentID=44}', 'observed'),
    ('[3]={componentType=0,playerID=2,componentID=44}', 'unknown'),
    ('[2]={componentType=0,playerID=-1,componentID=-1}', 'unknown'),
    ('[2]={componentType=0,playerID=0,componentID=44}', 'unknown'),
    ('', 'unknown'),
])
def test_interceptor_requires_matching_air_combat_event_not_damage(city, participant, expected):
    conn = SiegeConn() if city else CandidateAttackConn()
    state = jet(conn)
    conn.lua.globals().cityStrike = city
    conn.lua.execute("""
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);attacks=0;unit.GetDamage=function() return 23 end
 local dst=cityStrike and {componentType=2,playerID=2,componentID=7}
                      or {componentType=0,playerID=2,componentID=enemy:GetID()}
 local data={[0]={componentType=0,playerID=0,componentID=unit:GetID()},[1]=dst,PARTICIPANT}
 if cityStrike then wallHP=wallHP-30;Events.CombatVisEnd.Fire(data)
 else enemyHP=enemyHP-5;onCombat(data) end
end
""".replace("PARTICIPANT", participant))
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'attacker_hp:100->77' in result, result
    assert f'|interceptor:{expected}' in result, result
    assert len(conn.operations) == 1 and state.pending_action_summary is None


def test_other_combat_cannot_supply_interceptor_or_confirm_submission():
    conn = CandidateAttackConn()
    state = jet(conn)
    conn.lua.execute("""
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 onCombat({[0]={componentType=0,playerID=0,componentID=77},
           [1]={componentType=0,playerID=2,componentID=enemy:GetID()},
           [2]={componentType=0,playerID=2,componentID=44}})
end
""")
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute('attacks=0')
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert '|interceptor:unknown' in result, result
    assert len(conn.operations) == 1


@pytest.mark.parametrize('reach,expected', [(6, False), (8, True), (None, False)])
def test_jet_advice_uses_current_air_range_across_wrapped_map(reach, expected):
    conn = CandidateAttackConn()
    state = jet(conn)
    conn.lua.globals().reach = reach
    conn.lua.execute("""
x=1;moves=0
unit.GetRange=function() return reach end
enemy.GetX=function() return 54 end
Map.GetPlotXYWithRangeCheck=function(sx,sy,dx,dy,r)
 if dy==0 and math.abs(dx)<=r then return Map.GetPlot((sx+dx)%60,sy) end
end
Map.GetPlotDistance=function(sx,sy,tx,ty)
 if ty~=sy then return 99 end
 local d=math.abs(sx-tx);return math.min(d,60-d)
end
local unitsAt=Map.GetUnitsAt
Map.GetUnitsAt=function(tx,ty) if tx==54 and ty==16 then return unitsAt(19,16) end end
""")
    actor, = asyncio.run(state.get_units())
    assert (actor.unit_id, actor.unit_type) == (1245192, 'UNIT_JET_FIGHTER')
    result = asyncio.run(state.attack_unit(actor.unit_id, 54, 16))
    assert ('AIR_ATTACK|' in result) is expected, result
    assert actor.targets == (['UNIT_SWEDEN_CAROLEAN@54,16(6hp)'] if expected else [])
    assert len(conn.operations) == int(expected)


def test_air_observation_tracks_range_and_intercept_activity_independently_of_readiness():
    from civ_api import narrate

    conn = CandidateAttackConn()
    state = jet(conn)
    conn.lua.execute("""
ActivityTypes={ACTIVITY_INTERCEPT=17,ACTIVITY_AWAKE=2}
activity=17;ready=false;reach=8
UnitManager.GetActivityType=function() return activity end
unit.IsReadyToMove=function() return ready end
unit.GetRange=function() return reach end
""")
    actor, = asyncio.run(state.get_units())
    assert actor.air_status == {'attack_range': 8, 'intercept_activity': True}
    for compact in (False, True):
        report = narrate.narrate_units([actor], compact=compact)
        assert 'air attack range:8' in report and 'intercept activity:true' in report

    conn.lua.execute('Game.GetCurrentGameTurn=function() return 114 end;activity=2;ready=true;reach=6')
    actor, = asyncio.run(state.get_units())
    assert actor.air_status == {'attack_range': 6, 'intercept_activity': False}
    conn.lua.execute('UnitManager.GetActivityType=nil;unit.GetRange=nil')
    actor, = asyncio.run(state.get_units())
    assert actor.air_status == {'attack_range': None, 'intercept_activity': None}
    report = narrate.narrate_units([actor])
    assert 'air attack range:unknown' in report and 'intercept activity:unknown' in report
    conn.lua.execute('x=-9999')
    assert asyncio.run(state.get_units()) == []
    assert not conn.operations


def test_interceptor_observation_alone_cannot_close_a_jet_attack():
    conn = CandidateAttackConn()
    state = jet(conn)
    conn.lua.execute("""
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 onCombat({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
           [1]={componentType=0,playerID=2,componentID=enemy:GetID()},
           [2]={componentType=0,playerID=2,componentID=44}})
end
""")
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute('attacks=0')
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert '|interceptor:observed' in result and 'damage dealt:0' in result
    assert len(conn.operations) == 1


def test_jet_rebase_ignores_zero_mp_but_still_needs_the_new_position():
    from test_unit_rebase import RebaseConn, action
    from civ_api import GameState

    conn = RebaseConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_JET_FIGHTER'
GameInfo.Units[1].IgnoreMoves=true;moves=0;deferred=true
""")
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in action(state)
    conn.lua.execute('applyRebase()')
    assert 'REBASED|unit:851974|at:18,18' in action(state)
    assert conn.lua.eval('submissions') == 1


def test_terminal_jet_does_not_offer_an_air_strike():
    conn = CandidateAttackConn()
    state = jet(conn)
    conn.lua.execute("Game.GetWinningTeam=function() return 2 end")
    actor, = asyncio.run(state.get_units())
    assert actor.game_over and not actor.targets and actor.ready_to_move is False
    assert not conn.operations
