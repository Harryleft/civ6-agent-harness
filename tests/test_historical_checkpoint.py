"""Explicit archived sources start new runs; ordinary recovery stays scoped."""
import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from civ_api import checkpoints, game_launcher
from test_server import TestSaveTools as SaveToolFixture
from test_server import isolated_server  # Reuse its temporary save/registry paths.


def archive(tmp_path, monkeypatch):
    monkeypatch.setattr(checkpoints,'CHECKPOINT_DIR',tmp_path/'records')
    monkeypatch.setattr(game_launcher,'SINGLE_SAVE_DIR',str(tmp_path))
    assert checkpoints.begin_baseline_run('benchmark_gold_tun_1') is None
    (tmp_path/'source.Civ6Save').write_bytes(b'original completed historical save')
    checkpoints.mark_complete('source')
    assert checkpoints.record_checkpoint('source',('sumeria',-1896272000),150) is None
    record=json.loads((checkpoints.CHECKPOINT_DIR/(hashlib.sha256(b'source').hexdigest()+'.json')).read_text())
    assert checkpoints.begin_baseline_run('benchmark_gold_tun_1') is None
    return record


def test_historical_run_rejects_registration_if_source_binding_changes(tmp_path, monkeypatch):
    record = archive(tmp_path, monkeypatch)
    assert checkpoints.begin_archived_run("source", record["run_id"], record["sha256"]) is None
    marker = checkpoints.CHECKPOINT_DIR / "current-run.json"
    data = json.loads(marker.read_text())
    assert data["civilization"] == "sumeria" and data["seed"] == record["seed"]
    with pytest.raises(ValueError, match="historical source"):
        checkpoints.check_overwrite_target("source")
    data["source_checkpoint"]["sha256"] = "f" * 64
    marker.write_text(json.dumps(data))
    assert checkpoints.current_run() is None
    (tmp_path / "new.Civ6Save").write_bytes(b"game completed an unowned save")
    checkpoints.mark_complete("new")
    assert "OUTCOME_UNKNOWN" in checkpoints.record_checkpoint("new", ("sumeria", record["seed"]), 151)
    assert checkpoints.expected_checkpoint("new") is None


@pytest.mark.parametrize('change',['hash','run','file','unregistered'])
def test_archived_source_requires_exact_registered_identity_and_bytes(tmp_path,monkeypatch,change):
    record=archive(tmp_path,monkeypatch)
    run,sha,name=record['run_id'],record['sha256'],'source'
    if change=='hash':sha='f'*64
    if change=='run':run='e'*32
    if change=='file':(tmp_path/'source.Civ6Save').write_bytes(b'changed')
    if change=='unregistered':name='unknown'
    marker=(checkpoints.CHECKPOINT_DIR/'current-run.json').read_bytes()
    assert checkpoints.archived_checkpoint(name,run,sha) is None
    assert checkpoints.begin_archived_run(name,run,sha).startswith('ERR:OUTCOME_UNKNOWN')
    assert (checkpoints.CHECKPOINT_DIR/'current-run.json').read_bytes()==marker


@pytest.mark.parametrize('failure',['success','wrong_world','changed_file','pending','incomplete_arguments'])
def test_real_loader_only_rotates_run_after_complete_historical_confirmation(monkeypatch,failure):
    # The existing fixture supplies the real GameState/native-menu adapter.
    _,game=SaveToolFixture().prepare_real_menu_load()
    # Fixture identity is Rome; explicitly map its test-only origin.
    monkeypatch.setitem(checkpoints._BASELINES,'test_origin',('0'*64,('rome',4242,1)))
    name='MySave'
    record_path=checkpoints.CHECKPOINT_DIR/(hashlib.sha256(name.encode()).hexdigest()+'.json')
    record=json.loads(record_path.read_text())
    assert checkpoints.begin_baseline_run() is None
    marker=(checkpoints.CHECKPOINT_DIR/'current-run.json').read_bytes()
    options={'source_run_id':record['run_id'],'expected_sha256':record['sha256']}
    if failure=='pending':game._pending_save=True
    if failure=='incomplete_arguments':options.pop('expected_sha256')
    write=game.conn.execute_write
    if failure=='wrong_world':game.conn.identity=('rome',99)
    if failure=='changed_file':
        async def changed(query,timeout=None):
            value=await write(query,timeout)
            if 'local tr = p:GetTreasury()' in query:
                (Path(game_launcher.SINGLE_SAVE_DIR)/'MySave.Civ6Save').write_bytes(b'changed while loading')
            return value
        game.conn.execute_write=changed
    result=asyncio.run(game.load_game_save(name,**options))
    if failure=='success':
        assert result.startswith('Loaded MySave:') and not game.replacement_pending
        current=json.loads((checkpoints.CHECKPOINT_DIR/'current-run.json').read_text())
        assert current['run_id']!=record['run_id'] and current['source_checkpoint']['name']=='MySave'
        assert record_path.read_text() and json.loads(record_path.read_text())==record
    else:
        assert not result.startswith('Loaded ')
        assert (checkpoints.CHECKPOINT_DIR/'current-run.json').read_bytes()==marker
        if failure in {'pending','incomplete_arguments'}:assert not game.conn.load_calls
        else:assert len(game.conn.load_calls)==1 and game.replacement_pending


