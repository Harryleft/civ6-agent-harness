"""Independent CLI and Runtime adapters share verified source semantics."""
import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from civ_api import knowledge
from test_knowledge_queries import build, cli


def test_installed_runtime_uses_bundled_reader_with_external_data(monkeypatch, tmp_path):
    root = build(tmp_path)
    installed = tmp_path / 'installed' / 'civ_mcp'
    installed.mkdir(parents=True)
    source = Path(knowledge.__file__).resolve().parents[2] / 'civ6_knowledge' / 'reader.py'
    resource = installed / '_civ6_knowledge_reader.py'
    resource.write_bytes(source.read_bytes())
    find_spec = knowledge.importlib.util.find_spec
    monkeypatch.setattr(knowledge.importlib.util, 'find_spec', lambda name:
        knowledge.importlib.util.spec_from_file_location(name, resource)
        if name == '_civ6_knowledge_reader' else find_spec(name))
    monkeypatch.setattr(knowledge, 'DEFAULT_ROOT', tmp_path / 'absent-checkout')
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    result = json.loads(asyncio.run(knowledge.search('writing')))
    assert result['status'] == 'found'
    assert result['applicability']['current_session_verified'] is False


@pytest.mark.parametrize('corruption', ['manifest_schema', 'snapshot_schema', 'profile', 'duplicate_id', 'rule_schema',
                                        'manifest_boolean_version', 'snapshot_float_version', 'rule_boolean_version',
                                        'count_mismatch', 'removed_topic', 'removed_rule_and_topic'])
def test_all_readers_reject_the_same_invalid_source(monkeypatch, tmp_path, corruption):
    root = build(tmp_path)
    path = root / 'manifest.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if corruption in {'manifest_schema', 'manifest_boolean_version'}:
        manifest['schema_version'] = 999 if corruption == 'manifest_schema' else True
    elif corruption == 'profile':
        manifest['profile']['game_version'] = 'different'
    elif corruption == 'count_mismatch':
        manifest['counts']['technologies'] += 1
    elif corruption in {'removed_topic', 'removed_rule_and_topic'}:
        manifest['counts'].pop('congress')
        if corruption == 'removed_rule_and_topic':
            manifest['files'].pop('rules/congress.json')
    else:
        snapshot = corruption in {'snapshot_schema', 'snapshot_float_version'}
        relative = 'sources/snapshot.json' if snapshot else 'rules/technologies.json'
        content = json.loads((root / relative).read_text(encoding='utf-8'))
        if corruption == 'duplicate_id':
            content['cards'].append(content['cards'][0])
        else:
            content['schema_version'] = {'snapshot_float_version': 1.0, 'rule_boolean_version': True}.get(corruption, 999)
        raw = json.dumps(content).encode()
        (root / relative).write_bytes(raw)
        if snapshot:
            manifest['snapshot_sha256'] = hashlib.sha256(raw).hexdigest()
        else:
            manifest['files'][relative] = hashlib.sha256(raw).hexdigest()
    path.write_text(json.dumps(manifest))
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    assert cli(root, 'search', 'writing', ok=False)['status'] == 'error'
    assert cli(root, 'validate', ok=False)['status'] == 'error'
    assert json.loads(asyncio.run(knowledge.search('writing')))['status'] == 'error'
    assert json.loads(asyncio.run(knowledge.research('technology', 'writing')))['status'] == 'error'


def test_runtime_cannot_publish_valid_child_output_from_a_changed_manifest(monkeypatch, tmp_path):
    root = build(tmp_path)
    result = cli(root, 'search', 'writing', '--limit', '5')
    (root / 'query.py').write_text(
        "from pathlib import Path\nimport json\n"
        "p = Path(__file__).parent / 'manifest.json'\n"
        "p.write_bytes(p.read_bytes() + b' ')\n"
        + 'print(' + repr(json.dumps(result)) + ')\n'
    )
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    output = json.loads(asyncio.run(knowledge.search('writing')))
    assert output['status'] == 'error' and 'manifest changed' in output['error']


