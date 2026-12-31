import json
import subprocess
import sys

import pytest

from scripts.civ_learn.production import CAMPUS
from scripts.civ_strategy import memory, record
from test_strategy_audit import _session


def test_independent_cli_restarts_only_see_the_chosen_prefix(tmp_path):
    transcript, ledger, _, turn, _ = _session(tmp_path)
    log = transcript.read_bytes().splitlines(keepends=True)
    notes = tmp_path / "decisions.jsonl"
    cmd = [sys.executable, "-m", "scripts.civ_strategy.memory", transcript, ledger, "--journal", notes]

    def snapshot(n, *args):
        text = subprocess.check_output([*cmd, "--through", str(n), "--format", "json", *args])
        return json.loads(text)

    transcript.write_bytes(b"".join(log[:4]))
    note = dict(kind="decide", level="A", city=65536, item=CAMPUS, choice="学院项目", alternatives=["练兵"],
                reason="局势稳定", expected="四回合完工", due=turn+4, reconsider="交战重评")
    view = snapshot(4, "--note", json.dumps(note))
    key = view["declarations"][0]["id"]
    assert not view["orders"] and not view["alerts"]
    assert view["recovery"]["proposals"][0]["requests"] == [] and "未见对应请求" in memory.guidance(view)
    transcript.write_bytes(b"".join(log))
    assert snapshot(4, "--before-note")["declarations"] == []
    assert snapshot(4) == view
    assert snapshot(5)["pending"][0]["request"] == 5
    order, = snapshot(6)["orders"]
    assert order["declaration"] == key and order["native"] == "confirmed" and order["readback"] is None
    queue = snapshot(8)
    assert queue["orders"][0]["readback_match"] and queue["orders"][0]["completed_turn"] is None
    assert queue["orders"][0]["completion_delta"] is None and queue["recovery"]["proposals"][0]["requests"] == [5]
    assert not queue["terminal"] and "局势稳定" in memory.handoff(queue)
    final = snapshot(10)
    assert final["terminal"]["is_defeat"] and final["recovery"]["mode"] == "stop"
    before = notes.read_bytes()
    with pytest.raises(ValueError, match="latest"):
        memory.restore(transcript, ledger, notes, 4, note=dict(note, choice="新选择"))
    with pytest.raises(ValueError, match="branch"):
        memory.restore(transcript, ledger, notes, 11)
    assert notes.read_bytes() == before


def test_later_review_cannot_hide_unresolved_action_or_leak_into_earlier_view(tmp_path):
    path, ledger, _, turn, _ = _session(tmp_path, native="unknown")
    log = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b"".join(log[:4]))
    notes = tmp_path / "notes"
    first = memory.restore(path, ledger, notes, note=dict(kind="decide", level="B", reason="科技",
                          choice="学院", expected="等待通知", reconsider="外交", due=turn))
    key = first["declarations"][0]["id"]
    assert first["alerts"] == [dict(parent=key, reasons=[f"T{turn} 到期"])]
    assert first["recovery"]["mode"] == "review"
    path.write_bytes(b"".join(log[:8]))
    record.record(path, ledger, "S0", {})
    before = notes.read_bytes()
    with pytest.raises(ValueError, match="latest"):
        memory.restore(path, ledger, notes, note=dict(kind="review", parent=key, verdict="close", reason="未验证"))
    assert memory.restore(path, ledger, notes, 4) == first and notes.read_bytes() == before
    view = memory.restore(path, ledger, notes)
    assert view["orders"][0]["readback_match"] and view["pending"] and "未决" in memory.current(view)
    assert view["recovery"]["mode"] == "reconcile" and "禁止重发" in memory.guidance(view)
    assert "未记录主动声明" in memory.markdown(memory.restore(path, ledger))


def test_hidden_current_note_and_broken_future_transcript_are_not_used(tmp_path):
    path, ledger, _, turn, _ = _session(tmp_path)
    log = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b"".join(log[:4]))
    notes = tmp_path / "notes"
    note = dict(kind="decide", level="A", reason="没有威胁", choice="学院", expected="四回合后完工",
                reconsider="交战", due=turn + 4, alternatives=["守城"])
    first = memory.restore(path, ledger, notes, note=note)
    path.write_bytes(b"".join(log[:8]))
    record.record(path, ledger, "S0", {})
    updated = memory.restore(path, ledger, notes, note=dict(kind="review", parent=first["declarations"][0]["id"],
                             verdict="defer", reason="核对期限", due=turn+1))
    assert "尚待核实" in memory.handoff(updated)
    path.write_bytes(path.read_bytes() + b'{"sequence":9,')
    assert memory.restore(path, ledger, notes, 4) == first
    earlier = memory.restore(path, ledger, notes, 8, before_note=True)
    assert earlier["declarations"] == first["declarations"] and not earlier["alerts"]
    assert "核对期限" not in memory.markdown(earlier)


def _production_command(tmp_path, flag="--execute", preview=CAMPUS):
    path, ledger, *_ = _session(tmp_path)
    events = list(map(json.loads, path.read_text().splitlines()))
    request = events[4]
    command = dict(event="command", run_id="test", sequence=5,
                   input=f"city set-production 65536 PROJECT {CAMPUS} {flag}")
    dry = dict(event="dry_run", run_id="test", sequence=6, tool=request["tool"],
               arguments=dict(request["arguments"], item_name=preview), schema_valid=True,
               static_arguments_valid=True, potentially_mutating=True, would_send=False,
               local_policy_allows_execution=True, scope="schema_only", pending_checked=False)
    for event in events[4:]:
        event["sequence"] += 2
        if "request" in event:
            event["request"] += 2
    events[4:4] = [command, dry]
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    return path, ledger


@pytest.mark.parametrize("through", [5, 6])
def test_production_command_awaits_dispatch_without_inventing_a_request(tmp_path, through):
    path, ledger = _production_command(tmp_path)
    view = memory.restore(path, ledger, through=through)
    assert not view["orders"] and not view["pending"]
    assert view["recovery"]["mode"] == "await_command"
    assert "勿重发" in memory.guidance(view)


def test_production_command_tracks_actual_request_confirmation_and_readback(tmp_path):
    path, ledger = _production_command(tmp_path)
    started = memory.restore(path, ledger, through=7)
    assert started["recovery"]["mode"] == "reconcile" and started["pending"][0]["request"] == 7
    confirmed = memory.restore(path, ledger, through=8)
    assert confirmed["recovery"]["mode"] == "resume" and not confirmed["pending"]
    order, = confirmed["orders"]
    assert order["native"] == "confirmed" and order["request"] == 7 and order["readback"] is None
    observed, = memory.restore(path, ledger, through=10)["orders"]
    assert observed["readback"] == 10 and observed["readback_match"] and observed["observed"] == CAMPUS


@pytest.mark.parametrize("flag, preview", [
    ("--dry-run", CAMPUS), ("--execute", "PROJECT_ENHANCE_DISTRICT_INDUSTRIAL_ZONE"),
])
def test_unrelated_production_preview_does_not_match_execution(tmp_path, flag, preview):
    path, ledger = _production_command(tmp_path, flag, preview)
    view = memory.restore(path, ledger, through=6)
    assert not view["orders"] and not view["pending"]
    assert view["recovery"]["mode"] != "await_command"
