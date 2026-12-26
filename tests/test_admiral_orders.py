"""Read a commissioned Admiral's native lenses and exercise plot transfers."""
import asyncio

import pytest

from civ_api import GameState, narrate_gp_advisor
from test_gp_advisor_native import connection
from test_great_admiral_lifecycle import AdmiralConn
from test_unit_effect_confirmation import EffectConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def advisor():
    conn = connection()
    conn.lua.execute("""
GameInfo.Units[20].UnitType='UNIT_GREAT_ADMIRAL'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_ADMIRAL'
GameInfo.Districts[0].DistrictType='DISTRICT_HARBOR'
GameInfo.Districts.DISTRICT_HARBOR=GameInfo.Districts[0]
GameInfo.GreatPersonIndividuals={[0]={GreatPersonClassType='GREAT_PERSON_CLASS_ADMIRAL',
 AreaHighlightRadius=3,ActionEffectTileHighlighting=false}}
unit.GetName=function()return 'Admiral' end
gp=unit:GetGreatPerson()
gp.GetIndividual=function()return 0 end
gp.HasPassiveEffect=function()return true end
gp.GetPassiveEffectText=function()return 'Nearby eligible ships | current rules' end
gp.GetAreaHighlightPlots=function()return {54,55} end
gp.GetActivationHighlightPlots=function()return {} end
PlayersVisibility={[0]={IsRevealed=function(_,i)return i~=55 end}}
Map.GetPlotByIndex=function(i)
 assert(i~=55)
 return {GetIndex=function()return i end,GetX=function()return i end,GetY=function()return 9 end}
end
GameInfo.UnitOperations={UNITOPERATION_TELEPORT_TO_CITY={Hash=20}}
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
UnitOperationTypes={PARAM_X='x',PARAM_Y='y'}
UnitOperationResults={PLOTS='plots'}
UnitManager.GetOperationTargets=function(u,op)assert(u==unit and op==20);return {plots={8,55,11}} end
UnitManager.CanStartOperation=function(u,op,_,p)assert(u==unit and op==20);return p.x==8 and p.y==9 end
UnitManager.CanStartCommand=function(u,op)assert(u==unit and op==30);return true end
""")
    return conn


def test_advisor_distinguishes_passive_area_retirement_and_transfer():
    result = asyncio.run(GameState(advisor()).get_gp_advisor(65541))
    text = narrate_gp_advisor(result)
    assert 'Nearby eligible ships | current rules' in text
    assert 'individual_id: 0' in text
    assert 'Retire here: yes' in text
    assert result.activation_plots is None and result.cities[0].can_activate is None
    assert result.admiral_area == [(54, 9)]
    assert result.transfer_plots == [(8, 9)]
    assert '(55,9)' not in text and '(11,9)' not in text


def test_missing_lens_keeps_retirement_refusal_and_separate_activation_highlights():
    conn = advisor()
    conn.lua.execute("""
gp.GetAreaHighlightPlots=function()return {[2]=54} end
UnitManager.GetOperationTargets=nil
UnitManager.CanStartCommand=function()return false end
GameInfo.GreatPersonIndividuals[0].ActionEffectTileHighlighting=true
gp.GetActivationHighlightPlots=function()return {8} end
""")
    result = asyncio.run(GameState(conn).get_gp_advisor(65541))
    assert result.activation_plots == [(8, 9)]
    assert result.admiral_area is None and result.transfer_plots is None
    assert 'Retire here: no' in narrate_gp_advisor(result)


def test_empty_native_plot_lists_and_unknown_retirement_are_distinct():
    conn = advisor()
    conn.lua.execute("""
gp.GetAreaHighlightPlots=function()return {} end
UnitManager.GetOperationTargets=function()return {plots={}} end
UnitManager.CanStartCommand=nil
""")
    result = asyncio.run(GameState(conn).get_gp_advisor(65541))
    assert result.admiral_area == [] and result.transfer_plots == []
    assert 'Retire here: unknown' in narrate_gp_advisor(result)


def harbors():
    conn = AdmiralConn()
    conn.lua.execute("""
GameInfo.Districts={[3]={DistrictType='DISTRICT_HARBOR'},[4]={DistrictType='DISTRICT_ROYAL_NAVY_DOCKYARD'}}
GameInfo.DistrictReplaces={DISTRICT_ROYAL_NAVY_DOCKYARD={ReplacesDistrictType='DISTRICT_HARBOR'}}
function addPort(c,t)
 local d={id=c.id+100,GetType=function()return t end,GetID=function(self)return self.id end,
  GetX=function()return c.x+1 end,GetY=function()return c.y end}
 c.GetDistricts=function()return {Members=function()return ipairs({d}) end}end
 return d
end
admiral.x=11
sourcePort=addPort(origin,3);destPort=addPort(domestic,4)
UnitManager.CanStartOperation=function(u,op,_,p)
 return allowed and u==admiral and op==20 and p.x==21 and p.y==20
end
""")
    return conn


