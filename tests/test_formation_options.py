"""Exercise public formation queries and submissions against the same Lua 5.1 units."""
import asyncio

import pytest

from civ_api import GameState
from test_unit_formations import FormationConn


@pytest.fixture
def pair():
    conn = FormationConn()
    conn.lua.execute("""
GameInfo.Units={
 [1]={UnitType='UNIT_INFANTRY',Domain='DOMAIN_LAND'},
 [2]={UnitType='UNIT_LINE_INFANTRY',Domain='DOMAIN_LAND'},
 [3]={UnitType='UNIT_AT_CREW',Domain='DOMAIN_LAND'},
 [4]={UnitType='UNIT_SIEGE_TOWER',Domain='DOMAIN_LAND'},
 [5]={UnitType='UNIT_CARAVEL',Domain='DOMAIN_SEA'}}
MilitaryFormationTypes.STANDARD_FORMATION=0
actor,other=units[196608],units[196609]
""")
    return conn, GameState(conn)


@pytest.mark.parametrize('action', ['link', 'corps', 'army'])
@pytest.mark.parametrize('permission', [False, None])
def test_pair_permission_distinguishes_denial_from_unreadable_and_refreshes(pair, action, permission):
    conn, game = pair
    conn.lua.globals().permission = permission
    conn.lua.execute("""
actor.kind=3;other.kind=3
local check=UnitManager.CanStartCommand
UnitManager.CanStartCommand=function(u,cmd,params,results)
 if params and params.owner==0 and params.target==196609 then return permission end
 return check(u,cmd,params,results)
end
""")
    if action == 'link':
        conn.lua.execute('other.kind=4')
    if action == 'army':
        conn.lua.execute('actor.military=1')
    report = asyncio.run(game.get_unit_formations(196608))
    assert report['data']['actions'][action] == {'allowed': permission, 'targets': [] if permission is False else None}
    assert (action in report['unknown_fields']) == (permission is None)
    assert asyncio.run(game.change_unit_formation(196608, action, 196609)).outcome['status'] == 'not_submitted'
    conn.lua.execute('turn=turn+1;permission=true')
    option = asyncio.run(game.get_unit_formations(196608))['data']['actions'][action]
    assert option['allowed'] and [t['id'] for t in option['targets']] == [196609]
    assert conn.lua.eval('#submissions') == 0
    assert asyncio.run(game.change_unit_formation(196608, action, 196609)) == f'FORMATION_CONFIRMED|{action}|unit:196608'
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'MilitaryFormationTypes.CORPS_FORMATION=nil',
    'UnitManager.GetCommandTargets=function()return {units={{id=1}}} end',
    'actor.kind=2',
])
def test_missing_rank_reused_slot_or_stale_cross_era_pair_never_consumes_partner(pair, change):
    conn, game = pair
    conn.lua.execute(change)
    report = asyncio.run(game.get_unit_formations(196608))
    assert report['data']['actions']['corps'] == {'allowed': None, 'targets': None}
    assert 'corps' in report['unknown_fields']
    assert asyncio.run(game.change_unit_formation(196608, 'corps', 196609)).outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions==0 and units[196609]~=nil')


def test_usable_partner_survives_mixed_candidate_list_and_cross_type_escort_is_independent(pair):
    conn, game = pair
    conn.lua.execute("""
actor.kind=2
for id=196610,196611 do
 local recruit={};for k,v in pairs(actor)do recruit[k]=v end
 recruit.id=id;units[id]=recruit
end
UnitManager.GetCommandTargets=function()return {units={{id=196609},{id=196610},{id=196611}}} end
local check=UnitManager.CanStartCommand
UnitManager.CanStartCommand=function(u,cmd,params,results)
 if params and params.target==196610 then return false end
 return check(u,cmd,params,results)
end
""")
    data = asyncio.run(game.get_unit_formations(196608))['data']
    partner, = data['actions']['corps']['targets']
    assert partner['id'] == 196611 and partner['unit_type'] == data['unit_type'] == 'UNIT_LINE_INFANTRY'
    escort, = data['actions']['link']['targets']
    assert escort['unit_type'] == 'UNIT_INFANTRY'
    assert conn.lua.eval('#submissions') == 0
    assert asyncio.run(game.change_unit_formation(196608, 'corps', 196611)) == 'FORMATION_CONFIRMED|corps|unit:196608'
    assert conn.lua.eval('units[196609] and units[196610] and not units[196611]')


