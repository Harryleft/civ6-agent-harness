"""Public offline capture CLI; all game inputs are isolated temporary files."""
from datetime import datetime
import json
import os
import plistlib
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'civ6_knowledge' / 'capture.py'


def setup_inputs(tmp_path):
    game = tmp_path / 'Contents'
    game.mkdir()
    (game / 'Info.plist').write_bytes(plistlib.dumps({
        'CFBundleShortVersionString': '1.4.6', 'CFBundleVersion': '376653.178',
    }))
    user = tmp_path / 'user'
    (user / 'Cache').mkdir(parents=True)
    (user / 'Logs').mkdir()
    started = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    (user / 'Logs/Startup.log').write_text(f'[{started}]\tGame Version = 1.0.12.54 (951533)\n')
    (user / 'Logs/Modding.log').write_text('Enabled Mods (in no particular order):\n[123.0] 4873eb62-8ccc-4574-b784-dda455e74e68 (Expansion2)\nnext\n')
    manifest = tmp_path / 'appmanifest.acf'
    manifest.write_text('"buildid" "15296837"\n"LastOwner" "private-account"')
    with sqlite3.connect(user / 'Cache/DebugGameplay.sqlite') as con:
        for table, key in [('Technologies', 'TechnologyType'), ('Civics', 'CivicType'),
                           ('Districts', 'DistrictType'), ('Resolutions', 'ResolutionType'),
                           ('ProposalTypes', 'ProposalType'), ('VotingBlockers', 'VotingBlockerType')]:
            con.execute(f'CREATE TABLE {table} ({key} TEXT, Name TEXT)')
        con.execute("INSERT INTO Technologies VALUES ('TECH_WRITING','LOC_WRITING')")
    con.close()
    with sqlite3.connect(user / 'Cache/DebugLocalization.sqlite') as con:
        con.execute('CREATE TABLE LocalizedText (Language TEXT,Tag TEXT,Text TEXT)')
        con.executemany('INSERT INTO LocalizedText VALUES (?,?,?)', [
            ('zh_Hans_CN', 'LOC_WRITING', '写作'), ('en_US', 'LOC_WRITING', 'Writing'),
            ('en_US', 'LOC_UNRELATED', 'unrelated'),
        ])
    con.close()
    return game, user, manifest


def capture(tmp_path, game, user, manifest):
    output = tmp_path / 'knowledge/sources/snapshot.json'
    result = subprocess.run([sys.executable, str(SCRIPT), '--game-root', str(game),
                             '--user-root', str(user), '--steam-manifest', str(manifest),
                             '--output', str(output)], text=True, capture_output=True)
    return result, output


@pytest.mark.skipif(sys.platform != 'win32', reason='验证 Windows 默认代码页下的文件编码')
def test_capture_writes_utf8_without_inherited_utf8_mode(tmp_path):
    game, user, manifest = setup_inputs(tmp_path)
    output = tmp_path / 'knowledge/sources/snapshot.json'
    env = dict(os.environ, PYTHONUTF8='0')
    result = subprocess.run(
        [sys.executable, '-X', 'utf8=0', str(SCRIPT), '--game-root', str(game),
         '--user-root', str(user), '--steam-manifest', str(manifest), '--output', str(output)],
        stdin=subprocess.DEVNULL, capture_output=True, env=env,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(output.read_bytes().decode('utf-8'))
    assert data['localization']['LOC_WRITING']['zh_Hans_CN'] == '写作'


def test_capture_missing_database_never_creates_or_replaces_game_files(tmp_path):
    game, user, manifest = setup_inputs(tmp_path)
    database = user / 'Cache/DebugGameplay.sqlite'
    database.unlink()
    result, output = capture(tmp_path, game, user, manifest)
    assert result.returncode == 2
    assert not database.exists()
    assert not output.exists()


def test_capture_keeps_existing_sibling_file_and_publishes_complete_output(tmp_path):
    game, user, manifest = setup_inputs(tmp_path)
    directory = tmp_path / 'knowledge/sources'
    directory.mkdir(parents=True)
    sibling = directory / 'snapshot.tmp'
    sibling.write_bytes(b'independent capture in progress')
    result, output = capture(tmp_path, game, user, manifest)
    assert result.returncode == 0
    assert sibling.read_bytes() == b'independent capture in progress'
    assert json.loads(output.read_text(encoding='utf-8'))['tables']['Technologies']


def test_extend_installed_preserves_cache_and_rejects_changed_project_xml(tmp_path):
    game, user, manifest = setup_inputs(tmp_path)
    dlc = game / 'Assets/DLC/Test'
    dlc.mkdir(parents=True)
    (dlc / 'Sample.modinfo').write_text('''<Mod id="sample">
        <ActionCriteria><Criteria id="xp2"><RuleSetInUse>RULESET_EXPANSION_2</RuleSetInUse></Criteria></ActionCriteria>
        <InGameActions><UpdateDatabase id="test" criteria="xp2"><File>Projects.xml</File></UpdateDatabase></InGameActions>
        </Mod>''')
    definition = dlc / 'Projects.xml'
    definition.write_text('<GameInfo><Projects><Row ProjectType="PROJECT_DEMO" Cost="50"/></Projects></GameInfo>')
    result, output = capture(tmp_path, game, user, manifest)
    assert result.returncode == 0
    full = output.read_bytes()
    previous = json.loads(full)
    assert previous['tables'].pop('InstalledRuleRows')[0]['facts']['Cost'] == '50'
    previous['tables']['InstalledRuleRows'] = []
    output.write_text(json.dumps(previous), encoding='utf-8')
    command = [sys.executable, str(SCRIPT), '--game-root', str(game), '--extend-installed', str(output), '--output', str(output)]
    (user / 'Cache/DebugGameplay.sqlite').unlink()
    assert subprocess.run(command, capture_output=True).returncode == 0
    assert output.read_bytes() == full
    definition.write_text(definition.read_text() + '\n')
    result = subprocess.run(command, capture_output=True)
    assert result.returncode == 2 and b'installed source differs' in result.stderr
    assert output.read_bytes() == full
