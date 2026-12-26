"""Integration of the six Great Person families with native Lua 5.1 fakes."""
import asyncio

import pytest

from civ_api import GameState, narrate_gp_advisor, narrate_units
from test_admiral_orders import advisor, harbors
from test_gp_advisor_native import connection
from test_great_scientist_lifecycle import scientist_tech_connection
from test_improvement_candidates_lua import builder_conn, state_for
from test_trader_confirmation import TraderConn
from test_unit_effect_confirmation import EffectConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")
PEOPLE = ["GENERAL", "ADMIRAL", "ENGINEER", "MERCHANT", "PROPHET", "SCIENTIST"]


@pytest.mark.parametrize("kind", PEOPLE)
def test_own_city_transfer_without_trade_data_or_trade_permission(kind):
    conn = TraderConn()
    conn.lua.globals().kind = kind
    conn.lua.execute("""
GameInfo.Units[5]={UnitType='UNIT_GREAT_'..kind}
units[196608].GetGreatPerson=function()return {
 GetIndividual=function()return 0 end,GetClass=function()return 3 end}end
Players[0].GetTrade=nil;origin.GetTrade=nil;domestic.GetTrade=nil
""")
    state = GameState(conn)
    result = asyncio.run(state.teleport_to_city(196608, 20, 20))
    assert result.startswith("TELEPORTED|") and "individual:0" in result, result
    assert asyncio.run(state.make_trade_route(196608, 30, 30)).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions==1 and submissions[1].op==20")


def test_scientist_cannot_inherit_admiral_only_harbor_transfer():
    conn = harbors()
    conn.lua.execute("GameInfo.Units[6].UnitType='UNIT_GREAT_SCIENTIST'")
    result = asyncio.run(GameState(conn).teleport_to_city(196608, 21, 20))
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("kind", PEOPLE)
def test_roster_separates_component_uses_from_building(kind):
    conn = builder_conn("UNIT_GREAT_" + kind)
    conn.lua.execute("""
unit.GetBuildCharges=function()return 0 end
unit.GetActionCharges=function()return 0 end
unit.GetGreatPerson=function()return {GetActionCharges=function()return remaining end}end
""")
    for remaining in (2, 0, None):
        conn.lua.globals().remaining = remaining
        units = asyncio.run(state_for(conn).get_units())
        assert (units[0].build_charges, units[0].action_charges) == (0, remaining)
        assert f"charges:{remaining if remaining is not None else 'unknown'}" in narrate_units(units)


@pytest.mark.parametrize("kind", ["ENGINEER", "MERCHANT", "SCIENTIST", "PROPHET"])
def test_individual_activation_advice_uses_matching_person_and_correct_native_order(kind):
    conn = connection()
    conn.lua.globals().kind = kind
    conn.lua.execute("""
GameInfo.Units[20].UnitType='UNIT_GREAT_'..kind
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_'..kind
GameInfo.GreatPersonIndividuals={[42]={ActionRequiresCompletedDistrictType='DISTRICT_CAMPUS'}}
unit:GetGreatPerson().GetIndividual=function()return 42 end
unit:GetGreatPerson().GetActionCharges=function()return kind=='PROPHET' and 0 or 1 end
Game.GetGreatPeople=function()return {GetPastTimeline=function()return {
 {Class=3,Claimant=0,Individual=42,ActionUsageText='Observed location',ActionEffectText='Observed ability'},
 {Class=3,Claimant=1,Individual=42,ActionEffectText='Other player'}}end}end
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
GameInfo.UnitOperations={UNITOPERATION_FOUND_RELIGION={Hash=31}}
OperationResultsTypes={NO_TARGETS=0}
unit.GetMovesRemaining=function()return 2 end
UnitManager.CanStartCommand=function(actor,hash)return kind~='PROPHET' and hash==30 end
UnitManager.CanStartOperation=function(actor,hash,_,params,mode)
 return kind=='PROPHET' and hash==31 and params==false and mode==0 end
""")
    report = asyncio.run(GameState(conn).get_gp_advisor(65541))
    assert report.individual_id == 42 and report.can_activate_here is True
    text = narrate_gp_advisor(report)
    assert "Observed ability" in text and "Other player" not in text


