"""Regression coverage at portable knowledge CLI and isolated SQLite boundaries."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from test_knowledge_capture import setup_inputs

ROOT = Path(__file__).resolve().parents[1] / 'civ6_knowledge'


def capture_fixture(tmp_path, game, user, manifest):
    output = tmp_path / 'captured.json'
    result = subprocess.run([
        sys.executable, str(ROOT / 'capture.py'), '--game-root', str(game),
        '--user-root', str(user), '--steam-manifest', str(manifest), '--output', str(output),
    ], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    return json.loads(output.read_text(encoding='utf-8'))


def test_capture_fills_config_translation_and_base_game_text_without_overwrite(tmp_path):
    game, user, manifest = setup_inputs(tmp_path)
    with sqlite3.connect(user / 'Cache/DebugGameplay.sqlite') as conn:
        conn.execute('CREATE TABLE Victories (VictoryType TEXT, Name TEXT)')
        conn.execute("INSERT INTO Victories VALUES ('VICTORY_DIPLOMATIC','LOC_VICTORY_DIPLOMATIC_NAME')")
        conn.execute('CREATE TABLE UnitPromotions (UnitPromotionType TEXT, Name TEXT)')
        conn.execute("INSERT INTO UnitPromotions VALUES ('PROMOTION_GDR_AA_DEFENSE','LOC_PROMOTION_GDR_AA_DEFENSE_NAME')")
    with sqlite3.connect(user / 'Cache/DebugLocalization.sqlite') as conn:
        conn.executemany('INSERT INTO LocalizedText VALUES (?,?,?)', [
            ('en_US', 'LOC_VICTORY_DIPLOMATIC_NAME', 'Cached Diplomatic Victory'),
            ('zh_Hans_CN', 'LOC_PROMOTION_GDR_AA_DEFENSE_NAME', '缓存无人机防空'),
        ])
    text = game / 'Assets/DLC/Expansion2/Text'
    (text / 'en_US').mkdir(parents=True)
    (text / 'Expansion2_Translations_ConfigText.xml').write_text('''<GameData><LocalizedText>
        <Replace Tag="LOC_VICTORY_DIPLOMATIC_NAME" Language="zh_Hans_CN"><Text>外交胜利</Text></Replace>
        <Replace Tag="LOC_VICTORY_DIPLOMATIC_NAME" Language="en_US"><Text>Do not replace cache</Text></Replace>
        </LocalizedText></GameData>''', encoding='utf-8')
    (text / 'en_US/Expansion2_Promotions_Text.xml').write_text('''<GameData><BaseGameText>
        <Row Tag="LOC_PROMOTION_GDR_AA_DEFENSE_NAME"><Text>Drone Air Defense</Text></Row>
        </BaseGameText></GameData>''')
    captured = capture_fixture(tmp_path, game, user, manifest)
    assert captured['localization']['LOC_VICTORY_DIPLOMATIC_NAME'] == {'zh_Hans_CN': '外交胜利', 'en_US': 'Cached Diplomatic Victory'}
    assert captured['localization']['LOC_PROMOTION_GDR_AA_DEFENSE_NAME'] == {'zh_Hans_CN': '缓存无人机防空', 'en_US': 'Drone Air Defense'}
    path = captured['localization_sources']['LOC_VICTORY_DIPLOMATIC_NAME']['zh_Hans_CN']
    assert path.endswith('/Expansion2_Translations_ConfigText.xml')
    assert any(row['path'] == path and len(row['sha256']) == 64 for row in captured['sources'])
