"""One local Lua 5.1 roster for healing, logistics, observation and targeting."""
import asyncio
from dataclasses import asdict
import json

import pytest

from civ_api import GameState, narrate, observation_changes, observe_units_response
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_decision_context import read


def scene():
    conn = CandidateAttackConn()
    conn.lua.execute("""
turn=113;Game.GetCurrentGameTurn=function()return turn end
unitInfo.UnitType='UNIT_ARTILLERY';unitInfo.RangedCombat=0;unitInfo.Bombard=80
x=22;nativeRange=3;allowed.range=true;damage=30;maxMoves=4
unit.GetRange=function()return nativeRange end
unit.GetDamage=function()return damage end
unit.GetMaxMoves=function()return maxMoves end
GameInfo.UnitAbilities={}
for i,name in pairs({[0]='MEDIC_HEAL',[1]='GRANT_MOVEMENT_BONUS',[2]='UNOBSTRUCTED_VIEW',
 [3]='OBSERVATION_STRENGTH_BONUS',[4]='DRONE_GRANT_SIEGE_BONUS'}) do
 GameInfo.UnitAbilities[i]={Index=i,UnitAbilityType='ABILITY_'..name}
end
function member(kind,name,px,abilities)
 GameInfo.Units[kind]={UnitType='UNIT_'..name,Domain='DOMAIN_LAND',Combat=0,RangedCombat=0,Bombard=0,BaseSightRange=7}
 return setmetatable({id=196608+kind,kind=kind,px=px,abilities=abilities,
  GetID=function(self)return self.id end,GetType=function(self)return self.kind end,
  GetX=function(self)return self.px end,GetName=function()return name end,
  GetAbility=function(self)return {GetAbilities=function()return self.abilities end}end,
  GetCombat=function()return 0 end,GetRangedCombat=function()return 0 end,
  GetBombardCombat=function()return 0 end,GetRange=function()return 0 end,
  GetDamage=function(self)return self.damage or 0 end,
  GetAttacksRemaining=function()return 0 end,GetMovesRemaining=function()return 0 end}, {__index=unit})
end
medic=member(3,'MEDIC',23,{0});convoy=member(4,'SUPPLY_CONVOY',23,{1,0})
balloon=member(5,'OBSERVATION_BALLOON',23,{2,3});drone=member(6,'DRONE',23,{4,2,3})
gun=member(7,'BOMBARD',23,{});gun.GetRange=function()return 2 end
boat=member(9,'FRIGATE',0,{});GameInfo.Units[9].Domain='DOMAIN_SEA';boat.damage=7
far=member(10,'INFANTRY',25,{});far.damage=20
roster={medic,convoy,balloon,drone,unit,gun,boat,far}
Players[0].GetUnits=function()return {Members=function()return ipairs(roster)end,
 FindID=function(_,id)return UnitManager.GetUnit(0,id)end} end
UnitManager.GetUnit=function(_,id)
 for _,u in ipairs(roster)do if u:GetID()==id or u:GetID()%65536==id then return u end end
end
Map.GetPlotDistance=function(sx,sy,tx,ty)
 if sy~=ty then return 99 end
 if sx==23 and tx==0 then return 1 end
 return math.abs(sx-tx)
end
tags={{Type='UNIT_OBSERVATION_BALLOON',Tag='CLASS_OBSERVATION'},
 {Type='UNIT_DRONE',Tag='CLASS_OBSERVATION'},{Type='UNIT_DRONE',Tag='CLASS_DRONE'},
 {Type='UNIT_ARTILLERY',Tag='CLASS_FORWARD_OBSERVER'},{Type='UNIT_ARTILLERY',Tag='CLASS_TARGETTING_ASSIST'},
 {Type='UNIT_BOMBARD',Tag='CLASS_FORWARD_OBSERVER'}}
GameInfo.TypeTags=function()local i=0;return function()i=i+1;return tags[i] end end
""")
    return conn


def units(conn):
    return asyncio.run(GameState(conn).get_units())


def test_mixed_roster_keeps_distinct_passives_and_observations_in_one_extension():
    conn = scene()
    medic, convoy, balloon, drone, artillery, gun, boat, far = roster = units(conn)
    assert all(not u.targets and not u.moves_remaining for u in roster[:4])
    assert medic.support_abilities == ['ABILITY_MEDIC_HEAL']
    assert convoy.support_abilities == ['ABILITY_GRANT_MOVEMENT_BONUS', 'ABILITY_MEDIC_HEAL']
    assert medic.support_candidates['healing'] == convoy.support_candidates['healing'] == [
        dict(unit_id=boat.unit_id, distance=1), dict(unit_id=artillery.unit_id, distance=1)]
    land = {r['unit_id'] for r in convoy.support_candidates['movement']}
    assert land == {medic.unit_id, balloon.unit_id, drone.unit_id, artillery.unit_id, gun.unit_id}
    assert balloon.support_base_sight == drone.support_base_sight == 7
    assert balloon.support_candidates == {'range': [
        dict(unit_id=gun.unit_id, distance=0, current_range=2),
        dict(unit_id=artillery.unit_id, distance=1, current_range=3)]}
    assert drone.support_candidates['range'] == balloon.support_candidates['range']
    assert drone.support_candidates['bombard'] == [dict(unit_id=artillery.unit_id, distance=1, bombard_combat=80)]
    assert artillery.support_candidates is None and artillery.targets == ['UNIT_SWEDEN_CAROLEAN@19,16(6hp)']
    for compact in (True, False):
        text = narrate.narrate_units(roster, compact=compact)
        for phrase in ('nearby healing', 'land movement', 'base sight 7', 'unobstructed view',
                       'current range 3', 'bombard 80', 'effects unverified'):
            assert phrase in text
    assert not conn.operations


