"""Hypaspist attacks against a defended district away from the city center."""
import asyncio
import json

import pytest

from test_unit_attack_city import city_roster_conn, state_for


@pytest.fixture
def assault(fast_action_confirmation):
    conn = city_roster_conn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_MACEDONIAN_HYPASPIST';unitInfo.Bombard=0;unitInfo.Range=0
unit.GetName=function() return 'Hypaspist' end
CityManager.GetCityAt=function() end
CityManager.GetDistrictAt=function(px,py) if px==19 and py==16 then return center end end
GameInfo.Districts[1]={DistrictType='DISTRICT_ENCAMPMENT'}
center.GetType=function() return 1 end
center.IsComplete=function() return true end
Cities={GetPlotPurchaseCity=function(plot) if plot:GetIndex()==16019 then return city end end}
city.GetDistricts=function() return {IsPillaged=function(_,kind,index)
 assert(kind==1 and index==16019);return pillaged==true
end} end
CombatManager.SimulateAttackInto=function(a,mode,tx,ty)
 assert(mode==nil and tx==19 and ty==16)
 return {attacker={id=a,strength=41,modifier=bonus,damage=12},
  defender={id=center:GetComponentID(),strength=44,modifier=0,damage=17}}
end
bonus=9
""")
    return conn, state_for(conn)


def test_defended_district_has_its_own_identity_and_native_modifiers(assault):
    conn, state = assault
    roster = asyncio.run(state.get_units())
    assert roster[0].targets == ['DISTRICT_ENCAMPMENT@19,16(wall:100,garrison:200,owner:2,id:7)']
    for bonus in (9, -2):
        conn.lua.globals().bonus = bonus
        data = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
        assert data['status'] == 'estimated', data
        assert data['target']['kind'] == 'district' and data['target']['id'] == 7
        assert data['target']['type'] == 'DISTRICT_ENCAMPMENT'
        assert data['attacker']['strength'] == 41 + bonus
    assert not conn.operations
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'UNIT_DISTRICT_ATTACK_CONFIRMED' in result and 'district:DISTRICT_ENCAMPMENT' in result, result
    assert 'wall:100->70' in result and 'owner:2->2' in result
    assert conn.operations == [(1, {'x': 19, 'y': 16, 'modifiers': 7})]


@pytest.mark.parametrize('change', [
    'pillaged=true', 'Cities.GetPlotPurchaseCity=function() end', 'center.IsComplete=function() return false end',
    'center.GetDefenseStrength=function() return 0 end', 'atPeace=true', 'attacks=0',
    'arrivalTurn=2', 'allowed[1]=false', 'PlayersVisibility[0].IsVisible=function() return false end',
    'CombatManager.SimulateAttackInto=function(a) return {attacker={id=a},defender={id=enemy:GetComponentID()}} end',
])
def test_district_requires_live_defense_permission_and_bound_opponent(assault, change):
    conn, state = assault
    conn.lua.execute(change)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.startswith('Error:'), result
    assert not conn.operations and state.pending_action_summary is None


@pytest.mark.parametrize('change', ['cityOwner=0;x=19', 'center.GetID=function() return 8 end',
                                    'Game.GetCurrentGameTurn=function() return 114 end'])
def test_district_identity_change_cannot_confirm_capture_or_replay(assault, change):
    conn, state = assault
    conn.lua.execute('local send=UnitManager.RequestOperation;UnitManager.RequestOperation=function(...) send(...);'
                     + change + ' end')
    for _ in range(2):
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(conn.operations) == 1 and state.pending_action_summary is not None


def test_district_event_alone_waits_for_effect_without_resubmission(assault):
    conn, state = assault
    conn.lua.execute('local send=UnitManager.RequestOperation;UnitManager.RequestOperation=function(...) send(...);wallHP=100 end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute('pillaged=true')
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'UNIT_DISTRICT_ATTACK_CONFIRMED' in result and 'pillaged:true' in result, result
    assert len(conn.operations) == 1 and state.pending_action_summary is None


def test_preview_discards_district_that_changed_during_simulation(assault):
    conn, state = assault
    conn.lua.execute('local sim=CombatManager.SimulateAttackInto;CombatManager.SimulateAttackInto=function(...) '
                     'wallHP=wallHP-1;return sim(...) end')
    data = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert data['status'] == 'unknown' and data['estimate'] is None
    assert not conn.operations


def test_nondefending_district_does_not_hide_a_field_unit(assault):
    conn, state = assault
    conn.lua.execute('''
center.GetDefenseStrength=function() return 0 end
Map.GetUnitsAt=function() return {Units=function()
 local done=false;return function() if not done then done=true;return enemy end end
end} end
''')
    data = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert data['status'] == 'estimated' and data['target']['kind'] == 'unit', data
    assert not conn.operations


def test_lost_reply_recovers_original_district_attack_once(assault, tmp_path):
    from test_crash_gameplay_effects import run_restarted, server

    conn, _ = assault
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 1245192, 'attack', 19, 16),
                           lambda: len(conn.operations))
    assert 'UNIT_DISTRICT_ATTACK_CONFIRMED' in result and 'wall:100->70' in result
