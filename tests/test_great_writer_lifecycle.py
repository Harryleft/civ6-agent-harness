"""大作家只用离线规则和实际 Lua，经公开 GameState 检查观测与动作。"""
import asyncio
from functools import lru_cache
import json
from pathlib import Path
import pytest
from civ_api import GameState, narrate_gp_advisor, server
from test_gp_advisor_native import cultural_connection
from test_great_work_creation import CulturalConn, public_state


@lru_cache
def writing_slot_rules():
    rules = json.loads((Path(__file__).resolve().parents[1] /
                       'civ6_knowledge/rules/victory.json').read_text())
    # 使用已提交规则的关系，不复制生产代码的兼容判定。
    def find(value):
        if isinstance(value, dict):
            if value.get('id') == 'GREATWORKOBJECT_WRITING':
                return value
            for child in value.values():
                match = find(child)
                if match:
                    return match
        elif isinstance(value, list):
            for child in value:
                match = find(child)
                if match:
                    return match
    return [row['facts'] for row in find(rules)['rule']['related_records']
            if row['source_ref']['table'] == 'GreatWork_ValidSubTypes']


def advisor_connection():
    conn = cultural_connection()
    conn.lua.globals().writingRules = conn.lua.table_from(writing_slot_rules(), recursive=True)
    conn.lua.execute('''
GameInfo.GreatWork_ValidSubTypes=rows(writingRules)
GameInfo.GreatWorkSlotTypes={
 [4]={GreatWorkSlotType='GREATWORKSLOT_WRITING'},
 [5]={GreatWorkSlotType='GREATWORKSLOT_PALACE'},
 [6]={GreatWorkSlotType='GREATWORKSLOT_MUSIC'},
 [7]={GreatWorkSlotType='GREATWORKSLOT_RELIC'},
 [8]={GreatWorkSlotType='GREATWORKSLOT_ARTIFACT'}}
local person=unit:GetGreatPerson()
person.GetActionCharges=function()return 0 end
slotTypes={4,5,6,7,8};storedWorks={-1,77,-1,-1,-1}
city.GetBuildings=function()return {HasBuilding=function()return true end,
 GetNumGreatWorkSlots=function()return #slotTypes end,
 GetGreatWorkSlotType=function(_,building,slot)return slotTypes[slot+1]end,
 GetGreatWorkInSlot=function(_,building,slot)return storedWorks[slot+1]end}end
''')
    return conn


def advisor(conn):
    return asyncio.run(GameState(conn).get_gp_advisor(5))


def test_writer_counts_only_writing_compatible_slots_including_palace():
    result = advisor(advisor_connection())
    city, = result.cities
    assert (city.slots_free, city.slots_total) == (1, 2)
    assert 'writing-compatible' in narrate_gp_advisor(result)


@pytest.mark.parametrize('change', [
    'GameInfo.GreatWork_ValidSubTypes=nil',
    'GameInfo.GreatWorkSlotTypes[4]=nil',
    'slotTypes[1]=999',
])
def test_writer_slot_compatibility_unreadable_is_unknown(change):
    conn = advisor_connection()
    conn.lua.execute(change)
    result = advisor(conn)
    assert (result.cities[0].slots_free, result.cities[0].slots_total) == (-1, -1)


def test_writer_remaining_creations_are_not_inferred_from_zero_action_charges():
    result = advisor(advisor_connection())
    assert result.charges == 0
    assert 'remaining creations unknown' in narrate_gp_advisor(result)


def test_foreign_city_cannot_supply_writer_capacity():
    conn = advisor_connection()
    conn.lua.execute('cityOwner=1')
    result = advisor(conn)
    assert result.cities == [] and result.cities_known is False


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('kind', ['WRITER', 'ARTIST', 'MUSICIAN'])
@pytest.mark.parametrize('final', [False, True])
def test_cultural_creation_does_not_require_irrelevant_action_charge_getter(kind, final):
    conn = CulturalConn(kind=kind, final=final)
    conn.lua.execute('''
local original=u.GetGreatPerson
u.GetGreatPerson=function(self)
 local p=original(self)
 p.GetActionCharges=function()error('ordinary action charges unavailable')end
 return p
end
''')
    state, ctx = public_state(conn)
    result = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert result.startswith('GREAT_WORK_CREATED|')
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_summary is None


