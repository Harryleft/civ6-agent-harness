"""Verified offline source reads shared by standalone and Runtime adapters.

A read binds parsed source/rules to one manifest. Callers must finish through
this context manager (or verify_unchanged after an awaited child query) before
publishing a result. No game access, builds or cross-query data cache live here.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

PRIMARY = {'Civics': ('civics', 'CivicType'), 'Technologies': ('technologies', 'TechnologyType'), 'Districts': ('districts', 'DistrictType'), 'Resolutions': ('congress', 'ResolutionType'), 'ProposalTypes': ('congress', 'ProposalType'), 'VotingBlockers': ('congress', 'VotingBlockerType')}
CORE_RELATIONSHIPS = ('TechnologyPrereqs', 'CivicPrereqs', 'Boosts', 'District_Adjacencies', 'Adjacency_YieldChanges')
VERSION_KEYS = ('game_version', 'macos_bundle_version', 'macos_bundle_build', 'steam_build_id', 'ruleset')
TOPIC_NAMES = ('civics', 'technologies', 'districts', 'congress', 'civilizations',
               'economy', 'resources', 'combat', 'diplomacy', 'victory')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def has_schema_v1(document):
    version = document.get('schema_version')
    return type(version) is int and version == 1


def check_snapshot(snapshot):
    if not isinstance(snapshot, dict):
        raise ValueError('snapshot must be an object')
    if not has_schema_v1(snapshot):
        raise ValueError('unsupported snapshot schema_version')
    for key in ('profile', 'tables', 'localization'):
        if not isinstance(snapshot.get(key), dict):
            raise ValueError('missing or invalid snapshot field: ' + key)
    for key, value in snapshot['localization'].items():
        if not isinstance(value, dict):
            raise ValueError('invalid localization object: ' + key)
    for field in ('code_evidence', 'sources'):
        if not isinstance(snapshot.get(field, []), list) or any(not isinstance(row, dict) for row in snapshot.get(field, [])):
            raise ValueError('invalid snapshot list: ' + field)
    hashes = {entry.get('path'): entry.get('sha256') for entry in snapshot.get('sources', [])}
    for entry in snapshot.get('code_evidence', []):
        path, source_hash = entry.get('path'), entry.get('sha256')
        if not isinstance(path, str) or not path or not isinstance(source_hash, str) or hashes.get(path) != source_hash:
            raise ValueError('code evidence is not bound to a listed source: ' + str(entry.get('id')))
    for key in VERSION_KEYS:
        if not snapshot['profile'].get(key):
            raise ValueError('missing version field: ' + key)
    for table in PRIMARY:
        if not isinstance(snapshot['tables'].get(table), list):
            raise ValueError('missing primary table: ' + table)
    for table in CORE_RELATIONSHIPS:
        if not isinstance(snapshot['tables'].get(table), list):
            raise ValueError('missing core relationship table: ' + table)
    for table, rows in snapshot['tables'].items():
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError('invalid table rows: ' + table)
    adjacency_ids = set()
    for row in snapshot['tables']['Adjacency_YieldChanges']:
        ident = row.get('ID')
        if not isinstance(ident, str) or not ident or ident in adjacency_ids:
            raise ValueError('missing or duplicate adjacency definition ID: ' + str(ident))
        adjacency_ids.add(ident)


class VerifiedSnapshot:
    """One verified source with selected rule documents, never a live-game fact."""

    def __init__(self, root: Path, *, topics=None, manifest_bytes=None):
        self.root = Path(root)
        self._manifest_bytes = (self.root / 'manifest.json').read_bytes() if manifest_bytes is None else manifest_bytes
        self.manifest = manifest = json.loads(self._manifest_bytes)
        if not isinstance(manifest, dict):
            raise ValueError('manifest must be an object')
        if not has_schema_v1(manifest) or manifest.get('snapshot') != 'sources/snapshot.json':
            raise ValueError('unsupported manifest')
        if not isinstance(manifest.get('profile'), dict) or not isinstance(manifest.get('counts'), dict) or not isinstance(manifest.get('files'), dict):
            raise ValueError('Invalid knowledge manifest metadata')
        if any(topic not in TOPIC_NAMES for topic in manifest['counts']):
            raise ValueError('unknown manifest topic')
        counts, files = manifest['counts'], manifest['files']
        supported = manifest.get('support_files', {})
        if not isinstance(supported, dict):
            raise ValueError('invalid support file coverage')
        topics_in_distribution = {topic for topic, _ in PRIMARY.values()} | {
            topic for topic in TOPIC_NAMES if 'topics/' + topic + '.json' in supported
        }
        if set(counts) != topics_in_distribution or set(files) != {'rules/' + topic + '.json' for topic in counts}:
            raise ValueError('rule topic coverage differs from the distribution')
        if any(type(count) is not int or count < 0 for count in counts.values()):
            raise ValueError('invalid rule coverage counts')
        source = (self.root / manifest['snapshot']).read_bytes()
        if digest(source) != manifest.get('snapshot_sha256'):
            raise ValueError('snapshot fingerprint mismatch')
        self.snapshot = json.loads(source)
        check_snapshot(self.snapshot)
        if self.snapshot['profile'] != manifest['profile']:
            raise ValueError('Knowledge profile differs from source snapshot')
        self.documents = {}
        self.cards = {}
        selected = manifest['counts'] if topics is None else tuple(topics)
        for topic in selected:
            if topic not in manifest['counts']:
                raise ValueError('unknown manifest topic: ' + topic)
            relative = 'rules/' + topic + '.json'
            data = (self.root / relative).read_bytes()
            if digest(data) != manifest['files'].get(relative):
                raise ValueError('rule fingerprint mismatch: ' + relative)
            doc = json.loads(data)
            if not isinstance(doc, dict) or not has_schema_v1(doc) or doc.get('topic') != topic or not isinstance(doc.get('cards'), list):
                raise ValueError('unsupported rule document: ' + relative)
            if counts[topic] != len(doc['cards']):
                raise ValueError('coverage counts differ: ' + topic)
            self.documents[topic] = doc
            for card in doc['cards']:
                if not isinstance(card, dict) or not isinstance(card.get('id'), str):
                    raise ValueError('invalid card: ' + relative)
                if card['id'] in self.cards:
                    raise ValueError('duplicate card ID: ' + card['id'])
                self.cards[card['id']] = card
        self.verify_unchanged()

    @property
    def profile(self):
        return self.manifest['profile']

    @property
    def source_reference(self):
        return {'path': self.manifest['snapshot'], 'sha256': self.manifest['snapshot_sha256']}

    def verify_files(self):
        """A reused parse must still match every source byte in its manifest."""
        files = {self.manifest['snapshot']: self.manifest['snapshot_sha256'], **self.manifest['files']}
        for name, expected in files.items():
            with (self.root / name).open('rb') as stream:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            if actual != expected:
                raise ValueError('knowledge fingerprint mismatch: ' + name)
        self.verify_unchanged()

    def verify_unchanged(self):
        if (self.root / 'manifest.json').read_bytes() != self._manifest_bytes:
            raise ValueError('Knowledge manifest changed during query; query again')

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            self.verify_unchanged()
