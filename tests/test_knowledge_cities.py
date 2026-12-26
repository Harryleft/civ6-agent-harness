from collections import Counter
import json

from test_knowledge_mcp import session_run
from test_server import FakeGameState


def installed_cards(root):
    return {
        card['id']: card
        for topic in ('economy', 'districts', 'victory')
        for card in json.loads((root / 'rules' / f'{topic}.json').read_bytes())['cards']
        if card['summary'].get('source_scope') == 'installed_definition_catalog'
    }


def records(card, table):
    return [r['facts'] for r in card['rule']['related_records'] if r['table'] == table]


def test_city_catalog_separates_regular_definitions_and_cached_rows(committed_knowledge_root):
    cards = installed_cards(committed_knowledge_root)
    snapshot = json.loads((committed_knowledge_root / 'sources/snapshot.json').read_bytes())
    tables = snapshot['tables']
    assert Counter(card['summary']['entity_type'] for card in cards.values()) == {
        'Buildings': 27, 'Improvements': 16, 'Districts': 8, 'Projects': 4,
    }
    assert not cards.keys() & {'BUILDING_ALCHEMICAL_SOCIETY', 'PROJECT_CONVERT_ZOMBIES_SCIENCE',
                              'IMPROVEMENT_METEOR_GOODY', 'DISTRICT_WALLED_QUARTER'}
    for ident, card in cards.items():
        table = card['summary']['entity_type']
        key = table[:-1] + 'Type'
        assert ident not in {row[key] for row in tables[table]}
        assert card['rule']['facts'][key] == ident
        assert not card['summary']['name_fallbacks']
        for data in (card['rule'], card['summary']):
            assert data['source_scope'] == 'installed_definition_catalog'
            for field in ('conditions_evaluated', 'ownership_verified', 'activation_verified', 'applied'):
                assert data[field] is False
        for ref in card['source_refs']:
            if ref['table'] == 'InstalledRuleRows':
                source = tables[ref['table']][ref['row']]
                assert 'scenario' not in source['path'].lower() and '_mode' not in source['path'].lower()
        assert all(record['source_ref'] in card['source_refs'] for record in card['rule']['related_records'])
        if table == 'Improvements':
            assert records(card, 'Improvement_ValidBuildUnits')
    for ident, owner, rate in [
        ('PROJECT_LIJIA_FAITH', 'LEADER_YONGLE', '50'), ('PROJECT_LIJIA_FOOD', 'LEADER_YONGLE', '50'),
        ('PROJECT_LIJIA_GOLD', 'LEADER_YONGLE', '100'), ('PROJECT_COURT_FESTIVAL', 'LEADER_CATHERINE_DE_MEDICI_ALT', None),
    ]:
        assert owner in {r['target'] for r in cards[ident]['relations']}
        if rate:
            assert records(cards[ident], 'Project_YieldConversions')[0]['PercentOfProductionRate'] == rate


def test_expansion2_overrides_and_deletions_do_not_leak_into_regular_rules(committed_knowledge_root):
    cards = installed_cards(committed_knowledge_root)
    bio = cards['BUILDING_BIOSPHERE']
    assert not records(bio, 'Building_YieldChanges')
    assert {r['ModifierId'] for r in records(bio, 'BuildingModifiers')} == {
        'BIOSPHERE_GREEN_ENERGY_TOURISM', 'BIOSPHERE_MODIFIED_FREE_POWER',
        'BIOSPHERE_ADJUST_APPEAL_MARSH', 'BIOSPHERE_ADJUST_APPEAL_RAINFOREST',
    }
    station = cards['BUILDING_AMUNDSEN_SCOTT_RESEARCH_STATION']
    assert {r['id'] for r in station['rule']['prerequisites']} == {'CIVIC_RAPID_DEPLOYMENT', 'BUILDING_RESEARCH_LAB'}
    prasat = cards['BUILDING_PRASAT']
    assert records(prasat, 'Building_GreatWorks')[0]['NumSlots'] == '1'
    assert records(prasat, 'Building_YieldChanges')[0]['YieldChange'] == '6'
    assert [r['ModifierId'] for r in records(prasat, 'BuildingModifiers')] == ['PRASAT_CULTURE_POPULATION']
    assert records(cards['BUILDING_SUKIENNICE'], 'Building_YieldChanges')[0]['YieldChange'] == '2'
    assert cards['IMPROVEMENT_ALCAZAR']['rule']['facts']['YieldFromAppealPercent'] == '50'
    monastery = cards['IMPROVEMENT_MONASTERY']['rule']['facts']
    assert (monastery['Housing'], monastery['TilesRequired']) == ('2', '2')


