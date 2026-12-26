from collections import defaultdict
from functools import lru_cache
import xml.etree.ElementTree as ET


PRIMARY = {
    'Buildings': ('economy', 'BuildingType'),
    'Districts': ('districts', 'DistrictType'),
    'Improvements': ('economy', 'ImprovementType'),
    'Projects': ('victory', 'ProjectType'),
}
SUPPLEMENT = {
    'Projects', 'ProjectCompletionModifiers', 'Project_YieldConversions', 'BuildingPrereqs',
    'Building_GreatWorks', 'Building_ValidTerrains', 'Building_RequiredFeatures',
    'Building_GreatPersonPoints', 'Building_TourismBombs_XP2', 'MutuallyExclusiveBuildings',
    'DistrictModifiers', 'Districts_XP2', 'District_Adjacencies', 'District_CitizenYieldChanges',
    'District_TradeRouteYields', 'District_ValidTerrains', 'District_GreatPersonPoints',
    'MutuallyExclusiveDistricts', 'Adjacent_AppealYieldChanges', 'AppealHousingChanges',
    'Improvements_XP2', 'Improvement_BonusYieldChanges', 'Improvement_ValidBuildUnits',
    'Improvement_ValidTerrains', 'Improvement_ValidFeatures', 'Improvement_ValidAdjacentTerrains',
    'Improvement_Adjacencies', 'Improvement_Tourism', 'Adjacency_YieldChanges',
}
DIRECT = SUPPLEMENT | PRIMARY.keys() | {
    'BuildingModifiers', 'ImprovementModifiers', 'Building_YieldChanges', 'Improvement_YieldChanges',
    'BuildingReplaces', 'DistrictReplaces',
}
OWNER = ('BuildingType', 'ImprovementType', 'DistrictType', 'ProjectType', 'Building', 'District',
         'CivUniqueDistrictType', 'CivUniqueBuildingType')
SCOPE = 'installed_definition_catalog'
BOUNDARY = {'source_scope': SCOPE, 'applied': False, 'conditions_evaluated': False,
            'ownership_verified': False, 'activation_verified': False,
            'applicability': 'RULESET_EXPANSION_2_xml_projection; current_session_and_action_unverified'}


@lru_cache(maxsize=256)
def expansion2_criteria(xml):
    if not xml:
        return False
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('invalid installed XML criteria') from exc
    if root.find('GameModeInUse') is not None:
        return False
    rulesets = root.findtext('RuleSetInUse')
    if rulesets:
        return 'RULESET_EXPANSION_2' in (value.strip() for value in rulesets.split(','))
    return root.findtext('GameCoreInUse') == 'Expansion2' or any(
        'Expansion2_Players::' in (node.text or '') for node in root.findall('LeaderPlayable'))


def regular(row):
    context = (row.get('path', '') + ' ' + (row.get('criteria') or '')).lower()
    return 'scenario' not in context and '_mode' not in context and expansion2_criteria(row.get('criteria_definition'))


def candidate_ids(rows, tables):
    cached = {row[key] for table, (_, key) in PRIMARY.items() for row in tables.get(table, [])}
    return {
        row['facts'][PRIMARY[row['table']][1]]
        for row in rows if row['table'] in PRIMARY and row['operation'] == 'Row' and regular(row)
        and (row['table'] != 'Improvements' or row['facts'].get('Buildable') in ('true', '1'))
    } - cached


def supplement(rows, extra, tables):
    ids = candidate_ids(rows + extra, tables)
    direct = [row for row in extra if regular(row) and any(
        row['facts'].get(key) in ids or row['where'].get(key) in ids for key in OWNER)]
    adjacency = {row['facts']['YieldChangeId'] for row in direct if 'YieldChangeId' in row['facts']}
    return direct + [row for row in extra if row['table'] == 'Adjacency_YieldChanges'
                     and row['facts'].get('ID') in adjacency and regular(row)]


def projection(rows, ids):
    changes = defaultdict(list)
    links = defaultdict(list)
    for i, row in enumerate(rows):
        if not regular(row):
            continue
        table, facts = row['table'], row['facts']
        if table in DIRECT and row['operation'] in ('Update', 'Delete'):
            where = row['where'] if row['operation'] == 'Update' else facts
            if where:
                changes[table].append((i, where))
        elif row['operation'] == 'Row':
            if table in DIRECT:
                for owner in dict.fromkeys(facts.get(key) for key in OWNER):
                    if owner in ids:
                        links[owner].append(i)
            for key in ('ID', 'TraitType', 'ModifierId', 'Value'):
                if key in facts:
                    links[table, key, facts[key]].append(i)
    for ident in sorted(ids):
        live, sources = [], []
        for index in sorted(links[ident], key=lambda i: rows[i]['table'] not in PRIMARY):
            table = rows[index]['table']
            facts = rows[index]['facts'].copy()
            sources.append(index)
            ref = index
            for patch, where in changes[table]:
                if all(facts.get(key) == value for key, value in where.items()):
                    sources.append(patch)
                    if rows[patch]['operation'] == 'Delete':
                        break
                    facts.update(rows[patch]['facts'])
                    ref = patch
            else:
                live.append((table, facts, ref))
        definitions = [entry for entry in live if entry[0] in PRIMARY]
        if len(definitions) != 1:
            raise ValueError('ambiguous installed city definition: ' + ident)
        definition, = definitions
        live.remove(definition)
        if definition[0] == 'Projects':
            for arg in links['ModifierArguments', 'Value', ident]:
                modifier = rows[arg]['facts']['ModifierId']
                for grant in links['TraitModifiers', 'ModifierId', modifier]:
                    live.append(('TraitModifiers', rows[grant]['facts'], grant))
        for _, data, _ in [definition, *live]:
            if trait := data.get('TraitType'):
                for owner in ('CivilizationTraits', 'LeaderTraits'):
                    for target in links[owner, 'TraitType', trait]:
                        live.append((owner, rows[target]['facts'], target))
            if modifier := data.get('ModifierId'):
                for link in ('Modifiers', 'ModifierArguments'):
                    for target in links[link, 'ModifierId', modifier]:
                        live.append((link, rows[target]['facts'], target))
            if adjacent := data.get('YieldChangeId'):
                for target in links['Adjacency_YieldChanges', 'ID', adjacent]:
                    live.append(('Adjacency_YieldChanges', rows[target]['facts'], target))
        yield ident, definition, live, sources


