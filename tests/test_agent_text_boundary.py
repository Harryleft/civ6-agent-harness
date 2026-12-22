"""Keep agent instructions minimal while preserving public documentation."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / "audit/agent_text"
POLICY = json.loads((AUDIT / "boundary.json").read_text(encoding="utf-8"))


def test_root_agent_instructions_are_minimal():
    contract = POLICY["root"]
    root = (ROOT / contract["path"]).read_text(encoding="utf-8")
    assert root == contract["exact"]
    for alias, target in contract["aliases"].items():
        path = ROOT / alias
        if path.is_symlink():
            assert path.readlink().as_posix() == target
        else:  # Git may materialize symlinks as plain files on Windows.
            assert path.read_text(encoding="utf-8") in {target, root}


def test_public_readmes_link_to_each_other_and_setup():
    # The ablation measured agent tasks, not whether visitors could get started.
    for name, translation in (("README.md", "README.en.md"), ("README.en.md", "README.md")):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert f"]({translation})" in text, name
        assert "](docs/installation.md)" in text, name
    for guide in POLICY["public_guides"]:
        assert (ROOT / guide).is_file(), guide


def test_only_public_guides_and_historical_evidence_in_inventoried_directories():
    guides = set(POLICY["public_guides"])
    historical = tuple(POLICY["historical_markdown_prefixes"])
    unexpected = []
    for directory in POLICY["inventoried_directories"]:
        base = ROOT / directory
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if path.suffix not in {".md", ".mdc"} or not (path.is_file() or path.is_symlink()):
                continue
            relative = path.relative_to(ROOT).as_posix()
            if relative not in guides and not relative.startswith(historical):
                unexpected.append(relative)
    assert unexpected == []


def test_generic_skills_and_pruned_plugin_stay_disabled():
    for directory in (".claude", ".codex", ".cursor"):
        base = ROOT / directory
        if base.exists():
            assert list(base.rglob("SKILL.md")) == []
    for path in (ROOT / ".claude").glob("settings*.json"):
        settings = json.loads(path.read_text(encoding="utf-8"))
        enabled = settings.get("enabledPlugins", {})
        assert all(enabled.get(plugin) is not True for plugin in POLICY["disabled_plugins"])


def test_inventory_is_regenerated_after_text_changes():
    result = subprocess.run(
        [sys.executable, str(AUDIT / "inventory.py"), "--check"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_blinded_scorecard_and_prune_decision_recompute():
    result = subprocess.run(
        [sys.executable, str(AUDIT / "verify_results.py")],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
