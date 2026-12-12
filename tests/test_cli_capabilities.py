"""Domain command parameters use the same public tool schemas and lifecycle."""
import json
import asyncio

import pytest
from jsonschema import validate

from civ_api import parse_command
from civ_api import server, knowledge


@pytest.mark.parametrize("line,tool,parameters", [
    ('government show', 'get_policies', {}),
    ('government list', 'get_public_report', {'section':'governments','limit':50,'offset':0}),
    ('government change GOVERNMENT_AUTOCRACY --dry-run', 'change_government', {'government_type': 'GOVERNMENT_AUTOCRACY'}),
    ('religion pantheon', 'get_pantheon_beliefs', {}),
    ('religion choose-pantheon BELIEF_DIVINE_SPARK --dry-run', 'choose_pantheon', {'belief_type': 'BELIEF_DIVINE_SPARK'}),
    ('great-person recruit 1 --dry-run', 'recruit_great_person', {'individual_id': 1}),
    ('great-person buy 1 --currency gold --dry-run', 'patronize_great_person', {'individual_id': 1, 'yield_type': 'YIELD_GOLD'}),
    ('great-person buy 1 --currency faith --dry-run', 'patronize_great_person', {'individual_id': 1, 'yield_type': 'YIELD_FAITH'}),
    ('great-person reject 1 --dry-run', 'reject_great_person', {'individual_id': 1}),
    ('empire resources', 'get_empire_resources', {}),
    ('era show', 'get_game_overview', {}),
    ('ranking show', 'get_victory_progress', {}),
    ('civilization abilities CIVILIZATION_SUMERIA', 'get_knowledge', {'entry_id': 'CIVILIZATION_SUMERIA', 'level': 'brief'}),
    ('technology set TECH_WRITING --dry-run', 'set_research', {'tech_or_civic': 'TECH_WRITING', 'category': 'tech'}),
    ('civic set CIVIC_CRAFTSMANSHIP --dry-run', 'set_research', {'tech_or_civic': 'CIVIC_CRAFTSMANSHIP', 'category': 'civic'}),
])
def test_domain_commands_use_public_schema(line, tool, parameters):
    intent = parse_command(line)
    assert intent.tool == tool and intent.arguments == parameters
    native = next(t for t in server.mcp._tool_manager.list_tools() if t.name == tool)
    validate(intent.arguments, native.parameters)
    if '--dry-run' in line:
        assert intent.dry_run


@pytest.mark.parametrize("kind,query,filters,expected", [
    ('technology', 'TECH_POTTERY', ['food', 'housing'], 'TECH_POTTERY'),
    ('technology', '写作', ['science'], 'TECH_WRITING'),
    ('technology', 'TECH_IRRIGATION', ['improvement'], 'TECH_IRRIGATION'),
    ('civic', '技艺', ['production'], 'CIVIC_CRAFTSMANSHIP'),
])
def test_research_query(kind, query, filters, expected):
    def test_query():
        return asyncio.run(knowledge.research(kind, query, filters, 'all'))
    value = json.loads(test_query())
    assert value['status'] == 'found', value
    assert any(c['id'] == expected for c in value['results'])
    assert value['current_session_verified'] is False
    assert all(c['match_evidence'] for c in value['results'])


def test_unknown_filter_rejected_without_loading_game():
    value = json.loads(asyncio.run(knowledge.research('technology', filters=['not-a-filter'])))
    assert value['status'] == 'error'


@pytest.mark.parametrize('status,code', [('error','TOOL_REPORTED_ERROR'),('unknown','QUERY_UNCONFIRMED')])
def test_structured_query_errors_remain_errors_in_cli(status,code):
    from civ_api import tool_error
    from mcp.types import CallToolResult, TextContent
    result = CallToolResult(content=[TextContent(type='text',text=json.dumps({'status':status,'error':'unavailable','data':None}))])
    error = tool_error('get_public_report',result)
    assert error['code']==code and error['details']['source']=='structured_json'


def test_research_rejects_tampered_cached_rules(tmp_path):
    from test_knowledge_queries import build
    from civ_api import research_catalog
    root = build(tmp_path)
    rules = root / 'rules/technologies.json'
    rules.write_bytes(rules.read_bytes() + b' ')
    with pytest.raises(ValueError, match='fingerprint mismatch'):
        research_catalog.query(root, 'technology')


