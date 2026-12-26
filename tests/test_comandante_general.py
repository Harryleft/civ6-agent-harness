"""Exercise the public advisor and retirement receipt with Lua 5.1 engine doubles."""
import asyncio

import pytest

from civ_api import GameState, narrate_gp_advisor
from test_unit_effect_confirmation import EffectConn
from test_gp_advisor_native import connection, read

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def comandante(person="PIAR"):
    conn = EffectConn()
    conn.lua.globals().person = person
    conn.lua.execute("""
u.charges=1
GameInfo.Units[1].UnitType='UNIT_COMANDANTE_GENERAL'
local class='GREAT_PERSON_CLASS_COMANDANTE_GENERAL'
GameInfo.GreatPersonClasses={[3]={GreatPersonClassType=class,UnitType='UNIT_COMANDANTE_GENERAL'}}
individual={GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_COMMANDANTE_'..person,
 GreatPersonClassType=class,ActionCharges=1,ActionRequiresEnemyMilitaryUnitWithinXTiles=3}
GameInfo.GreatPersonIndividuals={[42]=individual}
GameInfo.RequirementArguments=function()
 return ipairsRows({{RequirementId='AOE_REQUIRES_OWNER_ADJACENCY',Name='MaxDistance',Value='3'}})
end
function ipairsRows(t) local i=0;return function()i=i+1;return t[i]end end
GameInfo.Units[4]={UnitType='UNIT_COLOMBIAN_LLANERO',Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_LAND_COMBAT'}
GameInfo.Units[5]={UnitType='UNIT_TRADER',Domain='DOMAIN_LAND'}
GameInfo.Units[6]={UnitType='UNIT_WARRIOR',Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_LAND_COMBAT'}
GameInfo.UnitAbilities={[10]={UnitAbilityType='ABILITY_COMMANDANTE_UNIT_STRENGTH_BUFF'},
 [11]={UnitAbilityType='ABILITY_COMMANDANTE_MELEE_ANTICAV_BUFF'},
 [12]={UnitAbilityType='ABILITY_COMMANDANTE_CAVALRY_BUFF'},
 [13]={UnitAbilityType='ABILITY_COMMANDANTE_UNIT_STR_VS_DISTRICTS'}}
function ally(id,t,x)
 local a=addUnit(id,true,0);a.damage=0;a.x=x;a.kind=t;a.xp=0;a.abilities={}
 a.GetType=function(self)return self.kind end;a.GetX=function(self)return self.x end
 a.GetDamage=function(self)return self.damage end
 a.GetAbility=function(self)return {GetAbilities=function()return self.abilities end} end
 a.GetExperience=function(self)return {GetExperiencePoints=function()return self.xp end,
    GetExperienceForNextLevel=function()return 23 end} end
 a.GetMaxMoves=function()return 6 end
 return a
end
a=ally(196609,6,19)
ll=ally(196610,4,22);ll.damage=17
far=ally(196611,4,23);far.damage=31
Map.GetPlotDistance=function(x,y,x2,y2)return math.abs(x-x2) end
title,capacity,gold=4,2,13.5
Players[0].GetGovernors=function()return {GetGovernorPoints=function()return title end}end
Players[0].GetTrade=function()return {GetOutgoingRouteCapacity=function()return capacity end}end
Players[0].GetTreasury=function()return {GetGoldBalance=function()return gold end}end
GameInfo.GreatPersonIndividualActionModifiers=function()return ipairsRows({
 {GreatPersonIndividualType=individual.GreatPersonIndividualType,ModifierId=modifier or
 'GREAT_PERSON_INDIVIDUAL_COMMANDANTE_GOVERNOR_TITLE'}})end
local activate=applyEffect
function applyEffect(op) activate(op);if reward then reward() end end
""")
    return conn


def retire(state):
    return asyncio.run(state.activate_great_person(196608))


