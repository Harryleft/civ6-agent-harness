"""Standalone knowledge commands tested through their public file and CLI seam."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def cli(root, *args, ok=True):
    # 子进程不会继承父解释器的 -X utf8，查询输出与读取端显式采用同一编码。
    result = subprocess.run(
        [sys.executable, '-X', 'utf8', str(ROOT / 'civ6_knowledge/query.py'), '--root', str(root), *args],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8',
    )
    assert result.returncode == (0 if ok else 2), result.stderr + result.stdout
    return json.loads(result.stdout)


def snapshot():
    return {
        'schema_version': 1,
        'profile': {'game_version': '1.0.12.54', 'macos_bundle_version': '1.4.6', 'macos_bundle_build': '376653.178', 'steam_build_id': '15296837', 'ruleset': 'RULESET_EXPANSION_2', 'source_scope': 'local_cached_rules_snapshot', 'current_session_verified': False, 'active_mods_verified': False, 'active_modes_verified': False},
        'tables': {
            'Civics': [{'CivicType': 'CIVIC_CODE_OF_LAWS', 'Name': 'LOC_LAWS', 'Cost': 20}],
            'Technologies': [{'TechnologyType': 'TECH_POTTERY', 'Name': 'LOC_POTTERY', 'Cost': 25}, {'TechnologyType': 'TECH_WRITING', 'Name': 'LOC_WRITING', 'Cost': 50}],
            'CivicPrereqs': [],
            'TechnologyPrereqs': [{'Technology': 'TECH_WRITING', 'PrereqTech': 'TECH_POTTERY'}],
            'Districts': [{'DistrictType': 'DISTRICT_CAMPUS', 'Name': 'LOC_CAMPUS', 'PrereqTech': 'TECH_WRITING', 'Cost': 54, 'RequiresPopulation': 1}],
            'Policies': [{'PolicyType': 'POLICY_DISCIPLINE', 'Name': 'LOC_DISCIPLINE', 'PrereqCivic': 'CIVIC_CODE_OF_LAWS', 'GovernmentSlotType': 'SLOT_MILITARY', 'TraitType': 'TRAIT_TEST'}],
            'Boosts': [{'TechnologyType': 'TECH_WRITING', 'Boost': 40, 'TriggerDescription': 'LOC_BOOST_WRITING'}],
            'District_Adjacencies': [{'DistrictType': 'DISTRICT_CAMPUS', 'YieldChangeId': 'Mountains_Science'}],
            'Adjacency_YieldChanges': [{'ID': 'Mountains_Science', 'YieldType': 'YIELD_SCIENCE', 'YieldChange': 1, 'AdjacentTerrain': 'TERRAIN_MOUNTAIN'}],
            'Resolutions': [{'ResolutionType': 'RESOLUTION_TEST', 'Name': 'LOC_RESOLUTION', 'Description': 'LOC_RESOLUTION_DESC'}],
            'ProposalTypes': [{'ProposalType': 'PROPOSAL_TEST', 'Name': 'LOC_PROPOSAL'}],
            'VotingBlockers': [{'VotingBlockerType': 'BLOCKER_TEST', 'ResolutionType': 'RESOLUTION_TEST', 'BlocksUp': 1, 'BlocksDown': 0}],
        },
        'localization': {'LOC_WRITING': {'zh_Hans_CN': '写作', 'en_US': 'Writing'}, 'LOC_POTTERY': {'en_US': 'Pottery'}, 'LOC_CAMPUS': {'zh_Hans_CN': '学院', 'en_US': 'Campus'}, 'LOC_LAWS': {'zh_Hans_CN': '法典', 'en_US': 'Code of Laws'}, 'LOC_BOOST_WRITING': {'zh_Hans_CN': '遇见另一个文明'}, 'LOC_DISCIPLINE': {'zh_Hans_CN': '纪律'}, 'LOC_RESOLUTION_DESC': {'zh_Hans_CN': '测试决议说明'}},
        'code_evidence': [], 'sources': [],
    }


def legacy_distribution(tmp_path):
    # Keep four-topic fixtures independent of later topic definitions.
    distribution = tmp_path / 'legacy-distribution'
    if not distribution.exists():
        shutil.copytree(ROOT / 'civ6_knowledge', distribution, ignore=shutil.ignore_patterns('*.json', '__pycache__'))
    return distribution


def build(tmp_path, data=None):
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(data or snapshot()), encoding='utf-8')
    output = tmp_path / 'knowledge'
    result = subprocess.run([sys.executable, str(legacy_distribution(tmp_path) / 'build.py'), '--source', str(source), '--output', str(output)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return output


def test_deterministic_rebuild_and_corruption_detection(tmp_path):
    root = build(tmp_path)
    first = {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*.json')}
    build(tmp_path)
    assert first == {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*.json')}
    path = root / 'rules/technologies.json'
    doc = json.loads(path.read_text(encoding='utf-8'))
    doc['cards'][0]['source_refs'][0]['row'] = 99
    path.write_text(json.dumps(doc))
    assert 'fingerprint' in cli(root, 'validate', ok=False)['error']
    # Even if a caller updates the file checksum, invalid semantic references are rejected.
    import hashlib
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    manifest['files']['rules/technologies.json'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'manifest.json').write_text(json.dumps(manifest))
    assert 'source references' in cli(root, 'validate', ok=False)['error']


def test_malformed_snapshot_and_manifest_roots_fail_as_structured_errors(tmp_path):
    source = tmp_path / 'array.json'
    source.write_text('[]')
    result = subprocess.run([sys.executable, str(legacy_distribution(tmp_path) / 'build.py'), '--source', str(source), '--output', str(tmp_path / 'bad-root')], capture_output=True, text=True)
    assert result.returncode == 2, result.stderr
    assert 'snapshot must be an object' in json.loads(result.stdout)['error']
    root = build(tmp_path)
    (root / 'manifest.json').write_text('[]')
    assert 'manifest must be an object' in cli(root, 'validate', ok=False)['error']


def test_district_retains_origin_destination_and_specialist_yields(tmp_path):
    data = snapshot()
    yields = {
        'District_TradeRouteYields': {'DistrictType': 'DISTRICT_CAMPUS', 'YieldType': 'YIELD_FOOD',
                                     'YieldChangeAsDomesticDestination': 1, 'YieldChangeAsInternationalDestination': 0,
                                     'YieldChangeAsOrigin': 0},
        'District_CitizenYieldChanges': {'DistrictType': 'DISTRICT_CAMPUS', 'YieldType': 'YIELD_SCIENCE', 'YieldChange': 2},
    }
    data['tables'].update({table: [row] for table, row in yields.items()})
    root = build(tmp_path, data)
    evidence = cli(root, 'show', 'DISTRICT_CAMPUS', '--level', 'evidence')
    for table, row in yields.items():
        assert any(record['source_ref']['table'] == table and record['facts'] == row for record in evidence['evidence'])


def test_search_phrase_cannot_begin_in_id_and_end_in_translation(tmp_path):
    root = build(tmp_path)
    # In the distributed JSON the English name follows the internal identifier.
    assert cli(root, 'search', 'WRITING Writing')['total'] == 0
    assert cli(root, 'search', 'Writing')['results'][0]['id'] == 'TECH_WRITING'


def test_mislinked_research_tree_rejects_cross_domain_prerequisite(tmp_path):
    data = snapshot()
    data['tables']['TechnologyPrereqs'] = [{'Technology': 'TECH_WRITING', 'PrereqTech': 'CIVIC_CODE_OF_LAWS'}]
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(data))
    result = subprocess.run([sys.executable, str(legacy_distribution(tmp_path) / 'build.py'),
                             '--source', str(source), '--output', str(tmp_path / 'invalid')],
                            text=True, capture_output=True)
    assert result.returncode == 2 and 'prerequisite' in result.stdout
    assert not (tmp_path / 'invalid').exists()


def test_validation_rejects_unbound_native_code_excerpt(tmp_path):
    data = snapshot()
    data['code_evidence'] = [{'id': 'technology-existing', 'text': 'unbound excerpt', 'line_start': 1,
                              'line_end': 1, 'path': 'game/Missing.lua', 'sha256': 'f' * 64}]
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(data))
    result = subprocess.run([sys.executable, str(legacy_distribution(tmp_path) / 'build.py'),
                             '--source', str(source), '--output', str(tmp_path / 'invalid')],
                            text=True, capture_output=True)
    assert result.returncode == 2 and 'listed source' in result.stdout


def test_conflicting_adjacency_definitions_cannot_be_certified_by_row_order(tmp_path):
    data = snapshot()
    rows = data['tables']['Adjacency_YieldChanges']
    rows.append(dict(rows[0], YieldChange=3))
    source = tmp_path / 'conflicted.json'
    for order in (rows[:], list(reversed(rows))):
        data['tables']['Adjacency_YieldChanges'] = order
        source.write_text(json.dumps(data))
        result = subprocess.run([sys.executable, str(legacy_distribution(tmp_path) / 'build.py'),
                                 '--source', str(source), '--output', str(tmp_path / 'generated')],
                                capture_output=True, text=True)
        assert result.returncode == 2
        assert 'duplicate adjacency' in json.loads(result.stdout)['error']