def installed_cities(snapshot, topics, cards, names, name_fallbacks):
    tables = snapshot['tables']
    rows = tables.get('InstalledRuleRows', [])
    if snapshot['profile']['ruleset'] != 'RULESET_EXPANSION_2' or not any(r['table'] in SUPPLEMENT for r in rows):
        return
    ids = candidate_ids(rows, tables)
    cached = {row['ID']: (i, row) for i, row in enumerate(tables['Adjacency_YieldChanges'])}
    paths = {entry['path'] for entry in snapshot['sources'] if len(entry.get('sha256', '')) == 64}
    for ident, (table, facts, _), related, sources in projection(rows, ids):
        topic = PRIMARY[table][0]
        if topic not in topics or ident in cards:
            continue
        refs, records, prerequisites, relations, adjacencies = [], [], [], [], []

        def attach(i, origin='InstalledRuleRows'):
            if origin == 'InstalledRuleRows' and (rows[i]['path'] not in paths or rows[i]['manifest'] not in paths):
                raise ValueError('unbound installed city source: ' + ident)
            ref = {'table': origin, 'row': i}
            if ref not in refs:
                refs.append(ref)
            return ref

        def link(kind, target, ref):
            relations.append({'type': kind, 'target': target, 'source_ref': ref,
                              'coverage': 'internal' if target in cards or target in ids else 'external'})

        for i in sources:
            attach(i)
        for field in ('PrereqTech', 'PrereqCivic', 'PrereqDistrict', 'PrereqResource', 'RequiredBuilding'):
            if target := facts.get(field):
                origin = next(i for i in reversed(sources) if rows[i]['table'] == table and rows[i]['facts'].get(field) == target)
                ref = attach(origin)
                prerequisites.append({'id': target, 'source_ref': ref})
                link('prerequisite', target, ref)
        for name, data, i in related:
            ref = attach(i)
            records.append({'table': name, 'source_ref': ref, 'facts': data, 'source_scope': SCOPE})
            if target := data.get('PrereqBuilding'):
                prerequisites.append({'id': target, 'source_ref': ref})
                link('prerequisite', target, ref)
            for field in ('CivilizationType', 'LeaderType', 'ReplacesBuildingType', 'ReplacesDistrictType',
                          'MutuallyExclusiveBuilding', 'MutuallyExclusiveDistrict', 'UnitType'):
                if target := data.get(field):
                    link(field, target, ref)
            if name == 'Adjacency_YieldChanges':
                adjacencies.append({'id': data['ID'], 'facts': data, 'source_ref': ref, 'source_scope': SCOPE})
        known = {item['id'] for item in adjacencies}
        for _, data, _ in related:
            target = data.get('YieldChangeId')
            if target and target not in known and target in cached:
                row, value = cached[target]
                adjacencies.append({'id': target, 'facts': value, 'source_ref': attach(row, 'Adjacency_YieldChanges'),
                                    'source_scope': 'cached_reference_only'})
        tag = facts['Name']
        localized = {key: names(snapshot, value, value) for key, value in facts.items() if value.startswith('LOC_')}
        card = {
            'id': ident, 'topic': topic, 'names': names(snapshot, tag, ident),
            'summary': {**BOUNDARY, 'entity_type': table, 'name_fallbacks': name_fallbacks(snapshot, tag),
                        'description': names(snapshot, facts.get('Description'), '')['zh_Hans_CN']},
            'rule': {**BOUNDARY, 'facts': facts, 'localized_fields': localized, 'prerequisites': prerequisites,
                     'related_records': records, 'adjacencies': adjacencies,
                     'limitations': ['按常规风云变幻安装定义及匹配的 XML Update／Delete 推导，保留 XML 字符串；未模拟载入、SQL、脚本或完整修正链。',
                                     '不含情景和可选模式。证据含覆盖前和删除的行，缓存相邻定义仅作参考。'],
                     'current_facts_needed': ['本局规则集、模式、包启用情况及文明或领袖特性',
                                              '城市或执行单位、地块、实际费用与原生许可']},
            'relations': relations, 'source_refs': refs,
        }
        topics[topic].append(card)
        cards[ident] = card
    for card in topics.get('civilizations', ()):
        for relation in card['relations']:
            if relation['target'] in ids and relation['target'] in cards:
                relation['coverage'] = 'internal'