def reward(kind, field, expected):
    conn = EffectConn()
    conn.lua.globals().family = kind
    conn.lua.globals().field = field
    conn.lua.globals().reward = expected
    conn.lua.execute("""
u.charges=1
GameInfo.Units[1].UnitType='UNIT_GREAT_'..family
GameInfo.GreatPersonIndividuals={[42]={GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_TEST',
 GreatPersonClassType='GREAT_PERSON_CLASS_'..family}}
function records(rows)return function()local i=0;return function()i=i+1;return rows[i]end end end
GameInfo.GreatPersonIndividualActionModifiers=records({
 {GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_TEST',ModifierId='GIFT'}})
GameInfo.Modifiers=records({{ModifierId='GIFT',ModifierType=field=='BuildingType'
 and 'MODIFIER_SINGLE_CITY_GRANT_BUILDING_IN_CITY_IGNORE' or
 (family=='MERCHANT' and 'MODIFIER_SINGLE_CITY_GRANT_UNIT_IN_CITY' or 'MODIFIER_PLAYER_UNIT_GRANT_UNIT_WITH_EXPERIENCE')}})
GameInfo.ModifierArguments=records({{ModifierId='GIFT',Name=field,Value=reward}})
city.owner=0
Map.GetPlot=function(x,y)return {GetX=function()return x end,GetY=function()return y end,GetOwner=function()return 0 end}end
Cities={GetPlotPurchaseCity=function()return city end}
GameInfo.Buildings={[reward]={BuildingType=reward,Index=8}}
built=false
city.GetBuildings=function()return {HasBuilding=function(_,i)assert(i==8);return built end}end
GameInfo.Units[4]={UnitType=reward,Index=4}
function spawn(id)
 local added=addUnit(id,true,0)
 added.GetType=function()return 4 end
end
deferred=true
""")
    return conn


@pytest.mark.parametrize("kind,item", [
    ("GENERAL", "UNIT_BOMBARD"), ("ADMIRAL", "UNIT_IRONCLAD"), ("MERCHANT", "UNIT_TRADER"),
    ("ENGINEER", "BUILDING_FACTORY"), ("SCIENTIST", "BUILDING_LIBRARY"),
    ("MERCHANT", "BUILDING_BANK"),
])
def test_only_new_matching_reward_after_activation_is_reported(kind, item):
    building = item.startswith("BUILDING_")
    conn = reward(kind, "BuildingType" if building else "UnitType", item)
    game = GameState(conn)
    if not building:
        conn.lua.execute("spawn(196610)")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.activate_great_person(196608))
    conn.lua.execute("built=true" if building else "spawn(196609)")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.activate_great_person(196608))
    conn.lua.execute("applyEffect(30)")
    result = asyncio.run(game.activate_great_person(196608))
    expected = "city:65539 " + item if building else "unit:196609 " + item
    assert expected in result and "attribution unverified" in result, result
    assert "196610" not in result and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("pre,post", [
    ("built=true", ""), ("", "city.id=131075"), ("", "city.owner=1"),
    ("built=nil", "built=true"), ("GameInfo.Modifiers=nil", ""),
])
def test_existing_building_or_missing_baseline_cannot_prove_a_new_grant(pre, post):
    conn = reward("ENGINEER", "BuildingType", "BUILDING_FACTORY")
    conn.lua.execute(pre)
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.activate_great_person(196608))
    conn.lua.execute("applyEffect(30);built=true;" + post)
    result = asyncio.run(game.activate_great_person(196608))
    assert result.startswith("GP_ACTIVATED|") and "BUILDING_FACTORY" not in result
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("kind", ["GENERAL", "ENGINEER", "MERCHANT", "PROPHET", "SCIENTIST"])
def test_transfer_advice_filters_hidden_foreign_and_denied_plots(kind):
    conn = advisor()
    conn.lua.globals().kind = kind
    conn.lua.execute("""
GameInfo.Units[20].UnitType='UNIT_GREAT_'..kind
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_'..kind
GameInfo.GreatPersonIndividuals[0].GreatPersonClassType='GREAT_PERSON_CLASS_'..kind
for _,d in ipairs({'ENCAMPMENT','INDUSTRIAL_ZONE','COMMERCIAL_HUB','HOLY_SITE'}) do
 GameInfo.Districts['DISTRICT_'..d]={DistrictType='DISTRICT_'..d}
end
CityManager={GetCityAt=function(x,y)
 return {GetOwner=function()return x==10 and 1 or 0 end, GetX=function()return x end,GetY=function()return y end}
end}
UnitManager.GetOperationTargets=function()return {plots={8,10,11,55}} end
UnitManager.CanStartOperation=function(u,op,_,p)return op==20 and p.x~=11 end
""")
    state = GameState(conn)
    result = asyncio.run(state.get_gp_advisor(65541))
    assert result.transfer_plots == [(8, 9)]
    assert 'Revealed teleport targets: (8,9)' in narrate_gp_advisor(result)
    conn.lua.execute('UnitManager.GetOperationTargets=nil')
    assert asyncio.run(state.get_gp_advisor(65541)).transfer_plots is None


