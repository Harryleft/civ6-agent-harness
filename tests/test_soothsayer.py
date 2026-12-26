"""Apocalypse actions through public unit_action and Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, narrate, patch_runtime, server, validate_arguments
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn
from test_unit_upgrade_hint import UpgradeHintConn


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


class Apocalypse(EffectConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
u.kind=4
GameInfo.Units[4]={UnitType='UNIT_SOOTHSAYER'}
u.GetDisasterCharges=function(self) return self.charges end
disaster='UNITOPERATION_CAUSE_DISASTER'
sacrifice='UNITOPERATION_SOOTHSAYER_SACRIFICE'
GameInfo.UnitOperations[disaster]={OperationType=disaster,Hash=-81}
GameInfo.UnitOperations[sacrifice]={OperationType=sacrifice,Hash=82}
GameInfo.RandomEvents={[7]={RandomEventType='RANDOM_EVENT_VOLCANO_TRIGGERED',UnitTriggered=true},
 [8]={RandomEventType='RANDOM_EVENT_VOLCANO_GENTLE',UnitTriggered=false}}
Events.RandomEventOccurred=event()
GameInfo.EmergencyAlliances={[12]={EmergencyType='EMERGENCY_SOOTHSAYER'}}
contest={EmergencyType=12,HasBegun=true,TurnsLeft=3,MemberIDs={0,1},ScoresTables={[0]=6,[1]=55}}
Game.GetEmergencyManager=function() return {GetEmergencyInfoTable=function(_,owner)
 assert(owner==0);return {contest} end} end
victim=addUnit(262145,true,0)
victim.owner=0;victim.x=20;victim.y=17;victim.kind=5;victim.combat=32
for _,name in ipairs({'GetX','GetY','GetOwner','GetType'}) do victim[name]=u[name] end
victim.GetCombat=function(self) return self.combat end
Map.GetPlotDistance=function(x,y,a,b) return math.max(math.abs(x-a),math.abs(y-b)) end
MapLayers={ANY=-1}
stack={victim}
Units={GetUnitsInPlotLayerID=function(x,y,layer) assert(x==20 and y==17 and layer==-1);return stack end}
UnitManager.GetOperationTargets=function(actor,op) assert(actor==u and op==sacrifice);return targets end
UnitManager.CanStartOperation=function(actor,op,unused,p,result)
 assert(actor==u and unused==nil)
 if op==-81 then assert(p==false and result==OperationResultsTypes.NO_TARGETS)
 else assert(op==sacrifice and p.x==20 and p.y==17) end
 if replace then victim.id=327681 end
 return actor.allowed
end
function cause()
 Events.UnitOperationStarted.Fire(0,196608,-81)
 u.charges=u.charges-1
 if u.charges==0 then removeUnit() end
 Events.RandomEventOccurred.Fire(7,2,20,17,0,38,90)
end
function offer()
 Events.UnitOperationStarted.Fire(0,196608,82)
 units[victim.id]=nil;stack={}
 Events.UnitRemovedFromMap.Fire(0,victim.id)
 contest.ScoresTables[0]=38
end
UnitManager.RequestOperation=function(actor,op,...)
 assert(actor==u)
 table.insert(submissions,op)
 if op==-81 then assert(select('#',...)==0);if not deferred then cause() end
 else local p=...;assert(op==sacrifice and p.x==20 and p.y==17);if not deferred then offer() end end
end
""")
        self.ctx = make_ctx(game=GameState(self))

    def act(self, action='cause_disaster', *coords):
        return asyncio.run(server.unit_action(self.ctx, 196608, action, *coords))


def test_disaster_charge_observation_refreshes_after_promotion_or_unreadable_stat():
    conn = UpgradeHintConn("""
GameInfo.Units[21]={UnitType='UNIT_SOOTHSAYER'}
remaining=0;unit.GetDisasterCharges=function() return remaining end
unit.GetActionCharges=function() return 99 end
""")
    game = GameState(conn)
    for count in [0, 4, None]:
        conn.lua.execute(f'remaining={count if count is not None else "nil"}')
        unit = asyncio.run(game.get_units())[0]
        assert unit.action_charges == count and unit.build_charges == 0
        assert f"disaster charges:{count if count is not None else 'unknown'}" in narrate.narrate_units([unit])


@pytest.mark.parametrize('charges', [1, 4])
def test_disaster_needs_no_target_and_can_consume_final_charge(charges):
    conn = Apocalypse()
    conn.lua.execute(f'u.charges={charges}')
    result = conn.act()
    assert result.startswith('CAUSE_DISASTER_CONFIRMED|')
    assert 'RANDOM_EVENT_VOLCANO_TRIGGERED' in result and f'charges_remaining:{charges-1}' in result
    assert conn.lua.eval('#submissions==1 and submissions[1]==-81')


def test_sacrifice_records_own_loss_and_competition_score():
    conn = Apocalypse()
    result = conn.act('soothsayer_sacrifice', 20, 17)
    assert result.startswith('SOOTHSAYER_SACRIFICE_CONFIRMED|')
    assert 'sacrificed:262145' in result and 'score:6->38' in result
    assert conn.lua.eval('#submissions==1 and submissions[1]==sacrifice and u.charges==2')


