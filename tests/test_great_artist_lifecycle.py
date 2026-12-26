"""Artist observations and effects through public APIs and actual generated Lua."""
import asyncio
import json
from pathlib import Path
import pytest
from civ_api import GameState, narrate_gp_advisor, server
from test_great_work_creation import CulturalConn, public_state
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


def test_artist_zero_action_charges_do_not_imply_exhausted_creations():
    conn = artist_advisor()
    conn.lua.execute('unit:GetGreatPerson().GetActionCharges=function()return 0 end')
    assert 'action charges:0; remaining creations unknown' in narrate_gp_advisor(read(conn))


def test_artist_without_cached_collection_uses_individual_works_only():
    conn = artist_advisor()
    conn.lua.execute("""
local ind=GameInfo.GreatPersonIndividuals[42]
ind.GreatPersonIndividualType='ARTIST_A';ind.GreatWorkCollection=nil
GameInfo.GreatWorks=rows({
 {GreatPersonIndividualType='ARTIST_A',GreatWorkObjectType='GREATWORKOBJECT_RELIGIOUS'},
 {GreatPersonIndividualType='ARTIST_A',GreatWorkObjectType='GREATWORKOBJECT_SCULPTURE'},
 {GreatPersonIndividualType='OTHER',GreatWorkObjectType='GREATWORKOBJECT_MUSIC'}})
""")
    city, = read(conn).cities
    assert (city.slots_free, city.slots_total) == (2, 3)


@pytest.mark.parametrize('creator,expected', [
    ("'LOC_ARTIST_A'", 1), ("'LOC_ARTIST_B'", 0), ('nil', -1),
])
def test_artist_repeat_slots_are_building_specific_and_independent_of_capacity(creator, expected):
    conn = artist_advisor()
    conn.lua.execute("""
GameInfo.GreatPersonIndividuals[42].Name='LOC_ARTIST_A'
GameInfo.Buildings=rows({{Index=1,BuildingType='BUILDING_MUSEUM_ART'},
                         {Index=2,BuildingType='BUILDING_PALACE'}})
local buildings=city:GetBuildings()
buildings.GetNumGreatWorkSlots=function(_,b)return b==1 and 2 or 1 end
buildings.GetGreatWorkSlotType=function(_,b,s)return b==1 and 1 or 4 end
buildings.GetGreatWorkInSlot=function(_,b,s)return b==1 and s==0 and 98 or -1 end
buildings.GetCreatorNameFromIndex=function(_,id)assert(id==98);return """ + creator + """ end
city.GetBuildings=function()return buildings end
""")
    result = read(conn)
    city, = result.cities
    assert (city.slots_free, city.slots_total) == (2, 3)
    assert city.same_artist_slots_free == expected
    assert 'already displaying this artist' in narrate_gp_advisor(result)


def test_artist_recruitment_returns_new_units_full_id():
    from test_great_person_pool_confirmation import GreatPeopleConn

    conn = GreatPeopleConn()
    conn.lua.execute("""
GameInfo.GreatPersonClasses={[3]={GreatPersonClassType='GREAT_PERSON_CLASS_ARTIST'}}
GameInfo.GreatPersonIndividuals[42]={Name='Artist A',GreatPersonClassType='GREAT_PERSON_CLASS_ARTIST'}
""")
    result = asyncio.run(GameState(conn).recruit_great_person(42))
    assert result.startswith('RECRUITED|Artist A|individual:42|')
    assert '|unit:262144' in result and conn.lua.eval('units[262144].individual') == 42


def test_artist_creates_across_turns_switches_city_and_reconciles_last_work():
    conn = CulturalConn('ARTIST')
    conn.lua.execute("""
local other=setmetatable({id=65540,x=30,y=22},{__index=city})
local otherSlots={[0]=-1,[1]=-1}
local otherBuildings=setmetatable({}, {__index=city:GetBuildings()})
otherBuildings.GetGreatWorkInSlot=function(_,b,s)return otherSlots[s]end
other.GetBuildings=function()return otherBuildings end
Players[0].GetCities=function()return {Members=function()return ipairs({city,other})end}end
CityManager.GetCityAt=function(x,y)
 for _,c in ipairs({city,other})do if c.x==x and c.y==y then return c end end
end
for i=2,3 do
 local w={Index=37+i,GreatWorkType='GREATWORK_TEST_'..i,GreatPersonIndividualType='INDIVIDUAL_TEST'}
 GameInfo.GreatWorks[w.Index]=w
 table.insert(GameInfo.GreatPersonIndividuals[42].GreatWorkCollection,w)
end
local first=applyCulturalEffect
function applyCulturalEffect()
 if created==0 then first();u.allowed=false;return end
 assert(u.x==other.x and u.y==other.y)
 created=created+1
 local index=97+created
 otherSlots[created-2]=index
 workData[index]={GreatWorkType=37+created,CreatorName='LOC_CREATOR',TurnCreated=turn}
 Events.UnitGreatPersonActivated.Fire(0,u.id,u.class,u.individual)
 Events.GreatWorkCreated.Fire(0,u.id,other.x,other.y,14,index)
 u.moves=0;u.allowed=false
 if created==3 then removeUnit()end
end
""")
    state, ctx = public_state(conn)

    def activate():
        return asyncio.run(server.unit_action(ctx, 196608, 'activate'))

    assert 'index:98|city:65539 building:14 slot:0 unit_state:present' in activate()
    assert activate().outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 1
    conn.lua.execute('turn=turn+1;u.moves=2;u.allowed=true;u.x=30;u.y=22')
    assert 'index:99|city:65540 building:14 slot:0 unit_state:present' in activate()
    conn.lua.execute('turn=turn+1;u.moves=2;u.allowed=true;deferred=true')
    assert 'OUTCOME_UNKNOWN' in activate()
    conn.lua.execute('applyCulturalEffect()')
    assert 'index:100|city:65540 building:14 slot:1 unit_state:removed' in activate()
    assert conn.lua.eval('#submissions') == 3
    assert conn.lua.eval('slots[0]==98 and units[196608]==nil')
    assert state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'u.individual=43', 'city.owner=1', 'turn=turn+1', 'units[196608]=nil', 'slots[0]=-1',
])
def test_artist_interrupted_creation_does_not_resubmit_or_claim_success(change):
    conn = CulturalConn('ARTIST')
    state, ctx = public_state(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    conn.lua.execute('applyCulturalEffect();' + change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert state.pending_action_summary is not None and conn.lua.eval('#submissions') == 1


def test_artist_eligibility_and_mixed_author_cache_are_independent():
    conn = artist_advisor()
    conn.lua.execute('''
GameInfo.Units[20].UnitType='UNIT_GREAT_ARTIST'
unit.GetOwner=function()return 0 end
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
UnitManager.CanStartCommand=function()return true end
local ind=GameInfo.GreatPersonIndividuals[42]
ind.GreatPersonIndividualType='ARTIST_A'
ind.GreatWorkCollection[1].GreatPersonIndividualType='ARTIST_B'
''')
    result = read(conn)
    assert result.can_create_now is True
    assert (result.cities[0].slots_free, result.cities[0].slots_total) == (-1, -1)
    assert 'remaining creations unknown' in narrate_gp_advisor(result)