@pytest.mark.parametrize('value', ['nil', 'false', "'0'", '-2', '0/0', 'math.huge'])
def test_writer_unreadable_action_count_does_not_destroy_independent_slot_advice(value):
    conn = advisor_connection()
    conn.lua.execute('unit:GetGreatPerson().GetActionCharges=function()return ' + value + ' end')
    result = advisor(conn)
    assert result.charges == -1
    assert (result.cities[0].slots_free, result.cities[0].slots_total) == (1, 2)
    assert 'action charges:unknown; remaining creations unknown' in narrate_gp_advisor(result)


@pytest.mark.parametrize('change,expected', [
    ('storedWorks={70,71,-1,-1,-1}', (0, 2)),
    ('slotTypes={6,7,8};storedWorks={-1,-1,-1}', (0, 0)),
])
def test_writer_known_full_or_incompatible_capacity_differs_from_unknown(change, expected):
    conn = advisor_connection()
    conn.lua.execute(change)
    result = advisor(conn)
    assert (result.cities[0].slots_free, result.cities[0].slots_total) == expected
    # Highlight remains a native observation, not a deduction from slot totals.
    assert result.cities[0].can_activate is True


def test_writer_city_changing_owner_during_read_cannot_publish_capacity():
    conn = advisor_connection()
    conn.lua.execute('city.GetYield=function()cityOwner=1;return 4.5 end')
    result = advisor(conn)
    assert result.cities == [] and result.cities_known is False


@pytest.mark.parametrize("highlight,expected", [("{8}", True), ("{}", False)])
def test_writer_palace_without_theater_reports_storage_and_native_highlight(highlight, expected):
    conn = advisor_connection()
    conn.lua.execute("""
campus=false
city.GetX=function()return 5 end
city.GetY=function()return 9 end
slotTypes={5,6};storedWorks={-1,-1}
unit:GetGreatPerson().GetActivationHighlightPlots=function()return """ + highlight + " end")
    result = advisor(conn)
    city, = result.cities
    assert result.cities_known and (city.slots_free, city.slots_total) == (1, 1)
    assert (city.district_x, city.district_y) == (5, 9)
    assert city.can_activate is expected
    assert "city center" in narrate_gp_advisor(result)


def test_writer_slot_advice_accepts_civilopedia_author_relation_without_cache():
    conn = advisor_connection()
    conn.lua.execute("""
local author=GameInfo.GreatPersonIndividuals[42]
author.GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_HOMER'
author.GreatWorkCollection=nil
GameInfo.GreatWorks=rows({
 {GreatPersonIndividualType=author.GreatPersonIndividualType,GreatWorkObjectType='GREATWORKOBJECT_WRITING'},
 {GreatPersonIndividualType='OTHER',GreatWorkObjectType='GREATWORKOBJECT_MUSIC'}})
""")
    city, = advisor(conn).cities
    assert (city.slots_free, city.slots_total) == (1, 2)


@pytest.mark.parametrize("answer,expected", [
    ("true", "yes"), ("false", "no"), ("nil", "unknown"), ("1", "unknown"),
])
def test_writer_current_native_permission_is_distinct_from_highlight_and_charges(answer, expected):
    conn = advisor_connection()
    conn.lua.execute("""
GameInfo.Units[20].UnitType='UNIT_GREAT_WRITER'
unit.GetOwner=function()return 0 end
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
UnitManager.CanStartCommand=function(actor,cmd,visible,details)
 assert(actor==unit and cmd==30 and visible==false and details==true)
 return """ + answer + """
end
unit:GetGreatPerson().GetActivationHighlightPlots=function()return {}end
""")
    result = advisor(conn)
    assert result.charges == 0 and result.cities[0].can_activate is False
    assert f"Native creation eligibility here (6,9): {expected}" in narrate_gp_advisor(result)
    assert "remaining creations unknown" in narrate_gp_advisor(result)


