"""Scientist activation lifecycle through public GameState and real offline Lua."""
import asyncio
import pytest
from civ_api import GameState
from test_unit_effect_confirmation import EffectConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('change', [
    'u.individual=43', 'u.class=4', 'u.charges=0', 'u.charges=3',
    'u.x=20', 'u.kind=2', 'u.owner=1', 'u.id=262144',
    'u.allowed=false', 'turn=turn+1', 'seed=seed+1', 'busy=true',
])
def test_changed_scientist_after_observer_registration_is_not_submitted(change):
    conn = EffectConn()
    conn.lua.execute('''
local add=Events.UnitGreatPersonActivated.Add
Events.UnitGreatPersonActivated.Add=function(handler)
 add(handler)
 ''' + change + '''
end
''')
    state = GameState(conn)
    result = asyncio.run(state.activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 0, result
    assert result.startswith('Error: UNIT_EFFECT_REFUSED|')
    assert state.pending_action_summary is None
    assert conn.lua.eval('Events.UnitGreatPersonActivated.Count()') == 0
    assert conn.lua.eval('Events.UnitRemovedFromMap.Count()') == 0


@pytest.mark.parametrize('change', ['u.individual=43', 'u.charges=3', 'u.x=20'])
def test_scientist_change_during_final_permission_check_is_not_submitted(change):
    conn = EffectConn()
    conn.lua.execute('''
local check=UnitManager.CanStartCommand
local calls=0
UnitManager.CanStartCommand=function(...)
 calls=calls+1
 if calls==2 then ''' + change + ''' end
 return check(...)
end
''')
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 0, result
    assert result.startswith('Error: UNIT_EFFECT_REFUSED|')


@pytest.mark.parametrize('change,restore', [
    ('u.individual=43', 'u.individual=42'),
    ('u.class=4', 'u.class=3'),
    ('u.x=20', 'u.x=19'),
    ('u.kind=2', 'u.kind=1'),
    ('u.owner=1', 'u.owner=0'),
    ('u.id=262144', 'u.id=196608'),
])
def test_observed_scientist_identity_conflict_cannot_be_erased(change, restore):
    conn = EffectConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute(restore + ';applyEffect(30)')
    result = asyncio.run(state.activate_great_person(196608))
    assert 'OUTCOME_UNKNOWN' in result, result
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('field', ['GetIndividual', 'GetClass'])
def test_temporarily_unreadable_scientist_identity_can_recover_without_resubmission(field):
    conn = EffectConn()
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('''
local original=u.GetGreatPerson
u.GetGreatPerson=function(self)
 local gp=original(self)
 gp.''' + field + '''=function() error('temporarily unreadable') end
 return gp
end
savedGetGreatPerson=original
''')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('u.GetGreatPerson=savedGetGreatPerson;applyEffect(30)')
    assert asyncio.run(state.activate_great_person(196608)).startswith('GP_ACTIVATED|')
    assert conn.lua.eval('#submissions') == 1


def test_scientist_advice_distinguishes_passive_action_and_current_permission():
    from civ_api import narrate_gp_advisor
    from test_gp_advisor_native import connection, read

    conn = connection()
    conn.lua.execute("""
local gp=unit:GetGreatPerson()
gp.GetIndividual=function() return 42 end
gp.HasPassiveEffect=function() return true end
gp.GetPassiveEffectText=function() return 'Nearby healing aura' end
Game.GetGreatPeople=function() return {GetPastTimeline=function() return {
 {Individual=42,Class=3,Claimant=1,ActionEffectText='Other player'},
 {Individual=42,Class=3,Claimant=0,ActionUsageText='At a valid tile',ActionEffectText='Technology boost'}
} end} end
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
UnitManager.CanStartCommand=function(actor,hash,visible,results)
 assert(actor==unit and hash==30 and visible==false and results==true)
 return false
end
""")
    info = read(conn)
    assert info.cities[0].can_activate is True  # A highlighted destination.
    text = narrate_gp_advisor(info)
    assert 'Nearby healing aura' in text and 'Technology boost' in text
    assert 'At a valid tile' in text and 'Other player' not in text
    assert 'individual:42' in text and 'activate here now: no' in text
    conn.lua.execute('unit:GetGreatPerson().HasPassiveEffect=function() return false end')
    conn.lua.execute('UnitManager.CanStartCommand=function() return true end')
    text = narrate_gp_advisor(read(conn))
    assert 'Passive: none' in text and 'activate here now: yes' in text


def test_scientist_unknown_ability_and_permission_preserve_highlights():
    from civ_api import narrate_gp_advisor
    from test_gp_advisor_native import connection, read

    info = read(connection())
    assert info.cities[0].can_activate is True
    text = narrate_gp_advisor(info)
    assert 'Passive: unknown' in text and 'activate here now: unknown' in text


def scientist_tech_connection():
    conn = EffectConn()
    conn.lua.execute("""
u.charges=1
local techs={{Index=0,TechnologyType='TECH_ALPHA'},{Index=1,TechnologyType='TECH_BETA'},
 {Index=2,TechnologyType='TECH_HIDDEN'}}
GameInfo.Technologies=function()
 local i=0;return function() i=i+1;return techs[i] end
end
research={boosted={[0]=false,true},complete={[0]=false,false},progress={[0]=12.5,0}}
research.IsTechRevealed=function(_,i) return i~=2 end
research.HasBoostBeenTriggered=function(self,i) assert(i~=2);return self.boosted[i] end
research.HasTech=function(self,i) assert(i~=2);return self.complete[i] end
research.GetResearchProgress=function(self,i) assert(i~=2);return self.progress[i] end
Players[0].GetTechs=function() return research end
""")
    return conn


def test_consumed_scientist_reports_only_observed_visible_changes_without_attribution():
    conn = scientist_tech_connection()
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('research.boosted[0]=true;research.progress[0]=42.75;research.complete[1]=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('applyEffect(30)')
    result = asyncio.run(state.activate_great_person(196608))
    assert result.startswith('GP_ACTIVATED|') and 'scientist:removed' in result
    assert 'TECH_ALPHA boost' in result and 'progress 12.5->42.75' in result
    assert 'TECH_BETA completed' in result and 'TECH_BETA boost' not in result
    assert 'TECH_HIDDEN' not in result and 'attribution unverified' in result
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change,expected', [
    ('', 'no visible tech changes observed'),
    ('research.GetResearchProgress=nil', 'tech changes unknown'),
    ('research.boosted[0]=1', 'tech changes unknown'),
    ('research.progress[0]=0/0', 'tech changes unknown'),
])
def test_unavailable_or_unchanged_science_is_not_an_activation_failure(change, expected):
    conn = scientist_tech_connection()
    conn.lua.execute('local activate=applyEffect;applyEffect=function(op) activate(op);' + change + ' end')
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert result.startswith('GP_ACTIVATED|') and expected in result
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change,expected', [
    ('', 'TELEPORTED|'), ('allowed=false', 'Error: TRADER_REFUSED|'),
    ('domestic.owner=1', 'Error: TRADER_REFUSED|'),
    ('scientist.individual=nil', 'Error: TRADER_REFUSED|'),
])
def test_scientist_city_transfer_uses_native_permission_without_starting_trade(change, expected):
    from test_trader_confirmation import TraderConn

    conn = TraderConn()
    conn.lua.execute("""
scientist=units[196608];scientist.individual=42
GameInfo.Units[5]={UnitType='UNIT_GREAT_SCIENTIST',MakeTradeRoute=false}
scientist.GetGreatPerson=function(self) return {GetIndividual=function() return self.individual end,
 GetClass=function() return 3 end} end
""" + change)
    state = GameState(conn)
    result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert result.startswith(expected), result
    if change:
        assert conn.lua.eval('#submissions') == 0
    else:
        assert conn.lua.eval('#submissions==1 and submissions[1].op==20 and scientist.x==20 and scientist.y==20')
        assert asyncio.run(state.make_trade_route(196608, 30, 30)).outcome['status'] == 'not_submitted'
        assert conn.lua.eval('#submissions==1 and activeCount()==0')


