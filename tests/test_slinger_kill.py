"""One-tile ranged attacks and their independent kill / Eureka evidence."""
import asyncio
import json
from pathlib import Path

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


@pytest.fixture
def slinger():
    conn = CandidateAttackConn()
    cards = json.loads((Path(__file__).parents[1] / 'civ6_knowledge/rules/combat.json').read_text())['cards']
    facts = next(c['rule']['facts'] for c in cards if c['id'] == 'UNIT_SLINGER')
    for field in ('UnitType', 'Combat', 'RangedCombat', 'Bombard', 'Range', 'Domain'):
        conn.lua.globals().unitInfo[field] = facts[field]
    conn.lua.execute("""
unit.GetName=function() return 'Slinger' end
allowed.range=true
boosted=false
GameInfo.Technologies={TECH_ARCHERY={Index=91}}
Players[0].GetTechs=function() return {HasBoostBeenTriggered=function(_,idx)
 assert(idx==91);return boosted
end} end
Events.UnitKilledInCombat={
 Add=function(f) death=f end,
 Remove=function(f) if death==f then death=nil end end}
function resolveShot()
 attacks=0;moves=1;boosted=true
 if not surviving then
  Players[2].GetUnits=function() return {FindID=function() end, Members=function() return ipairs({}) end} end
  Map.GetUnitsAt=function() return nil end
 end
 if death then death(2,5111813,0,1245192) end
 if onCombat then
  onCombat({[0]={componentType=0,playerID=0,componentID=1245192},
            [1]={componentType=0,playerID=2,componentID=5111813}})
 end
end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 if not deferred then resolveShot() end
end
""")
    return conn


def test_adjacent_shot_confirms_exact_kill_and_new_archery_boost(slinger):
    state = state_for(slinger)
    unit, = asyncio.run(state.get_units())
    assert (unit.unit_type, unit.unit_id) == ('UNIT_SLINGER', 1245192)
    assert unit.targets == ['UNIT_SWEDEN_CAROLEAN@19,16(6hp)']
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert result.outcome['status'] == 'confirmed'
    assert 'target_killed:2:5111813' in result, result
    assert 'TECH_ARCHERY_boost:false->true' in result
    assert 'elimination unconfirmed' not in result and 'damage dealt:' not in result
    assert slinger.operations == [('range', {'x': 19, 'y': 16})]
    assert slinger.previews == ['Ranged']
    assert slinger.lua.eval('x==20 and y==16 and attacks==0')
    assert asyncio.run(state.get_units())[0].targets == []


@pytest.mark.parametrize('change', [
    'Events.UnitKilledInCombat=nil',
    'Events.UnitKilledInCombat.Add=function() return false end',
    'Events.UnitKilledInCombat.Add=function(f) death=function() f(2,5111813) end end',
    'Events.UnitKilledInCombat.Add=function(f) death=function() f(2,5111813,0,1310728) end end',
    'Events.UnitKilledInCombat.Add=function(f) death=function() f(2,5177349,0,1245192) end end',
    'Events.UnitKilledInCombat.Add=function(f) death=function() f(3,5111813,0,1245192) end end',
    'Events.UnitKilledInCombat.Add=function(f) death=function() f(2,5111813,0,1245192);f(2,5111813,1,1245192) end end',
    'Events.CombatVisEnd.Add=function() end',
    'unitInfo.UnitType="UNIT_ARCHER"',
    'surviving=true',
])
def test_empty_tile_or_boost_without_consistent_death_and_combat_cannot_prove_kill(slinger, change):
    slinger.lua.execute(change)
    result = asyncio.run(state_for(slinger).attack_unit(1245192, 19, 16))
    assert result.outcome['status'] == 'confirmed'
    assert 'target_killed:' not in result and 'TECH_ARCHERY_boost:' not in result
    assert len(slinger.operations) == 1