def test_passive_changes_and_recipient_values_are_independent_across_turns():
    conn = scene()

    def frame():
        result, _, _ = read(view='structured')
        sections = result['sections']
        turn = conn.lua.eval('turn')
        result['identity']['turn'] = sections['victory']['data']['turn'] = turn
        roster = [asdict(u) for u in units(conn)]
        sections['units']['data'] = roster
        sections['overview']['data'].update(turn=turn, num_units=len(roster))
        return result

    before = frame()
    conn.lua.execute('roster[5],roster[6]=roster[6],roster[5];convoy.abilities={0,1}')
    assert not observation_changes(before, frame())['units'].get('changed')
    conn.lua.execute('turn=114;damage=0;maxMoves=5;moves=5;convoy.abilities={0};nativeRange=2;drone.px=26')
    after = frame()
    delta = observation_changes(before, after)['units']['changed']
    assert delta['1245192'] == {'ranged_attack': [dict(range=n, base_sight_range=None) for n in (3, 2)],
                               'health': [70, 100], 'moves_remaining': [2, 5], 'max_moves': [4, 5],
                               'targets': {'added': [], 'removed': ['UNIT_SWEDEN_CAROLEAN@19,16(6hp)']}}
    assert delta['196612']['support_abilities'][1] == ['ABILITY_MEDIC_HEAL']
    assert delta['196611']['support_candidates'][1]['healing'] == [dict(unit_id=196617, distance=1)]
    assert delta['196613']['support_candidates'][1]['range'][1]['current_range'] == 2
    assert delta['196614']['support_candidates'][1] == {'range': [], 'bombard': []}
    conn.lua.execute('turn=115;gun.id=262151;table.remove(roster,4)')
    change = observation_changes(after, frame())['units']
    assert change['removed'] == {'196614': 'UNIT_DRONE', '196615': 'UNIT_BOMBARD'}
    assert change['added'] == {'262151': 'UNIT_BOMBARD'}
    assert change['changed']['196613']['support_candidates'][1]['range'][0]['unit_id'] == 262151
    assert not conn.operations


@pytest.mark.parametrize('fault', ['convoy.abilities=nil', 'convoy.abilities={[2]=0}',
                                   'convoy.abilities={0,99}', 'convoy.GetAbility=false'])
def test_incomplete_abilities_preserve_proximity_and_distinguish_empty_list(fault):
    conn = scene()
    conn.lua.execute(fault + ';medic.abilities={};GameInfo.Units[3].BaseSightRange=nil')
    medic, convoy, *_ = units(conn)
    assert convoy.support_abilities is None and medic.support_abilities == []
    assert convoy.support_candidates['healing'] == medic.support_candidates['healing']
    assert 'passive support: unknown' in narrate.narrate_units([convoy])
    text = narrate.narrate_units([medic])
    assert 'none listed' in text and 'base sight unknown' in text


def test_visibility_ability_and_receiver_channels_can_each_be_unknown_or_absent():
    conn = scene()
    conn.lua.execute('table.remove(tags,3);nativeRange=nil;balloon.abilities={3};GameInfo.Units[9].Domain=nil')
    medic, convoy, balloon, drone, *_ = units(conn)
    assert convoy.support_candidates['movement'] is None and convoy.support_candidates['healing']
    assert 'unobstructed view' not in narrate.narrate_units([balloon])
    assert drone.support_candidates['bombard'] is None
    assert balloon.support_candidates['range'] == drone.support_candidates['range']
    assert balloon.support_candidates['range'][1]['current_range'] is None
    conn.lua.execute('tags[#tags+1]={Type="UNIT_DRONE",Tag="CLASS_DRONE"};unit.GetBombardCombat=false;nativeRange=4')
    candidates = units(conn)[3].support_candidates
    assert candidates['bombard'][0]['bombard_combat'] is None
    assert candidates['range'][1]['current_range'] == 4
    conn.lua.execute('GameInfo.TypeTags=nil')
    medic, convoy, balloon, drone, *_ = units(conn)
    assert balloon.support_candidates == {'range': None}
    assert drone.support_candidates == {'range': None, 'bombard': None}
    assert 'unobstructed view' in narrate.narrate_units([drone])
    assert medic.support_candidates['healing']


@pytest.mark.parametrize('change', ['drone.id=262150', 'gun.id=262151', 'gun.kind=9', 'drone.px=26',
                                    'unit.GetOwner=function()return 1 end'])
