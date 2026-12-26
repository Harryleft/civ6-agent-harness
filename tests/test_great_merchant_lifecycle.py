"""Merchant-specific capabilities through GameState and generated Lua 5.1."""
import asyncio
import json
from functools import lru_cache
from pathlib import Path

import pytest

from civ_api import GameState, narrate_units, narrate_gp_advisor
from test_gp_advisor_native import connection, read
from test_improvement_candidates_lua import builder_conn, state_for
from test_tile_actions import TileActionConn
from test_unit_effect_confirmation import EffectConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@lru_cache
def merchant_rules():
    path = Path(__file__).resolve().parents[1] / "civ6_knowledge/rules/victory.json"
    return {card["id"].removeprefix("GREAT_PERSON_INDIVIDUAL_"): card["rule"]["facts"]
            for card in json.loads(path.read_text())["cards"]
            if card["rule"]["facts"].get("GreatPersonClassType") == "GREAT_PERSON_CLASS_MERCHANT"}


@pytest.mark.parametrize("actions", [3, 0, None])
def test_corporation_build_charge_is_independent_of_great_person_charges(actions):
    conn = builder_conn("UNIT_GREAT_MERCHANT")
    conn.lua.globals().actions = actions
    conn.lua.execute("""
unit.GetBuildCharges=function() return 1 end
unit.GetActionCharges=function() return 0 end
unit.GetGreatPerson=function()return {GetActionCharges=function()return actions end}end
""")
    units = asyncio.run(state_for(conn).get_units())
    assert (units[0].build_charges, units[0].action_charges) == (1, actions)
    report = narrate_units(units)
    assert "build charges:1" in report
    assert f"activation charges:{actions if actions is not None else 'unknown'}" in report


def merchant(name="MELITTA_BENTZ"):
    conn = EffectConn()
    conn.lua.globals().person = conn.lua.table_from(merchant_rules()[name])
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_GREAT_MERCHANT'
GameInfo.GreatPersonIndividuals={[42]=person}
u.charges=person.ActionCharges
capacity,tourism,gold=4,15,99.5
Players[0].GetTrade=function()return {GetOutgoingRouteCapacity=function()return capacity end}end
Players[0].GetCulture=function()return {GetExtraTradeRouteTourismModifier=function()return tourism end}end
Players[0].GetTreasury=function()return {GetGoldBalance=function()return gold end}end
""")
    return conn


def test_delayed_trade_observations_are_bound_to_activation_and_retirement():
    conn = merchant()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute("capacity=6;tourism=52")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute("applyEffect(30)")
    result = asyncio.run(state.activate_great_person(196608))
    assert "GP_ACTIVATED|unit:196608|individual:42|charges_remaining:0|at:19,17" in result
    assert "merchant:removed" in result
    assert "route_capacity:4->6" in result and "extra_trade_tourism_pct:15->52" in result
    assert "gold_balance:99.5->99.5" in result
    assert "attribution unverified" in result
    assert conn.lua.eval("#submissions") == 1


def test_missing_trade_data_preserves_multi_charge_activation_and_measured_gold():
    conn = merchant("MARCUS_LICINIUS_CRASSUS")
    conn.lua.execute("""
Players[0].GetCulture=nil
local native=applyEffect
function applyEffect(op) native(op);capacity=nil;gold=120.25 end
""")
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert "charges_remaining:2" in result and "merchant:present" in result
    assert "route_capacity:4->unknown" in result
    assert "extra_trade_tourism_pct:unknown->unknown" in result
    assert "gold_balance:99.5->120.25" in result


@pytest.mark.parametrize("name,condition", [
    ("COLAEUS", "visible luxury"),
    ("MARCUS_LICINIUS_CRASSUS", "unowned tile adjacent to owned territory"),
])
def test_non_district_merchant_advice_identifies_site_and_separate_permission(name, condition):
    conn = connection()
    conn.lua.globals().person = conn.lua.table_from(merchant_rules()[name])
    conn.lua.globals().hubPerson = conn.lua.table_from(merchant_rules()["MELITTA_BENTZ"])
    conn.lua.execute("""
