"""Musician slot advice and creation lifecycle through public offline APIs."""
import asyncio
import json
from functools import lru_cache
from pathlib import Path
import pytest
from civ_api import narrate_gp_advisor, server
from test_gp_advisor_native import cultural_connection, read
from test_great_work_creation import CulturalConn, public_state


@lru_cache
def music_rules():
    tables = json.loads((Path(__file__).resolve().parents[1] /
                        'civ6_knowledge/sources/snapshot.json').read_text())['tables']
    return {
        'valid': tables['GreatWork_ValidSubTypes'],
        'slots': tables['GreatWorkSlotTypes'],
        'work': next(w for w in tables['GreatWorks']
                     if w['GreatWorkObjectType'] == 'GREATWORKOBJECT_MUSIC'),
    }


def musician_advisor(slot_types, occupied=()):
    conn = cultural_connection()
    conn.lua.globals().music_rules = conn.lua.table_from(music_rules(), recursive=True)
    conn.lua.globals().slot_types = conn.lua.table_from(slot_types)
    conn.lua.globals().occupied = conn.lua.table_from({i: True for i in occupied})
    conn.lua.execute('''
GameInfo.Units[20]={UnitType='UNIT_GREAT_MUSICIAN'}
unit.GetName=function() return 'Test musician' end
unit.GetOwner=function() return 0 end
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_MUSICIAN'
unit:GetGreatPerson().GetIndividual=function() return 42 end
music_rules.work.Index=38
GameInfo.GreatWorks={[38]=music_rules.work}
GameInfo.GreatPersonIndividuals={[42]={GreatPersonClassType='GREAT_PERSON_CLASS_MUSICIAN',GreatWorkCollection={music_rules.work}}}
GameInfo.GreatWork_ValidSubTypes=rows(music_rules.valid)
GameInfo.GreatWorkSlotTypes={}
local indices={}
for i,row in ipairs(music_rules.slots) do
 GameInfo.GreatWorkSlotTypes[i-1]=row;indices[row.GreatWorkSlotType]=i-1
end
city.GetBuildings=function() return {
 HasBuilding=function() return true end,
 GetNumGreatWorkSlots=function() return #slot_types end,
 GetGreatWorkSlotType=function(_,building,slot) return indices[slot_types[slot+1]] end,
 GetGreatWorkInSlot=function(_,building,slot) return occupied[slot] and 90+slot or -1 end} end
''')
    return conn


@pytest.mark.parametrize('slots,occupied,expected', [
    (['GREATWORKSLOT_WRITING', 'GREATWORKSLOT_ART'], (), (0, 0)),
    (['GREATWORKSLOT_MUSIC', 'GREATWORKSLOT_WRITING'], (), (1, 1)),
    (['GREATWORKSLOT_MUSIC', 'GREATWORKSLOT_PALACE', 'GREATWORKSLOT_ART'], (0,), (1, 2)),
    (['GREATWORKSLOT_MUSIC', 'GREATWORKSLOT_PALACE'], (0, 1), (0, 2)),
    (['GREATWORKSLOT_MUSIC'] * 8, (), (8, 8)),
])
def test_music_slots_count_only_rule_compatible_slots(slots, occupied, expected):
    result = read(musician_advisor(slots, occupied))
    city, = result.cities
    assert (city.slots_free, city.slots_total) == expected


@pytest.mark.parametrize('damage', [
    'GameInfo.GreatWork_ValidSubTypes=nil',
    'GameInfo.GreatWorkSlotTypes=nil',
    'GameInfo.GreatPersonIndividuals[42].GreatWorkCollection=nil',
    'GameInfo.GreatWorks[38].GreatWorkObjectType=nil',
])
def test_unknown_music_slot_rules_do_not_become_known_capacity(damage):
    conn = musician_advisor(['GREATWORKSLOT_MUSIC'])
    conn.lua.execute(damage)
    result = read(conn)
    city, = result.cities
    assert (city.slots_free, city.slots_total) == (-1, -1)
    assert 'great work slots unknown' in narrate_gp_advisor(result)


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('final,state_name', [(False, 'present'), (True, 'removed')])
def test_creation_receipt_exposes_observed_musician_state(final, state_name):
    conn = CulturalConn('MUSICIAN', final)
    state, ctx = public_state(conn)
    result = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert result.startswith('GREAT_WORK_CREATED|')
    assert f'unit_state:{state_name}' in result
    assert 'charges_remaining' not in result
    assert state.pending_action_summary is None


