"""General aura, retirement and formation readback through the offline Lua adapter."""
import asyncio

import pytest

from civ_api import GameState, narrate_gp_advisor
from test_gp_advisor_native import connection
from test_unit_effect_confirmation import EffectConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def advisor():
    conn = connection()
    conn.lua.execute("""
GameInfo.Units[20].UnitType='UNIT_GREAT_GENERAL'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL'
GameInfo.Districts.DISTRICT_ENCAMPMENT={Index=10,DistrictType='DISTRICT_ENCAMPMENT'}
GameInfo.GreatPersonIndividuals={[42]={GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL',
 GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_EL_CID', ActionEffectTileHighlighting=false}}
unit.GetOwner=function()return 0 end
unit.GetName=function()return 'El Cid' end
gp=unit:GetGreatPerson()
gp.GetIndividual=function()return 42 end
gp.HasPassiveEffect=function()return true end
gp.GetPassiveEffectText=function()return 'era-specific land aura' end
gp.GetAreaHighlightPlots=function()return {10,11,12} end
gp.GetActivationHighlightPlots=function()return {} end
PlayersVisibility={[0]={IsRevealed=function(_,index)return index~=12 end}}
Map.GetPlotByIndex=function(index)
 assert(index~=12)
 return {GetIndex=function()return index end,GetX=function()return index end,GetY=function()return 9 end}
end
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
UnitOperationResults={ADDITIONAL_DESCRIPTION='detail',FAILURE_REASONS='why'}
allowed=true
UI.IsGameCoreBusy=function()return false end
UnitManager.CanStartCommand=function(actor,cmd,loose,details)
 assert(actor==unit and cmd==30 and loose==false and details==true)
 return allowed,{detail={'Form a corps'},why=not allowed and {'Needs a standard land unit'} or nil}
end
GameInfo.UnitAbilities={[7]={UnitAbilityType='ABILITY_GREAT_GENERAL_STRENGTH'},
 [9]={UnitAbilityType='ABILITY_GREAT_GENERAL_MOVEMENT'}}
function ally(id,x,abilities)
 return {GetID=function()return id end,GetOwner=function()return 0 end,
  GetX=function()return x end,GetY=function()return 9 end,
  GetAbility=function()return {GetAbilities=function()return abilities end}end}
end
allies={unit,ally(65542,10,{7,9}),ally(65543,11,{}),ally(65544,12,{7})}
Players[0].GetUnits=function()return {Members=function()return ipairs(allies)end}end
""")
    return conn


def read(conn):
    return asyncio.run(GameState(conn).get_gp_advisor(65541))


def test_aura_is_separate_from_disabled_highlights_and_current_retirement():
    conn = advisor()
    result = read(conn)
    report = narrate_gp_advisor(result)
    assert 'era-specific land aura' in report
    assert 'GREAT_PERSON_INDIVIDUAL_EL_CID' in report and '65541' in report
    assert 'Form a corps' in report and 'Retire here: yes' in report
    assert result.general.area == [(10, 9), (11, 9)]
    assert result.general.abilities == [(65542, True, True), (65543, False, False)]
    assert '65544' not in report and '(12,9)' not in report
    assert 'highlights disabled' in report
    assert 'General -> Encampment' not in report
    conn.lua.execute('turn=turn+1;allowed=false;allies[2]=ally(65542,10,{9})')
    result = read(conn)
    assert result.general.abilities[0] == (65542, False, True)
    report = narrate_gp_advisor(result)
    assert 'Retire here: no' in report and 'Needs a standard land unit' in report


def test_missing_aura_or_permission_does_not_erase_retirement_plot_or_invent_a_denial():
    conn = advisor()
    conn.lua.execute("""
GameInfo.GreatPersonIndividuals[42].ActionEffectTileHighlighting=true
gp.GetActivationHighlightPlots=function()return {11}end
gp.GetAreaHighlightPlots=function()return {[2]=10}end
UnitManager.CanStartCommand=function()error('unavailable')end
""")
    result = read(conn)
    assert result.activation_plots == [(11, 9)]
    assert result.general.area is None and result.general.abilities is None
    assert 'Retire here: unknown' in narrate_gp_advisor(result)


def test_unreadable_ability_does_not_certify_absence_or_hide_other_units():
    conn = advisor()
    conn.lua.execute('allies[2]=ally(65542,10,{99})')
    assert read(conn).general.abilities == [(65542, None, None), (65543, False, False)]


def retirement():
    conn = EffectConn()
    conn.lua.execute("""
u.charges=1
GameInfo.Units[1].UnitType='UNIT_GREAT_GENERAL'
GameInfo.GreatPersonIndividuals={[42]={GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL',
 ActionRequiresMilitaryUnitDomain='DOMAIN_LAND',ActionRequiresUnitMilitaryFormation='STANDARD_MILITARY_FORMATION'}}
GameInfo.Units[4]={Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_LAND_COMBAT'}
MilitaryFormationTypes={STANDARD_FORMATION=4,CORPS_FORMATION=6,ARMY_FORMATION=8}
target=addUnit(196609,true,0)
target.kind=4;target.formation=4
target.GetType=function(self)return self.kind end
target.GetMilitaryFormation=function(self)return self.formation end
local apply=applyEffect
applyEffect=function(op)
 apply(op)
 if newLevel then target.formation=newLevel end
 if after then after() end
end
""")
    return conn