def test_scientist_rate_is_observed_separately_from_one_time_progress_after_lost_reply():
    conn = scientist_tech_connection()
    conn.lua.execute("""
research.rate=24.5
research.GetScienceYield=function(self) return self.rate end
local activate=applyEffect
applyEffect=function(op) activate(op);research.rate=27.25 end
""")
    conn.lose_reply = True
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    result = asyncio.run(state.activate_great_person(196608))
    assert 'science per turn 24.5->27.25' in result and 'no visible tech changes observed' in result
    assert 'scientist:removed' in result and 'attribution unverified' in result
    assert conn.lua.eval('#submissions') == 1


def test_spent_charge_on_present_scientist_does_not_claim_removal():
    conn = scientist_tech_connection()
    conn.lua.execute('removeUnit=function() end')
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert 'charges_remaining:0' in result and 'scientist:present' in result
    assert 'removed' not in result


@pytest.mark.parametrize('change', ['turn=turn+1', 'seed=seed+1', 'fail_request=true'])
def test_scope_change_or_native_interruption_cannot_claim_scientist_rewards(change):
    conn = scientist_tech_connection()
    conn.lua.execute('local activate=applyEffect;applyEffect=function(op) activate(op);research.boosted[0]=true;'
                     + change + ' end')
    state = GameState(conn)
    for _ in range(2):
        result = asyncio.run(state.activate_great_person(196608))
        assert 'OUTCOME_UNKNOWN' in result and 'TECH_ALPHA' not in result
    assert conn.lua.eval('#submissions') == 1