def writer_with_catalog():
    conn = CulturalConn()
    conn.lua.execute("""
GameInfo.GreatWorks[38].GreatWorkObjectType='GREATWORKOBJECT_WRITING'
local second={Index=39,GreatWorkType='GREATWORK_TEST_2',GreatPersonIndividualType='INDIVIDUAL_TEST',
 GreatWorkObjectType='GREATWORKOBJECT_WRITING'}
GameInfo.GreatWorks[39]=second
GameInfo.GreatPersonIndividuals[42].GreatWorkCollection[2]=second
GameInfo.Districts={DISTRICT_THEATER={Index=2}}
GameInfo.GreatWorkSlotTypes={[4]={GreatWorkSlotType='GREATWORKSLOT_WRITING'}}
local rule={GreatWorkObjectType='GREATWORKOBJECT_WRITING',GreatWorkSlotType='GREATWORKSLOT_WRITING'}
GameInfo.GreatWork_ValidSubTypes=function()
 local seen=false
 return function()if not seen then seen=true;return rule end end
end
city.GetBuildings().GetGreatWorkSlotType=function()return 4 end
city.GetName=function()return 'Capital' end
city.GetDistricts=function()return {Members=function()return ipairs({})end}end
Map.GetPlot=function()return {GetIndex=function()return 8 end}end
Map.GetPlotDistance=function()return 1 end
""")
    return conn


@pytest.mark.parametrize("change", [
    "slots[0]=-1;slots[1]=98",
    "slots[0]=-1",
    "Players[0].GetCities=function()return {Members=function()return pairs({})end}end",
])
def test_writer_known_work_survives_relocation_transfer_or_city_loss(change):
    conn = writer_with_catalog()
    state, ctx = public_state(conn)
    assert 'GREAT_WORK_CREATED|' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    conn.lua.execute("turn=turn+1;" + change)
    result = asyncio.run(state.get_gp_advisor(196608))
    assert result.writer_works == {'GREATWORK_TEST_1': (98, 41), 'GREATWORK_TEST_2': None}
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert 'at least 1' in report and 'GREATWORK_TEST_1 #98 T41' in report
    assert 'Unverified titles: GREATWORK_TEST_2' in report
    assert 'next work unknown' in report and 'remaining creations unknown' in report
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'workData[98]=nil', 'workData[98].CreatorName="OTHER"', 'workData[98].TurnCreated=turn-1',
    'workData[98].GreatWorkType=39', 'seed=seed+1', 'turn=turn-1',
])
def test_writer_history_is_only_a_locator_and_needs_matching_native_readback(change):
    conn = writer_with_catalog()
    state, ctx = public_state(conn)
    assert 'GREAT_WORK_CREATED|' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    conn.lua.execute('slots[0]=-1;' + change)
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert 'at least 1' not in report and 'created count unknown' in report
    assert 'remaining creations unknown' in report


def test_writer_preexisting_works_use_instance_and_author_not_position_or_type_order():
    conn = writer_with_catalog()
    state, ctx = public_state(conn)
    conn.lua.execute("""
slots[0]=38;slots[1]=40
workData[38]={GreatWorkType=39,CreatorName='LOC_CREATOR',TurnCreated=36}
workData[40]={GreatWorkType=38,CreatorName='OTHER',TurnCreated=37}
""")
    result = asyncio.run(state.get_gp_advisor(196608))
    assert result.writer_works == {'GREATWORK_TEST_1': None, 'GREATWORK_TEST_2': (38, 36)}
    conn.lua.execute('slots[0]=-1;turn=turn+1')
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert 'GREATWORK_TEST_2 #38 T36' in report and 'Unverified titles: GREATWORK_TEST_1' in report
    assert 'next work unknown' in report and 'remaining creations unknown' in report
    assert conn.lua.eval('#submissions') == 0