def test_transfer_binds_harbor_plot_not_city_center_or_trade_capacity():
    conn = harbors()
    conn.lua.execute('Players[0].GetTrade=nil;origin.GetTrade=nil;domestic.GetTrade=nil')
    result = asyncio.run(GameState(conn).teleport_to_city(196608, 21, 20))
    assert result.startswith('TELEPORTED|') and 'at:21,20' in result, result
    assert 'individual:42' in result and 'route_eligibility' not in result
    assert conn.lua.eval('#submissions==1 and admiral.x==21 and admiral.y==20')


@pytest.mark.parametrize('change', ['allowed=false', 'domestic.owner=1', "GameInfo.DistrictReplaces={}"])
def test_unavailable_harbor_does_not_submit(change):
    conn = harbors()
    conn.lua.execute(change)
    result = asyncio.run(GameState(conn).teleport_to_city(196608, 21, 20))
    assert result.outcome['status'] == 'not_submitted'
    assert result.outcome['data']['next_command'] == 'great-person advisor 196608'
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize('change', ['destPort.id=99', 'sourcePort.id=77', 'admiral.x=20', 'domestic.owner=1'])
def test_transfer_needs_same_harbors_and_exact_arrival(change):
    conn = harbors()
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.teleport_to_city(196608, 21, 20))
    conn.lua.execute('applyTrader(20,submissions[1].params);' + change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.teleport_to_city(196608, 21, 20))
    assert conn.lua.eval('#submissions') == 1


def test_retirement_needs_individual_event_and_consumption_not_reward_assumption():
    conn = EffectConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_GREAT_ADMIRAL'
u.charges=1;deferred=true
""")
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('Events.UnitGreatPersonActivated.Fire(0,196608,u.class,u.individual+1);removeUnit()')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('Events.UnitGreatPersonActivated.Fire(0,196608,u.class,u.individual)')
    result = asyncio.run(state.activate_great_person(196608))
    assert result.startswith('GP_ACTIVATED|') and 'rewards not measured' in result
    assert conn.lua.eval('#submissions') == 1


def ship_retirement():
    conn = EffectConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_GREAT_ADMIRAL'
GameInfo.Units[8]={UnitType='UNIT_FRIGATE',Domain='DOMAIN_SEA',FormationClass='FORMATION_CLASS_NAVAL_COMBAT'}
u.charges=1;deferred=true
GameInfo.GreatPersonIndividuals={[42]={GreatPersonClassType='GREAT_PERSON_CLASS_ADMIRAL',
 ActionRequiresMilitaryUnitDomain='DOMAIN_SEA',ActionRequiresUnitMilitaryFormation='STANDARD_MILITARY_FORMATION'}}
MilitaryFormationTypes={STANDARD_MILITARY_FORMATION=7,CORPS_FORMATION=8,ARMY_FORMATION=9}
ship=addUnit(196609,true,0)
ship.kind=8;ship.x=19;ship.y=17;ship.owner=0;ship.formation=7;ship.xp=15
ship.GetType=u.GetType;ship.GetX=u.GetX;ship.GetY=u.GetY;ship.GetOwner=u.GetOwner
ship.GetMilitaryFormation=function(self)return self.formation end
ship.GetExperience=function(self)return {GetExperiencePoints=function()return self.xp end}end
""")
    return conn


@pytest.mark.parametrize('mode,change,expected', [
    ('formation', 'ship.formation=8', 'formation:standard->fleet'),
    ('formation', 'ship.formation=9', 'formation:standard->armada'),
    ('experience', 'ship.xp=37', 'xp:15->37'),
])
def test_retirement_reports_only_the_observed_ship_change(mode, change, expected):
    conn = ship_retirement()
    if mode == 'experience':
        conn.lua.execute("""
local info=GameInfo.GreatPersonIndividuals[42]
info.ActionRequiresUnitMilitaryFormation=nil;info.ActionRequiresUnitCanGainExperience=true
""")
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('applyEffect(30);' + change)
    result = asyncio.run(state.activate_great_person(196608))
    assert 'ship:196609' in result and expected in result, result
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'ship.formation=7', 'ship.id=262145', 'ship.owner=1', 'ship.x=20',
    'ship.kind=3', 'ship.GetMilitaryFormation=nil', 'units[196609]=nil',
])
def test_retirement_missing_or_different_ship_is_not_reward_evidence(change):
    conn = ship_retirement()
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('applyEffect(30);ship.formation=8;' + change)
    result = asyncio.run(state.activate_great_person(196608))
    assert result.startswith('GP_ACTIVATED|') and 'rewards not measured' in result
    assert 'ship:' not in result
