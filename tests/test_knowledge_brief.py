"""Lossless rule projection and public CLI/MCP contracts, without a game."""
from copy import deepcopy
import importlib.util
import json

import pytest
from test_knowledge_queries import ROOT, cli
from test_knowledge_mcp import session_run
from test_server import FakeGameState

spec = importlib.util.spec_from_file_location('knowledge_brief', ROOT / 'civ6_knowledge/brief.py')
brief = importlib.util.module_from_spec(spec)
spec.loader.exec_module(brief)


def test_every_committed_card_is_exactly_reconstructable_including_all_conditions():
    root = ROOT / 'civ6_knowledge'
    manifest = json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    profile = manifest['profile']
    count = 0
    for path in (root/'rules').glob('*.json'):
        for card in json.loads(path.read_text(encoding='utf-8'))['cards']:
            original = deepcopy(card)
            packed = brief.compact(card, profile)
            assert brief.expand(packed) == card, card['id']
            assert brief.fingerprint(brief.expand(packed)) == brief.fingerprint(card)
            assert packed['encoding']['truncated'] is False
            assert card == original
            count += 1
    assert count == sum(manifest['counts'].values())
    assert count > 1800  # Covers all ten current topics, not just early-game cards.


def modifier_arguments(count=12):
    return [dict(source_ref=dict(table='ModifierArguments',row=i),
                 facts=dict(ModifierId=f'M{i%2}',Name=f'Argument{i%3}',Value=str(-i),
                            Extra='8' if i==count-1 else None,
                            SecondExtra='DIFFICULTY_PRINCE' if i==count-1 else None,
                            Type='LinearScaleFromDefaultHandicap' if i==count-1 else 'ARGTYPE_IDENTITY',
                            Future={'unknown':[None,True,1,-5],'variant':i%2}),
                 operation='Update',where={'id':i}) for i in range(count)]


def test_partial_defaults_are_limited_to_known_columns_and_profitable_repetition():
    records=modifier_arguments(3)
    for i,row in enumerate(records):
        row['facts']['Type']=f'unique-{i}'
        row['facts']['Extra']={'unknown':i%2}
    grouped=brief.group_records(records)
    assert 'Type' not in grouped['ModifierArguments']['common_facts']
    assert 'Extra' not in grouped['ModifierArguments']['common_facts']
    for row in records:
        row['source_ref']['table']='FutureTable'
    assert 'SecondExtra' not in brief.group_records(records)['FutureTable']['common_facts']


def test_tampered_condition_is_rejected_by_the_full_card_fingerprint():
    card={'id':'T','rule':{'conditions':[{'value':-5}], 'related_records':[]}, 'source_refs':[]}
    data=brief.compact(card,{})
    data['rule']['conditions'][0]['value']=5
    with pytest.raises(ValueError,match='fingerprint'):
        brief.expand(data)


def test_real_stdio_brief_matches_portable_cli_and_full_rules_without_game(monkeypatch, committed_knowledge_root):
    root=committed_knowledge_root
    monkeypatch.setenv('CIV6_KNOWLEDGE_DIR',str(root))
    ids=['CIVILIZATION_SUMERIA','LEADER_GILGAMESH','TECH_ARCHERY','DISTRICT_CAMPUS',
         'CIVIC_MERCENARIES','TECH_SATELLITES','UNIT_SPY']
    # Public lookups below use the actual built distribution; no captures or writes.
    async def scenario(session):
        for ident in ids:
            full=cli(root,'show',ident,'--level','rule')
            expected=cli(root,'show',ident,'--level','brief')
            result=await session.call_tool('get_knowledge',{'entry_id':ident,'level':'brief'})
            data=json.loads(result.content[0].text)
            assert data['status']=='found',data
            assert brief.expand(data)==full
            assert all(data[key]==value for key,value in expected.items())
            assert data['applicability']['current_session_verified'] is False
    session_run(monkeypatch,FakeGameState(),scenario)
