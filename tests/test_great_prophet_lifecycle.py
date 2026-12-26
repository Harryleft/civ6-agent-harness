"""Great Prophet lifecycle through GameState and real Lua, without a live game."""
import asyncio
import pytest
from civ_api import GameState, lua
from test_unit_effect_confirmation import EffectConn, quick_confirmation  # noqa: F401


UNIT_ID = 196608


def activate(state):
    return asyncio.run(state.activate_great_person(UNIT_ID))


@pytest.mark.parametrize('setup', [
    # Founding readiness must not claim that an unconsumed actor completed activation.
    'beliefs=2;hasProphet=true;Events.UnitOperationStarted.Fire(0,196608,31)',
    'beliefs=2;hasProphet=true;Events.UnitOperationStarted.Fire(0,196608,31);Events.UnitRemovedFromMap.Fire(0,196608)',
])
def test_readiness_does_not_confirm_while_prophet_still_exists(setup):
    conn = EffectConn('prophet')
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute(setup)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_summary is not None


@pytest.mark.parametrize('change', [
    'u.x=20', 'u.y=18', 'u.kind=1', 'u.individual=43', 'u.class=8',
    'u.owner=1', 'beliefs=2', 'createdReligion=4', 'u.moves=0',
    'turn=42', 'u.allowed=false',
])
def test_observer_setup_cannot_submit_stale_prophet_identity_or_founding_state(change):
    conn = EffectConn('prophet')
    # Observer installation is between preflight and native entry.
    conn.lua.execute('''
local add=Events.UnitOperationStarted.Add
Events.UnitOperationStarted.Add=function(handler)
 add(handler)
 ''' + change + '''
end
''')
    state = GameState(conn)
    result = activate(state)
    assert result.startswith('Error: UNIT_EFFECT_REFUSED|'), result
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None
    assert conn.lua.eval('Events.UnitOperationStarted.Count()') == 0
    assert conn.lua.eval('Events.UnitRemovedFromMap.Count()') == 0


@pytest.mark.parametrize('detail', [
    'beliefs_earned:0->0 prophet:removed', 'beliefs_earned:2->1 prophet:removed', 'beliefs_earned:0->2',
    'beliefs_earned:0->2 prophet:removed extra', 'beliefs_earned:0->1 prophet:removed',
])
def test_incomplete_or_contradictory_prophet_receipt_is_not_readiness(detail):
    token = 'a' * 32
    row = f'UNIT_EFFECT_CONFIRMED|{token}|activate_great_person|{UNIT_ID}|prophet|42|{detail}|at:19,17'
    assert lua.parse_unit_effect_confirmation([row], 'activate_great_person', UNIT_ID, token) is None


@pytest.mark.parametrize('eligibility', ['true', 'false', 'nil', '1', '"true"'])
def test_native_site_eligibility_is_required_and_receives_exact_current_coordinates(eligibility):
    conn = EffectConn('prophet')
    conn.lua.execute('''
UnitManager.CanStartOperation=function(actor,op,unused,params,visible)
 assert(actor.id==196608 and op==31 and unused==nil and visible==true)
 assert(params.x==19 and params.y==17)
 return ''' + eligibility + '''
end
''')
    state = GameState(conn)
    result = activate(state)
    if eligibility == 'true':
        assert result.startswith('RELIGION_FOUNDING_READY|'), result
        assert 'prophet:removed' in result and 'consumption confirmed' in result
        assert conn.lua.eval('#submissions') == 1
        assert conn.lua.eval('submissions[1].op') == 31
        assert conn.lua.eval('submissions[1].params.x') == 19
        assert conn.lua.eval('submissions[1].params.y') == 17
        assert conn.lua.eval('createdReligion') == -1  # readiness is not a founded religion
        assert conn.lua.eval('units[196608]') is None
        assert state.pending_action_summary is None
    else:
        assert result.startswith('Error: UNIT_EFFECT_REFUSED|'), result
        assert conn.lua.eval('#submissions') == 0
        assert state.pending_action_summary is None


@pytest.mark.parametrize('setup', [
    'Events.UnitOperationStarted.Fire(0,196608,31);removeUnit()',
    'beliefs=2;hasProphet=true;removeUnit()',
    'beliefs=2;hasProphet=true;Events.UnitOperationStarted.Fire(1,196608,31);removeUnit()',
    'beliefs=2;hasProphet=true;Events.UnitOperationStarted.Fire(0,262144,31);removeUnit()',
    'beliefs=2;hasProphet=true;Events.UnitOperationStarted.Fire(0,196608,32);removeUnit()',
    'beliefs=2;hasProphet=true;Events.UnitOperationStarted.Fire(0,196608,31);units[196608]=nil',
    'beliefs=2;hasProphet=false;Events.UnitOperationStarted.Fire(0,196608,31);removeUnit()',
    'beliefs=2;unreadable_founding_flag=true;Events.UnitOperationStarted.Fire(0,196608,31);removeUnit()',
    'beliefs=2;hasProphet=true;createdReligion=4;Events.UnitOperationStarted.Fire(0,196608,31);removeUnit()',
    'beliefs=2;hasProphet=true;Events.UnitOperationStarted.Fire(0,196608,31);removeUnit();busy=true',
])
def test_missing_conflicting_or_unreadable_evidence_stays_unknown_without_resubmission(setup):
    conn = EffectConn('prophet')
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute(setup)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_summary is not None