@pytest.mark.parametrize("kind,modifier", [
    ("ENGINEER", "MODIFIER_PLAYER_GRANT_SPECIFIC_TECH_BOOST"),
    ("ADMIRAL", "MODIFIER_PLAYER_GRANT_RANDOM_TECHNOLOGY_BOOST_BY_ERA"),
])
def test_tech_grant_is_a_revealed_change_not_a_scientist(kind, modifier):
    conn = scientist_tech_connection()
    conn.lua.globals().modifier = modifier
    conn.lua.globals().kind = kind
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_GREAT_'..kind
GameInfo.GreatPersonIndividuals={[42]={GreatPersonIndividualType='TEST', GreatPersonClassType='GREAT_PERSON_CLASS_'..kind}}
GameInfo.GreatPersonIndividualActionModifiers=function()return single_row({GreatPersonIndividualType='TEST',ModifierId='TECH'})end
GameInfo.Modifiers=function()return single_row({ModifierId='TECH',ModifierType=modifier})end
function single_row(row)return function()local one=row;row=nil;return one end end
deferred=true
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('research.boosted[0]=true;applyEffect(30)')
    text = asyncio.run(state.activate_great_person(196608))
    assert 'TECH_ALPHA boost' in text and 'attribution unverified' in text
    assert 'scientist:' not in text and 'TECH_HIDDEN' not in text


