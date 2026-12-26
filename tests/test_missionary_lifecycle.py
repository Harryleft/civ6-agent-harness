"""Missionary lifecycle through GameState and executed offline InGame/GameCore Lua."""
import asyncio
import pytest
from civ_api import GameState
from test_unit_effect_confirmation import EffectConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('change', [
    'u.spreads=0', 'u.spreads=1', 'u.spreads=nil',
    'u.allowed=false', 'u.allowed=nil', 'u.moves=0', 'busy=true',
])
def test_missionary_rechecks_spread_eligibility_and_charges_after_observers_arm(change):
    conn = EffectConn('spread')
    # Native state can advance between the eligibility snapshot and submission.
    # Observer installation is the deterministic pause at that boundary.
    conn.lua.execute('''
local add=Events.UnitOperationStarted.Add
Events.UnitOperationStarted.Add=function(handler)
 add(handler)
 ''' + change + '''
end
''')
    state = GameState(conn)
    result = asyncio.run(state.spread_religion(196608))
    assert result.startswith('Error: UNIT_EFFECT_REFUSED|'), result
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None
    assert conn.lua.eval('Events.UnitOperationStarted.Count()') == 0
    assert conn.lua.eval('Events.UnitRemovedFromMap.Count()') == 0


@pytest.mark.parametrize('change', ['u.spreads=1', 'u.moves=0', 'busy=true', 'city.pressure=200'])
def test_missionary_rechecks_baseline_after_native_eligibility_read(change):
    conn = EffectConn('spread')
    conn.lua.execute('''
local allowed=UnitManager.CanStartOperation
checks=0
UnitManager.CanStartOperation=function(...)
 checks=checks+1
 if checks==2 then ''' + change + ''' end
 return allowed(...)
end
''')
    state = GameState(conn)
    assert asyncio.run(state.spread_religion(196608)).startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


def test_missionary_roster_distinguishes_spreads_from_construction_and_unknown_from_spent():
    from civ_api import narrate
    from test_unit_upgrade_hint import UpgradeHintConn

    conn = UpgradeHintConn("""
GameInfo.Units[21]={UnitType='UNIT_MISSIONARY',SpreadCharges=3}
allowed=false
unit.GetReligionType=function() return 7 end
GameInfo.Religions=function()
 local seen=false
 return function() if not seen then seen=true;return {Index=7,ReligionType="RELIGION_TEST"} end end
end
unit.GetSpreadCharges=function() return remaining end
""")
    state = GameState(conn)
    for value, expected in [(5, 5), (1, 1), (0, 0), (None, None), ('2', None), (-1, None)]:
        conn.lua.globals().remaining = value
        unit, = asyncio.run(state.get_units())
        assert (unit.unit_id, unit.religion) == (131073, 'RELIGION_TEST')
        assert unit.spread_charges == expected and unit.build_charges == 0
        for compact in (True, False):
            assert f"spread charges:{expected if expected is not None else 'unknown'}" in narrate.narrate_units([unit], compact=compact)
    assert conn.lua.eval('requests') == 0


def test_defensive_missionary_cannot_initiate_even_when_move_preview_is_available():
    from test_religious_attack import ReligiousCombatConn

    conn = ReligiousCombatConn()
    conn.lua.execute("""
u.kind=5
GameInfo.UnitAbilities={[30]={UnitAbilityType='ABILITY_RELIGIOUS_CANNOT_ATTACK'}}
u.GetAbility=function() return {GetAbilities=function()return {30} end} end
""")
    state = GameState(conn)
    assert 'RELIGIOUS_CANNOT_ATTACK' in asyncio.run(state.religious_attack(196608, 20, 17))
    assert conn.lua.eval('#submissions') == 0 and state.pending_action_summary is None