def test_two_creations_across_turns_leave_two_works_and_remove_musician():
    conn = CulturalConn('MUSICIAN')
    conn.lua.execute('''
local second={Index=39,GreatWorkType='GREATWORK_TEST_2',GreatPersonIndividualType='INDIVIDUAL_TEST'}
GameInfo.GreatWorks[39]=second
GameInfo.GreatPersonIndividuals[42].GreatWorkCollection[2]=second
function applyCulturalEffect()
 created=created+1
 local index,typ,slot=97+created,37+created,created-1
 slots[slot]=index
 workData[index]={GreatWorkType=typ,CreatorName='LOC_CREATOR',TurnCreated=turn}
 Events.UnitGreatPersonActivated.Fire(0,196608,6,42)
 Events.GreatWorkCreated.Fire(0,196608,20,17,14,index)
 u.moves=0
 if created==2 then removeUnit() end
end
''')
    state, ctx = public_state(conn)
    first = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'work:GREATWORK_TEST_1 index:98' in first and 'unit_state:present' in first
    conn.lua.execute('turn=turn+1;u.moves=2')
    second = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'work:GREATWORK_TEST_2 index:99' in second and 'unit_state:removed' in second
    assert conn.lua.eval('slots[0]==98 and slots[1]==99 and units[196608]==nil')
    assert conn.lua.eval('#submissions') == 2
    assert state.pending_action_summary is None


def palace_without_theater():
    conn = musician_advisor(['GREATWORKSLOT_PALACE'])
    conn.lua.execute('''
campus=false
GameInfo.Buildings[1].BuildingType='BUILDING_PALACE'
GameInfo.Buildings[1].PrereqDistrict='DISTRICT_CITY_CENTER'
city.GetX=function()return 8 end
city.GetY=function()return 9 end
unit:GetGreatPerson().GetActionCharges=function()return 0 end
PlayersVisibility={[0]={IsRevealed=function()return true end}}
Map.GetPlotByIndex=function()return {GetIndex=function()return 8 end,GetX=city.GetX,GetY=city.GetY}end
''')
    return conn


def test_palace_music_capacity_survives_absent_theater_and_follows_occupancy():
    conn = palace_without_theater()
    result = read(conn)
    assert result.activation_plots == [(8, 9)]
    city, = result.cities
    assert (city.city_id, city.district_x, city.district_y) == (65536, 8, 9)
    assert (city.slots_free, city.slots_total, city.can_activate) == (1, 1, True)
    assert 'city center' in narrate_gp_advisor(result)
    conn.lua.execute('occupied[0]=true;unit:GetGreatPerson().GetActivationHighlightPlots=function()return {} end')
    city, = read(conn).cities
    assert (city.slots_free, city.slots_total, city.can_activate) == (0, 1, False)
    conn.lua.execute('cityOwner=1')
    result = read(conn)
    assert not result.cities and not result.cities_known


@pytest.mark.parametrize('eligibility,expected', [('true', 'yes'), ('false', 'no'), ('nil', 'unknown')])
def test_current_music_creation_uses_native_command_not_charges_or_highlights(eligibility, expected):
    conn = musician_advisor(['GREATWORKSLOT_MUSIC'])
    conn.lua.execute('''
unit:GetGreatPerson().GetActionCharges=function()return 0 end
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
UnitManager.CanStartCommand=function(actor,op,visible,results)
 assert(actor==unit and op==30 and visible==false and results==true)
 return ''' + eligibility + '''
end
''')
    result = read(conn)
    assert result.cities[0].can_activate is True
    report = narrate_gp_advisor(result)
    assert f'Native creation eligibility here (6,9): {expected}' in report
    assert 'action charges:0; remaining creations unknown' in report
    assert '1/1 music-compatible great work slots free' in report


def test_unreadable_palace_capacity_does_not_imply_complete_empty_scan():
    conn = palace_without_theater()
    conn.lua.execute('''
GameInfo.GreatWork_ValidSubTypes=nil
unit:GetGreatPerson().GetActivationHighlightPlots=function() return {} end
''')
    result = read(conn)
    assert not result.cities and result.cities_known is False
    assert 'City scan: unknown or incomplete' in narrate_gp_advisor(result)


@pytest.mark.parametrize('change', ['u.id=262144', 'u.individual=43', 'u.class=7'])
def test_recycled_or_unidentified_musician_cannot_activate(change):
    conn = CulturalConn('MUSICIAN')
    conn.lua.execute(change)
    state, ctx = public_state(conn)
    result = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0 and state.pending_action_summary is None
