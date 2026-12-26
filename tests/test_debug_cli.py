"""Foreground-session behavior through real stdio, with no game connection."""

import asyncio
from datetime import timedelta
from io import StringIO
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from unittest.mock import patch

import pytest
from mcp import ClientSession, StdioServerParameters

from civ_api import server
from civ_api import serve
from civ_api import Evidence


ROOT = Path(__file__).resolve().parents[1]
MOVE = 'call unit_action {"unit_id":0,"action":"move","target_x":22,"target_y":9}\n'


def test_execute_previews_once_and_preserves_pending_single_submission(tmp_path):
    command = 'unit move 0 22 9 --execute\n'
    status, state, events, engine, _ = run_fake(tmp_path,
        command + 'pending\n' + command + 'pending\nquit\n')
    assert status == 'PASS' and engine['submissions'] == 1
    assert state['tool_calls'] == 2
    assert [e['runtime']['has_pending'] for e in events if e['event'] == 'pending'] == [True, False]
    assert len([e for e in events if e['event'] == 'dry_run']) == 2
    for start in [i for i, e in enumerate(events) if e['event'] == 'tool_started']:
        assert events[start - 1]['event'] == 'dry_run'
        assert events[start - 1]['pending_checked'] is False


def fake_cli(tmp_path, stdin=subprocess.PIPE):
    driver = tmp_path / "driver.py"
    driver.write_text('''
import sys
from mcp import StdioServerParameters
from civ_mcp.devtools import debug
from civ_mcp.cli import main
original = debug.serve
async def injected(*args, **kwargs):
    server = StdioServerParameters(command=sys.executable,
        args=[%r, '--receipt', %r], cwd=%r)
    return await original(*args, **kwargs, server=server)
debug.serve = injected
raise SystemExit(main())
''' % (str(ROOT / 'tests/fake_debug_server.py'), str(tmp_path / 'engine.json'), str(ROOT)))
    return subprocess.Popen([sys.executable, str(driver), "debug", "--output", str(tmp_path / 'proof')],
        cwd=ROOT, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8')


def run_fake(tmp_path, text, timeout=None, scenario=None, *, startup_delay=0, drop_reply=None,
             drop_occurrence=1, ack_fault=None, corrupt_delivery=None, **options):
    receipt = tmp_path / "engine.json"
    evidence = Evidence(ROOT, ["debug-test"], str(tmp_path / "evidence"))
    state, events = {}, []
    fixture = ROOT / "tests/fake_debug_server.py"
    if startup_delay:
        # The fixed fixture is already installed before delaying its handshake;
        # it still replaces GameConnection, so no game can be contacted.
        wrapper = tmp_path / "delayed_debug_server.py"
        wrapper.write_text(f'''import json,runpy,sys,time
from pathlib import Path
sys.path.insert(0,{str(ROOT / "tests")!r})
from civ_mcp import server
original=server.main
def delayed_main():
    started=time.monotonic()
    time.sleep({startup_delay!r})
    Path({str(tmp_path / "startup-delay.json")!r}).write_text(json.dumps({{"elapsed_seconds":time.monotonic()-started}}))
    original()
server.main=delayed_main
runpy.run_path({str(fixture)!r},run_name="__main__")
''')
        fixture = wrapper
    params = StdioServerParameters(command=sys.executable,
        args=[str(fixture), "--receipt", str(receipt),
              *(["--snapshot", scenario] if scenario else [])], cwd=str(ROOT))
    dropped = "entire RPC reply discarded after Runtime returned"

    class FixtureSession(ClientSession):
        matching_calls = 0
        ack_interrupted = False

        async def call_tool(self, name, arguments=None, read_timeout_seconds=None,
                            progress_callback=None, *, meta=None):
            interrupt_ack = name == "ack_runtime_result" and not self.ack_interrupted and ack_fault
            if interrupt_ack:
                self.ack_interrupted = True
                if ack_fault == "before":
                    raise TimeoutError("ack request never reached Runtime")
            # 普通调用沿用会话时限，仅在专测超时时缩短单次请求的等待时间。
            if timeout is not None and read_timeout_seconds is None:
                read_timeout_seconds = timedelta(seconds=timeout)
            result = await super().call_tool(name, arguments, read_timeout_seconds=read_timeout_seconds,
                progress_callback=progress_callback, meta=meta)
            if name == drop_reply:
                self.matching_calls += 1
                if self.matching_calls == drop_occurrence:
                    raise TimeoutError(dropped)
            if interrupt_ack and ack_fault == "after":
                raise TimeoutError("ack reply discarded after SQLite committed")
            if name == "get_runtime_status" and corrupt_delivery is not None:
                status = json.loads(result.content[0].text)
                recovery = status.get("crash_recovery") or {}
                if recovery.get("status") == "settled":
                    corrupt_delivery(status, recovery["receipt"])
                    result.content[0].text = json.dumps(status)
            return result

    with patch('mcp.ClientSession', FixtureSession):
        status = asyncio.run(serve(evidence, state, offline=False, timeout=30,
                                  source=StringIO(text), emit=events.append, server=params, **options))
    if drop_reply is not None:
        # 前置写入若意外超时，不能把它当作指定的查询丢包。
        lost = next((e for e in events if e["event"] == "tool_outcome_unknown"), None)
        assert lost and lost["tool"] == drop_reply and lost["error"] == f"TimeoutError: {dropped}", lost
    return status, state, events, json.loads(receipt.read_text()), evidence


def test_real_pending_owner_survives_queries_and_confirms_without_new_submission(tmp_path):
    status, state, events, engine, evidence = run_fake(tmp_path,
        MOVE + 'pending\nstate units\npending\nquit\n' + MOVE + 'pending\nquit\n')
    pending = [event["runtime"] for event in events if event["event"] == "pending"]
    assert [value["has_pending"] for value in pending] == [True, True, False]
    assert len({(value["process_id"], value["session_id"]) for value in pending}) == 1
    assert engine["process_id"] == pending[0]["process_id"]
    assert engine["submissions"] == 1 and engine["remaining_reads"] == 0
    assert engine["observed"] == ["get_units"] and engine["phase"] == "closed"
    assert any(event.get("code") == "PENDING_ON_EXIT" for event in events)
    assert status == "PASS" and state["mcp_session_closed"] and not state["unresolved_on_exit"]
    assert (evidence.path / "debug.jsonl").is_file()
    timing = json.loads((evidence.path / "turn-timing.json").read_text())
    assert timing["command_count"] == sum(event["event"] == "command" for event in events)
    assert timing["by_actor"]["cli"]["unknown_count"] >= 1
    assert (evidence.path / "command-timing.json").is_file()


def test_popup_unknown_survives_stdio_status_blocks_mutation_and_quit(tmp_path):
    status, state, events, engine, _ = run_fake(tmp_path,
        "popup dismiss --dry-run\npopup dismiss\npending\n"
        "research set TECH_MINING\npopup dismiss\npending\nquit\n",
        scenario="popup-unknown")
    pending = [event["runtime"] for event in events if event["event"] == "pending"]
    assert len(pending) == 2
    assert all(row["pending"]["popup"] and row["has_pending"] for row in pending)
    assert len({(row["session_id"], row["process_id"]) for row in pending}) == 1
    results = [event for event in events if event["event"] == "tool_result"]
    assert results and all(event["is_error"] for event in results)
    assert engine["popup_writes"] == 1 and engine["submissions"] == 0
    assert any(event.get("code") == "PENDING_ON_EXIT" for event in events)
    assert status == "BLOCKED" and state["unresolved_on_exit"]


@pytest.mark.parametrize("delayed", [False, True])
def test_lost_entity_rpc_recovers_the_original_attack_receipt_over_stdio(tmp_path, delayed):
    followup = "unit list\npending\n" if delayed else ""
    status, state, events, engine, evidence = run_fake(
        tmp_path, "unit attack 2 12 20\npending\nunit list\npending\n" + followup + "unit list\nquit\n",
        scenario="attack-receipt-delayed" if delayed else "attack-receipt", drop_reply="get_units",
    )
    first_pending, *intermediate, recovered = [row for row in events if row["event"] == "pending"]
    original, = first_pending["runtime"]["pending_requests"]
    assert original["kind"] == "attack" and original["submitted"] is True
    assert engine["attack_writes"] == 1
    assert recovered["transport_unknown"] is None and not recovered["runtime"]["has_pending"]
    lost, = [row for row in events if row["event"] == "tool_outcome_unknown"]
    assert lost["status"] == "confirmation_unknown" and lost["submitted"] is False
    assert lost["next_command"] == "pending" and lost["action_request_id"] == original["request_id"]
    if delayed:
        waiting, = intermediate
        assert waiting["transport_unknown"]["action_request_id"] == original["request_id"]
        assert waiting["runtime"]["last_action_confirmation"] is None
        assert waiting["next_command"] == "unit list"
        assert waiting["recovered_confirmation"] is None
        reread = next(row for row in events if row["event"] == "tool_result" and row["tool"] == "get_units")
        assert reread["disposition"]["next_command"] == "pending" and reread["disposition"]["submitted"] is False
    proof = recovered["recovered_confirmation"]
    receipt = proof["action_confirmation"]
    assert receipt["status"] == "confirmed" and receipt["data"]["submitted"] is True
    assert receipt["data"]["request_id"] == original["request_id"] and "damage dealt:25" in receipt["message"]
    assert recovered["runtime"]["session_id"] == first_pending["runtime"]["session_id"]
    assert engine["observed"] == ["get_units"] * (3 if delayed else 2)
    assert json.loads((evidence.path / "transport-recovered.json").read_text()) == proof
    assert status == "PASS" and not state["unresolved_on_exit"]


def test_timing_export_failure_keeps_pending_owner_and_original_action(tmp_path, monkeypatch, capsys):
    from civ_api import TurnTiming
    def fail_export(*args):
        raise OSError("statistics output unavailable")
    monkeypatch.setattr(TurnTiming, "export", fail_export)
    status, state, events, engine, evidence = run_fake(tmp_path,
        MOVE + 'pending\nstate units\n' + MOVE + 'pending\nquit\n')
    assert status == "PASS" and engine["submissions"] == 1
    pending = [event["runtime"]["has_pending"] for event in events if event["event"] == "pending"]
    assert pending == [True, False] and not state["unresolved_on_exit"]
    assert 'Timing export failed' in capsys.readouterr().err


@pytest.mark.parametrize("ending,reason", [("quit --abandon\n", "abandoned"), ("", "eof_unresolved")])
def test_unresolved_exit_is_explicitly_blocked_and_keeps_original_snapshot(tmp_path, ending, reason):
    status, state, events, engine, _ = run_fake(tmp_path, MOVE + 'pending\n' + ending)
    assert status == "BLOCKED" and state["exit_reason"] == reason
    assert state["runtime"]["pending"]["action"] and state["mcp_session_closed"]
    assert engine["submissions"] == 1 and engine["remaining_reads"] == 1 and engine["has_pending"]


def test_timeout_retains_process_and_only_allows_read_only_inspection(tmp_path):
    status, state, events, engine, evidence = run_fake(tmp_path,
        'call test_slow {}\npending\nstate units\n' + MOVE + 'quit\nquit --abandon\n', timeout=2)
    assert status == "BLOCKED" and state["transport_unknown"]["tool"] == "test_slow"
    assert engine["submissions"] == 1
    assert any(event.get("code") == "TRANSPORT_UNRESOLVED" for event in events)
    assert any(event["event"] == "tool_outcome_unknown" for event in events)
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    pending = next(event["runtime"] for event in events if event["event"] == "pending")
    assert pending["process_id"] == engine["process_id"] and pending["has_pending"]
    assert (evidence.path / "transport-unknown.json").is_file()


@pytest.mark.parametrize("command,tool", [("unit list", "get_units"), ("city list", "get_cities")])
def test_lost_entity_list_without_action_owner_cannot_strand_session(tmp_path, command, tool):
    status, state, events, _, _ = run_fake(
        tmp_path, f"{command}\npending\n{command}\nunit move 0 22 9 --dry-run\nquit\n",
        drop_reply=tool)
    failed, = [e for e in events if e["event"] == "tool_outcome_unknown"]
    assert failed["status"] == "query_unavailable" and failed["submitted"] is False
    assert next(e for e in events if e["event"] == "dry_run")["local_policy_allows_execution"]
    assert not state.get("transport_unknown") and status == "PASS"


def test_pure_query_rpc_timeout_does_not_block_next_write_or_exit(tmp_path):
    status, state, events, engine, evidence = run_fake(tmp_path,
        "state overview\npending\nunit move 0 22 9 --execute\nunit move 0 22 9 --execute\nquit\n",
        timeout=2, scenario="slow-read")
    failed = next(event for event in events if event["event"] == "tool_outcome_unknown")
    assert failed["tool"] == "get_game_overview" and failed["status"] == "query_unavailable"
    assert failed["submitted"] is False and failed["next_command"] == "pending"
    assert state.get("transport_unknown") is None and not (evidence.path / "transport-unknown.json").exists()
    assert not any(event.get("code") == "TRANSPORT_UNRESOLVED" for event in events)
    assert engine["submissions"] == 1 and status == "PASS"


def test_malformed_commands_and_schema_errors_do_not_replace_session(tmp_path):
    status, state, events, engine, _ = run_fake(tmp_path,
        'call unit_action {"unit_id":0,"unit_id":1}\ncall unit_action []\ncall unit_action {"unit_id":NaN}\n'
        'state wrong\ncall missing {}\ntools unit_action\ncall unit_action {}\npending\nquit\n')
    assert status == "PASS" and engine["submissions"] == 0
    assert len([event for event in events if event.get("code") == "INVALID_JSON"]) == 3
    assert any(event.get("code") == "INVALID_TOOL_ARGUMENT" and event["details"]["issues"] for event in events)
    assert any(event["event"] == "tool_schema" for event in events)


@pytest.mark.usefixtures("isolated_subprocess_journal")
def test_real_cli_offline_mode_uses_one_actual_mcp_process_and_refuses_game_tools(tmp_path):
    output = tmp_path / "cli"
    result = subprocess.run([sys.executable, "-m", "civ_mcp.cli", "debug", "--offline", "--output", str(output)],
        input='pending\nstate units\ncall search_knowledge {"query":"写作","limit":1}\npending\nquit\n',
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    records = [json.loads(line) for line in result.stdout.splitlines()]
    runtime = [record["runtime"] for record in records if record["event"] in {"session_ready", "pending"}]
    assert len({(value["session_id"], value["process_id"]) for value in runtime}) == 1
    assert any(record.get("code") == "OFFLINE_ONLY" for record in records)
    started = [record["tool"] for record in records if record["event"] == "tool_started"]
    assert started == ["search_knowledge"]
    assert records[-1]["event"] == "session_closed" and records[-1]["status"] == "PASS"
    assert json.loads((output / "summary.json").read_text()) == records[-1]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signal delivery")
@pytest.mark.usefixtures("isolated_subprocess_journal")
def test_sigint_keeps_foreground_and_child_until_explicit_quit(tmp_path):
    process = subprocess.Popen([sys.executable, "-m", "civ_mcp.cli", "debug", "--offline", "--output", str(tmp_path / 'proof')],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')
    try:
        first = json.loads(process.stdout.readline())
        process.send_signal(signal.SIGINT)
        process.stdin.write('pending\nquit\n'); process.stdin.flush()
        stdout, stderr = process.communicate(timeout=20)
        rows = [json.loads(line) for line in stdout.splitlines()]
        assert process.returncode == 0 and 'Session retained' in stderr
        assert next(row["runtime"] for row in rows if row["event"] == "pending")["process_id"] == first["runtime"]["process_id"]
    finally:
        if process.poll() is None:
            process.kill(); process.wait()


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX signal delivery')
def test_sigint_during_request_does_not_cancel_or_duplicate_submission(tmp_path):
    process = fake_cli(tmp_path)
    try:
        first = json.loads(process.stdout.readline())
        process.stdin.write(MOVE); process.stdin.flush()
        while True:
            event = json.loads(process.stdout.readline())
            if event['event'] == 'tool_started':
                break
        process.send_signal(signal.SIGINT)
        process.stdin.write('pending\nquit --abandon\n'); process.stdin.flush()
        stdout, stderr = process.communicate(timeout=15)
        rows = [json.loads(line) for line in stdout.splitlines()]
        engine = json.loads((tmp_path / 'engine.json').read_text())
        assert process.returncode == 2 and engine['submissions'] == 1
        assert 'Session retained' in stderr
        assert next(row['runtime'] for row in rows if row['event'] == 'pending')['process_id'] == first['runtime']['process_id']
        assert not any(row['event'] == 'tool_outcome_unknown' for row in rows)
    finally:
        if process.poll() is None:
            process.kill(); process.wait()


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX pseudo-terminal')
def test_terminal_eof_refuses_exit_then_can_confirm_original_request(tmp_path):
    import pty
    master, slave = pty.openpty()
    process = fake_cli(tmp_path, stdin=slave)
    os.close(slave)
    try:
        first = json.loads(process.stdout.readline())
        os.write(master, MOVE.encode())
        while json.loads(process.stdout.readline())['event'] != 'tool_result':
            pass
        os.write(master, b'\x04')
        blocked = json.loads(process.stdout.readline())
        assert blocked['code'] == 'PENDING_ON_EXIT'
        os.write(master, ('pending\n' + MOVE + 'quit\n').encode())
        stdout, stderr = process.communicate(timeout=15)
        rows = [json.loads(line) for line in stdout.splitlines()]
        assert process.returncode == 0 and 'civ6> ' in stderr
        assert next(row['runtime'] for row in rows if row['event'] == 'pending')['process_id'] == first['runtime']['process_id']
        assert json.loads((tmp_path / 'engine.json').read_text())['submissions'] == 1
    finally:
        if process.poll() is None:
            process.kill(); process.wait()
        os.close(master)


def test_dry_run_validates_without_submitting_or_confirming_pending(tmp_path):
    preview = MOVE.replace("call ", "call --dry-run ")
    status, state, events, engine, _ = run_fake(tmp_path,
        preview + 'pending\n' + MOVE + preview + 'quit --abandon --dry-run\npending\n' + MOVE + 'quit\n')
    pending = [event['runtime'] for event in events if event['event'] == 'pending']
    assert [row['has_pending'] for row in pending] == [False, True]
    assert engine['submissions'] == 1 and engine['remaining_reads'] == 0
    assert engine['observed'] == []
    previews = [event for event in events if event['event'] == 'dry_run']
    assert len(previews) == 3
    assert all(row['would_send'] is False for row in previews)
    assert previews[0]['schema_valid'] and previews[0]['potentially_mutating']
    assert previews[1]['scope'] == 'schema_only' and not previews[1]['pending_checked']
    assert previews[2]['would_lose_context'] and previews[2]['session_retained']
    assert status == 'PASS' and state['tool_calls'] == 2


def test_discovery_and_field_errors_are_actionable_without_target_rpc(tmp_path):
    status, state, events, engine, _ = run_fake(tmp_path,
        'help\ncall --help\nhelp quit\ncall --dry-run unit_action {"unit_id":"bad","action":"move"}\n'
        'call --dry-run unit_action {"unit_id":1e999}\ncall --dry-run\nquit\n')
    overview = next(row for row in events if row['event'] == 'help' and row['topic'] == 'overview')
    assert 'topics' in overview and 'examples' not in overview
    assert 'named command' in overview['description']
    call_help = next(row for row in events if row['event'] == 'help' and row['topic'] == 'call')
    assert 'diagnostics only' in call_help['description']
    assert all('unit_action' not in example for example in call_help['examples'])
    assert any(row['event'] == 'help' and row.get('examples') for row in events)
    errors = [row for row in events if row['event'] == 'command_blocked']
    assert all(row['hint'] for row in errors)
    schema = next(row for row in errors if row['code'] == 'INVALID_TOOL_ARGUMENT')
    assert schema['details']['issues'][0]['path'] == ['unit_id']
    assert any(row['code'] == 'INVALID_JSON' for row in errors)
    assert engine['submissions'] == 0 and state['tool_calls'] == 0 and status == 'PASS'


def test_legacy_native_refusal_and_unknown_are_machine_readable_without_replay(tmp_path):
    status,state,events,engine,_=run_fake(tmp_path,
        'call test_legacy_error {}\ncall test_unknown_error {}\npending\nquit\n')
    results=[row for row in events if row['event']=='tool_result']
    assert [row['error']['code'] for row in results]==['NO_TILES','OUTCOME_UNKNOWN']
    assert all(row['is_error'] and not row['protocol_is_error'] for row in results)
    assert 'different eligible city/district' in results[0]['hint']
    assert 'original arguments' in results[1]['hint']
    assert results[0]['result']['content'][0]['text']=='Error: ERR:NO_TILES|No valid placement tiles found'
    assert state['tool_calls']==2 and status=='PASS' and engine['submissions']==0


@pytest.mark.parametrize('text,protocol,code', [
    ('No promotions available',False,None),('A note mentions Error: in context',False,None),
    ('Error: failed',False,'TOOL_REPORTED_ERROR'),('failure',True,'MCP_TOOL_ERROR')])
def test_error_detection_only_uses_explicit_failure_boundaries(text,protocol,code):
    from mcp.types import CallToolResult,TextContent
    from civ_api import tool_error
    result=CallToolResult(isError=protocol,content=[TextContent(type='text',text=text)])
    error=tool_error('get_units',result)
    assert (error['code'] if error else None)==code


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("view", ["brief", "structured"])
def test_actual_stdio_decision_anchor_survives_display_compaction(tmp_path, compact, view):
    status, _, events, engine, evidence = run_fake(tmp_path,
        f"game decision --view {view}\nquit\n", scenario="decision", compact=compact)
    assert status == "PASS" and engine["submissions"] == 0
    assert engine["observed"] == ["get_decision_context"]
    event = next(e for e in events if e["event"] == "tool_result")
    data = json.loads(event["result"]["content"][0]["text"])
    assert data["identity"]["turn"] == 12 and data["status"] == "ready"
    timing = json.loads((evidence.path / "turn-timing.json").read_text())
    assert timing["rounds"][0]["turn"] == 12
    assert timing["completed_turns"] == 0 and timing["command_count"] == 2
