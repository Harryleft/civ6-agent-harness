"""Run the real hook process against isolated Git repositories, without a game."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


SOURCE = Path(__file__).resolve().parents[1] / "scripts" / "codex_hooks.py"


def git(root, *arguments):
    return subprocess.run(["git", *arguments], cwd=root, capture_output=True, check=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "project with spaces"
    (root / "scripts").mkdir(parents=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    shutil.copyfile(SOURCE, root / "scripts" / "codex_hooks.py")
    shutil.copyfile(SOURCE.with_name("runtime_lint.py"), root / "scripts" / "runtime_lint.py")
    (root / "src" / "example.py").write_text("value = 1\n", encoding="utf-8")
    (root / ".gitignore").write_text(".scratch/\n", encoding="utf-8")
    git(root, "init")
    git(root, "config", "user.name", "Hook Test")
    git(root, "config", "user.email", "hook@example.invalid")
    git(root, "add", ".")
    git(root, "commit", "-m", "fixture")
    return root


def hook(root, kind, **extra):
    event = {"hook_event_name": kind, "cwd": str(root), "session_id": "test-session", **extra}
    result = subprocess.run([sys.executable, str(root / "scripts" / "codex_hooks.py")],
                            cwd=root, input=json.dumps(event), text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert not result.stderr
    return json.loads(result.stdout)


def report(root):
    return json.loads(next((root / ".scratch" / "codex-hooks").glob("*/report.json")).read_text(encoding="utf-8"))


def test_untracked_file_is_checked_without_executing_it(repo):
    assert hook(repo, "SessionStart") == {}
    (repo / "tests" / "test_new.py").write_text("raise RuntimeError('must not execute')  \n", encoding="utf-8")
    assert hook(repo, "SessionStart", source="resume") == {}
    output = hook(repo, "Stop")
    assert output["decision"] == "block"
    data = report(repo)
    assert data["python_files_checked"] == 1
    assert any("whitespace" in issue for issue in data["issues"])
    assert "uv run --locked pytest -q tests/test_new.py" in data["suggested_commands"]


def test_stop_rejects_import_time_game_startup(repo):
    hook(repo, "SessionStart")
    (repo / "scripts" / "bad.py").write_text("from asyncio import run\nrun(main())\n")
    output = hook(repo, "Stop")
    assert output["decision"] == "block" and "bad.py:2:1: CIV604" in output["reason"]


def test_stop_flags_planner_transport_and_points_to_offline_checks(repo):
    hook(repo, "SessionStart")
    path = repo / "src/civ_mcp/planning/victory.py"
    path.parent.mkdir(parents=True)
    path.write_text("from .. import server\nraise RuntimeError('never run')\n")
    proof = repo / "docs/planning/Bounds.lean"
    proof.parent.mkdir(parents=True)
    proof.write_text("import Std\n")
    output = hook(repo, "Stop")
    assert "lean -j1 -DwarningAsError=true docs/planning/Bounds.lean" in report(repo)["suggested_commands"]
    assert output["decision"] == "block" and "CIV606" in output["reason"]
    assert "uv run --locked civ6 test planning" in report(repo)["suggested_commands"]