def test_research_cost_modifier_does_not_count_as_positive_yield():
    from civ_api import search
    snapshot = {'tables': {
        'ModifierArguments': [{'ModifierId': 'cost', 'Name': 'YieldType', 'Value': 'YIELD_FAITH'},
                              {'ModifierId': 'cost', 'Name': 'Amount', 'Value': 25}],
        'Modifiers': [{'ModifierId': 'cost', 'ModifierType': 'MODIFIER_ADJUST_PURCHASE_COST'}],
        'PolicyModifiers': [{'PolicyType': 'POLICY_TEST', 'ModifierId': 'cost'}],
    }}
    cards = [{'id': 'CIVIC_TEST', 'names': {'en_US': 'Test'}, 'summary': {},
              'rule': {'unlocks': [{'id': 'POLICY_TEST', 'entity_type': 'Policies'}]}}]
    value = search(snapshot, cards, filters=['faith'])
    assert value['status'] == 'not_found'


def test_research_filter_uses_native_improvement_bonus_prerequisite_table():
    from civ_api import search
    card = {'id': 'TECH_CARTOGRAPHY', 'names': {'en_US': 'Cartography'}, 'summary': {}, 'rule': {}}
    row = {'ImprovementType': 'IMPROVEMENT_FISHING_BOATS', 'YieldType': 'YIELD_GOLD',
           'BonusYieldChange': 2, 'PrereqTech': 'TECH_CARTOGRAPHY', 'PrereqCivic': None}
    source = {'tables': {'Improvement_BonusYieldChanges': [row]}}
    result = search(source, [card], filters=['gold'])
    assert result['total'] == 1
    assert result['results'][0]['match_evidence']['gold'] == [{'table': 'Improvement_BonusYieldChanges', 'row': 0}]
    assert search(source, [card], filters=['food'])['total'] == 0


def test_terrace_farm_modifier_is_reachable_from_native_improvement_column():
    from civ_api import search
    entity = 'IMPROVEMENT_TERRACE_FARM'
    modifier = 'TERRACE_FARM_PRODUCTION_FRESH_WATER_NO_AQUEDUCT'
    tables = {
        'Modifiers': [{'ModifierId': modifier, 'ModifierType': 'MODIFIER_SINGLE_PLOT_ADJUST_PLOT_YIELDS'}],
        'ImprovementModifiers': [{'ImprovementType': entity, 'ModifierID': modifier}],
        'ModifierArguments': [{'ModifierId': modifier, 'Name': 'Amount', 'Value': '1'},
                              {'ModifierId': modifier, 'Name': 'YieldType', 'Value': 'YIELD_PRODUCTION'}],
    }
    card = {'id': 'TECH_TEST', 'names': {}, 'summary': {}, 'rule': {'unlocks': [
        {'id': entity, 'entity_type': 'Improvements', 'source_ref': {'table': 'Improvements', 'row': 0}}]}}
    result = search({'tables': tables}, [card], filters=['production'])
    assert result['total'] == 1
    assert result['results'][0]['match_evidence']['production'][0]['via'] == entity


def test_native_petra_yield_vector_matches_each_positive_component():
    from civ_api import search
    card = {'id': 'TECH_MATHEMATICS', 'names': {}, 'summary': {}, 'rule': {'unlocks': [
        {'id': 'BUILDING_PETRA', 'entity_type': 'Buildings', 'source_ref': {'table': 'Buildings', 'row': 0}}]}}
    tables = {
        'BuildingModifiers': [{'BuildingType': 'BUILDING_PETRA', 'ModifierId': 'PETRA_YIELD_MODIFIER'}],
        'Modifiers': [{'ModifierId': 'PETRA_YIELD_MODIFIER', 'ModifierType': 'MODIFIER_CITY_PLOT_YIELDS_ADJUST_PLOT_YIELD'}],
        'ModifierArguments': [{'ModifierId': 'PETRA_YIELD_MODIFIER', 'Name': 'Amount', 'Value': '2,2,1'},
                              {'ModifierId': 'PETRA_YIELD_MODIFIER', 'Name': 'YieldType',
                               'Value': 'YIELD_FOOD,YIELD_GOLD,YIELD_PRODUCTION'}],
    }
    assert search({'tables': tables}, [card], filters=['food', 'gold', 'production'], match='all')['total'] == 1
    tables['ModifierArguments'][0]['Value'] = '2,-1,0'
    assert search({'tables': tables}, [card], filters=['food'])['total'] == 1
    assert search({'tables': tables}, [card], filters=['gold', 'production'])['total'] == 0