@pytest.mark.parametrize('change,expected', [
    ('boosted=true', 'true->true'),
    ('boosted=nil', 'unknown->true'),
    ('GameInfo.Technologies=nil', 'unknown->unknown'),
    ('Players[0].GetTechs=function() error("unavailable") end', 'unknown->unknown'),
    ('local resolve=resolveShot;resolveShot=function() resolve();boosted=false end', 'false->false'),
    ('local resolve=resolveShot;resolveShot=function() resolve();boosted="true" end', 'false->unknown'),
])
def test_boost_and_kill_are_independent_observations(slinger, change, expected):
    slinger.lua.execute(change)
    result = asyncio.run(state_for(slinger).attack_unit(1245192, 19, 16))
    assert 'target_killed:2:5111813' in result
    assert 'TECH_ARCHERY_boost:' + expected in result


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize('advance', [False, True])
def test_retry_waits_for_observed_effect_in_original_turn_without_replaying(slinger, advance):
    slinger.lua.execute('deferred=true')
    state = state_for(slinger)
    first = asyncio.run(state.attack_unit(8, 19, 16))
    assert first.outcome['status'] == 'unknown' and first.outcome['data']['acknowledged']
    if advance:
        slinger.lua.execute('Game.GetCurrentGameTurn=function() return 114 end')
    slinger.lua.execute('resolveShot()')
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert ('target_killed:2:5111813' in result) is not advance
    assert (state.pending_action_summary is not None) == advance
    assert len(slinger.operations) == 1


@pytest.mark.parametrize('change', [None, 'Events.UnitKilledInCombat=nil'])
def test_restart_after_lost_reply_only_recovers_a_bound_kill(slinger, tmp_path, change):
    from civ_api import server
    from test_crash_gameplay_effects import run_restarted
    if change:
        slinger.lua.execute(change)
    result = run_restarted(tmp_path, slinger, lambda ctx: server.unit_action(ctx, 1245192, 'attack', 19, 16),
                           lambda: len(slinger.operations), expected='unknown' if change else 'confirmed')
    if not change:
        assert 'target_killed:2:5111813' in result and 'TECH_ARCHERY_boost:false->true' in result
        assert 'damage' not in result.outcome['data']


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize("change", [
    "Game.GetCurrentGameTurn=function() return 114 end",
    "allowed.range=false", "enemy.GetID=function() return 5177349 end", "x=21", "enemyHP=5",
    "PlayersVisibility[0].IsVisible=function() return false end", "atPeace=true",
])
def test_changed_context_during_eureka_baseline_prevents_an_old_shot(slinger, change):
    slinger.lua.execute("""
Players[0].GetTechs=function()
 """ + change + """
 return {HasBoostBeenTriggered=function() return false end}
end
""")
    state = state_for(slinger)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert not slinger.operations and state.pending_action_summary is None
    assert result.outcome['status'] == 'not_submitted'


def test_interrupted_readback_recovers_kill_only_once(slinger):
    state = state_for(slinger)
    slinger.stop_ambiguous_read = True
    first = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert first.outcome['status'] == 'unknown'
    slinger.stop_ambiguous_read = False
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'target_killed:2:5111813' in result and 'TECH_ARCHERY_boost:false->true' in result
    assert state.pending_action_summary is None and len(slinger.operations) == 1


@pytest.mark.parametrize('fault', ['token', 'victim', 'duplicate'])
def test_unbound_kill_row_cannot_override_a_shot_receipt(slinger, fault):
    execute = slinger.execute_write

    async def change_observation(code):
        rows = await execute(code)
        for i, line in enumerate(rows):
            if not line.startswith('SLINGER_KILL|'):
                continue
            fields = line.split('|')
            if fault == 'duplicate':
                return rows + [line]
            fields[1 if fault == 'token' else 7] = '123'
            rows[i] = '|'.join(fields)
        return rows

    slinger.execute_write = change_observation
    result = asyncio.run(state_for(slinger).attack_unit(1245192, 19, 16))
    assert 'elimination unconfirmed' in result and 'target_killed:' not in result
    assert len(slinger.operations) == 1