@pytest.mark.parametrize('formation,label', [(6, 'corps'), (8, 'army')])
def test_activation_and_same_tile_formation_change_are_both_observed(formation, label):
    conn = retirement()
    conn.lua.globals().newLevel = formation
    state = GameState(conn)
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    result = asyncio.run(state.activate_great_person(196608))
    assert result.startswith('GP_ACTIVATED|') and 'charges_remaining:0' in result
    assert f'target:196609 formation:standard->{label}' in result
    assert conn.lua.eval('#submissions') == 1 and state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'newLevel=nil', 'target.formation=6', 'target.GetOwner=function()return 1 end',
    'after=function()target.id=262145 end', 'after=function()units[196609]=nil end',
    'after=function()target.GetX=function()return 21 end end',
    'after=function()target.GetMilitaryFormation=nil end',
])
def test_retirement_alone_does_not_prove_a_formation_change(change):
    conn = retirement()
    conn.lua.execute('newLevel=6;' + change)
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert result.startswith('GP_ACTIVATED|') and 'rewards not measured' in result
    assert 'formation:standard->' not in result


def test_general_disappearance_after_submission_does_not_confirm_retirement():
    conn = retirement()
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('removeUnit();target.formation=6')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 1


def sun_tzu():
    from test_great_work_creation import CulturalConn

    conn = CulturalConn('GENERAL', final=True)
    conn.lua.execute("""
local def=GameInfo.GreatPersonIndividuals[42]
def.GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_SUN_TZU'
def.ActionCharges=0
local work=GameInfo.GreatWorks[38]
work.GreatPersonIndividualType=def.GreatPersonIndividualType
work.GreatWorkType='GREATWORK_SUN_TZU'
work.GreatWorkObjectType='GREATWORKOBJECT_WRITING'
""")
    return conn


def test_sun_tzu_zero_charges_still_creates_a_work_and_confirms_the_actual_slot():
    conn = sun_tzu()
    state = GameState(conn)
    result = asyncio.run(state.activate_great_person(196608))
    assert result.startswith('GREAT_WORK_CREATED|'), result
    assert 'work:GREATWORK_SUN_TZU index:98|city:65539 building:14 slot:0 unit_state:removed' in result
    assert conn.lua.eval('#submissions') == 1 and state.pending_action_summary is None


def test_sun_tzu_missing_work_evidence_does_not_confirm_on_removal_or_resubmit():
    conn = sun_tzu()
    conn.lua.execute('Events.GreatWorkCreated.Fire=function()end')
    state = GameState(conn)
    for _ in range(2):
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 1


def test_zero_charges_without_a_work_or_native_permission_still_refuses():
    for setup in ('GameInfo.GreatPersonIndividuals[42].GreatWorkCollection={}', 'u.allowed=false'):
        conn = sun_tzu()
        conn.lua.execute(setup)
        result = asyncio.run(GameState(conn).activate_great_person(196608))
        assert result.startswith('Error: UNIT_EFFECT_REFUSED|')
        assert conn.lua.eval('#submissions') == 0


def test_general_advisor_distinguishes_zero_action_charges_from_work_count():
    conn = advisor()
    conn.lua.execute("""
local def=GameInfo.GreatPersonIndividuals[42]
def.GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_SUN_TZU'
def.GreatWorkCollection={{GreatPersonIndividualType=def.GreatPersonIndividualType,GreatWorkType='GREATWORK_SUN_TZU'}}
gp.GetActionCharges=function()return 0 end
UnitManager.CanStartCommand=function()return true,{detail={'Create writing'}}end
""")
    report = narrate_gp_advisor(read(conn))
    assert 'Retire here: yes' in report and 'Create writing' in report
    assert 'remaining creations unknown' in report


@pytest.mark.parametrize('district', ['DISTRICT_AERODROME', 'DISTRICT_CITY_CENTER'])
def test_individual_district_and_city_retained_in_general_advice(district):
    conn = advisor()
    conn.lua.globals().districtName = district
    conn.lua.execute("""
GameInfo.GreatPersonIndividuals[42].ActionRequiresCompletedDistrictType=districtName
GameInfo.GreatPersonIndividuals[42].ActionEffectTileHighlighting=true
GameInfo.Districts[0].DistrictType=districtName
GameInfo.Districts[districtName]=GameInfo.Districts[0]
""")
    report = narrate_gp_advisor(read(conn))
    assert district in report and '(8,9)' in report


def test_sun_tzu_can_use_the_native_great_works_table_without_a_cached_collection():
    conn = sun_tzu()
    conn.lua.execute("""
GameInfo.GreatPersonIndividuals[42].GreatWorkCollection=nil
setmetatable(GameInfo.GreatWorks,{__call=function(t)
 local done=false
 return function()if not done then done=true;return t[38] end end
end})
""")
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert 'work:GREATWORK_SUN_TZU index:98' in result


def test_disabled_retirement_highlights_do_not_publish_candidate_tiles():
    conn = advisor()
    conn.lua.execute('gp.GetActivationHighlightPlots=function()return {11}end')
    result = read(conn)
    assert result.activation_plots is None and result.general.can_retire is True


def test_general_recruitment_and_wrong_unit_identity():
    from test_great_person_pool_confirmation import GreatPeopleConn

    conn = GreatPeopleConn()
    conn.lua.execute("""
GameInfo.GreatPersonClasses={[3]={GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL'}}
GameInfo.GreatPersonIndividuals[42]={Name='El Cid',GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL'}
deferred=true
""")
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.recruit_great_person(42))
    conn.lua.execute('points=50;addGP(262144,43)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.recruit_great_person(42))
    conn.lua.execute('addGP(327681,42)')
    result = asyncio.run(state.recruit_great_person(42))
    assert result.startswith('RECRUITED|El Cid|individual:42|') and 'unit:327681' in result
    assert conn.lua.eval('#submissions') == 1


def test_general_cannot_confirm_after_a_turn_boundary():
    conn = retirement()
    state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('turn=turn+1;newLevel=6;applyEffect(30)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 1
