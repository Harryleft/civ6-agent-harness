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
def test_native_site_eligibility_uses_strict_untargeted_operation(eligibility):
    conn = EffectConn('prophet')
    conn.lua.execute('''
UnitManager.CanStartOperation=function(actor,op,unused,loose,results)
 assert(actor.id==196608 and op==31 and unused==nil and loose==false)
 assert(results==OperationResultsTypes.NO_TARGETS and actor.x==19 and actor.y==17)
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
        assert conn.lua.eval('submissions[1].params') is None
        assert 'at:19,17' in result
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
UnitManager.CanStartOperation=function(actor,op,unused,loose,results)
 assert(actor.id==196608 and op==31 and loose==false and results==OperationResultsTypes.NO_TARGETS)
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


@pytest.mark.parametrize('flag', ['hasProphet=false', 'unreadable_founding_flag=true'])
def test_consumption_and_earned_beliefs_survive_loss_of_pre_activation_unit_flag(flag):
    conn = EffectConn('prophet')
    conn.lua.execute('deferred=true;hasProphet=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute('applyEffect(31);' + flag)
    assert activate(state).startswith('RELIGION_FOUNDING_READY|')
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('site', ['holy_site', 'stonehenge'])
def test_journey_shows_earned_beliefs_then_resumes_an_interrupted_choice(site):
    conn = ProphetJourneyConn(site)
    state = GameState(conn)
    assert asyncio.run(state.get_religion_founding_status()).beliefs_earned == 0
    assert activate(state).startswith('RELIGION_FOUNDING_READY|')
    status = asyncio.run(state.get_religion_founding_status())
    assert status.beliefs_earned == 2 and not status.has_religion
    conn.lua.execute('deferredReligion=3')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.found_religion(*RELIGION_ARGS))
    assert conn.lua.eval('#submissions') == 3
    conn.lua.execute('applyReligionChoice(submissions[3].op,submissions[3].params)')
    assert asyncio.run(state.found_religion(*RELIGION_ARGS)).startswith('RELIGION_FOUNDED|')
    assert conn.lua.eval('#submissions') == 4
    assert conn.lua.eval('religions[1].Beliefs[1]==10 and religions[1].Beliefs[2]==20')


@pytest.mark.parametrize('group', ['ENHANCER', 'WORSHIP', 'FOUNDER', 'PANTHEON', 'FOLLOWER'])
def test_second_belief_accepts_a_distinct_non_pantheon_class(group):
    from test_religion_belief_availability import query_conn

    conn = query_conn()
    conn.lua.execute(f"pantheon=1;GameInfo.Beliefs[20].BeliefClassType='BELIEF_CLASS_{group}'")
    state = GameState(conn)
    result = asyncio.run(state.found_religion(*RELIGION_ARGS))
    if group in {'PANTHEON', 'FOLLOWER'}:
        assert result.startswith('Error: RELIGION_PLAN_REFUSED|')
        assert conn.lua.eval('#submissions') == 0
    else:
        assert result.startswith('RELIGION_FOUNDED|'), result
        assert conn.lua.eval('religions[1].Beliefs[2]') == 20
        assert conn.lua.eval('#submissions') == 3


def custom_connection():
    from test_religion_belief_availability import query_conn

    conn = query_conn()
    conn.lua.execute('''
pantheon=1;rename=true
GameCapabilities={HasCapability=function(key) assert(key=='CAPABILITY_RENAME');return rename end}
Locale.ToUpper=string.upper
PlayerOperations.PARAM_RELIGION_CUSTOM_NAME='name'
religion.GetName=function(_,id) if id==6 then return observedName end end
local apply=applyReligion
function applyReligion(op,p)
 apply(op,p)
 if op==11 then observedName=overrideName or p.name end
end
''')
    return conn


CUSTOM_ARGS = ('RELIGION_CUSTOM', *RELIGION_ARGS[1:])
CUSTOM_NAME = '山海 | "月"'


def test_custom_religion_native_name_and_noop_are_bound_to_the_original_choice():
    from civ_api import narrate, parse_command, server
    from test_server import make_ctx

    conn = custom_connection()
    state = GameState(conn)
    status = asyncio.run(state.get_religion_founding_status())
    assert 'RELIGION_CUSTOM' in status.custom_name_required
    assert '--custom-name' in narrate.narrate_religion_founding_status(status)
    command = parse_command("religion found " + " ".join(CUSTOM_ARGS) + " --custom-name '" + CUSTOM_NAME + "'")
    result = asyncio.run(server.found_religion(make_ctx(game=state), **command.arguments))
    assert result.startswith('RELIGION_FOUNDED|'), result
    assert conn.lua.eval('submissions[1].params.name') == CUSTOM_NAME
    assert asyncio.run(state.get_religion_founding_status()).religion_name == CUSTOM_NAME
    assert asyncio.run(state.found_religion(*CUSTOM_ARGS, custom_name=CUSTOM_NAME)).startswith('RELIGION_UNCHANGED|')
    assert asyncio.run(state.found_religion(*CUSTOM_ARGS, custom_name='另一个')).startswith('Error:')
    assert conn.lua.eval('#submissions') == 3


def test_wrong_custom_name_blocks_beliefs_and_retry_cannot_change_intent():
    conn = custom_connection()
    conn.lua.execute("overrideName='Other'")
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.found_religion(*CUSTOM_ARGS, custom_name=CUSTOM_NAME))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.found_religion(*CUSTOM_ARGS, custom_name='Other'))
    assert conn.lua.eval('#submissions') == 1
    conn.lua.globals().observedName = CUSTOM_NAME
    assert asyncio.run(state.found_religion(*CUSTOM_ARGS, custom_name=CUSTOM_NAME)).startswith('RELIGION_FOUNDED|')
    assert conn.lua.eval('#submissions') == 3


@pytest.mark.parametrize('name', [None, '', '   ', 'a\nb', '名' * 33, 'LOC_UI_RELIGION_CHOOSE_RELIGION_NAME'])
def test_invalid_custom_religion_name_never_consumes_a_choice(name):
    conn = custom_connection()
    state = GameState(conn)
    assert asyncio.run(state.found_religion(*CUSTOM_ARGS, custom_name=name)).startswith('Error:')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


def test_native_rename_disabled_uses_only_the_localized_default():
    conn = custom_connection()
    conn.lua.execute("rename=false;GameInfo.Religions[6].Name='Default name'")
    state = GameState(conn)
    assert 'RELIGION_CUSTOM' not in asyncio.run(state.get_religion_founding_status()).custom_name_required
    assert asyncio.run(state.found_religion(*CUSTOM_ARGS, custom_name=CUSTOM_NAME)).startswith('Error:')
    assert conn.lua.eval('#submissions') == 0
    assert asyncio.run(state.found_religion(*CUSTOM_ARGS)).startswith('RELIGION_FOUNDED|')
    assert conn.lua.eval('submissions[1].params.name') == 'Default name'


@pytest.mark.parametrize('setup', [
    'GameCapabilities=nil', 'PlayerOperations.PARAM_RELIGION_CUSTOM_NAME=nil',
    'takenReligions[6]=true', 'tooMany[20]=true', 'pantheon=-1',
])
def test_unavailable_custom_religion_or_belief_refuses_without_submission(setup):
    conn = custom_connection()
    conn.lua.execute(setup)
    state = GameState(conn)
    assert asyncio.run(state.found_religion(*CUSTOM_ARGS, custom_name=CUSTOM_NAME)).startswith('Error:')
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize('spawned', [True, False])
def test_single_instance_prophet_recruitment_needs_the_new_individual(spawned):
    from test_great_person_pool_confirmation import GreatPeopleConn

    conn = GreatPeopleConn()
    conn.lua.execute('''
GameInfo.GreatPersonClasses={[3]={GreatPersonClassType='GREAT_PERSON_CLASS_PROPHET',MaxPlayerInstances=1}}
GameInfo.GreatPersonIndividuals[42]={Name='Test Prophet',GreatPersonClassType='GREAT_PERSON_CLASS_PROPHET'}
function applyPool(op,p)
 assert(op==10 and p.individual==42)
 current={{Class=3,Cost=2147483647}}
 addGP(262144,''' + ('42' if spawned else '43') + ''')
end
''')
    state = GameState(conn)
    result = asyncio.run(state.recruit_great_person(42))
    if spawned:
        assert result.startswith('RECRUITED|Test Prophet|individual:42|')
        assert 'gp_points_net_change:0|unit:262144' in result
    else:
        assert 'OUTCOME_UNKNOWN' in result
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.recruit_great_person(42))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('flag,expected', [('true', True), ('false', False), ('nil', None)])
def test_unactivated_prophet_possession_is_distinct_from_earned_beliefs(flag, expected):
    from civ_api import narrate

    conn = ProphetJourneyConn('holy_site')
    conn.lua.execute('hasProphet=' + flag)
    status = asyncio.run(GameState(conn).get_religion_founding_status())
    assert status.beliefs_earned == 0
    assert status.has_founding_unit is expected
    label = {True: 'yes', False: 'no', None: 'unknown'}[expected]
    assert 'Founding unit held: ' + label in narrate.narrate_religion_founding_status(status)
    assert conn.lua.eval('#submissions') == 0


def test_displaced_prophet_cannot_certify_consumption_at_the_original_site():
    conn = EffectConn('prophet')
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute('u.x=20')
    assert 'OUTCOME_UNKNOWN' in activate(state)
    conn.lua.execute('applyEffect(31)')
    assert 'OUTCOME_UNKNOWN' in activate(state)
    assert conn.lua.eval('#submissions') == 1


def test_new_turn_may_recheck_an_unsubmitted_prophet_at_a_valid_site():
    conn = ProphetJourneyConn('invalid')
    state = GameState(conn)
    assert activate(state).startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    conn.lua.execute("turn=42;u.x=20;nativeSite='holy_site'")
    result = activate(state)
    assert result.startswith('RELIGION_FOUNDING_READY|') and 'at:20,17' in result
    assert conn.lua.eval('#submissions') == 1
