"""Naval raider abilities are observations, not target visibility or orders."""
import asyncio
import json
from pathlib import Path

import pytest

from civ_api import GameState, narrate
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_attack_city import SiegeConn
from test_unit_transforms import TransformConn


@pytest.fixture(scope="module")
def sub_rules():
    cards = json.loads((Path(__file__).parents[1] / "civ6_knowledge/rules/combat.json").read_text())["cards"]
    return next(c["rule"]["facts"] for c in cards if c["id"] == "UNIT_NUCLEAR_SUBMARINE")


def equip(conn, facts):
    for key in ("UnitType", "PromotionClass", "Domain", "Combat", "RangedCombat", "Range", "Bombard", "WMDCapable"):
        conn.lua.globals().unitInfo[key] = facts[key]
    conn.lua.execute("""
unit.GetName=function() return '核潜艇' end
GameInfo.UnitAbilities={
 [0]={UnitAbilityType='ABILITY_STEALTH'}, [7]={UnitAbilityType='ABILITY_SEE_HIDDEN'},
 [9]={UnitAbilityType='ABILITY_IGNORE_ZOC'}, [11]={UnitAbilityType='ABILITY_COASTAL_RAID'}}
abilities={0,7,9,11}
unit.GetAbility=function() return {GetAbilities=function() return abilities end} end
allowed.range=true
enemyInfo.UnitType='UNIT_SUBMARINE'
Players[2].IsMajor=function() return true end
PlayerConfigurations[2]={GetCivilizationShortDescription=function() return 'Other' end}
""")


@pytest.fixture
def sub(sub_rules):
    conn = CandidateAttackConn()
    equip(conn, sub_rules)
    return conn


def test_raider_passives_are_current_even_when_enemy_is_undetected(sub):
    state = state_for(sub)
    sub.lua.execute("PlayersVisibility[0].IsUnitVisible=function() return false end")
    actor, = asyncio.run(state.get_units())
    assert (actor.unit_id, actor.unit_index, actor.unit_type) == (1245192, 8, "UNIT_NUCLEAR_SUBMARINE")
    for compact in (True, False):
        view = narrate.narrate_units([actor], compact=compact)
        assert "STEALTH" in view and "SEE_HIDDEN" in view and "IGNORE_ZOC" in view
        assert "COASTAL_RAID" not in view
    assert not actor.targets and not asyncio.run(state.get_threat_scan())
    assert asyncio.run(state.attack_unit(actor.unit_id, 19, 16)).outcome["status"] == "not_submitted"
    assert not sub.operations
    sub.lua.execute("""
Game.GetCurrentGameTurn=function() return 114 end
abilities={0,11}
PlayersVisibility[0].IsUnitVisible=function() return true end
""")
    current, = asyncio.run(state.get_units())
    assert current.naval_raider_passives == {"stealth": True, "see_hidden": False, "ignore_zoc": False}
    assert "SEE_HIDDEN" not in narrate.narrate_units([current])
    assert current.targets == ["UNIT_SUBMARINE@19,16(6hp)"]
    assert [t.unit_type for t in asyncio.run(state.get_threat_scan())] == ["UNIT_SUBMARINE"]


@pytest.mark.parametrize("fault", [
    "unit.GetAbility=nil", "abilities=nil", "abilities={[1]=0,[3]=7}", "abilities={0,99}",
    "unit.GetAbility=function() error('unavailable') end",
])
def test_unavailable_passives_do_not_erase_the_roster_or_imply_absence(sub, fault):
    sub.lua.execute(fault)
    actor, = asyncio.run(state_for(sub).get_units())
    assert "raider passives:unknown" in narrate.narrate_units([actor])
    assert actor.targets and not sub.operations


def test_empty_ability_list_differs_from_unavailable_and_is_not_inferred_from_type(sub):
    sub.lua.execute("abilities={}")
    actor, = asyncio.run(state_for(sub).get_units())
    assert actor.naval_raider_passives == {"stealth": False, "see_hidden": False, "ignore_zoc": False}
    assert "raider passives:none reported" in narrate.narrate_units([actor])


@pytest.mark.parametrize("source", ["UNIT_SUBMARINE", "UNIT_GERMAN_UBOAT"])
def test_upgrade_observes_new_type_and_native_cost_once(source, sub_rules):
    conn = TransformConn()
    conn.lua.globals().GameInfo.Units[1].UnitType = source
    conn.lua.globals().GameInfo.Units[2].UnitType = sub_rules["UnitType"]
    result = asyncio.run(GameState(conn).upgrade_unit(196608))
    assert result.outcome["status"] == "confirmed"
    assert conn.lua.eval("GameInfo.Units[u:GetType()].UnitType") == sub_rules["UnitType"]
    assert conn.lua.eval("#submissions==1 and balance==100-cost")


@pytest.mark.usefixtures("fast_action_confirmation")
def test_interrupted_conventional_fire_rechecks_once_and_never_infers_kill(sub):
    state = state_for(sub)
    sub.stop_ambiguous_read = True
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "unknown" and state.pending_action_summary
    sub.stop_ambiguous_read = False
    sub.lua.execute("PlayersVisibility[0].IsUnitVisible=function() return false end")
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "confirmed" and "elimination unconfirmed" in result
    assert "damage dealt:" not in result
    assert sub.operations == [("range", {"x": 19, "y": 16})]


def test_conventional_fire_against_city_only_confirms_observed_damage(sub_rules):
    conn = SiegeConn()
    equip(conn, sub_rules)
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert "wall:100->70" in result and "owner:2->2" in result
    assert conn.operations == [(2, {"x": 19, "y": 16})]


def test_spent_sub_refuses_a_second_shot_and_stale_id_cannot_fire_next_turn(sub):
    state = state_for(sub)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "confirmed" and "damage dealt:5" in result
    assert not asyncio.run(state.get_units())[0].targets
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(1245192, 19, 16))
    sub.lua.execute("""
Game.GetCurrentGameTurn=function() return 114 end
attacks=1
unit.GetID=function() return 1310728 end
""")
    replacement, = asyncio.run(state.get_units())
    assert replacement.unit_index == 8 and replacement.unit_id == 1310728 and replacement.targets
    assert "UNIT_ID_CHANGED" in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(sub.operations) == 1


@pytest.mark.usefixtures("fast_action_confirmation")
def test_later_turn_damage_cannot_settle_a_pending_shot(sub):
    state = state_for(sub)
    sub.lua.execute("UnitManager.RequestOperation=function(_,op,p) record_operation(op,p) end")
    assert asyncio.run(state.attack_unit(1245192, 19, 16)).outcome["status"] == "unknown"
    sub.lua.execute("Game.GetCurrentGameTurn=function() return 114 end; attacks=0; enemyHP=1")
    assert asyncio.run(state.confirm_pending_action(wait=False)).outcome["status"] == "unknown"
    assert state.pending_action_summary and len(sub.operations) == 1


def test_unrelated_promotion_class_does_not_receive_raider_passives(sub):
    sub.lua.execute("unitInfo.UnitType='UNIT_BATTLESHIP'; unitInfo.PromotionClass='PROMOTION_CLASS_NAVAL_RANGED'")
    actor, = asyncio.run(state_for(sub).get_units())
    assert actor.naval_raider_passives is None
    assert "raider passives" not in narrate.narrate_units([actor])