def test_writer_combines_previous_creation_and_new_slot_evidence_without_double_counting():
    conn = writer_with_catalog()
    state, ctx = public_state(conn)
    assert 'GREAT_WORK_CREATED|' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    conn.lua.execute("""
turn=turn+1
slots[0]=99
workData[99]={GreatWorkType=39,CreatorName='LOC_CREATOR',TurnCreated=turn}
""")
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert "at least 2 created" in report and "Unverified titles" not in report
    assert "remaining creations unknown" in report
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('value', ['true', '0.5', '"41"'])
def test_writer_invalid_native_creation_turn_never_becomes_proof(value):
    conn = writer_with_catalog()
    state, ctx = public_state(conn)
    conn.lua.execute("slots[0]=98;workData[98]={GreatWorkType=38,CreatorName='LOC_CREATOR',TurnCreated=" + value + "}")
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert "created count unknown" in report and "GREATWORK_TEST_1 #98" not in report
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize("rewind", [True, False])
def test_writer_current_slot_revalidates_reused_instance_before_history(rewind):
    conn = writer_with_catalog()
    state, ctx = public_state(conn)
    assert 'GREAT_WORK_CREATED|' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert asyncio.run(state.get_gp_advisor(196608)).writer_works['GREATWORK_TEST_1'] == (98, 41)
    if rewind:
        conn.lua.execute("turn=40;slots[0]=-1;workData[98]=nil")
        assert asyncio.run(state.get_gp_advisor(196608)).writer_works['GREATWORK_TEST_1'] is None
    conn.lua.execute("""
turn=42;slots[0]=98
workData[98]={GreatWorkType=38,CreatorName='LOC_CREATOR',TurnCreated=42}
""")
    assert asyncio.run(state.get_gp_advisor(196608)).writer_works['GREATWORK_TEST_1'] == (98, 42)
    conn.lua.execute("turn=43;slots[0]=-1")
    assert 'GREATWORK_TEST_1 #98 T42' in asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert conn.lua.eval('#submissions') == 1


def test_writer_rewind_cannot_revive_prior_timeline_from_an_absent_slot():
    conn = writer_with_catalog()
    state, ctx = public_state(conn)
    assert 'GREAT_WORK_CREATED|' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    conn.lua.execute('turn=45')
    assert asyncio.run(state.get_gp_advisor(196608)).writer_works['GREATWORK_TEST_1'] == (98, 41)
    conn.lua.execute('turn=43;slots[0]=-1')
    assert asyncio.run(state.get_gp_advisor(196608)).writer_works['GREATWORK_TEST_1'] is None
    conn.lua.execute('turn=46')
    assert asyncio.run(state.get_gp_advisor(196608)).writer_works['GREATWORK_TEST_1'] is None


def test_writer_conflicting_current_instance_does_not_fall_back_to_stale_title():
    conn = writer_with_catalog()
    state, ctx = public_state(conn)
    assert 'GREAT_WORK_CREATED|' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    conn.lua.execute("""
turn=42;slots[0]=99
workData[99]={GreatWorkType=38,CreatorName='OTHER',TurnCreated=42}
""")
    assert asyncio.run(state.get_gp_advisor(196608)).writer_works['GREATWORK_TEST_1'] is None
    conn.lua.execute("slots[0]=-1")
    assert asyncio.run(state.get_gp_advisor(196608)).writer_works['GREATWORK_TEST_1'] is None


def writer_with_preview():
    conn = writer_with_catalog()
    conn.lua.execute("""
GameInfo.GreatWorks[38].Name='LOC_A'
GameInfo.GreatWorks[39].Name='LOC_B'
GameInfo.GreatWorkObjectTypes={GREATWORKOBJECT_WRITING={Name='LOC_WRITING',IconString='[icon]'}}
local names={LOC_A='《甲》',LOC_B='《乙》',LOC_WRITING='著作'}
Locale.Lookup=function(key,title,icon,kind)
 if key=='LOC_GREATPERSON_ACTION_EFFECT_GREAT_WORK_OBJECT' then
  return title..'（'..icon..' '..kind..'）.'
 end
 return names[key] or key
end
UnitOperationResults.ADDITIONAL_DESCRIPTION=72
a='《甲》（[icon] 著作）.'
b='《乙》（[icon] 著作）.'
details={a..'[NEWLINE]'..b}
local original=UnitManager.CanStartCommand
UnitManager.CanStartCommand=function(actor,cmd,visible,wantDetails)
 local allowed=original(actor,cmd,visible,wantDetails)
 return allowed,details and {[72]=details}
end
""")
    return conn


