"""Discover required facts locally without crossing the Runtime I/O boundary."""

import pytest

from civ_api import HelpRequested, parse_command
from test_debug_cli import run_fake


def help_for(command):
    with pytest.raises(HelpRequested) as result:
        parse_command(command + " --help")
    return result.value.document


@pytest.mark.parametrize("command,required", [
    ("city list", ["majority religion ID/name", "-1=none", "0=valid ID", "null/unknown=unknown", "InGame", "GameCore freshness is unverified"]),
    ("map area", ["GameCore_Tuner Plot:GetYield", "native decimals and negative", "InGame city workforce", "F/P zeros", "G/S/C/Fa=0", "no yield block=unknown"]),
    ("government list", ["can_change_at_all", "can_change_now", "can_select_now/refusal_reasons", "Keep-current ACK", "Paid policy unlock"]),
    ("unit combat-preview", ["Runtime preflight", "before CanStartOperation", "eligible AIR attacks", "Theological combat is unsupported", "do not guarantee actual damage", "resources, queues and pending", "hidden state/RNG"]),
    ("save reload", ["active-game reload", "current run", "Save verification results separately", "state overview, unit list, city list", "then pending", "transport_unknown"]),
    ("save load", ["Menu-only load", "--source-run/--sha256", "creates a new run", "then pending"]),
    ("game recover", ["explicit authorized fault recovery", "slow turn alone", "registered checkpoints", "then pending"]),
])
def test_short_help_exposes_fact_and_refusal_contracts(command, required):
    doc = help_for(command)
    assert all(fragment in doc["notes"] for fragment in required)
    assert len(doc["notes"].encode()) < 1400


def test_group_advertises_a_working_command_help_without_game_io(tmp_path):
    status, state, events, engine, _ = run_fake(tmp_path, "help\nhelp city\ncity list --help\nquit\n")
    overview, group, command = [e for e in events if e["event"] == "help"]
    assert "city" in overview["topics"]
    advertised = next(sub for sub in group["subcommands"] if sub["name"] == "list")
    assert advertised["help_command"] == "city list --help"
    assert command["command"] == "city list" and command["kind"] == "help"
    assert status == "PASS" and state["tool_calls"] == engine["submissions"] == 0


def test_help_rejects_action_arguments_and_broken_quotes_without_sending(tmp_path):
    status, state, events, engine, _ = run_fake(tmp_path,
        "help unit move 42 22 9\nhelp pending extra\nhelp city absent\nhelp 'city\nquit\n")
    errors = [e for e in events if e["event"] == "command_blocked"]
    assert len(errors) == 4 and all(e["hint"] for e in errors)
    assert status == "PASS" and state["tool_calls"] == 0 and engine["submissions"] == 0


def test_plan_is_a_discoverable_optional_read_in_the_same_session(tmp_path):
    status, _, events, engine, _ = run_fake(
        tmp_path,
        "help game\ngame plan --help\ngame decision --view structured\n"
        "game plan --include research --focus tech --nodes 100\nquit\n",
        scenario="decision",
    )
    group, command = [e for e in events if e["event"] == "help"]
    assert any(sub["name"] == "plan" and sub["help_command"] == "game plan --help"
               for sub in group["subcommands"])
    assert "--focus" in command["usage"]
    facts, advice = [e for e in events if e["event"] == "tool_result"]
    assert "plan" not in facts and advice["plan"]["advisory"]
    assert advice["plan"]["submitted"] is False
    assert status == "PASS" and engine["submissions"] == 0
    assert engine["observed"] == ["get_decision_context", "get_decision_context"]
