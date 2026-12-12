"""Civilization abilities through portable build/query and isolated capture inputs."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from test_knowledge_queries import snapshot
from test_knowledge_capture import setup_inputs, capture

ROOT = Path(__file__).resolve().parents[1] / 'civ6_knowledge'


def fixture():
    data = snapshot()
    data['knowledge_topics'] = ['civics', 'technologies', 'districts', 'congress', 'civilizations']
    data['tables'].update({
        'Civilizations': [{'CivilizationType': 'CIVILIZATION_TEST', 'Name': 'LOC_CIV'},
                          {'CivilizationType': 'CIVILIZATION_OTHER', 'Name': 'LOC_OTHER'}],
        'Leaders': [{'LeaderType': 'LEADER_BASE', 'Name': 'LOC_LEADER'},
                    {'LeaderType': 'LEADER_VARIANT', 'Name': 'LOC_LEADER', 'InheritFrom': 'LEADER_BASE'},
                    {'LeaderType': 'LEADER_OTHER', 'Name': 'LOC_OTHER'}],
        'Traits': [{'TraitType': 'TRAIT_CIV', 'Name': 'LOC_ABILITY', 'Description': 'LOC_DESC'},
                   {'TraitType': 'TRAIT_BASE', 'Name': 'LOC_BASE'},
                   {'TraitType': 'TRAIT_VARIANT', 'Name': 'LOC_VARIANT'},
                   {'TraitType': 'TRAIT_OTHER', 'Name': 'LOC_OTHER'}],
        'CivilizationLeaders': [{'CivilizationType': 'CIVILIZATION_TEST', 'LeaderType': 'LEADER_BASE'},
                                {'CivilizationType': 'CIVILIZATION_TEST', 'LeaderType': 'LEADER_VARIANT'},
                                {'CivilizationType': 'CIVILIZATION_OTHER', 'LeaderType': 'LEADER_OTHER'}],
        'CivilizationTraits': [{'CivilizationType': 'CIVILIZATION_TEST', 'TraitType': 'TRAIT_CIV'}],
        'LeaderTraits': [{'LeaderType': 'LEADER_BASE', 'TraitType': 'TRAIT_BASE'},
                         {'LeaderType': 'LEADER_VARIANT', 'TraitType': 'TRAIT_VARIANT'},
                         {'LeaderType': 'LEADER_OTHER', 'TraitType': 'TRAIT_OTHER'}],
        'TraitModifiers': [{'TraitType': 'TRAIT_CIV', 'ModifierId': 'MOD_NEGATIVE'},
                           {'TraitType': 'TRAIT_BASE', 'ModifierId': 'MOD_BASE'},
                           {'TraitType': 'TRAIT_OTHER', 'ModifierId': 'MOD_OTHER'}],
        'Modifiers': [{'ModifierId': 'MOD_NEGATIVE', 'ModifierType': 'MODIFIER_YIELD', 'SubjectRequirementSetId': 'REQSET_RIVER'},
                      {'ModifierId': 'MOD_BASE', 'ModifierType': 'MODIFIER_YIELD'},
                      {'ModifierId': 'MOD_OTHER', 'ModifierType': 'MODIFIER_YIELD'}],
        'ModifierArguments': [{'ModifierId': 'MOD_NEGATIVE', 'Name': 'Amount', 'Value': '-50'},
                              {'ModifierId': 'MOD_BASE', 'Name': 'Amount', 'Value': '1'},
                              {'ModifierId': 'MOD_OTHER', 'Name': 'Amount', 'Value': '999'}],
        'DynamicModifiers': [{'ModifierType': 'MODIFIER_YIELD', 'EffectType': 'EFFECT_ADJUST_YIELD'}],
        'RequirementSets': [{'RequirementSetId': 'REQSET_RIVER', 'RequirementSetType': 'REQUIREMENTSET_TEST_ALL'}],
        'RequirementSetRequirements': [{'RequirementSetId': 'REQSET_RIVER', 'RequirementId': 'REQ_RIVER'}],
        'Requirements': [{'RequirementId': 'REQ_RIVER', 'RequirementType': 'REQUIREMENT_PLOT_ADJACENT_TO_RIVER'}],
        'Units': [{'UnitType': 'UNIT_UNIQUE', 'Name': 'LOC_UNIT', 'TraitType': 'TRAIT_BASE', 'PrereqTech': 'TECH_WRITING'}],
        'Buildings': [{'BuildingType': 'BUILDING_UNIQUE', 'Name': 'LOC_BUILDING', 'TraitType': 'TRAIT_CIV', 'PrereqTech': 'TECH_POTTERY'}],
        'Improvements': [{'ImprovementType': 'IMPROVEMENT_UNIQUE', 'Name': 'LOC_IMPROVEMENT', 'TraitType': 'TRAIT_CIV', 'PrereqCivic': 'CIVIC_CODE_OF_LAWS'}],
        'UnitReplaces': [{'CivUniqueUnitType': 'UNIT_UNIQUE', 'ReplacesUnitType': 'UNIT_BASE'}],
        'BuildingReplaces': [{'CivUniqueBuildingType': 'BUILDING_UNIQUE', 'ReplacesBuildingType': 'BUILDING_BASE'}],
        'DistrictReplaces': [{'CivUniqueDistrictType': 'DISTRICT_CAMPUS', 'ReplacesDistrictType': 'DISTRICT_BASE'}],
    })
    data['tables']['Districts'][0]['TraitType'] = 'TRAIT_CIV'
    data['localization'].update({'LOC_CIV': {'zh_Hans_CN': '样本文明', 'en_US': 'Sample Civilization'},
                                 'LOC_LEADER': {'zh_Hans_CN': '同名领袖', 'en_US': 'Same Name'},
                                 'LOC_ABILITY': {'zh_Hans_CN': '样本能力', 'en_US': 'Sample Ability'},
                                 'LOC_DESC': {'zh_Hans_CN': '满足河流条件时科研减少50%。'}})
    return data


def build(tmp_path, data=None, ok=True):
    distribution = tmp_path / 'distribution'
    if not distribution.exists():
        shutil.copytree(ROOT, distribution, ignore=shutil.ignore_patterns('*.json', '__pycache__'))
        (distribution / 'topics/civilizations.json').write_text(json.dumps({'schema_version': 1, 'topic': 'civilizations', 'cards': []}))
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(data or fixture()))
    result = subprocess.run([sys.executable, '-B', str(distribution / 'build.py'), '--source', str(source), '--output', str(tmp_path / 'knowledge')], text=True, capture_output=True)
    assert result.returncode == (0 if ok else 2), result.stdout + result.stderr
    return tmp_path / 'knowledge' if ok else json.loads(result.stdout)


def query(root, *args):
    result = subprocess.run([sys.executable, '-B', str(root / 'query.py'), '--root', str(root), *args], text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize('fault, expected', [
    ('cycle', 'inheritance cycle'), ('missing_parent', 'missing inherited leader'),
    ('missing_trait', 'dangling trait ownership'), ('missing_leader', 'dangling civilization leader'),
    ('missing_table', 'missing civilization relationship table'),
])
def test_invalid_ownership_or_inheritance_never_silently_produces_abilities(tmp_path, fault, expected):
    data = fixture()
    if fault == 'cycle':
        data['tables']['Leaders'][0]['InheritFrom'] = 'LEADER_VARIANT'
    elif fault == 'missing_parent':
        data['tables']['Leaders'][0]['InheritFrom'] = 'LEADER_ABSENT'
    elif fault == 'missing_trait':
        data['tables']['LeaderTraits'][0]['TraitType'] = 'TRAIT_ABSENT'
    elif fault == 'missing_leader':
        data['tables']['CivilizationLeaders'][0]['LeaderType'] = 'LEADER_ABSENT'
    else:
        del data['tables']['LeaderTraits']
    assert expected in build(tmp_path, data, ok=False)['error']
    assert not (tmp_path / 'knowledge').exists()


def installed_fixture():
    data = fixture()
    context = {'package': 'sample-pack', 'manifest': 'game/Sample.modinfo', 'path': 'game/Data.xml',
               'action': 'data', 'criteria': 'sample', 'criteria_definition': '<Criteria><RuleSetInUse>RULESET_EXPANSION_2</RuleSetInUse></Criteria>',
               'scope': 'installed_definition_catalog', 'operation': 'Row', 'row': 0, 'where': {}}
    records = [
        ('Civilizations', {'CivilizationType': 'CIVILIZATION_INSTALLED', 'Name': 'LOC_INSTALLED'}),
        ('Leaders', {'LeaderType': 'LEADER_INSTALLED', 'Name': 'LOC_INSTALL_LEADER', 'InheritFrom': 'LEADER_BASE'}),
        ('Traits', {'TraitType': 'TRAIT_INSTALLED', 'Name': 'LOC_INSTALL_TRAIT', 'Description': 'LOC_INSTALL_DESC'}),
        ('CivilizationLeaders', {'CivilizationType': 'CIVILIZATION_INSTALLED', 'LeaderType': 'LEADER_INSTALLED'}),
        ('CivilizationTraits', {'CivilizationType': 'CIVILIZATION_INSTALLED', 'TraitType': 'TRAIT_INSTALLED'}),
        ('LeaderTraits', {'LeaderType': 'LEADER_INSTALLED', 'TraitType': 'TRAIT_INSTALLED'}),
        ('TraitModifiers', {'TraitType': 'TRAIT_INSTALLED', 'ModifierId': 'MOD_INSTALLED'}),
        ('Modifiers', {'ModifierId': 'MOD_INSTALLED', 'ModifierType': 'MODIFIER_YIELD'}),
        ('ModifierArguments', {'ModifierId': 'MOD_INSTALLED', 'Name': 'Amount', 'Value': '-50'}),
        ('Buildings', {'BuildingType': 'BUILDING_INSTALLED', 'Name': 'LOC_BUILDING', 'TraitType': 'TRAIT_INSTALLED', 'PrereqTech': 'TECH_WRITING'}),
        ('BuildingReplaces', {'CivUniqueBuildingType': 'BUILDING_INSTALLED', 'ReplacesBuildingType': 'BUILDING_BASE'}),
    ]
    data['tables']['InstalledRuleRows'] = [context | {'table': table, 'facts': facts} for table, facts in records]
    data['localization'].update({'LOC_INSTALLED': {'zh_Hans_CN': '安装文明', 'en_US': 'Installed Civilization'},
                                 'LOC_INSTALL_TRAIT': {'zh_Hans_CN': '安装能力'},
                                 'LOC_INSTALL_LEADER': {'en_US': 'Installed Leader'}})
    return data


def test_installed_inheritance_labels_cache_references_as_unapplied_context(tmp_path):
    root = build(tmp_path, installed_fixture())
    leader = query(root, 'show', 'LEADER_INSTALLED', '--level', 'rule')
    assert {item['id'] for item in leader['rule']['traits']} == {'TRAIT_INSTALLED', 'TRAIT_BASE'}
    evidence = query(root, 'show', 'LEADER_INSTALLED', '--level', 'evidence')
    cache_rows = [row for row in evidence['evidence'] if row['source_ref']['table'] != 'InstalledRuleRows']
    assert cache_rows and all(row['source_scope'] == 'cached_reference_only' for row in cache_rows)
    installed_rows = [row for row in evidence['evidence'] if row['source_ref']['table'] == 'InstalledRuleRows']
    assert all(row['source_scope'] == 'installed_definition_catalog' for row in installed_rows)


def installed_unit_ability_fixture():
    data = installed_fixture()
    context = data['tables']['InstalledRuleRows'][0]
    records = [
        ('Units', {'UnitType': 'UNIT_INSTALLED', 'Name': 'LOC_UNIT', 'TraitType': 'TRAIT_INSTALLED'}),
        ('TypeTags', {'Type': 'UNIT_INSTALLED', 'Tag': 'CLASS_INSTALLED'}),
        ('TypeTags', {'Type': 'ABILITY_INSTALLED', 'Tag': 'CLASS_INSTALLED'}),
        ('TypeTags', {'Type': 'UNIT_OTHER_INSTALLED', 'Tag': 'CLASS_INSTALLED'}),
        ('UnitAbilities', {'UnitAbilityType': 'ABILITY_INSTALLED', 'Name': 'LOC_INSTALL_ABILITY', 'Inactive': '1'}),
        ('UnitAbilityModifiers', {'UnitAbilityType': 'ABILITY_INSTALLED', 'ModifierId': 'MOD_INSTALLED_ABILITY'}),
        ('TraitModifiers', {'TraitType': 'TRAIT_INSTALLED', 'ModifierId': 'MOD_GRANT_INSTALLED_ABILITY'}),
        ('Modifiers', {'ModifierId': 'MOD_GRANT_INSTALLED_ABILITY', 'ModifierType': 'MODIFIER_YIELD', 'SubjectRequirementSetId': 'REQSET_RIVER'}),
        ('ModifierArguments', {'ModifierId': 'MOD_GRANT_INSTALLED_ABILITY', 'Name': 'AbilityType', 'Value': 'ABILITY_INSTALLED'}),
        ('Modifiers', {'ModifierId': 'MOD_INSTALLED_ABILITY', 'ModifierType': 'MODIFIER_YIELD', 'SubjectRequirementSetId': 'REQSET_RIVER'}),
        ('ModifierArguments', {'ModifierId': 'MOD_INSTALLED_ABILITY', 'Name': 'Amount', 'Value': '17'}),
    ]
    data['tables']['InstalledRuleRows'] += [context | {'table': table, 'facts': facts} for table, facts in records]
    data['tables']['InstalledRuleRows'] += [context | {'package': 'unrelated-pack', 'table': table, 'facts': facts} for table, facts in [
        ('TypeTags', {'Type': 'ABILITY_OTHER_PACKAGE', 'Tag': 'CLASS_INSTALLED'}),
        ('UnitAbilities', {'UnitAbilityType': 'ABILITY_OTHER_PACKAGE', 'Inactive': '0'}),
        ('UnitAbilityModifiers', {'UnitAbilityType': 'ABILITY_OTHER_PACKAGE', 'ModifierId': 'MOD_OTHER'}),
    ]]
    return data


def test_installed_unique_unit_ability_uses_package_type_tags_without_shared_tag_unit_leak(tmp_path):
    root = build(tmp_path, installed_unit_ability_fixture())
    card = query(root, 'show', 'CIVILIZATION_INSTALLED', '--level', 'rule')
    unit = next(item for item in card['rule']['unique_content'] if item['id'] == 'UNIT_INSTALLED')
    assert [(a['id'], a['facts']['Inactive'], a['activation']) for a in unit['abilities']] == [
        ('ABILITY_INSTALLED', '1', 'unverified_trait_grant_conditions')]
    assert any(row['facts'] == {'ModifierId': 'MOD_INSTALLED_ABILITY', 'Name': 'Amount', 'Value': '17'} for row in card['rule']['related_records'])
    evidence = query(root, 'show', 'CIVILIZATION_INSTALLED', '--level', 'evidence')
    facts = [row['facts'].get('facts', row['facts']) for row in evidence['evidence']]
    assert {'RequirementId': 'REQ_RIVER', 'RequirementType': 'REQUIREMENT_PLOT_ADJACENT_TO_RIVER'} in facts
    assert not any(row.get('Type') == 'UNIT_OTHER_INSTALLED' or row.get('UnitAbilityType') == 'ABILITY_OTHER_PACKAGE' or row.get('ModifierId') == 'MOD_OTHER' for row in facts)
    assert card['rule']['applied'] is False
    assert query(root, 'validate')['status'] == 'valid'


def test_unique_unit_follows_native_upgrade_and_training_owner_columns(tmp_path):
    data = installed_unit_ability_fixture()
    data['tables']['UnitUpgrades'] = [
        {'Unit': 'UNIT_UNIQUE', 'UpgradeUnit': 'UNIT_SUCCESSOR'},
        {'Unit': 'UNIT_PREDECESSOR', 'UpgradeUnit': 'UNIT_UNIQUE'},
    ]
    context = data['tables']['InstalledRuleRows'][0]
    data['tables']['InstalledRuleRows'].append(context | {
        'table': 'Unit_BuildingPrereqs',
        'facts': {'Unit': 'UNIT_INSTALLED', 'PrereqBuilding': 'BUILDING_INSTALLED', 'NumSupported': -1},
    })
    root = build(tmp_path, data)
    cached = query(root, 'show', 'LEADER_BASE', '--level', 'evidence')
    assert [r['facts']['Unit'] for r in cached['evidence'] if r['source_ref']['table'] == 'UnitUpgrades'] == ['UNIT_UNIQUE']
    installed = query(root, 'show', 'CIVILIZATION_INSTALLED', '--level', 'rule')
    assert any(r.get('table') == 'Unit_BuildingPrereqs' for r in installed['rule']['related_records'])


def test_installed_card_relations_link_to_their_catalog_sources(tmp_path):
    root = build(tmp_path, installed_fixture())
    leader = query(root, 'show', 'LEADER_INSTALLED', '--level', 'rule')
    edges = {(r['type'], r['target']): r for r in leader['relations']}
    for edge in [('civilization', 'CIVILIZATION_INSTALLED'), ('trait', 'TRAIT_INSTALLED'),
                 ('inherited_trait', 'TRAIT_BASE'), ('inherits_leader', 'LEADER_BASE')]:
        assert edges[edge]['coverage'] == 'internal'
        assert edges[edge]['source_ref'] in leader['source_refs']
    assert edges['civilization', 'CIVILIZATION_INSTALLED']['source_ref']['table'] == 'InstalledRuleRows'
    assert leader['rule']['applied'] is False


def test_search_matches_scoped_dlc_persona_name_without_replacing_cached_name(tmp_path):
    data = installed_fixture()
    context = data['tables']['InstalledRuleRows'][0]
    data['tables']['InstalledRuleRows'].append(context | {
        'table': 'Leaders', 'operation': 'Update', 'where': {'LeaderType': 'LEADER_BASE'},
        'facts': {'Name': 'LOC_PERSONA'},
    })
    data['localization']['LOC_PERSONA'] = {'zh_Hans_CN': '同名领袖（北境王）', 'en_US': 'Same Name (Konge)'}
    root = build(tmp_path, data)
    for name in data['localization']['LOC_PERSONA'].values():
        result = query(root, 'search', name, '--topic', 'civilizations', '--limit', '1')
        assert result['total'] == 1 and result['results'][0]['id'] == 'LEADER_BASE'
        assert result['results'][0]['names']['zh_Hans_CN'] == '同名领袖'


def test_installed_xml_accepts_uppercase_id_in_unit_ability_modifiers(tmp_path):
    data = installed_unit_ability_fixture()
    for row in data['tables']['InstalledRuleRows']:
        if row['table'] in ('TraitModifiers', 'UnitAbilityModifiers'):
            facts = row['facts']
            facts['ModifierID'] = facts.pop('ModifierId')
    root = build(tmp_path, data)
    card = query(root, 'show', 'CIVILIZATION_INSTALLED', '--level', 'rule')
    unit = next(item for item in card['rule']['unique_content'] if item['id'] == 'UNIT_INSTALLED')
    assert unit['abilities'][0]['modifiers'][0]['id'] == 'MOD_INSTALLED_ABILITY'


def test_installed_partial_update_keeps_unapplied_change_and_cached_reference(tmp_path):
    data = installed_fixture()
    context = data['tables']['InstalledRuleRows'][0]
    data['tables']['InstalledRuleRows'].append(context | {'table': 'Traits', 'operation': 'Update',
        'where': {'TraitType': 'TRAIT_BASE'}, 'facts': {'Description': 'LOC_NEW_DESC'}})
    root = build(tmp_path, data)
    card = query(root, 'show', 'LEADER_INSTALLED', '--level', 'rule')
    assert not any(r['id'] == 'TRAIT_BASE' for r in card['rule']['unresolved_references'])
    rows = card['rule']['related_records']
    assert any(r['source_ref']['table'] == 'Traits' and r['facts']['TraitType'] == 'TRAIT_BASE'
               and r['source_scope'] == 'cached_reference_only' for r in rows)
    assert any(r.get('operation') == 'Update' and r.get('where') == {'TraitType': 'TRAIT_BASE'} for r in rows)
    assert card['rule']['applied'] is False


def test_trait_grant_to_ordinary_units_exposes_the_ability_effect(tmp_path):
    data = installed_unit_ability_fixture()
    data['tables']['TraitModifiers'].append({'TraitType': 'TRAIT_CIV', 'ModifierId': 'GRANT_ORDINARY'})
    data['tables']['Modifiers'] += [
        {'ModifierId': 'GRANT_ORDINARY', 'ModifierType': 'MODIFIER_YIELD'},
        {'ModifierId': 'EFFECT_ORDINARY', 'ModifierType': 'MODIFIER_YIELD'},
    ]
    data['tables']['ModifierArguments'] += [
        {'ModifierId': 'GRANT_ORDINARY', 'Name': 'AbilityType', 'Value': 'ABILITY_ORDINARY'},
        {'ModifierId': 'EFFECT_ORDINARY', 'Name': 'Amount', 'Value': '1'},
    ]
    data['tables']['UnitAbilities'] = [{'UnitAbilityType': 'ABILITY_ORDINARY', 'Inactive': 1}]
    data['tables']['UnitAbilityModifiers'] = [{'UnitAbilityType': 'ABILITY_ORDINARY', 'ModifierId': 'EFFECT_ORDINARY'}]
    root = build(tmp_path, data)
    card = query(root, 'show', 'CIVILIZATION_TEST', '--level', 'evidence')
    assert any(r['facts'].get('ModifierId') == 'EFFECT_ORDINARY' and r['facts'].get('Value') == '1'
               for r in card['evidence'])


def test_civilization_displays_leaders_from_other_dlc_as_unapplied_candidates(tmp_path):
    data = installed_fixture()
    context = data['tables']['InstalledRuleRows'][0]
    data['tables']['InstalledRuleRows'].append(context | {'table': 'CivilizationLeaders',
        'facts': {'CivilizationType': 'CIVILIZATION_TEST', 'LeaderType': 'LEADER_INSTALLED'}})
    root = build(tmp_path, data)
    card = query(root, 'show', 'CIVILIZATION_TEST', '--level', 'rule')
    assert 'LEADER_INSTALLED' not in [r['id'] for r in card['rule']['leaders']]
    candidates = card['rule']['installed_leader_candidates']
    assert [r['id'] for r in candidates] == ['LEADER_INSTALLED']
    assert candidates[0]['applied'] is False
    assert all(ref in card['source_refs'] for ref in candidates[0]['source_refs'])


def test_leader_trait_specific_governor_and_visibility_source_are_linked(committed_knowledge_root):
    cards = {r['id']: r for r in json.loads((committed_knowledge_root / 'rules/civilizations.json').read_bytes())['cards']}
    suleiman = cards['LEADER_SULEIMAN']
    assert any(item['id'] == 'GOVERNOR_IBRAHIM' for item in suleiman['rule']['unique_content'])
    catherine = cards['LEADER_CATHERINE_DE_MEDICI']
    assert any(row['source_ref']['table'] == 'DiplomaticVisibilitySources'
               and row['facts']['VisibilitySourceType'] == 'SOURCE_TRAIT'
               and row['facts']['TraitType'] == 'FLYING_SQUADRON_TRAIT' for row in catherine['rule']['related_records'])
    assert not any(row['source_ref']['table'] == 'DiplomaticVisibilitySources' for row in suleiman['rule']['related_records'])