@pytest.mark.parametrize('relative', ['sources/snapshot.json', 'rules/civics.json'])
def test_warm_lookup_rechecks_content_even_when_size_and_mtime_match(tmp_path, monkeypatch, relative):
    import os

    root = build(tmp_path)
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    def lookup():
        return json.loads(asyncio.run(knowledge.get('TECH_WRITING', 'rule', 'prerequisites')))
    original = lookup()
    assert original['value'] == cli(root, 'show', 'TECH_WRITING', '--level', 'rule')['rule']['prerequisites']
    f = root / relative
    data, stamp = f.read_bytes(), f.stat()
    f.write_bytes(data[:-1] + b' ')
    os.utime(f, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert lookup()['status'] == 'error'
    f.write_bytes(data)
    assert lookup() == original


def test_field_read_tracks_rebuilt_package_and_preserves_lookup_boundaries(tmp_path, monkeypatch):
    from test_knowledge_queries import snapshot

    data = snapshot()
    root = build(tmp_path, data)
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    def read(field):
        return json.loads(asyncio.run(knowledge.get('TECH_WRITING', 'rule', field)))
    with monkeypatch.context() as standard:
        def unexpected_child(*args, **kwargs):
            pytest.fail('stock lookup started a child process')
        standard.setattr(asyncio, 'create_subprocess_exec', unexpected_child)
        directory = read('*')
    full = cli(root, 'show', 'TECH_WRITING', '--level', 'rule')
    sections = {**full['rule'], 'relations': full['relations']}
    assert directory['fields'] == sorted(sections)
    assert directory['applicability']['current_session_verified'] is False
    assert read('missing')['status'] == 'error'
    for field, value in sections.items():
        response = read(field)
        assert response['value'] == value
        assert response['limitations'] == full['rule']['limitations']
        assert response['full_rule'] == directory['full_rule']
    data['tables']['Technologies'][1]['Cost'] = 101
    build(tmp_path, data)
    assert read('facts')['value']['Cost'] == 101
    (root / 'query.py').write_text('print(\'{"status":"error","error":"custom query"}\')')
    assert read('facts')['error'] == 'custom query'


def test_custom_cli_in_default_distribution_remains_a_subprocess(tmp_path, monkeypatch):
    import os

    root = build(tmp_path)
    monkeypatch.setattr(knowledge, 'DEFAULT_ROOT', root)
    monkeypatch.delenv('CIV6_KNOWLEDGE_DIR', raising=False)
    script = root / 'query.py'
    script.write_text("import os, json\nprint(json.dumps({'status':'error','error':str(os.getpid())}))\n")
    manifest = root / 'manifest.json'
    data = json.loads(manifest.read_bytes())
    data['support_files']['query.py'] = hashlib.sha256(script.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(data))
    result = json.loads(asyncio.run(knowledge.search('writing')))
    assert result['status'] == 'error' and int(result['error']) != os.getpid()


def test_external_search_cannot_reuse_a_result_for_another_query(monkeypatch, tmp_path):
    root = build(tmp_path)
    cached = cli(root, 'search', 'pottery', '--limit', '5')
    (root / 'query.py').write_text('print(' + repr(json.dumps(cached)) + ')\n')
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    correct = json.loads(asyncio.run(knowledge.search('pottery')))
    assert correct['status'] == 'found' and correct['results'][0]['id'] == 'TECH_POTTERY'
    wrong = json.loads(asyncio.run(knowledge.search('writing')))
    assert wrong['status'] == 'error' and 'results' not in wrong


@pytest.mark.parametrize("fault", ["duplicate", "topic", "content", "count"])
def test_external_search_checks_distinct_matching_snapshot_rows(monkeypatch, tmp_path, fault):
    root = build(tmp_path)
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    cached = cli(root, 'search', 'tech_', '--limit', '5')
    assert len(cached['results']) == 2
    topic = None
    if fault == "duplicate":
        cached["results"][1] = cached["results"][0]
    elif fault == "topic":
        topic = "civics"
    elif fault == "content":
        cached["results"][0]["names"]["en_US"] = "Unrelated"
    else:
        cached.update(total=6, truncated=True, limit=2)
    (root / 'query.py').write_text('print(' + repr(json.dumps(cached)) + ')\n')
    result = json.loads(asyncio.run(knowledge.search('tech_', topic, cached["limit"])))
    assert result["status"] == "error" and "results" not in result


@pytest.mark.parametrize("fault", ["order", "omit", "coverage", "extra", "duplicate_key"])
def test_external_page_must_equal_standard_search(monkeypatch, tmp_path, fault):
    root = build(tmp_path)
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    cached = cli(root, 'search', 'tech_', '--limit', '5')
    if fault == "order":
        cached["results"].reverse()
    elif fault == "omit":
        cached["results"].pop()
        cached["total"] -= 1
    elif fault == "coverage":
        cached["coverage"] = "live"
    elif fault == "extra":
        cached["other"] = False
    body = json.dumps(cached)
    if fault == "duplicate_key":
        body = '{"total":0,' + body[1:]
    (root / 'query.py').write_text('print(' + repr(body) + ')\n')
    result = json.loads(asyncio.run(knowledge.search("tech_")))
    assert result["status"] == "error" and "results" not in result


@pytest.mark.parametrize("level", ["summary", "brief", "rule", "evidence"])
def test_external_entry_must_equal_standard_level(monkeypatch, tmp_path, level):
    root = build(tmp_path)
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    cached = cli(root, "show", "TECH_WRITING", "--level", level)
    script = root / "query.py"
    # JSON object key order and formatting may differ.
    payload = dict(reversed(list(cached.items())))
    script.write_text('print(' + repr(json.dumps(payload)) + ')\n')
    correct = json.loads(asyncio.run(knowledge.get("TECH_WRITING", level)))
    assert correct["status"] == "found"
    payload["evidence" if level == "evidence" else "summary"] = {"incorrect": True}
    script.write_text('print(' + repr(json.dumps(payload)) + ')\n')
    bad = json.loads(asyncio.run(knowledge.get("TECH_WRITING", level)))
    assert bad["status"] == "error" and "summary" not in bad


def test_external_result_requires_json_numeric_types_to_match(monkeypatch, tmp_path):
    root = build(tmp_path)
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    cached = cli(root, 'show', 'TECH_WRITING', '--level', 'rule')
    assert cached["rule"]["facts"]["Cost"] == 50
    cached["rule"]["facts"]["Cost"] = 50.0
    (root / 'query.py').write_text('print(' + repr(json.dumps(cached)) + ')\n')
    result = json.loads(asyncio.run(knowledge.get("TECH_WRITING", "rule", "facts")))
    assert result["status"] == "error" and "value" not in result


def test_external_result_requires_rule_files_to_still_match(monkeypatch, tmp_path):
    root = build(tmp_path)
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR', str(root))
    cached = cli(root, 'search', 'writing', '--limit', '5')
    (root / 'query.py').write_text(
        "from pathlib import Path\n"
        "p = Path(__file__).parent / 'rules' / 'technologies.json'\n"
        "p.write_bytes(p.read_bytes() + b' ')\n"
        + 'print(' + repr(json.dumps(cached)) + ')\n'
    )
    result = json.loads(asyncio.run(knowledge.search("writing")))
    assert result["status"] == "error" and "fingerprint" in result["error"]