@pytest.mark.parametrize(('kind', 'levels'), [(1, ('standard', 'corps', 'army')), (5, ('standard', 'fleet', 'armada'))])
def test_land_and_sea_ranks_follow_survivor_across_turn_and_slot_reuse(pair, kind, levels):
    conn, game = pair
    conn.lua.execute(f'actor.kind={kind};other.kind={kind};keepTarget=true')
    key = 'naval_formation' if kind == 5 else 'military_formation_kind'
    data = asyncio.run(game.get_unit_formations(196608))['data']
    assert data[key] == data['actions']['corps']['targets'][0][key] == levels[0]
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.change_unit_formation(196608, 'corps', 196609))
    assert asyncio.run(game.change_unit_formation(196608, 'corps', 196609)) == 'FORMATION_CONFIRMED|corps|unit:196609'
    assert asyncio.run(game.get_unit_formations(196608))['status'] == 'unknown'
    conn.lua.execute("""
turn=turn+1;keepTarget=false
local recruit={};for k,v in pairs(other)do recruit[k]=v end
recruit.id=262144;recruit.military=0;units[262144]=recruit
candidateList=function()return {{player=0,id=262144}} end
""")
    current = asyncio.run(game.get_unit_formations(196609))['data']
    assert current[key] == levels[1] and current['actions']['army']['targets'][0]['id'] == 262144
    assert asyncio.run(game.change_unit_formation(196609, 'army', 196608)).outcome['status'] == 'not_submitted'
    assert asyncio.run(game.change_unit_formation(196609, 'army', 262144)) == 'FORMATION_CONFIRMED|army|unit:196609'
    final = asyncio.run(game.get_unit_formations(196609))['data']
    assert final[key] == levels[2] and final['escort_unit_count'] == 1
    assert conn.lua.eval('#submissions') == 2


def test_naval_rank_follows_native_enums_and_each_units_domain(pair):
    conn, game = pair
    conn.lua.execute('actor.kind=5;other.kind=5;actor.count=2;MilitaryFormationTypes.CORPS_FORMATION=8;other.military=8')
    data = asyncio.run(game.get_unit_formations(196608))['data']
    assert data['naval_formation'] == 'standard' and data['escort_unit_count'] == 2
    partner, = data['actions']['army']['targets']
    assert partner['military_formation'] == 8 and partner['naval_formation'] == 'fleet'
    conn.lua.execute('actor.military=1;other.kind=1')
    data = asyncio.run(game.get_unit_formations(196608))['data']
    assert data['naval_formation'] == 'unknown'
    escort, = data['actions']['link']['targets']
    assert 'naval_formation' not in escort and escort['military_formation_kind'] == 'corps'
    assert conn.lua.eval('#submissions') == 0


def test_tower_escort_movement_refreshes_independently_of_personal_moves(pair):
    conn, game = pair
    conn.lua.execute("""
actor.kind=4;actor.moves=2;groupMoves=0
UnitManager.GetCommandTargets=function() return {units={}} end
actor.GetFormationMovesRemaining=function()return groupMoves end
actor.GetFormationMaxMoves=function()return 2 end
""")
    assert 'FORMATION_CONFIRMED' in asyncio.run(game.change_unit_formation(196608, 'link', 196609))
    data = asyncio.run(game.get_unit_formations(196608))['data']
    assert data['escort_moves_remaining'] == 0 and data['escort_max_moves'] == 2
    conn.lua.execute('turn=turn+1;groupMoves=1.5')
    assert asyncio.run(game.get_unit_formations(196608))['data']['escort_moves_remaining'] == 1.5
    conn.lua.execute('actor.GetFormationMovesRemaining=nil')
    report = asyncio.run(game.get_unit_formations(196608))
    assert report['status'] == 'partial' and report['unknown_fields'] == ['escort_moves_remaining']
    assert report['data']['escort_moves_remaining'] is None and report['data']['escort_max_moves'] == 2
    assert report['data']['actions']['unlink']['allowed']
    assert 'FORMATION_CONFIRMED' in asyncio.run(game.change_unit_formation(196608, 'unlink'))
    solo = asyncio.run(game.get_unit_formations(196608))
    assert solo['status'] == 'ready' and solo['data']['escort_unit_count'] == 1
    assert 'escort_max_moves' not in solo['data']
    assert conn.lua.eval('#submissions') == 2


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize('change', ['emitEvents=false', 'turn=turn+1'])
def test_observed_fleet_cannot_replace_the_original_merge_evidence(pair, change):
    conn, game = pair
    conn.lua.execute('actor.kind=5;other.kind=5;deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.change_unit_formation(196608, 'corps', 196609))
    conn.lua.execute(change + ';applyFormation(actor,12,{target=196609})')
    assert asyncio.run(game.get_unit_formations(196608))['data']['naval_formation'] == 'fleet'
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.change_unit_formation(196608, 'corps', 196609))
    assert game.pending_action_summary and conn.lua.eval('#submissions') == 1
