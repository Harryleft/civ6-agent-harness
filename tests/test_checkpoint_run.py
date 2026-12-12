"""Current baseline-run ownership at the checkpoint and public loader seams."""
import importlib

from civ_api import checkpoints, game_launcher, main


def test_run_ownership_survives_in_memory_completion_loss(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    assert checkpoints.begin_baseline_run() is None
    (tmp_path / "result.Civ6Save").write_bytes(b"completed checkpoint")
    checkpoints.mark_complete("result")
    assert checkpoints.record_checkpoint("result", ("sumeria", 719665280), 21) is None
    importlib.reload(checkpoints)
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    assert checkpoints.expected_checkpoint("result") == ("sumeria", 719665280, 21)


def test_explicit_original_pins_bytes_without_claiming_game_then_allows_checkpoint(tmp_path, monkeypatch, capsys):
    import hashlib
    import json
    import pytest

    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    path = tmp_path / "Prince Japan.Civ6Save"
    contents = b"CIV6" + checkpoints._SAVE_TURN_PROPERTY + bytes([1, 0, 0, 0]) + b"native fixture"
    path.write_bytes(contents)
    digest = hashlib.sha256(contents).hexdigest()
    cmd = ["checkpoint", "register-original", path.name, "--sha256", digest, "--civilization",
           "CIVILIZATION_JAPAN", "--seed", "-728", "--turn", "1"]
    assert checkpoints.verified_checkpoint("Prince Japan") is None
    assert main([*cmd, "--output", str(tmp_path / "proof")]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["run_started"] is False
    assert checkpoints.current_run() is None
    expected = checkpoints.verified_checkpoint("Prince Japan")
    assert expected.identity == ("japan", -728, 1) and expected.sha256 == digest
    assert checkpoints.verified_checkpoint("Prince Japan", allow_baseline=False) is None
    assert checkpoints.is_original_baseline_name("PRINCE JAPAN.CIV6SAVE. ")
    with pytest.raises(ValueError, match="original"):
        checkpoints.check_overwrite_target("Prince Japan")
    assert checkpoints.begin_baseline_run("Prince Japan.Civ6Save") is None
    run_id = checkpoints.current_run_for(("japan", -728))
    (tmp_path / "later.Civ6Save").write_bytes(b"checkpoint after native completion")
    checkpoints.mark_complete("later")
    assert checkpoints.record_checkpoint("later", ("japan", -728), 40, expected_run_id=run_id) is None
    checkpoint = checkpoints.verified_checkpoint("later", allow_baseline=False)
    assert checkpoint.run_id == run_id and checkpoint.identity == ("japan", -728, 40)
    assert checkpoints.begin_baseline_run() is None
    assert checkpoints.verified_checkpoint("later", allow_baseline=False) is None
    assert checkpoints.begin_archived_run("later", run_id, checkpoint.sha256) is None
    assert checkpoints.current_run().baseline_sha256 == digest
    assert main([*cmd, "--output", str(tmp_path / "repeat")]) == 0
    capsys.readouterr()
    with pytest.raises(ValueError, match="different original"):
        checkpoints.register_original(path.name, digest, "CIVILIZATION_EGYPT", 7, 1)
    path.write_bytes(contents.replace(b"native fixture", b"changed"))
    assert checkpoints.verified_checkpoint("Prince Japan") is None
    with pytest.raises(ValueError, match="fingerprint"):
        checkpoints.register_original(path.name, digest, "CIVILIZATION_JAPAN", -728, 1)
    path.write_bytes(contents.replace(bytes([1, 0, 0, 0]) + b"native", bytes([2, 0, 0, 0]) + b"native"))
    with pytest.raises(ValueError, match="turn 1"):
        checkpoints.register_original(path.name, hashlib.sha256(path.read_bytes()).hexdigest(), "CIVILIZATION_JAPAN", -728, 1)


def test_advanced_start_registration_requires_matching_native_turn(tmp_path, monkeypatch):
    import hashlib
    import pytest

    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    payload = b"CIV6" + checkpoints._SAVE_TURN_PROPERTY + (241).to_bytes(4, "little")
    (tmp_path / "industrial.Civ6Save").write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    with pytest.raises(ValueError, match="supplied turn 1"):
        checkpoints.register_original("industrial", digest, "CIVILIZATION_FRANCE", 7, 1)
    checkpoints.register_original("industrial", digest, "CIVILIZATION_FRANCE", 7, 241)
    source = checkpoints.verified_checkpoint("industrial")
    assert source.identity == ("france", 7, 241)
    assert checkpoints.current_run() is None


def test_starting_run_preserves_existing_sibling_work_file(tmp_path, monkeypatch):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path)
    sibling = tmp_path / "current-run.tmp"
    sibling.write_bytes(b"independent native checkpoint metadata")
    assert checkpoints.begin_baseline_run() is None
    assert sibling.read_bytes() == b"independent native checkpoint metadata"
    assert checkpoints.current_run() is not None


def test_checkpoint_never_acknowledges_metadata_its_reader_rejects(tmp_path, monkeypatch):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    monkeypatch.setitem(checkpoints._BASELINES, "test-map", ("f" * 64, ("aztec", 1, 1)))
    assert checkpoints.begin_baseline_run("test-map") is None
    (tmp_path / "checkpoint.Civ6Save").write_bytes(b"completed save")
    for seed, turn in [(True, 3), (1, True), (1, 1.5), (1, "3")]:
        checkpoints.mark_complete("checkpoint")
        result = checkpoints.record_checkpoint("checkpoint", ("aztec", seed), turn)
        assert isinstance(result, str) and "OUTCOME_UNKNOWN" in result
        assert checkpoints.verified_checkpoint("checkpoint") is None


def test_registry_listing_ignores_unrelated_json_with_checkpoint_like_fields(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    assert checkpoints.begin_baseline_run() is None
    (tmp_path / "official.Civ6Save").write_bytes(b"save")
    checkpoints.mark_complete("official")
    assert checkpoints.record_checkpoint("official", ("sumeria", 719665280), 31) is None
    record = json.loads(checkpoints._record_path("official").read_text())
    (checkpoints.CHECKPOINT_DIR / "copied-metadata.json").write_text(json.dumps(record | {"name": "misleading"}))
    assert checkpoints.registered_names() == ["official"]


def test_copy_of_registered_checkpoint_cannot_become_an_independent_original(tmp_path, monkeypatch):
    import hashlib
    import pytest

    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    assert checkpoints.begin_baseline_run() is None
    contents = b"CIV6" + checkpoints._SAVE_TURN_PROPERTY + (70).to_bytes(4, 'little') + b"archived"
    (tmp_path / "existing.Civ6Save").write_bytes(contents)
    checkpoints.mark_complete("existing")
    assert checkpoints.record_checkpoint("existing", ("sumeria", 719665280), 70) is None
    copy = tmp_path / "new-name.Civ6Save"
    copy.write_bytes(contents)
    assert not copy.samefile(tmp_path / "existing.Civ6Save")
    with pytest.raises(ValueError, match="checkpoint"):
        checkpoints.register_original(copy.name, hashlib.sha256(contents).hexdigest(), "CIVILIZATION_SUMERIA", 719665280, 70)
    assert checkpoints.registered_original("new-name") is None