@pytest.mark.parametrize('setup', ['u.kind=1', 'u.id=262144', 'u.moves=0', 'u.allowed=false',
    'u.charges=0', 'u.charges=nil', 'Events.RandomEventOccurred=nil'])
def test_disaster_refused_before_submission(setup):
    conn = Apocalypse()
    conn.lua.execute(setup)
    assert 'CAUSE_DISASTER_REFUSED' in conn.act()
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize('setup', ['contest.HasBegun=false', 'contest.MemberIDs={1}', 'contest.TurnsLeft=-1',
    'targets.plots={}', 'victim.owner=1', 'victim.combat=0', 'stack={victim,victim}', 'replace=true',
    'u.allowed=false', 'u.x=15', 'contest.ScoresTables[0]=nil'])
def test_sacrifice_invalid_or_ambiguous_target_never_submits(setup):
    conn = Apocalypse()
    conn.lua.execute(setup)
    assert 'SOOTHSAYER_SACRIFICE_REFUSED' in conn.act('soothsayer_sacrifice', 20, 17)
    assert conn.lua.eval('#submissions') == 0


def test_late_disaster_event_must_be_unit_triggered_and_local():
    conn = Apocalypse()
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in conn.act()
    conn.lua.execute("""
Events.UnitOperationStarted.Fire(0,196608,-81);u.charges=1
Events.RandomEventOccurred.Fire(8,1,19,17)
Events.RandomEventOccurred.Fire(7,2,42,37)
""")
    assert 'OUTCOME_UNKNOWN' in conn.act()
    conn.lua.execute('Events.RandomEventOccurred.Fire(7,2,20,17)')
    assert 'CAUSE_DISASTER_CONFIRMED' in conn.act()
    assert conn.lua.eval('#submissions') == 1


def test_loss_without_score_stays_pending_and_retries_do_not_sacrifice_again():
    conn = Apocalypse()
    conn.lua.execute('deferred=true')
    args = ('soothsayer_sacrifice', 20, 17)
    assert 'OUTCOME_UNKNOWN' in conn.act(*args)
    conn.lua.execute('offer();contest.ScoresTables[0]=6')
    assert 'OUTCOME_UNKNOWN' in conn.act('soothsayer_sacrifice', 21, 17)
    assert 'OUTCOME_UNKNOWN' in conn.act(*args)
    conn.lua.execute('contest.ScoresTables[0]=38')
    assert 'SOOTHSAYER_SACRIFICE_CONFIRMED' in conn.act(*args)
    assert conn.lua.eval('#submissions') == 1


def test_new_turn_cannot_confirm_old_disaster():
    conn = Apocalypse()
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in conn.act()
    conn.lua.execute('turn=turn+1;cause()')
    assert 'CONFIRMED|' not in conn.act()
    assert conn.lua.eval('#submissions') == 1


def test_only_sacrifice_accepts_and_requires_coordinates():
    assert validate_arguments('unit_action', dict(action='cause_disaster', unit_id=196608, target_x=20, target_y=17))
    assert validate_arguments('unit_action', dict(action='soothsayer_sacrifice', unit_id=196608))


@pytest.mark.parametrize('args', [('cause_disaster',), ('soothsayer_sacrifice', 20, 17)])
def test_lost_acknowledgement_reconciles_original_once(args):
    conn = Apocalypse()
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in conn.act(*args)
    assert conn.act(*args).startswith(args[0].upper() + '_CONFIRMED|')
    assert conn.lua.eval('#submissions==1 and Events.UnitOperationStarted.Count()==0')


@pytest.mark.parametrize('effect', [
    'u.charges=1;Events.RandomEventOccurred.Fire(7,2,19,17)',
    'Events.UnitOperationStarted.Fire(0,196608,-81);Events.RandomEventOccurred.Fire(7,2,19,17)',
    'cause();u.id=262144',
    'cause();u.x=18',
    'cause();removeUnit()',
    'u.charges=1;Events.UnitRemovedFromMap.Fire=function() end;cause()',
])
def test_disaster_requires_bound_operation_and_matching_consumption(effect):
    conn = Apocalypse()
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in conn.act()
    conn.lua.execute(effect)
    assert 'OUTCOME_UNKNOWN' in conn.act()
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('effect', [
    'contest.ScoresTables[0]=38;Events.UnitOperationStarted.Fire(0,196608,82)',
    'Events.UnitRemovedFromMap.Fire=function() end;offer()',
    'offer();units[victim.id]=victim',
    'offer();contest.EmergencyType=999',
])
def test_score_alone_or_unbound_loss_cannot_confirm_sacrifice(effect):
    conn = Apocalypse()
    conn.lua.execute('deferred=true')
    args = ('soothsayer_sacrifice', 20, 17)
    assert 'OUTCOME_UNKNOWN' in conn.act(*args)
    conn.lua.execute(effect)
    assert 'OUTCOME_UNKNOWN' in conn.act(*args)
    assert conn.lua.eval('#submissions') == 1