def test_writer_command_preview_is_fresh_and_independent_of_slot_history():
    conn = writer_with_preview()
    state, ctx = public_state(conn)
    before = asyncio.run(state.get_gp_advisor(196608))
    assert before.charges == 0 and before.writer_remaining == 2
    assert before.writer_next_work is None and before.writer_next_candidate == 'GREATWORK_TEST_1'
    assert before.writer_preview == ('GREATWORK_TEST_1', 'GREATWORK_TEST_2')
    first = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'writer_preview:GREATWORK_TEST_1,GREATWORK_TEST_2|first_candidate:hit|actual_position:1/2' in first
    conn.lua.execute('u.allowed=false;details=nil')
    after = asyncio.run(state.get_gp_advisor(196608))
    assert after.writer_preview is None and after.can_create_now is False
    assert after.writer_remaining is None and after.writer_next_work is None
    assert after.writer_next_candidate is None
    assert after.writer_works['GREATWORK_TEST_1'] == (98, 41)
    conn.lua.execute('turn=42;u.allowed=true;slots[0]=-1;workData[98]=nil;details={b}')
    result = asyncio.run(state.get_gp_advisor(196608))
    assert result.writer_preview == ('GREATWORK_TEST_2',)
    assert result.writer_remaining == 1 and result.writer_next_work == 'GREATWORK_TEST_2'
    assert result.writer_next_candidate is None
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert 'created count unknown' in report
    assert 'action charges:0; remaining creations:1' in report
    assert 'next work GREATWORK_TEST_2' in report
    assert 'Unverified titles: GREATWORK_TEST_1' in report
    conn.lua.execute("""
u.moves=5
function applyCulturalEffect()
 slots[1]=99
 workData[99]={GreatWorkType=39,CreatorName='LOC_CREATOR',TurnCreated=turn}
 Events.UnitGreatPersonActivated.Fire(0,196608,6,42)
 Events.GreatWorkCreated.Fire(0,196608,20,17,14,99)
 removeUnit()
end
""")
    receipt = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'work:GREATWORK_TEST_2 index:99' in receipt and 'unit_state:removed' in receipt
    assert 'writer_preview:GREATWORK_TEST_2|sole_title:hit|actual_position:1/1' in receipt
    assert 'first_candidate' not in receipt
    assert conn.lua.eval('#submissions') == 2


def test_writer_one_free_slot_does_not_make_the_first_preview_a_unique_next_work():
    conn = writer_with_preview()
    conn.lua.execute("""
slots[0]=97
workData[97]={GreatWorkType=37,CreatorName='OTHER',TurnCreated=41}
""")
    state, ctx = public_state(conn)
    result = asyncio.run(state.get_gp_advisor(196608))
    city, = result.cities
    assert (city.slots_free, city.slots_total) == (1, 2)
    assert result.writer_remaining == 2 and result.writer_next_work is None
    assert result.writer_next_candidate == 'GREATWORK_TEST_1'
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert '1/2 writing-compatible' in report and 'next work unknown' in report
    assert 'Native command preview: GREATWORK_TEST_1, GREATWORK_TEST_2' in report


