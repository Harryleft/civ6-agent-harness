"""A knight can reach a melee target beyond the adjacent ring in a single turn."""
import asyncio
import json

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_attack_city import city_roster_conn


def knight(city=False):
    conn = city_roster_conn() if city else CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_KNIGHT';unitInfo.PromotionClass='PROMOTION_CLASS_HEAVY_CAVALRY'
unitInfo.RangedCombat=0;unitInfo.Bombard=0;unitInfo.Range=0;unitInfo.Combat=50
unit.GetName=function() return 'Knight' end
unit.GetMaxMoves=function() return 4 end
x=21;moves=4;enemyHP=100
GameInfo.UnitAbilities={[7]={UnitAbilityType="ABILITY_IGNORE_ZOC"}}
unit.GetAbility=function() return {GetAbilities=function() return {7} end} end
Map.GetPlotDistance=function(sx,sy,tx,ty)
 if ty==sy then return math.abs(tx-sx) end
 return 99
end
UnitManager.GetReachableTargets=function(actor) assert(actor==unit);return {16019,16019} end
UnitManager.GetMoveToPathEx=function(actor,to)
 return {plots={16021,16020,to},turns={1,1,arrivalTurn or 1}}
end
""")
    return conn, state_for(conn)


@pytest.mark.parametrize('city', [False, True])
def test_knight_reachable_attack_is_listed_once_and_rechecked_each_turn(city):
    conn, state = knight(city)
    row = asyncio.run(state.get_units())[0]
    assert row.unit_type == 'UNIT_KNIGHT' and row.unit_id == 1245192
    assert conn.operations == []
    result = asyncio.run(state.attack_unit(row.unit_id, 19, 16))
    assert result.outcome['status'] == 'confirmed', result
    assert len(conn.operations) == 1
    if city:
        assert 'wall:100->70|garrison:200->200|owner:2->2' in result
        assert row.targets == ['DISTRICT_CITY_CENTER@19,16(wall:100,garrison:200,owner:2,id:65536)']
    else:
        assert 'damage dealt:5' in result and 'attacker_hp:100->100' in result
        assert row.targets == ['UNIT_SWEDEN_CAROLEAN@19,16(100hp)']
    assert asyncio.run(state.get_units())[0].targets == []
    conn.lua.execute('Game.GetCurrentGameTurn=function()return 114 end;attacks=1;moves=4')
    assert len(asyncio.run(state.get_units())[0].targets) == 1


@pytest.mark.parametrize('change', [
    'arrivalTurn=2', 'attacks=0', 'attacks=nil', 'allowed.move=false', 'atPeace=true',
    'PlayersVisibility[0].IsVisible=function() return false end',
    'PlayersVisibility[0].IsUnitVisible=function() return false end',
    'UnitManager.GetReachableTargets=function() return {} end',
    'UnitManager.GetReachableTargets=function() error("unknown") end',
    'UnitManager.GetReachableTargets=function() return {"16019", -1, 1.5} end',
    'UI.IsGameCoreBusy=function() return true end',
])
def test_knight_native_target_hint_alone_cannot_establish_a_charge(change):
    conn, state = knight()
    conn.lua.execute(change)
    assert asyncio.run(state.get_units())[0].targets == []
    assert conn.operations == []


@pytest.mark.usefixtures('fast_action_confirmation')
def test_charge_modifier_is_native_and_prediction_is_not_a_receipt():
    conn, state = knight()
    conn.lua.execute("""
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
 local result=simulate(...);result.attacker.modifier=10;result.defender.damage=27
 return result
end
onlyMove=true
""")
    preview = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert preview['mode'] == 'MELEE' and preview['attacker']['strength'] == 60
    assert preview['damage_to_target'] == 27 and conn.operations == []
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute('enemyHP=95;attacks=0')
    reply = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'damage dealt:5' in reply and state.pending_action_summary is None
    assert len(conn.operations) == 1


@pytest.mark.parametrize('city', [False, True])
def test_knight_entered_zoc_can_still_attack_an_explicit_native_target(city):
    conn, state = knight(city)
    conn.lua.execute("movedIntoZOC=true")
    if not city:
        preview = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
        assert preview['eligibility'] == 'current_turn_preflight_passed'
    assert len(asyncio.run(state.get_units())[0].targets) == 1
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome['status'] == 'confirmed' and len(conn.operations) == 1


@pytest.mark.parametrize('change', [
    'UnitManager.GetReachableTargets=function()return {16020} end',
    "unit.GetAbility=nil", "unit.GetAbility=function()return {GetAbilities=function()return {} end}end",
    "UnitManager.GetReachableTargets=nil", 'allowed.move=false', 'arrivalTurn=2',
])
def test_zoc_entry_does_not_allow_an_unproven_attack(change):
    conn, state = knight()
    conn.lua.execute('movedIntoZOC=true;' + change)
    assert asyncio.run(state.get_units())[0].targets == []
    assert asyncio.run(state.attack_unit(1245192, 19, 16)).outcome['status'] == 'not_submitted'
    assert conn.operations == []