@pytest.mark.parametrize("person,before,reward,expected", [
    ("PIAR", "", "a.abilities={10}", "UNIT_STRENGTH_BUFF@196609"),
    ("ANTONIO_PAEZ", "", "ll.abilities={12}", "CAVALRY_BUFF@196610"),
    ("MARINO", "", "a.abilities={11}", "MELEE_ANTICAV_BUFF@196609"),
    ("MONTILLA", "", "a.abilities={13}", "UNIT_STR_VS_DISTRICTS@196609"),
    ("URDANETA", "a.moves=0", "a.moves=6", "moves@196609:0->6"),
    ("URDANETA", "a.moves=6;ll.moves=6", "", "moves:no_spent_moves_observed"),
    ("PAULA_SANTANDER", "", "title=5", "titles:4->5"),
    ("PAULA_SANTANDER", """
modifier='GREAT_PERSON_INDIVIDUAL_COMMANDANTE_RANDOM_CIVIC'
GameInfo.Civics=function()return ipairsRows({{Index=9}})end
Players[0].GetCulture=function()return {HasCivic=function(_,i)return i==9 and unlocked==true end}end
""", "unlocked=true", "civic:9"),
    ("MACGREGOR", "", "gold=67.5;a.xp=23", "gold:13.5->67.5 xp@196609:0->23"),
    ("NARINO", "", "capacity=3;ally(196612,5,26)", "capacity:2->3 trader:196612"),
    ("JOSE_DE_SUCRE", "units[196609]=nil", "ally(196612,6,19).xp=23", "land_unit:196612 xp:23"),
    ("RIBAS", """
Events.UnitDamageChanged=event()
enemy=ally(196612,6,20);units[196612]=nil;enemy.GetOwner=function()return 1 end
PlayersVisibility={[0]={IsVisible=function()return true end,IsUnitVisible=function(_,v)return v==enemy end}}
Players[0].GetDiplomacy=function()return {IsAtWarWith=function(_,o)return o==1 end}end
Map.GetPlotXYWithRangeCheck=function(x,y,dx,dy,d)
 if dx==1 and dy==0 then return {GetX=function()return 20 end,GetY=function()return 17 end} end
end
MapLayers={ANY=1};Units={GetUnitsInPlotLayerID=function()return {enemy}end}
""", "Events.UnitDamageChanged.Fire(1,196612,27,0);enemy=nil", "damage@1:196612:0->27"),
])
def test_retirement_observes_individual_reward_and_only_nearby_healing(person, before, reward, expected):
    conn = comandante(person)
    conn.lua.execute(before + "\nfunction reward() ll.damage=0;far.damage=0;" + reward + " end")
    result = retire(GameState(conn))
    assert f"comandante_retired:{person}" in result, result
    assert expected in result
    assert "llanero@196610:17->0" in result and "196611" not in result
    assert conn.lua.eval("#submissions==1 and submissions[1].op==30")


@pytest.mark.parametrize("change", [
    "u.allowed=false", "u.charges=0", "u.charges=2",
    "individual.GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL'",
    "GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL'",
])
def test_ineligible_or_inconsistent_comandante_is_not_submitted(change):
    conn = comandante()
    conn.lua.execute(change)
    assert retire(GameState(conn)).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


def test_early_charge_loss_and_missing_reward_do_not_confirm_and_retry_only_reads():
    conn = comandante()
    state = GameState(conn)
    conn.lua.execute("""
deferred=true
function activateOnly()
 u.charges=0;Events.UnitGreatPersonActivated.Fire(0,196608,u.class,u.individual)
end
""")
    assert "OUTCOME_UNKNOWN" in retire(state)
    conn.lua.execute("activateOnly()")
    assert "OUTCOME_UNKNOWN" in retire(state)
    conn.lua.execute("removeUnit();ll.damage=0;ll.abilities={10}")
    assert "OUTCOME_UNKNOWN" in retire(state)
    conn.lua.execute("a.abilities={10}")
    assert "UNIT_STRENGTH_BUFF@196609" in retire(state)
    assert conn.lua.eval("#submissions") == 1


def test_new_turn_before_submission_and_lost_reply():
    conn = comandante()
    conn.lua.execute("turn=turn+1;function reward() a.abilities={10};ll.damage=0 end")
    conn.lose_reply = True
    state = GameState(conn)
    result = retire(state)
    if "OUTCOME_UNKNOWN" in result:
        result = retire(state)
    assert "comandante_retired:PIAR" in result
    assert conn.lua.eval("#submissions") == 1


def test_advisor_uses_native_retirement_permission_without_encampment_requirement():
    conn = connection()
    conn.lua.execute("""
GameInfo.Units[20].UnitType='UNIT_COMANDANTE_GENERAL'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_COMANDANTE_GENERAL'
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
UnitManager.CanStartCommand=function(actor,cmd,visible,results)
 assert(actor==unit and cmd==30 and visible==false and results==true);return allowed
end
unit:GetGreatPerson().GetIndividual=function()return 42 end
GameInfo.GreatPersonIndividuals={[42]={GreatPersonClassType='GREAT_PERSON_CLASS_COMANDANTE_GENERAL',
 GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_COMMANDANTE_PIAR'}}
GameInfo.GreatPersonIndividualActionModifiers=rows({{GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_COMMANDANTE_PIAR',
 ModifierId='GREAT_PERSON_INDIVIDUAL_COMMANDANTE_UNIT_STRENGTH'}})
GameInfo.ModifierStrings=rows({{ModifierId='GREAT_PERSON_INDIVIDUAL_COMMANDANTE_UNIT_STRENGTH',
 Context='Summary',Text='Native retirement'}})
unit:GetGreatPerson().GetPassiveEffectText=function()return 'Native aura' end
allowed=false
""")
    result = read(conn)
    assert result.can_retire is False and not result.cities
    assert "Native aura" in narrate_gp_advisor(result)
    assert "Native retirement" in narrate_gp_advisor(result)
    assert "Encampment" not in narrate_gp_advisor(result)
    conn.lua.execute("allowed=true")
    assert read(conn).can_retire is True
    conn.lua.execute("allowed=nil")
    assert read(conn).can_retire is None


