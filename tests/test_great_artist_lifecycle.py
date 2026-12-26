"""Artist observations and effects through public APIs and actual generated Lua."""
import json
from pathlib import Path
import pytest
from civ_api import narrate_gp_advisor
from test_gp_advisor_native import cultural_connection, read


def artist_advisor(object_type='GREATWORKOBJECT_LANDSCAPE'):
    conn = cultural_connection()
    cards = json.loads((Path(__file__).resolve().parents[1] / 'civ6_knowledge/rules/victory.json').read_text())['cards']
    slots = [card for card in cards if card['summary']['entity_type'] == 'GreatWorkSlotTypes']
    valid = [record['facts'] for card in slots for record in card['rule']['related_records']
             if record['source_ref']['table'] == 'GreatWork_ValidSubTypes']
    conn.lua.globals().slot_rules = conn.lua.table_from(valid, recursive=True)
    conn.lua.globals().object_type = object_type
    conn.lua.execute('''
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_ARTIST'
unit:GetGreatPerson().GetIndividual=function()return 42 end
GameInfo.GreatPersonIndividuals={[42]={GreatPersonClassType='GREAT_PERSON_CLASS_ARTIST',
 GreatWorkCollection={{GreatWorkObjectType=object_type}}}}
GameInfo.GreatWork_ValidSubTypes=rows(slot_rules)
GameInfo.GreatWorkSlotTypes={
 [1]={GreatWorkSlotType='GREATWORKSLOT_ART'},
 [2]={GreatWorkSlotType='GREATWORKSLOT_ARTIFACT'},
 [3]={GreatWorkSlotType='GREATWORKSLOT_MUSIC'},
 [4]={GreatWorkSlotType='GREATWORKSLOT_PALACE'}}
slot_types={1,1,2,3,4};slot_works={-1,99,-1,-1,-1}
city.GetBuildings=function()return {
 HasBuilding=function()return true end,
 GetNumGreatWorkSlots=function()return #slot_types end,
 GetGreatWorkSlotType=function(_,building,slot)return slot_types[slot+1] end,
 GetGreatWorkInSlot=function(_,building,slot)return slot_works[slot+1] end}end
''')
    return conn


@pytest.mark.parametrize('object_type', [
    'GREATWORKOBJECT_LANDSCAPE', 'GREATWORKOBJECT_PORTRAIT',
    'GREATWORKOBJECT_RELIGIOUS', 'GREATWORKOBJECT_SCULPTURE',
])
def test_artist_counts_only_collection_compatible_slots_using_offline_rules(object_type):
    conn = artist_advisor(object_type)
    result = read(conn)
    assert (result.cities[0].slots_free, result.cities[0].slots_total) == (2, 3)


def test_artist_with_only_incompatible_empty_slots_reports_zero():
    conn = artist_advisor()
    conn.lua.execute('slot_types={2,3};slot_works={-1,-1}')
    result = read(conn)
    assert (result.cities[0].slots_free, result.cities[0].slots_total) == (0, 0)


@pytest.mark.parametrize('change', [
    'GameInfo.GreatPersonIndividuals[42].GreatWorkCollection=nil',
    'GameInfo.GreatWork_ValidSubTypes=nil',
    'GameInfo.GreatWorkSlotTypes[4]=nil',
    'GameInfo.GreatPersonIndividuals[42].GreatWorkCollection[1].GreatWorkObjectType=nil',
    "GameInfo.GreatPersonIndividuals[42].GreatPersonClassType='GREAT_PERSON_CLASS_WRITER'",
])
def test_artist_unknown_compatibility_never_claims_free_capacity(change):
    conn = artist_advisor()
    conn.lua.execute(change)
    result = read(conn)
    assert (result.cities[0].slots_free, result.cities[0].slots_total) == (-1, -1)
    assert 'great work slots unknown' in narrate_gp_advisor(result)


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def test_artist_advisor_refreshes_capacity_separately_from_native_eligibility():
    conn = artist_advisor()
    conn.lua.execute('slot_types={1};slot_works={-1}')
    assert read(conn).cities[0].slots_free == 1
    conn.lua.execute('slot_works={98};unit:GetGreatPerson().GetActivationHighlightPlots=function()return {}end')
    result = read(conn)
    assert result.cities[0].slots_free == 0
    assert result.cities[0].can_activate is False
    conn.lua.execute('slot_works={-1};unit:GetGreatPerson().GetActivationHighlightPlots=function()error("unknown")end')
    result = read(conn)
    assert result.cities[0].slots_free == 1
    assert result.cities[0].can_activate is None


@pytest.mark.parametrize('kind,object_type,expected', [
    ('WRITER', 'GREATWORKOBJECT_WRITING', (1, 1)),
    ('MUSICIAN', 'GREATWORKOBJECT_MUSIC', (2, 2)),
])
def test_shared_cultural_advisor_uses_each_individual_collection(kind, object_type, expected):
    conn = artist_advisor(object_type)
    conn.lua.execute(f"GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_{kind}';GameInfo.GreatPersonIndividuals[42].GreatPersonClassType='GREAT_PERSON_CLASS_{kind}'")
    result = read(conn)
    assert (result.cities[0].slots_free, result.cities[0].slots_total) == expected
    report = narrate_gp_advisor(result)
    assert 'full collection' in report and 'do not measure remaining creations' in report