def test_stale_local_identity_or_position_during_tag_lookup_cannot_certify_candidates(change):
    conn = scene()
    conn.lua.execute('local lookup=GameInfo.TypeTags;GameInfo.TypeTags=function() ' + change + ';return lookup() end')
    drone = units(conn)[3]
    assert drone.support_candidates['range'] is None
    assert not conn.operations


def test_unknown_distance_recovers_and_does_not_reuse_old_candidates():
    conn = scene()
    conn.lua.execute('moves=0;local old=Map.GetPlotDistance;savedDistance=old;Map.GetPlotDistance=function()return -1 end')
    for u in units(conn)[:4]:
        assert u.support_abilities and all(rows is None for rows in u.support_candidates.values())
    conn.lua.execute('Map.GetPlotDistance=savedDistance;damage=0;boat.damage=0;medic.damage=10')
    medic, convoy, *_ = units(conn)
    assert medic.support_candidates['healing'] == []
    assert convoy.support_candidates['healing'] == [dict(unit_id=medic.unit_id, distance=0)]


def test_legacy_support_row_without_named_extension_remains_readable():
    from test_units_json_wire import frame, unit_row

    row = unit_row()
    row[4] = 'UNIT_MEDIC'
    observation = observe_units_response(frame([row]))
    assert observation.complete and observation.value[0].support_candidates is None
    assert 'wounded: unknown' in narrate.narrate_units(observation.value)


@pytest.mark.parametrize('change', [{'unit_id': 1310728}, {'unit_id': 196614}, {'distance': 0}, {'current_range': False}])
def test_corrupted_receiver_cannot_be_attached_to_another_unit(change):
    conn = scene()
    units(conn)
    wire = next(line for line in conn.rows if line.startswith('UNITS_JSON|'))
    payload = json.loads(wire.split('|', 1)[1])
    candidates = payload['rows'][3][-1]['support']['candidates']['range']
    next(row for row in candidates if row['unit_id'] == 1245192).update(change)
    assert not observe_units_response(['UNITS_JSON|' + json.dumps(payload)]).complete


def test_overlapping_observers_never_extend_or_authorize_an_attack():
    conn = scene()
    state = state_for(conn)
    conn.lua.execute('nativeRange=2')
    assert not units(conn)[4].targets
    conn.lua.execute('nativeRange=3;allowed.range=false')
    roster = units(conn)
    assert roster[2].support_candidates['range'] and not roster[4].targets
    assert 'RANGED_TARGET_UNAVAILABLE' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert not conn.operations
    conn.lua.execute("""
allowed.range=true
CombatManager.SimulateAttackVersus=function(a,d,mode)
 record_preview(mode)
 return {attacker={id=a,strength=80,modifier=5,damage=0},defender={id=d,strength=55,modifier=0,damage=4}}
end
""")
    preview = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert preview['mode'] == 'BOMBARD' and preview['attacker']['strength'] == 85
    assert not conn.operations
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome['status'] == 'confirmed' and 'range:3 dist:3' in result and 'damage dealt:5' in result
    assert len(conn.operations) == 1


@pytest.mark.parametrize('source,target', [('UNIT_MEDIC','UNIT_SUPPLY_CONVOY'), ('UNIT_OBSERVATION_BALLOON','UNIT_DRONE')])
@pytest.mark.usefixtures('fast_action_confirmation')
def test_support_upgrade_requires_replacement_and_payment_without_resubmission(source, target):
    from test_upgrade_replacement import ReplacementConn
    conn = ReplacementConn()
    conn.lua.execute(f"GameInfo.Units[28].UnitType='{source}';GameInfo.Units[47].UnitType='{target}';deferred=true")
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.upgrade_unit(655363))
    conn.lua.execute('applyReplacement();balance=balance+cost')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.upgrade_unit(655363))
    conn.lua.execute('balance=balance-cost')
    result = asyncio.run(state.upgrade_unit(655363))
    assert 'UPGRADED|unit:1245193' in result and 'old_unit:655363,replacement:confirmed' in result
    assert conn.lua.eval('#submissions') == 1


def test_support_and_anti_air_use_the_same_ability_read():
    conn = scene()
    conn.lua.execute("""
GameInfo.Units[6].FormationClass="FORMATION_CLASS_SUPPORT"
GameInfo.Units[6].AntiAirCombat=10
GameInfo.UnitAbilities[9]={Index=9,UnitAbilityType="ABILITY_ANTI_AIR_COVER"}
drone.abilities={4,2,3,9}
reads=0
drone.GetAntiAirCombat=function() return 13 end
local ability=drone.GetAbility
drone.GetAbility=function(self) reads=reads+1;assert(reads==1);return ability(self) end
""")
    drone = units(conn)[3]
    assert drone.anti_air_strength == 13 and drone.base_anti_air_strength == 10
    assert drone.air_cover_listed is True and "ABILITY_ANTI_AIR_COVER" in drone.support_abilities
    assert drone.support_candidates["bombard"] == [dict(unit_id=1245192, distance=1, bombard_combat=80)]
    assert conn.lua.eval("reads") == 1