@pytest.mark.parametrize("observed_seed", [4242, 98])
def test_registered_original_only_starts_run_after_native_world_readback(observed_seed):
    _, game = SaveToolFixture().prepare_real_menu_load()
    payload = b"CIV6" + checkpoints._SAVE_TURN_PROPERTY + (12).to_bytes(4, "little")
    path = Path(game_launcher.SINGLE_SAVE_DIR) / "Advanced source.Civ6Save"
    path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    previous = checkpoints.current_run()
    checkpoints.register_original(path.name, digest, "CIVILIZATION_ROME", 4242, 12)
    assert checkpoints.current_run() == previous
    game.conn.identity = ("rome", observed_seed)
    result = asyncio.run(game.load_game_save("Advanced source"))
    assert len(game.conn.load_calls) == 1
    if observed_seed == 4242:
        assert result.startswith("Loaded Advanced source")
        assert checkpoints.current_run().baseline_sha256 == digest
    else:
        assert "OUTCOME_UNKNOWN" in result
        assert checkpoints.current_run() == previous


def test_reload_explains_which_entry_can_open_a_registered_original():
    _, game = SaveToolFixture().prepare_real_menu_load()
    payload = b"CIV6" + checkpoints._SAVE_TURN_PROPERTY + (12).to_bytes(4, "little")
    path = Path(game_launcher.SINGLE_SAVE_DIR) / "New opening.Civ6Save"
    path.write_bytes(payload)
    checkpoints.register_original(path.name, hashlib.sha256(payload).hexdigest(), "CIVILIZATION_ROME", 4242, 12)
    result = asyncio.run(game.reload_game_save("New opening"))
    assert result.outcome["code"] == "ORIGINAL_REQUIRES_MENU"
    assert "save load 'New opening'" in result
    assert game.conn.load_calls == []


def test_wrong_run_reload_reports_the_scope_and_keeps_the_original_save():
    _, game = SaveToolFixture().prepare_real_menu_load()
    assert checkpoints.begin_baseline_run() is None
    result = asyncio.run(game.reload_game_save("MySave"))
    assert result.outcome["status"] == "not_submitted"
    assert "current run" in result and "--source-run" in result and "--sha256" in result
    assert game.conn.load_calls == []


@pytest.mark.parametrize("change", ["none", "bytes", "marker", "during_startup", "other_run"])
def test_recover_only_the_verified_origin_of_this_branch(tmp_path, monkeypatch, change):
    _, game = SaveToolFixture().prepare_real_menu_load()
    original = checkpoints.verified_checkpoint("MySave")
    assert checkpoints.begin_archived_run("MySave", original.run_id, original.sha256) is None
    branch = checkpoints.current_run()
    calls = []

    async def stop():
        calls.append("stop")
        return game_launcher.ProcessResult(True, "stopped")

    async def start():
        calls.append("start")
        if change == "during_startup":
            assert checkpoints.begin_archived_run("MySave", original.run_id, original.sha256) is None
        return game_launcher.ProcessResult(True, "started")

    monkeypatch.setattr(game_launcher, "stop_game", stop)
    monkeypatch.setattr(game_launcher, "start_game", start)
    if change == "bytes":
        (tmp_path / "MySave.Civ6Save").write_bytes(b"wrong")
    if change == "marker":
        marker = checkpoints.CHECKPOINT_DIR / "current-run.json"
        data = json.loads(marker.read_text())
        data["source_checkpoint"]["sha256"] = "0" * 64
        marker.write_text(json.dumps(data))
    if change == "other_run":
        assert checkpoints.begin_baseline_run("test_origin") is None

    assert checkpoints.verified_checkpoint("MySave", allow_baseline=False) is None
    listing = asyncio.run(game.list_saves())
    result = asyncio.run(game.restart_and_load("MySave"))
    if change == "none":
        assert "game recover MySave" in listing
        assert result.outcome["data"]["checkpoint_verified"] and len(game.conn.load_calls) == 1
        assert checkpoints.current_run() == branch
        assert checkpoints.archived_checkpoint("MySave", original.run_id, original.sha256)
    elif change == "during_startup":
        assert calls == ["stop", "start"] and "OUTCOME_UNKNOWN" in result and not game.conn.load_calls
    else:
        assert not calls and result.outcome["status"] == "not_submitted"
        assert "game recover MySave" not in listing
