"""Siege tower pathing and visible city checks through GameState and Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState
from test_move_target_lua import TargetMovementConn


pytestmark = pytest.mark.usefixtures('fast_action_confirmation')


def test_tower_cannot_enter_enemy_city_and_is_not_directed_to_attack():
    conn = TargetMovementConn()
    conn.lua.execute("""
war=true;can_target=true
GameInfo.Units[1]={UnitType='UNIT_SIEGE_TOWER',Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_SUPPORT'}
CityManager={GetCityAt=function() return {GetOwner=function() return 2 end} end}
""")
    state = GameState(conn)
    result = asyncio.run(state.move_unit(6, 20, 17))
    assert 'ENEMY_CITY_MOVE' in result and 'use unit attack' not in result
    assert 'adjacent' in result
    assert conn.lua.eval('submissions') == 0 and state.pending_action_summary is None

    async def preview(source):
        conn.rows.clear()
        conn.lua.execute(source)
        return [line for line in conn.rows if line != '---END---']

    conn.execute_write = preview
    with pytest.raises(ValueError, match='ENEMY_CITY_MOVE'):
        asyncio.run(state.get_pathing_estimate(6, 20, 17))
    conn.lua.execute('CityManager.GetCityAt=function() error("unavailable") end')
    with pytest.raises(ValueError, match='MOVE_TARGET_UNKNOWN'):
        asyncio.run(state.get_pathing_estimate(6, 20, 17))
    assert conn.lua.eval('submissions') == 0


@pytest.mark.parametrize('visible', [True, False])
def test_guard_keeps_friendly_city_entry_and_does_not_inspect_hidden_cities(visible):
    conn = TargetMovementConn()
    conn.lua.globals().visible = visible
    conn.lua.execute("""
can_target=true;cityReads=0
GameInfo.Units[1]={UnitType='UNIT_SIEGE_TOWER',Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_SUPPORT'}
PlayersVisibility[0].IsVisible=function() return visible end
CityManager={GetCityAt=function()
 cityReads=cityReads+1
 return {GetOwner=function() return 0 end}
end}
""")
    assert 'now_at:20,17' in asyncio.run(GameState(conn).move_unit(6, 20, 17))
    assert conn.lua.eval('cityReads') == int(visible)
    assert conn.lua.eval('submissions') == 1


@pytest.fixture
def tower_pair():
    from test_unit_formations import FormationConn

    conn = FormationConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_MAN_AT_ARMS'},[2]={UnitType='UNIT_SIEGE_TOWER'}}
guard,tower=units[196608],units[196609]
tower.kind=2
UnitManager.GetCommandTargets=function() return {units={}} end
""")
    return conn, GameState(conn)


def test_escort_event_identifies_both_units_after_joint_move_and_turn_change(tower_pair):
    conn, game = tower_pair
    assert 'FORMATION_CONFIRMED' in asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    conn.lua.execute("""
turn=turn+1
tower.GetX=function()return 13 end;guard.GetX=tower.GetX
""")
    for uid, partner, name in [(196609, 196608, 'UNIT_MAN_AT_ARMS'), (196608, 196609, 'UNIT_SIEGE_TOWER')]:
        report = asyncio.run(game.get_unit_formations(uid))
        other = report['data']['escort_partner']
        assert (other['id'], other['unit_type'], other['x']) == (partner, name, 13)
        assert other['link_turn'] == report['identity']['turn'] - 1
        assert other['evidence'] == 'enter_event_and_readback'
    assert 'FORMATION_CONFIRMED' in asyncio.run(game.change_unit_formation(196608, 'unlink'))
    assert asyncio.run(game.get_unit_formations(196609))['data']['escort_partner'] is None
    assert conn.lua.eval('#submissions') == 2


def test_copresence_and_counts_do_not_substitute_for_a_pair_event(tower_pair):
    conn, game = tower_pair
    conn.lua.execute('tower.count=2;guard.count=2')
    report = asyncio.run(game.get_unit_formations(196609))
    assert report['data']['escort_partner'] is None and 'escort_partner' in report['unknown_fields']
    conn.lua.execute('Events.UnitEnterFormation.Fire(0,tower.id,0,guard.id)')
    assert asyncio.run(game.get_unit_formations(196609))['data']['escort_partner']['id'] == 196608
    conn.lua.execute('Events.UnitExitFormation.Fire(0,guard.id,0,tower.id)')
    assert asyncio.run(game.get_unit_formations(196609))['data']['escort_partner'] is None
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize('change', [
    'seed=seed+1',
    'turn=turn-1',
    'guard.kind=3',
    'guard.id=262144',
    'guard.count=1',
    'guard.GetOwner=function() return 1 end',
    'guard.GetX=function() return 16 end',
    'Events.UnitRemovedFromMap.Fire(0,guard.id)',
    'tower.count=3;guard.count=3',
])
def test_escort_partner_is_withheld_on_conflict_and_stale_evidence_cannot_revive(tower_pair, change):
    conn, game = tower_pair
    assert 'FORMATION_CONFIRMED' in asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    conn.lua.execute('local g=guard;owner=g.GetOwner;x=g.GetX;' + change)
    assert asyncio.run(game.get_unit_formations(196609))['data']['escort_partner'] is None
    conn.lua.execute("""
seed=719665280;turn=42;guard.kind=1;guard.id=196608;guard.count=2;tower.count=2
guard.GetOwner=owner;guard.GetX=x
""")
    report = asyncio.run(game.get_unit_formations(196609))
    assert report['data']['escort_partner'] is None
    assert 'escort_partner' in report['unknown_fields']
    assert conn.lua.eval('#submissions') == 1


def replace_guard(conn):
    conn.lua.execute("""
local newGuard={};for k,v in pairs(guard) do newGuard[k]=v end
newGuard.id=196610;units[newGuard.id]=newGuard
Events.UnitEnterFormation.Fire(0,tower.id,0,newGuard.id)
""")


@pytest.mark.parametrize('exit_observed', [True, False])
def test_pending_link_cannot_be_confirmed_after_an_unrelated_relink(tower_pair, exit_observed):
    conn, game = tower_pair
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    if exit_observed:
        conn.lua.execute('Events.UnitExitFormation.Fire(0,tower.id,0,guard.id)')
    replace_guard(conn)
    assert asyncio.run(game.get_unit_formations(196609))['data']['escort_partner']['id'] == 196610
    assert asyncio.run(game.get_unit_formations(196608))['data']['escort_partner'] is None
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', ['none', 'exit', 'switch', 'switch_only', 'rejoin', 'remove', 'unrelated'])
def test_lost_confirmation_requires_the_same_uninterrupted_escort(tower_pair, change):
    conn, game = tower_pair
    execute = conn.execute_write
    dropped = []

    async def lose_first_confirmation(code):
        rows = await execute(code)
        if not dropped and any(row.startswith('UNIT_FORMATION_CONFIRMED|') for row in rows):
            dropped.append(True)
            raise OSError('lost formation confirmation')
        return rows

    conn.execute_write = lose_first_confirmation
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    assert dropped and game.pending_action_summary is not None
    if change in ('exit', 'switch', 'rejoin'):
        conn.lua.execute('Events.UnitExitFormation.Fire(0,tower.id,0,guard.id)')
    if change in ('switch', 'switch_only'):
        replace_guard(conn)
    elif change == 'rejoin':
        conn.lua.execute('Events.UnitEnterFormation.Fire(0,tower.id,0,guard.id)')
    elif change == 'remove':
        conn.lua.execute('Events.UnitRemovedFromMap.Fire(0,guard.id)')
    elif change == 'unrelated':
        conn.lua.execute('Events.UnitExitFormation.Fire(1,tower.id,1,guard.id)')
    partner = asyncio.run(game.get_unit_formations(196609))['data']['escort_partner']
    expected_partner = {'exit': None, 'switch': 196610, 'switch_only': 196610, 'remove': None}.get(change, 196608)
    assert (partner and partner['id']) == expected_partner
    result = asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    if change in ('none', 'unrelated'):
        assert result == 'FORMATION_CONFIRMED|link|unit:196608'
        assert game.pending_action_summary is None
    else:
        assert 'OUTCOME_UNKNOWN' in result
        assert game.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('interrupted', [True, False])
def test_escort_listeners_return_to_the_read_only_baseline(tower_pair, interrupted):
    conn, game = tower_pair
    conn.lua.execute("""
listeners={}
for name,ev in pairs(Events) do
 local add,remove=ev.Add,ev.Remove
 ev.Add=function(h) listeners[h]=name;return add(h) end
 ev.Remove=function(h) listeners[h]=nil;return remove(h) end
end
function countListeners()
 local n=0;for _ in pairs(listeners) do n=n+1 end;return n
end
""")
    asyncio.run(game.get_unit_formations(196609))
    baseline = conn.lua.eval('countListeners()')
    assert baseline > 0
    conn.lose_reply = interrupted
    result = asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    if interrupted:
        assert 'OUTCOME_UNKNOWN' in result
        conn.lua.execute('Events.UnitExitFormation.Fire(0,tower.id,0,guard.id)')
        assert 'OUTCOME_UNKNOWN' in asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    else:
        assert 'FORMATION_CONFIRMED' in result
    asyncio.run(game.get_unit_formations(196609))
    assert conn.lua.eval('countListeners()') == baseline
