"""Infantry military formations through GameState and native Lua 5.1 fakes."""
import asyncio

import pytest

from civ_api import GameState, patch_runtime
from test_unit_formations import FormationConn


@pytest.fixture
def infantry(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .02)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)
    conn = FormationConn()
    conn.lua.execute('''
GameInfo.Units={[1]={UnitType="UNIT_INFANTRY"}}
MilitaryFormationTypes.STANDARD_FORMATION=0
local check=UnitManager.CanStartCommand
UnitManager.CanStartCommand=function(u,cmd,params,results)
 if cmd==12 or cmd==13 then
  if params then
   assert(params.owner==0)
   if params.target==196609 and deny then return false end
   if params.target==196609 and unreadable then return nil end
  end
 end
 return check(u,cmd,params,results)
end
''')
    return conn, GameState(conn)


@pytest.mark.parametrize('action', ['corps', 'army'])
@pytest.mark.parametrize('fault', ['deny', 'unreadable'])
def test_infantry_options_require_permission_for_exact_partner(infantry, action, fault):
    conn, state = infantry
    if action == 'army':
        conn.lua.execute('units[196608].military=1')
    conn.lua.execute(f'{fault}=true')
    report = asyncio.run(state.get_unit_formations(196608))
    option = report['data']['actions'][action]
    if fault == 'deny':
        assert option == {'allowed': False, 'targets': []}
    else:
        assert action in report['unknown_fields']
        assert option == {'allowed': None, 'targets': None}
    result = asyncio.run(state.change_unit_formation(196608, action, 196609))
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0


def test_infantry_formation_names_and_exact_target_subset_use_native_values(infantry):
    conn, state = infantry
    conn.lua.execute('''
MilitaryFormationTypes.CORPS_FORMATION=17
MilitaryFormationTypes.ARMY_FORMATION=23
units[196608].military=17
units[196608].count=2
local third={}
for k,v in pairs(units[196609])do third[k]=v end
third.id=196610;units[196610]=third
UnitManager.GetCommandTargets=function()return{units={{id=196609},{id=196610}}}end
deny=true
''')
    data = asyncio.run(state.get_unit_formations(196608))['data']
    assert data['military_formation_kind'] == 'corps'
    assert data['military_formation'] == 17 and data['escort_unit_count'] == 2
    target, = data['actions']['army']['targets']
    assert target['id'] == 196610 and target['military_formation_kind'] == 'standard'
    conn.lua.execute('units[196608].military=23')
    after = asyncio.run(state.get_unit_formations(196608))['data']
    assert after['military_formation_kind'] == 'army'
    assert after['actions']['army'] == {'allowed': False, 'targets': []}
    assert conn.lua.eval('#submissions') == 0


def test_missing_corps_enum_does_not_authorize_using_army_enum(infantry):
    conn, state = infantry
    conn.lua.execute('MilitaryFormationTypes.CORPS_FORMATION=nil')
    result = asyncio.run(state.change_unit_formation(196608, 'corps', 196609))
    assert conn.lua.eval('#submissions') == 0, result
    assert result.outcome['status'] == 'not_submitted'
    report = asyncio.run(state.get_unit_formations(196608))
    assert report['data']['actions']['corps'] == {'allowed': None, 'targets': None}


def test_infantry_survivor_identity_across_corps_then_army(infantry):
    conn, state = infantry
    conn.lua.execute('keepTarget=true')
    first = asyncio.run(state.get_unit_formations(196608))['data']
    partner, = first['actions']['corps']['targets']
    assert first['unit_type'] == partner['unit_type'] == 'UNIT_INFANTRY'
    assert partner['id'] == 196609
    conn.lose_reply = True
    lost = asyncio.run(state.change_unit_formation(196608, 'corps', 196609))
    assert lost.outcome['status'] == 'unknown'
    assert asyncio.run(state.change_unit_formation(196608, 'corps', 196609)) == 'FORMATION_CONFIRMED|corps|unit:196609'
    assert conn.lua.eval('#submissions') == 1
    assert asyncio.run(state.get_unit_formations(196608))['status'] == 'unknown'
    conn.lua.execute('''
turn=turn+1
local recruit={}
for k,v in pairs(units[196609])do recruit[k]=v end
recruit.id=262144;recruit.military=0;units[recruit.id]=recruit
candidateList=function()return{{player=0,id=262144}}end
keepTarget=false
''')
    current = asyncio.run(state.get_unit_formations(196609))
    assert current['identity']['turn'] == 42
    assert current['data']['military_formation_kind'] == 'corps'
    assert current['data']['actions']['army']['targets'][0]['id'] == 262144
    refused = asyncio.run(state.change_unit_formation(196609, 'army', 196608))
    assert refused.outcome['status'] == 'not_submitted'
    assert asyncio.run(state.change_unit_formation(196609, 'army', 262144)) == 'FORMATION_CONFIRMED|army|unit:196609'
    final = asyncio.run(state.get_unit_formations(196609))['data']
    assert final['military_formation_kind'] == 'army' and final['escort_unit_count'] == 1
    assert conn.lua.eval('#submissions') == 2


@pytest.mark.parametrize('fault', ['turn=turn+1', 'emitEvents=false'])
def test_disappearance_cannot_replace_same_turn_merge_evidence(infantry, fault):
    conn, state = infantry
    conn.lua.execute('deferred=true')
    pending = asyncio.run(state.change_unit_formation(196608, 'corps', 196609))
    assert pending.outcome['status'] == 'unknown' and pending.outcome['data']['submitted'] is True
    conn.lua.execute(fault + ';applyFormation(units[196608],12,{target=196609})')
    assert conn.lua.eval('units[196609]==nil and units[196608].military==1')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.change_unit_formation(196608, 'corps', 196609))
    assert conn.lua.eval('#submissions') == 1


def test_old_native_candidate_id_cannot_advertise_new_infantry_in_same_slot(infantry):
    conn, state = infantry
    conn.lua.execute('UnitManager.GetCommandTargets=function()return{units={{player=0,id=1}}}end')
    report = asyncio.run(state.get_unit_formations(196608))
    assert report['data']['actions']['corps'] == {'allowed': None, 'targets': None}
    assert 'corps' in report['unknown_fields']
    result = asyncio.run(state.change_unit_formation(196608, 'corps', 196609))
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0