@pytest.mark.parametrize("kind", ["GENERAL", "ADMIRAL", "MERCHANT"])
def test_new_envoys_observed_for_declared_grants(kind):
    conn = reward(kind, "UnitType", "UNIT_TRADER")
    conn.lua.execute("""
GameInfo.Modifiers=records({{ModifierId='GIFT',ModifierType='MODIFIER_PLAYER_GRANT_INFLUENCE_TOKEN'}})
tokens=0
Players[0].GetInfluence=function()return {GetTokensToGive=function()return tokens end}end
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('tokens=2;applyEffect(30)')
    text = asyncio.run(state.activate_great_person(196608))
    assert "envoys:0->2" in text and "attribution unverified" in text


def test_merchant_plot_reward_requires_an_unowned_plot_becoming_ours():
    conn = reward("MERCHANT", "UnitType", "UNIT_TRADER")
    conn.lua.execute("""
GameInfo.Modifiers=records({{ModifierId='GIFT',ModifierType='MODIFIER_UNIT_GRANT_PLOT'}})
owner=-1
local plot=Map.GetPlot(19,17)
plot.GetOwner=function()return owner end
Map.GetPlot=function()return plot end
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('owner=0;applyEffect(30)')
    text = asyncio.run(state.activate_great_person(196608))
    assert "plot:19,17 unowned->owned" in text and "attribution unverified" in text


@pytest.mark.parametrize("kind", ["ENGINEER", "SCIENTIST"])
@pytest.mark.parametrize("effect,expected", [
    ("progress=475.25", "progress:200->475.25"),
    ("hash=88;Events.CityProjectCompleted.Fire(0,65539,8)", "completed:event"),
    ("hash=88;Events.CityProjectCompleted.Fire(0,65539,9)", None),
    ("hash=88;Events.CityProjectCompleted.Fire(1,65539,8)", None),
    ("city.id=65540;progress=475", None),
    ("cost=600;progress=475", None),
])
def test_space_race_project_evidence_is_bound_to_city_and_project(kind, effect, expected):
    conn = reward(kind, "BuildingType", "BUILDING_LIBRARY")
    conn.lua.execute("""
local person=GameInfo.GreatPersonIndividuals[42]
person.ActionRequiresIncompleteSpaceRaceProject=true
person.ActionRequiresCompletedDistrictType="DISTRICT_SPACEPORT"
GameInfo.Modifiers=records({{ModifierId="GIFT",ModifierType="MODIFIER_SINGLE_CITY_GRANT_PRODUCTION_IN_CITY"}})
GameInfo.Projects=records({{Index=8,Hash=77,ProjectType="PROJECT_LAUNCH_EARTH_SATELLITE",PrereqDistrict="DISTRICT_SPACEPORT"}})
GameInfo.Districts={[9]={DistrictType="DISTRICT_SPACEPORT"}}
local plot=Map.GetPlot(19,17)
plot.GetDistrictType=function()return 9 end
Map.GetPlot=function()return plot end
hash=77;progress=200;cost=500
city.GetBuildQueue=function()return {
 GetCurrentProductionTypeHash=function()return hash end,
 GetProjectProgress=function(_,i)assert(i==8);return progress end,
 GetProjectCost=function(_,i)assert(i==8);return cost end}end
Events.CityProjectCompleted=event()
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute(effect + ";applyEffect(30)")
    text = asyncio.run(state.activate_great_person(196608))
    assert text.startswith("GP_ACTIVATED|") and conn.lua.eval("#submissions") == 1
    if expected:
        assert "city:65539 PROJECT_LAUNCH_EARTH_SATELLITE " + expected in text
        assert "attribution unverified" in text
    else:
        assert "PROJECT_LAUNCH_EARTH_SATELLITE" not in text


@pytest.mark.parametrize("setup,change", [
    ("spawn(196609)", ""),
    ("", "spawn(196609);units[196609].GetOwner=function()return 1 end"),
    ("", "spawn(196609);GameInfo.Units[4].UnitType='UNIT_WARRIOR'"),
    ("GameInfo.GreatPersonIndividuals[42].GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'", "spawn(196609)"),
    ("GameInfo.GreatPersonIndividualActionModifiers=records({})", "spawn(196609)"),
])
def test_existing_foreign_or_unrelated_units_are_not_grants(setup, change):
    conn = reward("GENERAL", "UnitType", "UNIT_BOMBARD")
    conn.lua.execute(setup)
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute("applyEffect(30);" + change)
    result = asyncio.run(state.activate_great_person(196608))
    assert result.startswith("GP_ACTIVATED|") and "unit:196609" not in result
    assert conn.lua.eval("#submissions") == 1


def retire_with_change(conn, after):
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.activate_great_person(196608))
    conn.lua.execute("applyEffect(30);" + after)
    result = asyncio.run(game.activate_great_person(196608))
    assert result.startswith("GP_ACTIVATED|") and conn.lua.eval("#submissions") == 1
    return result


@pytest.mark.parametrize("family,extra,observed", [
    ("GENERAL", "", True), ("ADMIRAL", "", True),
    ("ADMIRAL", "soldier.id=262145", False),
    ("ADMIRAL", "soldier.GetX=function()return 20 end", False),
    ("ADMIRAL", "soldier.GetOwner=function()return 1 end", False),
    ("GENERAL", "soldier.id=262145", False),
    ("GENERAL", "soldier.GetX=function()return 20 end", False),
    ("GENERAL", "GameInfo.Units[4].Domain='DOMAIN_SEA'", False),
    ("GENERAL", "xp=10;bonus=0;promotions={}", False),
])
def test_retirement_observes_recipient_experience_and_declared_ability(family, extra, observed):
    conn = reward(family, "AbilityType", "ABILITY_TEST")
    conn.lua.execute("""
local person=GameInfo.GreatPersonIndividuals[42]
person.ActionRequiresMilitaryUnitDomain=family=='GENERAL' and 'DOMAIN_LAND' or 'DOMAIN_SEA'
person.ActionRequiresUnitCanGainExperience=true
GameInfo.GreatPersonIndividualActionModifiers=records({
 {GreatPersonIndividualType=person.GreatPersonIndividualType,ModifierId='XP'},
 {GreatPersonIndividualType=person.GreatPersonIndividualType,ModifierId='GIFT'}})
GameInfo.Modifiers=records({
 {ModifierId='XP',ModifierType='MODIFIER_PLAYER_UNIT_ADJUST_GRANT_EXPERIENCE'},
 {ModifierId='GIFT',ModifierType='MODIFIER_PLAYER_UNIT_GRANT_ABILITY'}})
GameInfo.Units[4]={Domain=person.ActionRequiresMilitaryUnitDomain,UnitType='UNIT_TEST',
 FormationClass=family=='GENERAL' and 'FORMATION_CLASS_LAND_COMBAT' or 'FORMATION_CLASS_NAVAL'}
spawn(196609)
soldier=units[196609]
xp=10;bonus=0;promotions={}
soldier.GetExperience=function()return {GetExperiencePoints=function()return xp end,
 GetPromotions=function()return promotions end}end
if family=='ADMIRAL' then
 GameInfo.UnitAbilities={[7]={Index=7,UnitAbilityType='ABILITY_TEST'},[8]={Index=8,UnitAbilityType='ABILITY_OTHER'}}
 soldier.GetAbility=function()return {GetAbilities=function()return bonus==1 and {8,7} or {8} end}end
else
 soldier.GetAbility=function()return {GetAbilityCount=function(_,k)assert(k=='ABILITY_TEST');return bonus end}end
end
""")
    result = retire_with_change(conn, "xp=25;bonus=1;promotions={7};" + extra)
    if observed:
        assert "xp:10->25" in result and "unit:196609 ABILITY_TEST:0->1" in result, result
        assert "unit:196609 promotions:0->1" in result and "attribution unverified" in result
    else:
        assert "Observed gains" not in result


@pytest.mark.parametrize("before,after,observed", [
    ("other.GetX=function()return 20 end", "held={7}", True),
    ("other.GetOwner=function()return 1 end", "held={7}", True),
    ("", "held={7}", False),
    ("units[196610]=nil;held={7}", "held={7}", False),
    ("units[196610]=nil;held=nil", "held={7}", False),
    ("units[196610]=nil", "held={[2]=7}", False),
    ("units[196610]=nil", "held={8}", False),
    ("units[196610]=nil", "held={7};soldier.id=262145", False),
    ("units[196610]=nil;GameInfo.Units[4].FormationClass='FORMATION_CLASS_CIVILIAN'", "held={7}", False),
])
def test_admiral_ability_requires_a_unique_same_tile_ship_and_a_new_matching_ability(before, after, observed):
    key = "ABILITY_LASKARINA_BOUBOULINA_BONUS_EXPERIENCE"
    conn = reward("ADMIRAL", "AbilityType", key)
    conn.lua.execute("""
GameInfo.GreatPersonIndividuals[42].ActionRequiresMilitaryUnitDomain='DOMAIN_SEA'
GameInfo.Modifiers=records({{ModifierId='GIFT',ModifierType='MODIFIER_PLAYER_UNIT_GRANT_ABILITY'}})
GameInfo.Units[4]={Domain='DOMAIN_SEA',UnitType='UNIT_FRIGATE',FormationClass='FORMATION_CLASS_NAVAL'}
GameInfo.UnitAbilities={[7]={Index=7,UnitAbilityType=reward},[8]={Index=8,UnitAbilityType='ABILITY_GREAT_ADMIRAL_MOVEMENT'}}
spawn(196609);spawn(196610)
soldier=units[196609];other=units[196610]
held={}
soldier.GetAbility=function()return {GetAbilities=function()return held end}end
other.GetAbility=soldier.GetAbility
""" + before)
    result = retire_with_change(conn, after)
    assert (f"unit:196609 {key}:0->1" in result) is observed
    assert "unit:196610" not in result


@pytest.mark.parametrize("extra,expected", [
    ("", "city:65539 loyalty_per_turn:-2.5->1"),
    ("city.owner=1", None), ("city.id=131075", None), ("rate=-3", None),
])
def test_retirement_loyalty_is_owned_city_rate_only(extra, expected):
    conn = reward("GENERAL", "Amount", "4")
    conn.lua.execute("""
GameInfo.Modifiers=records({{ModifierId='GIFT',ModifierType='MODIFIER_SINGLE_CITY_ADJUST_IDENTITY_PER_TURN'}})
rate=-2.5
city.GetCulturalIdentity=function()return {GetLoyaltyPerTurn=function()return rate end}end
""")
    result = retire_with_change(conn, "rate=1;" + extra)
    assert (expected in result if expected else "Observed gains" not in result), result


@pytest.mark.parametrize("plot,extra,expected", [
    (False, "", "RESOURCE_TEST accumulation_per_turn:1->2"),
    (False, "rate=nil", None), (False, "rate=1", None),
    (True, "", "RESOURCE_TEST amount:0->1"),
    (True, "visible=false", None), (True, "resource=8", None),
])
def test_retirement_resource_observes_only_declared_metric(plot, extra, expected):
    conn = reward("ADMIRAL", "ResourceType", "RESOURCE_TEST")
    conn.lua.globals().fromPlot = plot
    conn.lua.execute("""
GameInfo.Modifiers=records({{ModifierId='GIFT',ModifierType=fromPlot
 and 'MODIFIER_PLAYER_GRANT_FREE_RESOURCE_FROM_UNIT_PLOT' or 'MODIFIER_PLAYER_ADJUST_FREE_RESOURCE_EXTRACTION'}})
resource=7;visible=true;rate=1;amount=0
local info={ResourceType='RESOURCE_TEST',Index=7,Hash=87}
GameInfo.Resources={[7]=info,RESOURCE_TEST=info}
local plot=Map.GetPlot(19,17)
plot.GetResourceType=function()return resource end
Map.GetPlot=function()return plot end
Players[0].GetResources=function()return {
 IsResourceVisible=function(_,hash)assert(hash==87);return visible end,
 GetResourceAccumulationPerTurn=function(_,key)assert(key=='RESOURCE_TEST');return rate end,
 GetResourceAmount=function(_,key)assert(key=='RESOURCE_TEST');return amount end}end
""")
    result = retire_with_change(conn, "amount=1;rate=2;" + extra)
    assert (expected in result if expected else "Observed gains" not in result), result
