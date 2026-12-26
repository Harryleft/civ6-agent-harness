"""Gaesatae use native melee modifiers against units and defended districts."""

import asyncio
import json

import pytest

from test_attack_mode_lua import state_for
from test_combat_preview import PreviewConn
from test_unit_attack_city import city_roster_conn


GAUL = """
PlayerConfigurations[0].GetCivilizationTypeName=function()return 'CIVILIZATION_GAUL' end
unitInfo.UnitType='UNIT_GAUL_GAESATAE'
unitInfo.Range,unitInfo.RangedCombat,unitInfo.Bombard=0,0,0
unit.GetName=function()return 'Gaesatae' end
"""


def encampment():
    conn = city_roster_conn()
    conn.lua.execute(GAUL + """
GameInfo.Districts[1]={DistrictType='DISTRICT_ENCAMPMENT'}
center.GetType=function()return 1 end
center.IsComplete=function() return true end
Cities={GetPlotPurchaseCity=function() return city end}
city.GetDistricts=function() return {IsPillaged=function() return false end} end
CityManager.GetCityAt=function()return nil end
CityManager.GetDistrictAt=function(x,y)if x==19 and y==16 then return center end end
CombatManager.SimulateAttackInto=function(a,mode,x,y)
 assert(mode==nil and x==19 and y==16)
 return {attacker={id=a,strength=unitInfo.Combat,modifier=13,damage=21},
         defender={id=center:GetComponentID(),strength=50,modifier=0,damage=27}}
end
""")
    return conn


def test_gaesatae_stronger_opponent_uses_native_total_only():
    conn = PreviewConn()
    conn.lua.execute(GAUL + """
CombatManager.SimulateAttackVersus=function(a,d,mode)
 assert(mode==nil)
 return {attacker={id=a,strength=unitInfo.Combat,modifier=17,damage=21},
         defender={id=d,strength=enemyInfo.Combat,modifier=0,damage=27}}
end
""")
    result = json.loads(asyncio.run(state_for(conn).get_combat_preview(1245192, 19, 16)))
    assert result['mode'] == 'MELEE' and result['attacker']['strength'] == 47
    assert result['target']['kind'] == 'unit' and not conn.operations


def test_gaesatae_see_preview_and_hit_unguarded_encampment():
    conn = encampment()
    state = state_for(conn)
    actor = asyncio.run(state.get_units())[0]
    assert actor.unit_type == 'UNIT_GAUL_GAESATAE'
    assert actor.targets == ['DISTRICT_ENCAMPMENT@19,16(wall:100,garrison:200,owner:2,id:7)']
    preview = json.loads(asyncio.run(state.get_combat_preview(actor.unit_id, 19, 16)))
    assert preview['mode'] == 'MELEE' and preview['attacker']['strength'] == 43
    assert preview['target']['kind'] == 'district' and preview['target']['id'] == 7
    assert preview['target']['type'] == 'DISTRICT_ENCAMPMENT' and not conn.operations
    result = asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert 'UNIT_DISTRICT_ATTACK_CONFIRMED' in result and 'target:2:7' in result
    assert 'wall:100->70' in result and 'owner:2->2' in result
    assert conn.operations == [(1, {'x': 19, 'y': 16, 'modifiers': 7})]
    assert state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'attacks=0', 'atPeace=true', 'arrivalTurn=2', 'allowed[1]=false',
    'center.GetDefenseStrength=function()return 0 end',
    'cityHP=0;wallHP=0', 'center.GetX=function()return 18 end',
    'PlayersVisibility[0].IsVisible=function()return false end',
    'CombatManager.SimulateAttackInto=function(a)return {attacker={id=a},defender={id=enemy:GetComponentID()}} end',
])
def test_gaesatae_refuse_ineligible_or_unbound_district(change):
    conn = encampment()
    conn.lua.execute(change)
    state = state_for(conn)
    assert json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))['status'] == 'unknown'
    assert asyncio.run(state.attack_unit(1245192, 19, 16)).startswith('Error:')
    assert not conn.operations and state.pending_action_summary is None


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize('change', [
    'cityOwner=0;x=19', 'center.GetID=function()return 17 end',
    'center.GetComponentID=function()return {player=2,type=2,id=27} end',
    'CityManager.GetDistrictAt=function()return nil end',
])
def test_district_change_cannot_confirm_city_capture_or_repeat_attack(change):
    conn = encampment()
    conn.lua.execute('local submit=UnitManager.RequestOperation;UnitManager.RequestOperation=function(...) submit(...);'
                     + change + ' end')
    state = state_for(conn)
    for _ in range(2):
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(conn.operations) == 1 and state.pending_action_summary is not None


@pytest.mark.usefixtures('fast_action_confirmation')
def test_depleted_district_readback_recovers_without_second_attack():
    conn = encampment()
    conn.lua.execute("""
local submit,damage=UnitManager.RequestOperation,center.GetDamage
UnitManager.RequestOperation=function(...)
 submit(...)
 wallHP,cityHP=0,0
 center.GetDefenseStrength=function()return 0 end
 center.GetDamage=function(...)if readable then return damage(...) end end
end
""")
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute('readable=true')
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'UNIT_DISTRICT_ATTACK_CONFIRMED' in result and 'garrison:200->0' in result
    assert 'wall:100->0' in result and 'terminal_conquest' not in result
    assert len(conn.operations) == 1 and state.pending_action_summary is None


def test_gaesatae_recheck_district_after_turn_refresh():
    conn = encampment()
    state = state_for(conn)
    conn.lua.execute('moves=0;attacks=0')
    assert not asyncio.run(state.get_units())[0].targets
    assert asyncio.run(state.attack_unit(1245192, 19, 16)).startswith('Error:')
    conn.lua.execute('Game.GetCurrentGameTurn=function()return 114 end;moves=2;attacks=1')
    assert 'UNIT_DISTRICT_ATTACK_CONFIRMED' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(conn.operations) == 1


@pytest.mark.usefixtures('fast_action_confirmation')
def test_temporarily_unreadable_district_identity_can_be_confirmed():
    conn = encampment()
    conn.lua.execute("""
local submit,component=UnitManager.RequestOperation,center.GetComponentID
UnitManager.RequestOperation=function(...)
 submit(...)
 center.GetComponentID=function()if readable then return component() end end
end
""")
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute('readable=true')
    assert 'UNIT_DISTRICT_ATTACK_CONFIRMED' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(conn.operations) == 1


def test_unfortified_district_does_not_hide_unit_target():
    conn = PreviewConn()
    conn.lua.execute(GAUL + """
GameInfo.Districts[5]={DistrictType='DISTRICT_CAMPUS'}
CityManager.GetDistrictAt=function(x,y)
 return {GetX=function()return x end, GetY=function()return y end,
         GetType=function()return 5 end, GetDefenseStrength=function()return 0 end}
end
""")
    state = state_for(conn)
    assert json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))['target']['kind'] == 'unit'
    assert 'MELEE_ATTACK' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(conn.operations) == 1
