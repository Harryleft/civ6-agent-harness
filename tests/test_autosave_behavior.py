"""Characterize duplicate autosave implementations before choosing a canonical one.

These are behavior comparisons, not approval of either directory policy. Native
Windows/macOS/Linux filesystem behavior is checked by the existing CI matrix.
"""
import os

import pytest
from civ_api import autosave, game_launcher


def directories(tmp_path, monkeypatch):
    single = tmp_path / "Single"
    auto = single / "auto"
    auto.mkdir(parents=True)
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(single))
    monkeypatch.setattr(game_launcher, "SAVE_DIR", str(auto))
    return single, auto


def save(directory, name, mtime):
    path = directory / (name + ".Civ6Save")
    path.write_bytes(name.encode("ascii"))
    os.utime(path, (mtime, mtime))
    return path


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_empty_directories_have_the_same_result(tmp_path, monkeypatch, platform):
    directories(tmp_path, monkeypatch)
    monkeypatch.setattr(autosave, "_IS_LINUX", platform == "linux")
    assert autosave.get_latest_autosave() is None
    assert game_launcher.get_latest_autosave() is None
    assert game_launcher.list_autosaves() == []


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_auto_save_ordering_matches_when_no_manual_checkpoint_exists(tmp_path, monkeypatch, platform):
    _, auto = directories(tmp_path, monkeypatch)
    monkeypatch.setattr(autosave, "_IS_LINUX", platform == "linux")
    save(auto, "AutoSave_0001", 10)
    save(auto, "AutoSave_0002", 30)
    save(auto, "AutoSave_0003", 20)
    assert autosave.get_latest_autosave() == game_launcher.get_latest_autosave() == "AutoSave_0002"
    assert game_launcher.list_autosaves() == ["AutoSave_0002", "AutoSave_0003", "AutoSave_0001"]


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_manual_checkpoint_fallback_and_priority_are_not_equivalent(tmp_path, monkeypatch, platform):
    single, auto = directories(tmp_path, monkeypatch)
    monkeypatch.setattr(autosave, "_IS_LINUX", platform == "linux")
    save(single, "0_MCP_0009", 40)
    assert autosave.get_latest_autosave() == "0_MCP_0009"
    assert game_launcher.get_latest_autosave() is None

    save(auto, "AutoSave_0001", 10)
    expected = "AutoSave_0001" if platform == "linux" else "0_MCP_0009"
    assert autosave.get_latest_autosave() == expected
    assert game_launcher.get_latest_autosave() == "AutoSave_0001"


def test_extension_removal_and_limit_behavior_remain_visible(tmp_path, monkeypatch):
    _, auto = directories(tmp_path, monkeypatch)
    save(auto, "AutoSave_part.Civ6Save.backup", 10)
    assert autosave.get_latest_autosave() == "AutoSave_part.Civ6Save.backup"
    assert game_launcher.get_latest_autosave() == "AutoSave_part.backup"
    assert game_launcher.list_autosaves(0) == []


def test_stat_failures_are_not_silently_reinterpreted_as_no_save(tmp_path, monkeypatch):
    _, auto = directories(tmp_path, monkeypatch)
    save(auto, "AutoSave_0001", 10)

    def fail(_path):
        raise OSError("simulated stat failure")

    monkeypatch.setattr(os.path, "getmtime", fail)
    for implementation in (autosave.get_latest_autosave, game_launcher.get_latest_autosave):
        with pytest.raises(OSError, match="simulated stat failure"):
            implementation()