@pytest.mark.parametrize('charges,pressure', [(1, 17.90625), (3, 17.90625), (3, 217.90625)])
def test_foreign_spread_reports_target_religion_followers_and_exact_charge(charges, pressure):
    from test_spread_pressure import SpreadPressureConn

    conn = SpreadPressureConn()
    conn.lua.execute(f'city.owner=1;u.spreads={charges};deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute(f'applySpread();religionRows[3].Pressure={pressure}')
    result = asyncio.run(state.spread_religion(2686987))
    assert result.startswith('RELIGION_SPREAD|') and 'city:1:327684' in result
    assert 'InGame followers:0->2' in result and f'charges_remaining:{charges-1}' in result
    assert ('Pressure increase confirmed' in result) == (pressure > 17.90625)
    assert conn.lua.eval('#submissions') == 1 and state.pending_action_summary is None


@pytest.mark.parametrize('damage', [
    'religionRows[3].Followers=nil', 'religionRows[3].Followers=-1',
    'religionRows[3].Followers=1.5', 'religionRows[3].Followers="2"',
    'religionRows[3].Followers=0;religionRows[2].Followers=4',
    'city.owner=2', 'city.id=777', 'turn=129',
])
def test_unchanged_pressure_never_borrows_unknown_or_unrelated_follower_gain(damage):
    from test_spread_pressure import SpreadPressureConn

    conn = SpreadPressureConn()
    conn.lua.execute('city.owner=1;deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute('applySpread();religionRows[3].Pressure=17.90625;' + damage)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    assert conn.lua.eval('#submissions') == 1


def test_missing_target_religion_row_is_not_a_zero_follower_baseline():
    from test_spread_pressure import SpreadPressureConn

    conn = SpreadPressureConn()
    conn.lua.execute('city.owner=1;religionRows[3]=nil;deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute('applySpread();religionRows[3].Pressure=0')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    assert conn.lua.eval('#submissions') == 1


def test_missionary_roster_exposes_native_spread_permission_without_submitting():
    from civ_api import narrate
    from test_unit_upgrade_hint import UpgradeHintConn

    conn = UpgradeHintConn("""
GameInfo.Units[21]={UnitType='UNIT_MISSIONARY'}
GameInfo.UnitOperations={UNITOPERATION_SPREAD_RELIGION={Hash=32}}
GameInfo.Religions=function()return function()end end
UI={IsGameCoreBusy=function() return false end}
OperationResultsTypes={NO_TARGETS=0}
unit.GetReligionType=function()return 7 end
unit.GetSpreadCharges=function()return 2 end
UnitManager.CanStartOperation=function(actor,op,unused,loose,results)
 assert(actor==unit and op==32 and unused==nil and loose==false and results==0)
 return permission
end
UnitManager.RequestOperation=function()requests=requests+1 end
""")
    state = GameState(conn)
    for permission, expected in [(True, True), (False, False), (None, None), (1, None)]:
        conn.lua.globals().permission = permission
        unit, = asyncio.run(state.get_units())
        assert unit.native_can_spread is expected
        label = 'unknown' if expected is None else str(expected).lower()
        assert f'native spread:{label}' in narrate.narrate_units([unit])
    conn.lua.execute('permission=true;Game.GetWinningTeam=function() return 0 end')
    unit, = asyncio.run(state.get_units())
    assert unit.game_over and unit.native_can_spread is False
    assert conn.lua.eval('requests') == 0


def test_missionary_faith_purchase_binds_new_id_and_native_cost():
    from test_purchase_quotes import QuoteConn

    conn = QuoteConn()
    conn.lua.execute("""
local unit=GameInfo.Units.UNIT_APOSTLE
unit.UnitType='UNIT_MISSIONARY'
GameInfo.Units.UNIT_MISSIONARY=unit;GameInfo.Units.UNIT_APOSTLE=nil
GameInfo.Unit_BuildingPrereqs=rows({{Unit='UNIT_MISSIONARY',PrereqBuilding='BUILDING_SHRINE'}})
GameInfo.Buildings.BUILDING_SHRINE={Index=23,BuildingType='BUILDING_SHRINE'}
purchaseOnly=true
""")
    state = GameState(conn)
    item, = asyncio.run(state.list_city_production(65537, 'UNIT', 'UNIT_MISSIONARY'))
    quote = next(q for q in item.purchases if q.currency == 'YIELD_FAITH')
    assert quote.can_purchase and not item.can_produce
    result = asyncio.run(state.purchase_item(65537, 'UNIT', 'UNIT_MISSIONARY', 'YIELD_FAITH'))
    assert result.startswith('PURCHASED|UNIT_MISSIONARY|') and 'unit:262144' in result
    assert quote.balance - conn.lua.eval('faith') == quote.cost


def test_missionary_can_move_on_religious_layer_to_builder_tile():
    from test_religious_movement import religious_mover

    conn = religious_mover()
    conn.lua.execute('GameInfo.Units[1].UnitType="UNIT_MISSIONARY"')
    result = asyncio.run(GameState(conn).move_unit(3145737, 35, 22))
    assert 'now_at:35,22' in result and conn.lua.eval('submissions') == 1


def test_unconfirmed_last_spread_does_not_replay_or_infer_consumption_from_absence():
    from test_spread_pressure import SpreadPressureConn

    conn = SpreadPressureConn()
    conn.lua.execute('deferred=true;u.spreads=1')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute('Events.UnitOperationStarted.Fire(0,u.id,32);units[u.id]=nil;religionRows[3].Followers=2')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute('Events.UnitRemovedFromMap.Fire(0,u.id)')
    result = asyncio.run(state.spread_religion(2686987))
    assert result.startswith('RELIGION_SPREAD|') and 'charges_remaining:0' in result
    assert conn.lua.eval('#submissions') == 1 and state.pending_action_summary is None


def test_missionary_lost_ack_then_next_turn_reads_last_charge_before_consumption():
    from test_spread_pressure import SpreadPressureConn

    conn = SpreadPressureConn()
    conn.lua.execute("""
u.spreads=2
u.GetBuildCharges=function()return 0 end
u.GetGreatPerson=function()return nil end
u.GetMaxMoves=function()return 4 end
u.GetMaxDamage=function()return 100 end
u.GetDamage=function()return 0 end
GameInfo.Religions=function()return function()end end
""")
    state = GameState(conn)
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    assert 'charges_remaining:1' in asyncio.run(state.spread_religion(2686987))
    assert conn.lua.eval('#submissions') == 1
    conn.lua.execute('u.moves=0')
    assert 'UNIT_EFFECT_REFUSED' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute('turn=129;u.moves=4')
    unit, = asyncio.run(state.get_units())
    assert unit.unit_id == 2686987 and unit.spread_charges == 1 and unit.native_can_spread
    conn.lua.execute('local apply=applySpread; function applySpread() apply();religionRows[3].Pressure=317.90625 end')
    assert 'charges_remaining:0' in asyncio.run(state.spread_religion(2686987))
    assert asyncio.run(state.get_units()) == [] and conn.lua.eval('#submissions') == 2
