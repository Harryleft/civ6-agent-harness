"""A visible sea tile can lose detection of the submarine on it."""
import asyncio
import json

import pytest

from civ_api import narrate

from test_attack_mode_lua import CandidateAttackConn, state_for


def submarine_battle():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.PromotionClass='PROMOTION_CLASS_NAVAL_RAIDER'
unitInfo.UnitType='UNIT_SUBMARINE'; unitInfo.Domain='DOMAIN_SEA'
unit.GetName=function() return 'Submarine' end
enemyInfo.UnitType='UNIT_SUBMARINE'; enemyInfo.Domain='DOMAIN_SEA'
Players[2].IsMajor=function() return true end
PlayerConfigurations[2]={GetCivilizationShortDescription=function() return 'Other' end}
allowed.range=true
detected=true
PlayersVisibility[0].IsUnitVisible=function(_,u) if u==enemy then return detected end return true end
hiddenReads=0
local damage=enemy.GetDamage
enemy.GetDamage=function(self)
 if self==enemy and detected~=true then hiddenReads=hiddenReads+1 end
 return damage()
end
""")
    return conn, state_for(conn)


@pytest.mark.parametrize('operation', ['advice', 'preview', 'attack'])
def test_detection_lost_during_native_eligibility(operation):
    conn, game = submarine_battle()
    # attack_unit runs a separate read-only estimate before the submission packet.
    conn.lua.globals().lose_on = 2 if operation == 'attack' else 1
    conn.lua.execute("""
local check=UnitManager.CanStartOperation
local calls=0
UnitManager.CanStartOperation=function(...)
 calls=calls+1
 if calls==lose_on then detected=false end
 return check(...)
end
""")
    if operation == 'advice':
        assert asyncio.run(game.get_units())[0].targets == []
    elif operation == 'preview':
        result = json.loads(asyncio.run(game.get_combat_preview(1245192, 19, 16)))
        assert result['status'] == 'unknown' and not conn.previews
    else:
        result = asyncio.run(game.attack_unit(1245192, 19, 16))
        assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.globals().hiddenReads == 0
    assert conn.operations == [] and game.pending_action_summary is None


@pytest.mark.parametrize('order', ['enemy,civilian', 'civilian,enemy'])
def test_escort_stack_matches_preview_when_submarine_is_undetected(order):
    from test_combat_preview import unit_stack

    conn, game = submarine_battle()
    unit_stack(conn, order)
    conn.lua.execute('detected=false')
    assert asyncio.run(game.get_units())[0].targets == []
    assert json.loads(asyncio.run(game.get_combat_preview(1245192, 19, 16)))['status'] == 'unknown'
    assert asyncio.run(game.attack_unit(1245192, 19, 16)).outcome['status'] == 'not_submitted'
    assert conn.operations == [] and conn.lua.globals().hiddenReads == 0


@pytest.mark.parametrize('change', [
    'enemy.GetID=function() return 5111813+65536 end',
    'PlayersVisibility[0].IsVisible=function() return false end',
    'detected=nil',
])
def test_submarine_attack_rechecks_original_contact_before_firing(change):
    conn, game = submarine_battle()
    conn.lua.execute("""
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
 local result=simulate(...)
 UnitManager.CanStartOperation=function() %s; return true end
 return result
end
""" % change)
    result = asyncio.run(game.attack_unit(1245192, 19, 16))
    assert result.outcome['status'] == 'not_submitted'
    assert conn.operations == [] and game.pending_action_summary is None


NAVAL = """
unitInfo.UnitType='UNIT_DESTROYER';unitInfo.Domain='DOMAIN_SEA'
unitInfo.Combat=85;unitInfo.RangedCombat=0;unitInfo.Range=0;unitInfo.AntiAirCombat=90
unit.GetName=function()return 'Destroyer' end
enemyInfo.UnitType='UNIT_SUBMARINE';enemyInfo.Domain='DOMAIN_SEA'
"""


def patrol():
    conn = CandidateAttackConn()
    conn.lua.execute(NAVAL + """
