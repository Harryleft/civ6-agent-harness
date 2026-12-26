"""Inquisitor lifecycle through public actions and executed offline Lua."""
import asyncio
import pytest
from civ_api import GameState
from test_remove_heresy import PurgeConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('corruption', ['truncated', 'extra_field', 'observed', 'conflicting_token'])
def test_incomplete_or_conflicting_purge_proof_does_not_confirm_or_replay(corruption):
    class DamagedProofConn(PurgeConn):
        damaged = True

        async def execute_write(self, source):
            rows = await super().execute_write(source)
            proof = next((row for row in rows if row.startswith('REMOVE_HERESY_CONFIRMED|')), None)
            if self.damaged and proof:
                fields = proof.split('|')
                if corruption == 'truncated':
                    rows = [row if row != proof else '|'.join(fields[:4]) for row in rows]
                elif corruption == 'extra_field':
                    rows = [row if row != proof else row + '|unexpected' for row in rows]
                elif corruption == 'observed':
                    rows.append('REMOVE_HERESY_OBSERVED|' + fields[1] + '|PRESSURE_UNAVAILABLE')
                else:
                    fields[1] = 'other-request'
                    rows.append('|'.join(fields))
            return rows

    conn = DamagedProofConn()
    state = GameState(conn)
    result = asyncio.run(state.remove_heresy(196608))
    assert 'OUTCOME_UNKNOWN' in result
    assert result.outcome['status'] == 'unknown'
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1
    conn.damaged = False
    result = asyncio.run(state.remove_heresy(196608))
    assert result.startswith('HERESY_REMOVED|unit:196608|religion:12|charges_remaining:2|')
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('setup,permission,city,pressure', [
    ('u.x=34', 'true', '65539', 'true'),
    ('targets={};religionRows={{Religion=12,Pressure=100}}', 'true', '65539', 'false'),
    ('city.owner=1', 'true', 'unknown', 'unknown'),
    ('u.x=34;targets={}', 'true', 'unknown', 'unknown'),
    ('religionRows=nil', 'true', '65539', 'unknown'),
    ('u.allowed=false', 'false', 'unknown', 'unknown'),
    ('u.allowed=nil', 'unknown', 'unknown', 'unknown'),
    ('u.allowed=1', 'unknown', 'unknown', 'unknown'),
    ('UnitManager.CanStartOperation=nil', 'unknown', 'unknown', 'unknown'),
])
def test_read_only_purge_permission_does_not_infer_target_or_effect(setup, permission, city, pressure):
    from test_religion_defense import query

    conn = PurgeConn()
    conn.lua.execute('GameInfo.Units[5].TrackReligion=true;' + setup)
    result = query(conn)
    assert 'unit=196608 owner=0 type=UNIT_INQUISITOR' in result
    assert (f'remove_heresy: actor=196608 native_can_remove_heresy={permission} '
            f'owned_city={city} foreign_pressure_present={pressure}') in result
    assert conn.lua.eval('#submissions') == 0


def test_purge_permission_only_queries_own_inquisitor_and_preserves_native_reason():
    from test_religion_defense import DefenseConn, query

    conn = DefenseConn()
    conn.lua.execute('''
GameInfo.Units[2].UnitType='UNIT_INQUISITOR'
ownUnits[2]=makeUnit(196609,0,2,34,26)
GameInfo.UnitOperations={UNITOPERATION_REMOVE_HERESY={OperationType='UNITOPERATION_REMOVE_HERESY',Hash=77}}
OperationResultsTypes={NO_TARGETS=0};UnitOperationResults={FAILURE_REASONS=9}
checked=0
UnitManager.CanStartOperation=function(unit,op,unused,visible,results)
 checked=checked+1
 assert(unit==ownUnits[2] and op==77 and unused==nil and visible==false and results==0)
 return false,{[9]={'LOC_TEST_BLOCKED'}}
end
''')
    result = query(conn)
    assert 'actor=196609 native_can_remove_heresy=false' in result
    assert 'remove_heresy: actor=196609 failure_reason=LOC_TEST_BLOCKED' in result
    assert 'remove_heresy: actor=262145' not in result
    assert conn.lua.eval('checked') == 1 and conn.lua.eval('mutations') == 0