def test_government_slot_modifier_in_culture_system_does_not_imply_culture_yield():
    from civ_api import search
    modifier_type = 'MODIFIER_PLAYER_CULTURE_ADJUST_GOVERNMENT_SLOTS_MODIFIER'
    tables = {
        'BuildingModifiers': [{'BuildingType': 'BUILDING_ALHAMBRA', 'ModifierId': 'ALHAMBRA_GOVERNMENT_SLOT'}],
        'Modifiers': [{'ModifierId': 'ALHAMBRA_GOVERNMENT_SLOT', 'ModifierType': modifier_type}],
        'DynamicModifiers': [{'ModifierType': modifier_type, 'EffectType': 'EFFECT_ADJUST_PLAYER_GOVERNMENT_SLOT_TYPE'}],
        'ModifierArguments': [{'ModifierId': 'ALHAMBRA_GOVERNMENT_SLOT', 'Name': 'GovernmentSlotType', 'Value': 'SLOT_MILITARY'}],
    }
    card = {'id': 'TECH_CASTLES', 'names': {}, 'summary': {}, 'rule': {'unlocks': [
        {'id': 'BUILDING_ALHAMBRA', 'entity_type': 'Buildings'}]}}
    assert search({'tables': tables}, [card], filters=['culture'])['total'] == 0


def test_feudalism_and_replaceable_parts_report_conditional_farm_and_terrace_food():
    from civ_api import research_catalog
    from pathlib import Path
    for kind, ident, definition in [('civic', 'CIVIC_FEUDALISM', 'Terrace_MedievalAdjacency'),
                                    ('technology', 'TECH_REPLACEABLE_PARTS', 'Farms_MechanizedAdjacency')]:
        root = Path(__file__).resolve().parents[1] / 'civ6_knowledge'
        result = research_catalog.query(root, kind, query=ident, filters=['food'])
        row = next(item for item in result['results'] if item['id'] == ident)
        indices = [r['row'] for r in row['match_evidence']['food'] if r['table'] == 'Adjacency_YieldChanges']
        tables = json.loads((root / 'sources/snapshot.json').read_bytes())['tables']
        assert definition in {tables['Adjacency_YieldChanges'][i]['ID'] for i in indices}


def test_reveal_technology_retains_resource_tile_yield_evidence(committed_knowledge_root):
    from civ_api import research_catalog
    for tech, resource, tag in [('TECH_BRONZE_WORKING', 'RESOURCE_IRON', 'science'),
                                ('TECH_REFINING', 'RESOURCE_OIL', 'production')]:
        result = research_catalog.query(committed_knowledge_root, 'technology', query=tech, filters=[tag])
        evidence = [ref for item in result['results'] if item['id'] == tech
                    for ref in item['match_evidence'][tag]]
        assert any(ref['table'] == 'Resource_YieldChanges' and ref['via'] == resource for ref in evidence)


def test_oracle_presents_real_faith_yield_separately_from_patronage_currency(committed_knowledge_root):
    from civ_api import research_catalog
    root = committed_knowledge_root
    tables = json.loads((root / 'sources/snapshot.json').read_bytes())['tables']
    result = research_catalog.query(root, 'civic', query='CIVIC_MYSTICISM', filters=['faith'])
    oracle = [ref for item in result['results'] if item['id'] == 'CIVIC_MYSTICISM'
              for ref in item['match_evidence']['faith'] if ref.get('via') == 'BUILDING_ORACLE']
    facts = [tables[ref['table']][ref['row']] for ref in oracle]
    assert any(fact.get('YieldType') == 'YIELD_FAITH' and fact.get('YieldChange') == 1 for fact in facts)
    assert all(fact.get('ModifierId') != 'ORACLE_PATRONAGE_FAITH_DISCOUNT' for fact in facts)