GameInfo.UnitAbilities={[27]={UnitAbilityType='ABILITY_SEE_HIDDEN'},[3]={UnitAbilityType='ABILITY_OTHER'}}
abilities={3,27}
unit.GetAbility=function()return {GetAbilities=function()return abilities end}end
Players[2].IsMajor=function()return true end
PlayersVisibility[0].IsUnitVisible=function(_,u)return u==unit or detected end
detected=false
""")
    return conn


@pytest.mark.parametrize('setup,expected', [
    ('abilities={3,27}', 'yes'), ('abilities={3}', 'no'), ('abilities={}', 'no'),
    ('abilities=nil', 'unknown'), ('unit.GetAbility=nil', 'unknown'),
    ('abilities={999}', 'unknown'), ('abilities={[2]=27}', 'unknown'),
])
def test_destroyer_reports_current_passive_ability_without_revealing_a_contact(setup, expected):
    conn = patrol()
    conn.lua.execute(setup)
    state = state_for(conn)
    ship, = asyncio.run(state.get_units())
    assert ship.unit_id == 1245192 and ship.targets == []
    for compact in (True, False):
        text = narrate.narrate_units([ship], compact=compact)
        assert f'passive see-hidden:{expected}' in text
        assert 'base AA:90' in text and 'SUBMARINE' not in text
    assert asyncio.run(state.get_threat_scan()) == []
    assert not conn.operations


def test_contact_is_player_visibility_independent_of_own_ability_and_attack_budget():
    conn = patrol()
    state = state_for(conn)
    for change, visible, target in [
        ('detected=true;abilities={}', True, True),
        ('abilities={27};attacks=0', True, False),
        ('attacks=1;arrivalTurn=2', True, False),
        ('arrivalTurn=1;detected=false', False, False),
        ('Game.GetCurrentGameTurn=function()return 114 end;detected=true', True, True),
    ]:
        conn.lua.execute(change)
        ship, = asyncio.run(state.get_units())
        assert ship.has_see_hidden is conn.lua.eval('#abilities>0')
        assert ship.targets == (['UNIT_SUBMARINE@19,16(6hp)'] if target else [])
        threats = asyncio.run(state.get_threat_scan())
        assert [t.unit_id for t in threats] == ([5111813] if visible else [])
    assert not conn.operations


def test_hidden_contact_cannot_be_attacked_even_with_see_hidden():
    conn = patrol()
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome['status'] == 'not_submitted'
    assert not conn.previews and not conn.operations and state.pending_action_summary is None


def test_submarine_uses_raider_flags_without_promising_enemy_detection():
    conn, game = submarine_battle()
    conn.lua.execute("""
GameInfo.UnitAbilities={[0]={UnitAbilityType='ABILITY_STEALTH'},[1]={UnitAbilityType='ABILITY_SEE_HIDDEN'}}
abilities={0,1};detected=false;reads=0
unit.GetAbility=function() reads=reads+1;return {GetAbilities=function() return abilities end} end
unitInfo.AntiAirCombat=5
""")
    unit, = asyncio.run(game.get_units())
    assert unit.naval_raider_passives == {"stealth": True, "see_hidden": True, "ignore_zoc": False}
    assert not unit.targets and conn.lua.eval("reads")==1
    assert "enemy detection unknown" in narrate.narrate_units([unit], compact=True)
    conn.lua.execute("abilities={1};detected=true;Game.GetCurrentGameTurn=function()return 114 end")
    refreshed, = asyncio.run(game.get_units())
    assert refreshed.naval_raider_passives["stealth"] is False
    assert refreshed.targets == ["UNIT_SUBMARINE@19,16(6hp)"]


def test_contact_lost_while_installing_combat_observer_prevents_shot():
    conn, game = submarine_battle()
    conn.lua.execute("""
local add=Events.CombatVisEnd.Add
Events.CombatVisEnd.Add=function(handler) add(handler); detected=false end
""")
    result = asyncio.run(game.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "not_submitted"
    assert not conn.operations and game.pending_action_summary is None
    assert conn.lua.eval("onCombat==nil")


def test_contact_lost_during_air_defense_read_is_not_a_visible_threat():
    conn, game = submarine_battle()
    conn.lua.execute("enemy.GetAntiAirCombat=function() detected=false; return 60 end")
    assert asyncio.run(game.get_threat_scan()) == []
    assert conn.lua.eval("hiddenReads") == 0