GameInfo.Units[20].UnitType='UNIT_GREAT_MERCHANT'
GameInfo.GreatPersonClasses[3].GreatPersonClassType=person.GreatPersonClassType
GameInfo.GreatPersonIndividuals={[42]=person}
GameInfo.Districts.DISTRICT_COMMERCIAL_HUB={Index=6,DistrictType='DISTRICT_COMMERCIAL_HUB'}
district.GetType=function()return 6 end
GameInfo.Districts[6]=GameInfo.Districts.DISTRICT_COMMERCIAL_HUB
local gp=unit:GetGreatPerson()
gp.GetIndividual=function()return 42 end
gp.GetActionCharges=function()return person.ActionCharges end
gp.GetActivationHighlightPlots=function()return {42}end
PlayersVisibility={[0]={IsRevealed=function()return true end}}
Map.GetPlotByIndex=function(i)return {GetIndex=function()return i end,
 GetX=function()return 12 end,GetY=function()return 8 end}end
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
UnitManager.CanStartCommand=function(u,op,visible,results)
 assert(u==unit and op==30 and visible==false and results==true);return false end
""")
    result = read(conn)
    report = narrate_gp_advisor(result)
    assert condition in report and "Commercial Hub" not in report
    assert "individual_id:42" in report and "(12,8)" in report
    assert "activate here: no" in report
    conn.lua.execute("UnitManager.CanStartCommand=function()return true end")
    assert "activate here: yes" in narrate_gp_advisor(read(conn))
    conn.lua.execute("UnitManager.CanStartCommand=nil")
    assert "activate here: unknown" in narrate_gp_advisor(read(conn))
    conn.lua.execute("""
GameInfo.GreatPersonIndividuals[42]=hubPerson
UnitManager.CanStartCommand=function()return true end
unit:GetGreatPerson().GetActivationHighlightPlots=function()return {8}end
Map.GetPlotByIndex=function(i)return {GetIndex=function()return i end,
 GetX=function()return 8 end,GetY=function()return 9 end}end
""")
    hub = read(conn)
    assert hub.target_district == "DISTRICT_COMMERCIAL_HUB" and hub.activation_site is None
    assert hub.cities[0].can_activate and hub.can_activate_here


@pytest.mark.parametrize("setup", [
    "u.allowed=false", "u.charges=0", "u.id=262144",
    "Events.UnitGreatPersonActivated.Add=function() u.x=20 end",
])
def test_merchant_activation_refusal_has_no_submission(setup):
    conn = merchant()
    conn.lua.execute(setup)
    result = asyncio.run(GameState(conn).activate_great_person(196608))
    assert result.startswith("Error: UNIT_EFFECT_REFUSED|")
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "removeUnit()",
    "turn=turn+1;applyEffect(30)",
    "Events.UnitGreatPersonActivated.Fire(0,196608,3,99);removeUnit()",
])
def test_disappearance_or_unrelated_event_cannot_certify_activation_or_rewards(change):
    conn = merchant()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute("capacity=5;" + change)
    result = asyncio.run(state.activate_great_person(196608))
    assert "OUTCOME_UNKNOWN" in result and "route_capacity:" not in result
    assert conn.lua.eval("#submissions") == 1


def test_lost_reply_recovers_without_resubmitting_or_inferring_removal_from_zero():
    conn = merchant()
    conn.lose_reply = True
    conn.lua.execute("removeUnit=function() end")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.activate_great_person(196608))
    result = asyncio.run(state.activate_great_person(196608))
    assert "charges_remaining:0" in result and "merchant:present" in result
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("method", ["recruit_great_person", "patronize_great_person"])
def test_merchant_appears_as_new_owned_unit_with_the_requested_individual(method):
    from test_great_person_pool_confirmation import GreatPeopleConn

    conn = GreatPeopleConn()
    conn.lua.globals().person = conn.lua.table_from(merchant_rules()["MELITTA_BENTZ"])
    conn.lua.execute("GameInfo.GreatPersonIndividuals[42]=person")
    result = asyncio.run(getattr(GameState(conn), method)(42))
    assert "|individual:42|" in result and "|unit:262144" in result
    assert conn.lua.eval("#submissions") == 1


def test_corporation_uses_native_improvement_operation_and_build_charge():
    conn = TileActionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_GREAT_MERCHANT'
local corp={Index=6,Hash=106,ImprovementType='IMPROVEMENT_CORPORATION',Buildable=true}
GameInfo.Improvements=rows({corp},{IMPROVEMENT_CORPORATION=corp,[6]=corp})
buildCost.UnitType='UNIT_GREAT_MERCHANT'
buildCost.ImprovementType=corp.ImprovementType
plot.improvement=5
u.charges=1;remove_unit=true
""")
    result = asyncio.run(GameState(conn).improve_tile(196608, "IMPROVEMENT_CORPORATION"))
    assert result.startswith("IMPROVED|") and "charges:1->0" in result
    assert conn.lua.eval("#submissions==1 and submissions[1].op==31 and plot.improvement==6")