def test_normal_general_keeps_generic_activation():
    conn = comandante()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_GREAT_GENERAL'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL'
individual.GreatPersonClassType='GREAT_PERSON_CLASS_GENERAL'
individual.GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_SUN_TZU'
""")
    result = retire(GameState(conn))
    assert result.startswith("GP_ACTIVATED|") and "comandante_retired" not in result


@pytest.mark.parametrize("change", ["turn=turn+1", "u.class=7", "u.individual=43"])
def test_changed_identity_or_turn_does_not_confirm_delayed_retirement(change):
    conn = comandante()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in retire(state)
    conn.lua.execute(change + ";applyEffect(30);a.abilities={10};ll.damage=0")
    assert "OUTCOME_UNKNOWN" in retire(state)
    assert conn.lua.eval("#submissions") == 1


def test_missing_llanero_healing_can_be_read_later_without_resubmitting():
    conn = comandante()
    state = GameState(conn)
    conn.lua.execute("function reward() a.abilities={10} end")
    assert "OUTCOME_UNKNOWN" in retire(state)
    conn.lua.execute("ll.damage=0")
    assert "llanero@196610:17->0" in retire(state)
    assert conn.lua.eval("#submissions") == 1


def test_city_transfer_is_native_gated_and_does_not_allow_trade_routes():
    from test_great_admiral_lifecycle import AdmiralConn

    conn = AdmiralConn()
    conn.lua.execute("""
GameInfo.Units[6].UnitType='UNIT_COMANDANTE_GENERAL'
GameInfo.Units[6].Domain='DOMAIN_LAND'
allowed=false
""")
    state = GameState(conn)
    assert asyncio.run(state.teleport_to_city(196608, 20, 20)).outcome["status"] == "not_submitted"
    conn.lua.execute("allowed=true")
    assert asyncio.run(state.make_trade_route(196608, 30, 30)).outcome["status"] == "not_submitted"
    assert asyncio.run(state.teleport_to_city(196608, 20, 20)).startswith("TELEPORTED|")
    assert conn.lua.eval("#submissions==1 and submissions[1].op==20")


def test_narino_requires_a_new_trader_in_addition_to_capacity():
    conn = comandante("NARINO")
    state = GameState(conn)
    conn.lua.execute("""
ally(196612,5,24)
function reward() capacity=3;ll.damage=0 end
""")
    assert "OUTCOME_UNKNOWN" in retire(state)
    conn.lua.execute("ally(196613,5,24)")
    assert "capacity:2->3 trader:196613" in retire(state)
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", ["u.individual=43", "u.charges=0", "u.allowed=false", "u.x=20"])
def test_effect_snapshot_cannot_replace_the_selected_individual(change):
    conn = comandante()
    conn.lua.execute("""
local read=Map.GetPlotDistance
Map.GetPlotDistance=function(...)
 """ + change + """
 return read(...)
end
""")
    result = retire(GameState(conn))
    assert result.outcome["status"] == "not_submitted", result
    assert conn.lua.eval("#submissions") == 0


def test_false_retirement_return_cannot_confirm_or_replay():
    conn = comandante()
    conn.lua.execute("""
function reward() a.abilities={10};ll.damage=0 end
local send=UnitManager.RequestCommand
UnitManager.RequestCommand=function(...) send(...);return false end
""")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in retire(state)
    assert conn.lua.eval("#submissions") == 1


def test_sucre_requires_the_new_land_unit_on_the_retirement_tile():
    conn = comandante("JOSE_DE_SUCRE")
    conn.lua.execute("""
units[196609]=nil
function reward() ally(196612,6,20).xp=23;ll.damage=0 end
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in retire(state)
    conn.lua.execute("ally(196613,6,19).xp=23")
    result = retire(state)
    assert "land_unit:196613" in result and "resource_upkeep:unmeasured" in result
    assert conn.lua.eval("#submissions") == 1