def test_other_great_people_do_not_collect_scientist_observations():
    conn = scientist_tech_connection()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_GREAT_ENGINEER'
reads=0;Players[0].GetTechs=function() reads=reads+1;return research end
""")
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert result.startswith('GP_ACTIVATED|') and 'scientist:' not in result
    assert conn.lua.eval('reads') == 0


def test_scientist_transfer_then_fresh_advice_on_later_turn():
    from test_trader_confirmation import TraderConn

    conn = TraderConn()
    conn.lua.execute("""
local actor=units[196608]
GameInfo.Units[5]={UnitType='UNIT_GREAT_SCIENTIST',MakeTradeRoute=false}
actor.GetName=function() return 'Scientist' end
actor.GetGreatPerson=function() return {
 GetIndividual=function() return 42 end,GetClass=function() return 3 end,
 GetActionCharges=function() return 1 end,GetActivationHighlightPlots=function() return {} end} end
GameInfo.GreatPersonClasses={[3]={GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST'}}
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
GameInfo.Districts={DISTRICT_CAMPUS={Index=1}}
UnitManager.CanStartCommand=function(unit,cmd)
 return cmd==30 and unit.x==20 and unit.y==20 and turn>41
end
""")
    state = GameState(conn)
    assert asyncio.run(state.get_gp_advisor(196608)).can_activate_here is False
    assert asyncio.run(state.teleport_to_city(196608, 20, 20)).startswith('TELEPORTED|')
    conn.lua.execute('turn=turn+1')
    info = asyncio.run(state.get_gp_advisor(196608))
    assert (info.individual_id, info.gp_x, info.gp_y, info.can_activate_here) == (42, 20, 20, True)
    assert conn.lua.eval('#submissions') == 1


def test_newly_hidden_tech_is_not_reported_and_cannot_prove_unchanged_research():
    conn = scientist_tech_connection()
    conn.lua.execute("""
local activate=applyEffect
applyEffect=function(op)
 activate(op)
 research.boosted[0]=true
 research.IsTechRevealed=function(_,i) return i==1 end
end
""")
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert 'tech changes unknown' in result and 'TECH_ALPHA' not in result
    assert 'no visible tech changes observed' not in result
