#!/usr/bin/env python3
"""Read offline Civ6 knowledge with explicit summary, brief, rule and evidence levels."""
import argparse
import json
from pathlib import Path
import sys



def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def summary(card):
    return {key: card[key] for key in ('id', 'topic', 'names', 'summary')}


def compare(profile, expected):
    from reader import VERSION_KEYS

    if not isinstance(profile, dict) or not isinstance(expected, dict):
        raise ValueError('profile must be an object')
    supplied = expected.get('profile', expected)
    if not isinstance(supplied, dict):
        raise ValueError('profile must be an object')
    mismatches = {key: {'knowledge': profile.get(key), 'requested': supplied.get(key)} for key in VERSION_KEYS if not supplied.get(key) or str(profile.get(key)) != str(supplied.get(key))}
    if mismatches:
        raise ValueError('profile incompatible: ' + json.dumps(mismatches, ensure_ascii=False, sort_keys=True))
    return {'status': 'version_snapshot_match', 'current_session_verified': False, 'action_applicability': 'unverified', 'active_mods_verified': False, 'active_modes_verified': False}


def execute(root, args):
    from reader import VerifiedSnapshot

    with VerifiedSnapshot(root) as source:
        return _execute(source, args)


def _execute(source, args):
    root, manifest, snapshot = source.root, source.manifest, source.snapshot
    if args.profile:
        compare(manifest['profile'], read(args.profile))
    if args.command == 'check-profile':
        return compare(manifest['profile'], read(args.expected))
    if args.command == 'validate':
        from build import coverage, digest, generate, support_files

        if set(manifest.get('support_files', {})) != set(support_files(root)):
            raise ValueError('missing support file coverage')
        for name in support_files(root):
            if digest((root / name).read_bytes()) != manifest['support_files'][name]:
                raise ValueError('support file fingerprint mismatch: ' + name)
        if snapshot['profile'] != manifest['profile']:
            raise ValueError('profile differs from source')
        expected = generate(snapshot, root)
        if expected != source.documents:
            raise ValueError('cards, relations or source references differ from source snapshot')
        if coverage(snapshot, root) != manifest['coverage']:
            raise ValueError('coverage differs from actual source tables')
        source_hashes = {entry.get('path'): entry.get('sha256') for entry in snapshot.get('sources', [])}
        for entry in snapshot.get('code_evidence', []):
            if not entry.get('text') or entry.get('line_start', 0) < 1 or entry.get('line_end', 0) < entry['line_start'] or len(entry.get('sha256', '')) != 64:
                raise ValueError('invalid code evidence: ' + str(entry.get('id')))
            if entry.get('path') in source_hashes and entry['sha256'] != source_hashes[entry['path']]:
                raise ValueError('code source fingerprint mismatch: ' + str(entry.get('id')))
            if entry.get('text_sha256') and digest(entry['text'].encode('utf-8')) != entry['text_sha256']:
                raise ValueError('code evidence fingerprint mismatch: ' + str(entry.get('id')))
        return {'status': 'valid', 'counts': manifest['counts'], 'profile': manifest['profile'], 'coverage': manifest['coverage']}
    if args.command == 'topics':
        return {'topics': [{'id': topic, 'count': count, 'guide': 'topics/' + topic + '.md'} for topic, count in manifest['counts'].items()], 'coverage': manifest['coverage'], 'profile': manifest['profile']}
    if args.command == 'search':
        return search_cards(source, args.text, args.topic, args.limit)
    from brief import compact
    return show_card(source, args.ident, args.level, compact)


def search_cards(source, text, topic, limit):
    needle = text.casefold()
    def lookup_names(card):
        aliases = (name for alias in card.get('aliases', []) for name in alias['names'].values())
        return [card['id'], *card['names'].values(), *aliases]
    matches = [card for _, card in sorted(source.cards.items()) if (not topic or topic == card['topic'])
               and any(needle in name.casefold() for name in lookup_names(card))]
    # Use an observed alternate name only when the package has no literal match.
    if not matches and needle == '科研同盟':
        alliance = source.cards.get('ALLIANCE_RESEARCH')
        if alliance and (not topic or topic == alliance['topic']):
            matches.append(alliance)
    # Keep the existing ID order for ties; a short exact name must survive --limit 1.
    matches.sort(key=lambda card: needle not in {value.casefold() for value in lookup_names(card)})
    return {'total': len(matches), 'limit': limit, 'truncated': len(matches) > limit, 'results': [summary(card) for card in matches[:limit]], 'status': 'found' if matches else 'not_found', 'coverage': 'captured_entities_only'}


def show_card(source, ident, level, compact_card):
    if ident not in source.cards:
        raise ValueError('unknown ID: ' + ident)
    card = source.cards[ident]
    if level == 'summary':
        return summary(card)
    if level == 'rule':
        return card
    if level == 'brief':
        return compact_card(card, source.profile)
    snapshot = source.snapshot
    evidence = [{'source_ref': ref, 'facts': snapshot['tables'][ref['table']][ref['row']]} for ref in card['source_refs']]
    if card['topic'] == 'civilizations':
        for entry in evidence:
            entry['source_scope'] = ('installed_definition_catalog' if entry['source_ref']['table'] == 'InstalledRuleRows'
                                     else 'cached_reference_only' if card['summary']['source_scope'] == 'installed_definition_catalog'
                                     else 'local_cached_rules_snapshot')
    tags = {value for entry in evidence for value in (
        entry['facts'].get('facts', entry['facts']) if entry['source_ref']['table'] == 'InstalledRuleRows' else entry['facts']
    ).values() if isinstance(value, str) and value.startswith('LOC_')}
    localization = {tag: snapshot['localization'][tag] for tag in sorted(tags) if tag in snapshot['localization']}
    prefix = {'technologies': 'technology-', 'civics': 'civic-', 'districts': 'district-', 'congress': 'congress-'}.get(card['topic'], card['topic'] + '-')
    excerpts = [entry for entry in snapshot.get('code_evidence', []) if entry['id'].startswith(prefix)]
    boundary = {key: card['summary'][key] for key in ('source_scope', 'applied', 'conditions_evaluated', 'ownership_verified', 'activation_verified') if key in card['summary']}
    return {'id': card['id'], **boundary, 'source_refs': card['source_refs'], 'evidence': evidence, 'localization': localization, 'localization_sources': {tag: snapshot.get('localization_sources', {}).get(tag, {}) for tag in localization}, 'code_evidence': excerpts, 'profile': source.profile, 'sources': snapshot.get('sources', [])}


def positive(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError('limit must be positive')
    return result


def main():
    from reader import TOPIC_NAMES

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('--profile', type=Path)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('topics')
    search = sub.add_parser('search')
    search.add_argument('text')
    search.add_argument('--topic', choices=TOPIC_NAMES)
    search.add_argument('--limit', type=positive, default=10)
    show = sub.add_parser('show')
    show.add_argument('ident')
    show.add_argument('--level', choices=('summary', 'brief', 'rule', 'evidence'), default='summary')
    sub.add_parser('validate')
    profile = sub.add_parser('check-profile')
    profile.add_argument('expected', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(execute(args.root, args), ensure_ascii=False, sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