def test_observed_city_ids_are_searchable_readable_and_unverified(monkeypatch, committed_knowledge_root):
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(committed_knowledge_root))

    async def scenario(session):
        async def invoke(tool, **arguments):
            response = await session.call_tool(tool, arguments)
            data = json.loads(response.content[0].text)
            assert data['status'] == 'found'
            assert data['applicability']['action_applicability'] == 'unverified'
            return data

        for text, ident in [('外交区', 'DISTRICT_DIPLOMATIC_QUARTER'), ('领事馆', 'BUILDING_CONSULATE'),
                            ('外交办', 'BUILDING_CHANCERY'), ('自由女神像', 'BUILDING_STATUE_LIBERTY'),
                            ('大庄园', 'IMPROVEMENT_HACIENDA'), ('甘榜屋', 'IMPROVEMENT_KAMPUNG')]:
            page = await invoke('search_knowledge', query=text, limit=1)
            assert page['results'][0]['id'] == ident
            assert page['results'][0]['summary']['source_scope'] == 'installed_definition_catalog'
            card = await invoke('get_knowledge', entry_id=ident, level='brief')
            section = await invoke('get_knowledge', entry_id=ident, level='rule', section='facts')
            assert section['source_scope'] == 'installed_definition_catalog'
            assert card['rule']['facts'] == section['value']
            assert section['full_rule']['card_sha256'] == card['encoding']['card_sha256']
        assert section['value']['AdjacentSeaResource'] == 'true'
        prereqs = await invoke('get_knowledge', entry_id='BUILDING_CHANCERY', level='rule', section='prerequisites')
        assert {r['id'] for r in prereqs['value']} == {'DISTRICT_DIPLOMATIC_QUARTER', 'BUILDING_CONSULATE', 'CIVIC_DIPLOMATIC_SERVICE'}
        district = await invoke('get_knowledge', entry_id='DISTRICT_DIPLOMATIC_QUARTER', level='rule')
        modifiers = {r['ModifierId'] for r in records(district, 'DistrictModifiers')}
        assert 'DIPLOMATIC_QUARTER_DELEGATION_FAVOR' in modifiers
        assert 'DIPLOMATIC_QUARTER_DELEGATION_CULTURE' not in modifiers
        statue = await invoke('get_knowledge', entry_id='BUILDING_STATUE_LIBERTY', level='rule')
        assert 'STATUELIBERTY_GRANTSETTLERS' not in str(statue['rule'])
        assert any(r['ModifierId'] == 'STATUELIBERTY_DIPLOVP' and r['Value'] == '4' for r in records(statue, 'ModifierArguments'))
        evidence = await invoke('get_knowledge', entry_id='BUILDING_STATUE_LIBERTY', level='evidence')
        assert evidence['applied'] is False
        assert all(r['source_scope'] == 'installed_definition_catalog' for r in evidence['evidence'])
        assert any(r['facts']['operation'] == 'Delete' and r['facts']['facts']['ModifierId'] == 'STATUELIBERTY_GRANTSETTLERS'
                   for r in evidence['evidence'])

    session_run(monkeypatch, FakeGameState(), scenario)