def test_writer_first_listed_candidate_cannot_override_actual_creation():
    conn = writer_with_preview()
    conn.lua.execute("details={b..'[NEWLINE]'..a}")
    state, ctx = public_state(conn)
    result = asyncio.run(state.get_gp_advisor(196608))
    assert result.writer_preview == ('GREATWORK_TEST_2', 'GREATWORK_TEST_1')
    assert result.writer_next_candidate == 'GREATWORK_TEST_2' and result.writer_next_work is None
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert 'Native command preview: GREATWORK_TEST_2, GREATWORK_TEST_1' in report
    assert 'remaining creations:2' in report and 'next work unknown' in report
    assert 'Unconfirmed next candidate (first listed): GREATWORK_TEST_2' in report
    assert conn.lua.eval('#submissions') == 0
    receipt = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'work:GREATWORK_TEST_1 index:98' in receipt
    assert 'writer_preview:GREATWORK_TEST_2,GREATWORK_TEST_1|first_candidate:miss|actual_position:2/2' in receipt
    assert conn.lua.eval('submissions[1].params == nil')
    conn.lua.execute('turn=42;details={b};u.moves=5')
    after = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert 'Verified titles: GREATWORK_TEST_1 #98 T41' in after
    assert 'next work GREATWORK_TEST_2' in after and 'Unconfirmed next candidate' not in after
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'details={}', 'details={a,b}', 'details={a.."[NEWLINE]"..a}', 'details={a.."[NEWLINE]other"}',
    'details={a.."[NEWLINE]"}', 'details={a,[3]=b}', 'details={42}',
    'GameInfo.GreatWorks[39].Name="LOC_A"', 'GameInfo.GreatWorkObjectTypes=nil',
])
def test_writer_invalid_preview_does_not_erase_independent_evidence(change):
    conn = writer_with_preview()
    conn.lua.execute(change)
    state, ctx = public_state(conn)
    result = asyncio.run(state.get_gp_advisor(196608))
    assert result.writer_preview is None and result.can_create_now is True
    assert result.writer_next_candidate is None
    assert result.writer_works == {'GREATWORK_TEST_1': None, 'GREATWORK_TEST_2': None}
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert 'remaining creations unknown' in report and 'next work unknown' in report


@pytest.mark.parametrize('change', [
    'GameInfo.GreatWork_ValidSubTypes=nil',
    'GameInfo.GreatWorkSlotTypes[4]=nil',
    'city.GetBuildings().GetGreatWorkSlotType=nil',
])
def test_writer_preexisting_creation_is_readable_without_slot_compatibility(change):
    conn = writer_with_catalog()
    conn.lua.execute("""
slots[1]=98
workData[98]={GreatWorkType=38,CreatorName='LOC_CREATOR',TurnCreated=41}
""" + change)
    state, ctx = public_state(conn)
    result = asyncio.run(state.get_gp_advisor(196608))
    assert result.writer_works['GREATWORK_TEST_1'] == (98, 41)
    assert not result.cities_known and not result.cities
    assert 'remaining creations unknown' in asyncio.run(server.get_gp_advisor(ctx, 196608))


@pytest.mark.parametrize('change', [
    'u.allowed=false;details={b}', 'u.allowed=nil;details={b}', 'details={a}', 'details={a.."[NEWLINE]"..b}',
])
def test_writer_disabled_or_conflicting_preview_cannot_claim_a_remaining_work(change):
    conn = writer_with_preview()
    conn.lua.execute("""
slots[0]=98
workData[98]={GreatWorkType=38,CreatorName='LOC_CREATOR',TurnCreated=41}
""" + change)
    state, ctx = public_state(conn)
    result = asyncio.run(state.get_gp_advisor(196608))
    assert result.writer_remaining is None and result.writer_next_work is None
    assert result.writer_next_candidate is None
    report = asyncio.run(server.get_gp_advisor(ctx, 196608))
    assert 'remaining creations unknown' in report and 'next work unknown' in report
    assert 'GREATWORK_TEST_1 #98 T41' in report


def test_writer_receipt_uses_last_permission_check_even_without_an_advisor_query():
    conn = writer_with_preview()
    state, ctx = public_state(conn)
    conn.lua.execute("""
local add=Events.GreatWorkCreated.Add
Events.GreatWorkCreated.Add=function(f) add(f);details={b} end
""")
    receipt = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert receipt.startswith('GREAT_WORK_CREATED|')
    assert 'work:GREATWORK_TEST_1 index:98' in receipt
    assert 'writer_preview:GREATWORK_TEST_2|sole_title:miss|actual_position:not_listed' in receipt
    assert conn.lua.eval('#submissions') == 1 and state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'details=nil', 'details={a.."[NEWLINE]"..a}', 'details={b.."[NEWLINE]unknown"}',
    'GameInfo.GreatWorks[39].Name="LOC_A"', 'GameInfo.GreatWorkObjectTypes=nil',
])
def test_writer_missing_activation_preview_does_not_reuse_advice_or_hide_creation(change):
    conn = writer_with_preview()
    state, ctx = public_state(conn)
    assert asyncio.run(state.get_gp_advisor(196608)).writer_next_candidate == 'GREATWORK_TEST_1'
    conn.lua.execute(change)
    receipt = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert receipt.startswith('GREAT_WORK_CREATED|') and 'writer_preview:unavailable' in receipt
    assert 'first_candidate' not in receipt and 'actual_position' not in receipt
    assert conn.lua.eval('#submissions') == 1 and state.pending_action_summary is None


