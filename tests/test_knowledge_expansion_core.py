"""Public commands for standalone topic definitions, isolated from game files."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

from test_knowledge_queries import snapshot

ROOT = Path(__file__).resolve().parents[1] / 'civ6_knowledge'


def stage(tmp_path):
    distribution = tmp_path / 'distribution'
    shutil.copytree(ROOT, distribution, ignore=shutil.ignore_patterns('*.json', '__pycache__'))
    definition = {'schema_version': 1, 'topic': 'economy', 'cards': [{
        'id': 'MECHANIC_ECONOMY_FOOD', 'names': {'zh_Hans_CN': '食物与成长', 'en_US': 'Food and growth'},
        'summary': '食物机制示例', 'conditions': ['有效食物需读取本局。'],
        'source_selectors': [{'table': 'Yields', 'key': 'YieldType', 'value': 'YIELD_FOOD'}],
        'related': ['YIELD_FOOD'], 'current_facts_needed': ['城市食物盈余'], 'limitations': [],
    }]}
    (distribution / 'topics/economy.json').write_text(json.dumps(definition))
    (distribution / 'topics/economy.md').write_text('# 经济\n')
    data = snapshot()
    data['tables'].update({'Yields': [{'YieldType': 'YIELD_FOOD', 'Name': 'LOC_FOOD'}], 'Buildings': []})
    data['localization']['LOC_FOOD'] = {'zh_Hans_CN': '食物', 'en_US': 'Food'}
    source = tmp_path / 'source.json';source.write_text(json.dumps(data))
    return distribution, source


def run(script, *args):
    result = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True)
    return result, json.loads(result.stdout)


def test_curated_mechanism_and_source_facts_are_disclosed_separately(tmp_path):
    dist, source = stage(tmp_path);output = tmp_path / 'output'
    result, _ = run(dist / 'build.py', '--source', str(source), '--output', str(output))
    assert result.returncode == 0
    result, card = run(output / 'query.py', 'show', 'MECHANIC_ECONOMY_FOOD', '--level', 'rule')
    assert result.returncode == 0
    assert card['rule']['conditions'] == [{'interpretation': '有效食物需读取本局。'}]
    assert card['rule']['related_records'][0]['facts']['YieldType'] == 'YIELD_FOOD'
    assert card['relations'][0]['coverage'] == 'internal'
    result, search = run(output / 'query.py', 'search', '食物', '--topic', 'economy')
    assert result.returncode == 0 and search['total'] == 2
    assert all('rule' not in c for c in search['results'])
    assert run(output / 'query.py', 'validate')[1]['status'] == 'valid'


def test_snapshot_named_entities_have_queryable_cards(committed_knowledge_root):
    root = committed_knowledge_root
    tables = json.loads((root / 'sources/snapshot.json').read_bytes())['tables']
    cards = {
        card['id']: card
        for path in (root / 'rules').glob('*.json')
        for card in json.loads(path.read_bytes())['cards']
    }
    # Civilopedia pages are navigation records, with section-scoped page IDs.
    named = {table for table, rows in tables.items() if table != 'CivilopediaPages'
             and any(str(row.get('Name', '')).startswith('LOC_') for row in rows)}
    named.update(('CommemorationTypes', 'UnitCommands', 'UnitOperations',
                  'GreatWorkSlotTypes', 'DiplomaticVisibilitySources', 'ProposalBlockers'))
    primary_rows = {(card['source_refs'][0]['table'], card['source_refs'][0]['row']): card
                    for card in cards.values() if card['summary']['entity_type'] in named}
    for table in named:
        for index, row in enumerate(tables[table]):
            assert primary_rows[table, index]['rule']['facts'] == row, (table, index)
    for term, ident in [('科研同盟', 'ALLIANCE_RESEARCH'), ('梁', 'GOVERNOR_THE_BUILDER'), ('漫天繁星', 'COMMEMORATION_AERONAUTICAL'),
                        ('克拉拉·舒曼', 'GREAT_PERSON_INDIVIDUAL_CLARA_SCHUMANN')]:
        result, payload = run(root / 'query.py', 'search', term, '--limit', '1')
        assert result.returncode == 0 and payload['results'][0]['id'] == ident
    records = cards['IMPROVEMENT_FARM']['rule']['related_records']
    discussion = cards['WC_EMERGENCY_CITY_STATE']
    assert any(r['target'] == 'EMERGENCY_CAPTURE_CITY_STATE' and r['coverage'] == 'internal'
               for r in discussion['relations'])
    result, payload = run(root / 'query.py', 'search', '城邦紧急状况', '--topic', 'congress', '--limit', '5')
    assert result.returncode == 0 and 'EMERGENCY_CAPTURE_CITY_STATE' in [r['id'] for r in payload['results']]
    assert any(r['facts'].get('UnitType') == 'UNIT_BUILDER' and
               r['source_ref']['table'] == 'Improvement_ValidBuildUnits' for r in records)


def test_explicit_native_district_and_era_requirements_reach_entity_prerequisites(committed_knowledge_root):
    root = committed_knowledge_root
    for topic, table, field in [('economy', 'Buildings', 'PrereqDistrict'), ('combat', 'Units', 'PrereqDistrict'),
                                ('combat', 'Routes', 'PrereqEra')]:
        document = json.loads((root / 'rules' / (topic + '.json')).read_bytes())
        applicable = [card for card in document['cards'] if card['summary']['entity_type'] == table
                      and card['rule']['facts'].get(field)]
        assert applicable
        for card in applicable:
            target = card['rule']['facts'][field]
            origin = 'InstalledRuleRows' if card['summary'].get('source_scope') == 'installed_definition_catalog' else table
            assert any(item['id'] == target and item['source_ref']['table'] == origin
                       for item in card['rule']['prerequisites'])


def test_promotion_branches_distinguish_predecessors_from_future_choices(committed_knowledge_root):
    tables = json.loads((committed_knowledge_root / 'sources/snapshot.json').read_bytes())['tables']
    for topic, table, entity, prerequisite in [
        ('combat', 'UnitPromotionPrereqs', 'UnitPromotion', 'PrereqUnitPromotion'),
        ('economy', 'GovernorPromotionPrereqs', 'GovernorPromotionType', 'PrereqGovernorPromotion'),
    ]:
        document = json.loads((committed_knowledge_root / 'rules' / (topic + '.json')).read_bytes())
        cards = {c['id']: c for c in document['cards']}
        for index, row in enumerate(tables[table]):
            ref = {'table': table, 'row': index}
            card, predecessor = cards[row[entity]], cards[row[prerequisite]]
            assert {'id': predecessor['id'], 'source_ref': ref} in card['rule']['prerequisites']
            assert any(r['type'] == 'enables_promotion' and r['target'] == card['id'] and r['source_ref'] == ref
                       for r in predecessor['relations'])