def test_consumption_requires_both_native_and_owned_rosters_to_report_absence():
    conn = EffectConn('prophet')
    conn.lua.execute('''
deferred=true
Players[0].GetUnits=function() return {FindID=function(_,id) return u end} end
''')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute('applyEffect(31)')
    assert 'OUTCOME_UNKNOWN' in activate(state)
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change,restore', [
    ('turn=42', 'turn=41'), ('seed=123', 'seed=719665280'),
    ('PlayerConfigurations[1]=PlayerConfigurations[0];Game.GetLocalPlayer=function() return 1 end',
     'Game.GetLocalPlayer=function() return 0 end'),
])
def test_pending_activation_cannot_complete_in_a_different_world_turn_or_owner(change, restore):
    conn = EffectConn('prophet')
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute(restore + ';applyEffect(31)')
    assert 'OUTCOME_UNKNOWN' in activate(state)
    assert conn.lua.eval('#submissions') == 1


def test_delayed_activation_and_lost_reply_confirm_without_a_second_native_request():
    for lost in (False, True):
        conn = EffectConn('prophet')
        conn.lose_reply = lost
        conn.lua.execute('deferred=true')
        state = GameState(conn)
        assert 'OUTCOME_UNKNOWN' in activate(state)
        conn.lua.execute('applyEffect(31)')
        assert activate(state).startswith('RELIGION_FOUNDING_READY|')
        assert conn.lua.eval('#submissions') == 1
        assert state.pending_action_summary is None


class ProphetJourneyConn(EffectConn):
    """A founding-ready Prophet and player religion operations in one Lua world."""

    def __init__(self, site):
        super().__init__('prophet')
        self.lua.globals().nativeSite = site
        self.lua.execute('''
pantheon=1;religions={};deferredReligion=nil
local function definitions(rows,key)
 local t={}
 for _,row in ipairs(rows) do
  row.Name=row[key];row.Description=row.Name
  t[row.Index]=row;t[row[key]]=row
 end
 return setmetatable(t,{__call=function()
  local i=0;return function() i=i+1;return rows[i] end
 end})
end
GameInfo.Religions=definitions({
 {Index=0,Hash=200,ReligionType='RELIGION_PANTHEON',Pantheon=true,RequiresCustomName=false},
 {Index=4,Hash=204,ReligionType='RELIGION_BUDDHISM',Pantheon=false,RequiresCustomName=false}
},'ReligionType')
GameInfo.Beliefs=definitions({
 {Index=10,Hash=110,BeliefType='BELIEF_WORK',BeliefClassType='BELIEF_CLASS_FOLLOWER'},
 {Index=20,Hash=120,BeliefType='BELIEF_PROPERTY',BeliefClassType='BELIEF_CLASS_FOUNDER'}
},'BeliefType')
local originalReligion=Players[0]:GetReligion()
originalReligion.GetPantheon=function() return pantheon end
originalReligion.GetFaithBalance=function() return 100 end
Players[0].GetReligion=function() return originalReligion end
Game.GetReligion=function() return {
 GetReligions=function() return religions end,
 HasBeenFounded=function(_,id) return createdReligion==id end,
 IsInSomePantheon=function() return false end,
 IsInSomeReligion=function(_,id)
  for _,record in ipairs(religions) do
   for _,belief in ipairs(record.Beliefs) do if belief==id then return true end end
  end
  return false
 end,
 IsTooManyForReligion=function() return false end
} end
PlayerOperations={FOUND_RELIGION=11,ADD_BELIEF=12,
 PARAM_BELIEF_TYPE='belief',PARAM_RELIGION_TYPE='religion',PARAM_INSERT_MODE='insert',VALUE_EXCLUSIVE=1}
UnitManager.CanStartOperation=function(actor,op,unused,params)
 assert(actor.id==196608 and op==31 and params.x==actor.x and params.y==actor.y)
 return nativeSite=='holy_site' or nativeSite=='stonehenge'
end
function applyReligionChoice(op,p)
 if op==11 then
  assert(p.religion==204)
  createdReligion=4;religions={{Religion=4,Founder=0,Beliefs={}}}
 else
  local id=p.belief==110 and 10 or 20
  table.insert(religions[1].Beliefs,id)
 end
end
UI.RequestPlayerOperation=function(owner,op,p)
 assert(owner==0)
 table.insert(submissions,{op=op,params=p})
 if deferredReligion~=#submissions then applyReligionChoice(op,p) end
end
''')


RELIGION_ARGS = ('RELIGION_BUDDHISM', 'BELIEF_WORK', 'BELIEF_PROPERTY')


def test_founding_guidance_includes_the_snapshot_stonehenge_alternative():
    from civ_api import narrate

    conn = ProphetJourneyConn('stonehenge')
    options = asyncio.run(GameState(conn).get_religion_founding_status())
    guidance = narrate.narrate_religion_founding_status(options)
    assert 'Holy Site' in guidance and 'Stonehenge' in guidance


def test_prophet_readiness_requires_the_two_belief_minimum_used_by_religion_selection():
    conn = ProphetJourneyConn('holy_site')
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute('beliefs=1;hasProphet=true;Events.UnitOperationStarted.Fire(0,196608,31);removeUnit()')
    assert 'OUTCOME_UNKNOWN' in activate(state)
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_summary is not None