@pytest.mark.parametrize('lost_reply', [False, True])
def test_writer_retry_compares_only_the_original_request_preview(lost_reply):
    conn = writer_with_preview()
    state, ctx = public_state(conn)
    conn.lose_reply = lost_reply
    conn.lua.globals().deferred = not lost_reply
    conn.lua.execute('last_work=true')
    pending = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'OUTCOME_UNKNOWN' in pending and 'first_candidate' not in pending
    conn.lua.execute('details[1]=b; if deferred then applyCulturalEffect() end')
    receipt = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'unit_state:removed' in receipt
    assert 'writer_preview:GREATWORK_TEST_1,GREATWORK_TEST_2|first_candidate:hit|actual_position:1/2' in receipt
    assert conn.lua.eval('#submissions') == 1 and state.pending_action_summary is None


@pytest.mark.parametrize('change', ['__civmcpUnitEffect=nil', 'turn=turn+1', 'u.individual=43'])
def test_writer_lost_or_changed_actor_cannot_supply_a_preview_match(change):
    conn = writer_with_preview()
    state, ctx = public_state(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    conn.lua.execute('applyCulturalEffect();' + change)
    pending = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'OUTCOME_UNKNOWN' in pending and 'first_candidate' not in pending
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('transferred', [False, True])
def test_writer_preview_conflicting_with_verified_title_is_not_a_miss(transferred):
    conn = writer_with_preview()
    conn.lua.execute("""
slots[1]=97
workData[97]={GreatWorkType=39,CreatorName='LOC_CREATOR',TurnCreated=40}
details={b..'[NEWLINE]'..a}
""")
    state, ctx = public_state(conn)
    if transferred:
        assert asyncio.run(state.get_gp_advisor(196608)).writer_preview is None
        conn.lua.execute('slots[1]=-1')
    receipt = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'work:GREATWORK_TEST_1 index:98' in receipt
    assert 'writer_preview:unavailable' in receipt and 'first_candidate' not in receipt
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('replacement', ['nil', 'setmetatable({individual=43},{__index=u})'])
def test_writer_replaced_during_preview_is_not_submitted(replacement):
    conn = writer_with_preview()
    state, ctx = public_state(conn)
    conn.lua.execute("""
local lookup=Locale.Lookup
Locale.Lookup=function(key,...)
 if key=='LOC_GREATPERSON_ACTION_EFFECT_GREAT_WORK_OBJECT' then
  units[196608]=""" + replacement + """
 end
 return lookup(key,...)
end
""")
    refusal = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert refusal.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0 and state.pending_action_summary is None


@pytest.mark.parametrize('field', [1, 2, 3, 4])
def test_writer_mismatched_preview_row_cannot_override_confirmed_work(field):
    conn = writer_with_preview()
    state, ctx = public_state(conn)
    emit = conn.lua.globals().print

    def corrupt_preview(row):
        if row.startswith('WRITER_PREVIEW|'):
            parts = row.split('|')
            parts[field] = '999'
            row = '|'.join(parts)
        emit(row)

    conn.lua.globals().print = corrupt_preview
    receipt = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert receipt.startswith('GREAT_WORK_CREATED|') and 'work:GREATWORK_TEST_1 index:98' in receipt
    assert 'first_candidate' not in receipt and 'actual_position' not in receipt
    assert conn.lua.eval('#submissions') == 1 and state.pending_action_summary is None