@pytest.mark.parametrize('allowed,reason', [
    ('nil', 'REMOVE_HERESY_PERMISSION_UNKNOWN'), ('false', 'CANNOT_REMOVE_HERESY'),
])
def test_unreadable_purge_eligibility_is_distinct_from_native_denial(allowed, reason):
    conn = PurgeConn()
    conn.lua.execute('u.allowed=' + allowed)
    result = asyncio.run(GameState(conn).remove_heresy(196608))
    assert reason in result and result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0


def test_final_purge_waits_for_removal_event_and_disappearance_before_confirming():
    conn = PurgeConn()
    state = GameState(conn)
    conn.lua.execute('u.spreads=1;finishRemoval=removeUnit;removeUnit=function() end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    conn.lua.execute('finishRemoval()')
    assert 'charges_remaining:0' in asyncio.run(state.remove_heresy(196608))
    assert state.pending_action_summary is None and conn.lua.eval('#submissions') == 1


def test_removed_inquisitor_cannot_confirm_as_a_survivor_with_charges():
    conn = PurgeConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    conn.lua.execute('applyPurge();Events.UnitRemovedFromMap.Fire(0,196608)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    assert state.pending_action_summary is not None and conn.lua.eval('#submissions') == 1


def test_inquisition_gates_faith_purchase_and_new_unit_identity():
    from test_purchase_quotes import QuoteConn

    conn = QuoteConn()
    conn.lua.execute('''
local item=GameInfo.Units.UNIT_APOSTLE
item.UnitType='UNIT_INQUISITOR';item.RequiresInquisition=true
GameInfo.Units.UNIT_INQUISITOR=item
GameInfo.Unit_BuildingPrereqs[1].Unit=item.UnitType
Players[0].GetReligion=function() return {GetFaithBalance=function() return faith end,
 HasLaunchedInquisition=function() return launched end} end
launched=false;allowed=false;purchaseOnly=true
''')
    state = GameState(conn)
    args = (65537, 'UNIT', 'UNIT_INQUISITOR', 'YIELD_FAITH')
    item, = asyncio.run(state.list_city_production(*args[:3]))
    quote = next(q for q in item.purchases if q.currency == 'YIELD_FAITH')
    assert quote.can_purchase is False and 'INQUISITION_NOT_LAUNCHED' in quote.reasons
    assert asyncio.run(state.purchase_item(*args)).outcome['status'] == 'not_submitted'
    conn.lua.execute('launched=true;allowed=true;hasTemple=false')
    assert asyncio.run(state.purchase_item(*args)).outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0
    conn.lua.execute('hasTemple=true')
    before = conn.lua.eval('faith')
    result = asyncio.run(state.purchase_item(*args))
    assert result.startswith('PURCHASED|UNIT_INQUISITOR|') and 'unit:262144' in result
    assert conn.lua.eval('faith') < before and conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', ['turn=42', 'u.religion=9', 'u.id=262144'])
def test_interrupted_purge_cannot_confirm_after_turn_or_actor_change(change):
    conn = PurgeConn()
    state = GameState(conn)
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    conn.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    conn.lua.execute('turn=41;u.religion=12;u.id=196608')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    assert conn.lua.eval('#submissions') == 1


def test_inquisitor_can_initiate_native_theological_combat():
    from test_religious_attack import ReligiousCombatConn

    conn = ReligiousCombatConn()
    conn.lua.execute("GameInfo.Units[4]={UnitType='UNIT_INQUISITOR',TrackReligion=true,ReligiousStrength=75}")
    result = asyncio.run(GameState(conn).religious_attack(196608, 20, 17))
    assert result.startswith('RELIGIOUS_COMBAT_CONFIRMED|unit:196608|target:1:5767169|')
    assert 'defender_hp:100->65' in result and conn.lua.eval('#submissions') == 1
