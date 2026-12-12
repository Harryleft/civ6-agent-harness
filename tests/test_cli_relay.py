"""Reply framing of the foreground CLI transport; no game access."""
import importlib.util
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tempfile
import uuid
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location(
    "cli_relay", Path(__file__).resolve().parents[1] / "scripts/civ6_cli_relay.py")
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


@pytest.mark.parametrize("terminal", ["tool_result", "command_blocked", "tool_outcome_unknown"])
def test_execute_drains_preview_and_final_result_before_next_command(terminal):
    command = "turn end --execute"
    stream = iter([
        {"event": "command", "input": command},
        {"event": "dry_run", "would_send": False},
        {"event": terminal, "request": 3},
        {"event": "command_finished", "input": command},
        {"event": "command", "input": "pending"},
        {"event": "pending", "runtime": {"has_pending": True}},
        {"event": "command_finished", "input": "pending"},
    ])
    first = relay.receive_command(lambda: next(stream), command)
    assert [event["event"] for event in first] == ["command", "dry_run", terminal]
    second = relay.receive_command(lambda: next(stream), "pending")
    assert second[-1] == {"event": "pending", "runtime": {"has_pending": True}}


@pytest.mark.parametrize("command,terminal", [
    ("turn end --dry-run", "dry_run"),
    ("save create --dry-run -- '--execute'", "dry_run"),
    ("save create 'name --execute suffix' --dry-run", "dry_run"),
    ("turn end --execute --dry-run", "command_blocked"),
    ("turn end '--execute", "command_blocked"),
    ("turn end --execute --help", "help"),
    ("timing export", "timing_exported"),
    ("pending --ack 1", "runtime_result_acknowledged"),
])
def test_nonexecution_and_invalid_commands_keep_their_completion(command, terminal):
    stream = iter([{"event": "command", "input": command}, {"event": terminal},
                   {"event": "command_finished", "input": command}])
    assert relay.receive_command(lambda: next(stream), command)[-1] == {"event": terminal}


def test_ack_failure_belongs_to_the_command_that_produced_the_receipt():
    stream = iter([{"event": "command", "input": "unit list"}, {"event": "tool_result"},
                   {"event": "command_blocked", "code": "RUNTIME_ACK_FAILED"},
                   {"event": "command_finished", "input": "unit list"}])
    assert relay.receive_command(lambda: next(stream), "unit list")[-1]["code"] == "RUNTIME_ACK_FAILED"


@pytest.mark.parametrize("value", [
    {"event": "command", "input": "unit list"},
    {"event": "tool_result", "tool": "get_game_snapshot"},
])
def test_mismatched_or_stale_reply_fails_closed(value):
    with pytest.raises(RuntimeError, match="stream mismatch"):
        relay.receive_command(lambda: value, "state overview")


@pytest.mark.parametrize("statistics_failure", [False, True])
def test_framing_failure_retains_owner_and_refuses_next_submission(tmp_path, monkeypatch, statistics_failure):
    class Client:
        def __init__(self, command, request_id):
            self.request = json.dumps({"actor": "test", "command": command, "request_id": request_id})
            self.reply = None
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def settimeout(self, value): pass
        def makefile(self, mode, **kwargs): return io.StringIO(self.request + "\n")
        def sendall(self, data): self.reply = json.loads(data)

    first = Client("turn end", "ad1f6590-2ec4-4352-9939-41cf48af5517")
    second = Client("unit move 1 2 3", "b62e684a-7bf3-4766-a9e8-4a1992333ca9")
    clients = iter([first, second])
    class Listener:
        def bind(self, path): Path(path).touch()
        def listen(self, count): pass
        def accept(self): return next(clients), None

    process = SimpleNamespace(pid=123, stdin=io.StringIO(), stdout=io.StringIO(
        '\n'.join(json.dumps(x) for x in [
            {"event": "session_ready"},
            {"event": "command", "input": "turn end"},
            {"event": "tool_started", "sequence": 7},
            {"event": "command", "input": "unexpected"},
        ]) + '\n'))
    monkeypatch.setattr(relay.subprocess, "Popen", lambda *a, **k: process)
    def listen(path, **kwargs):
        Path(path).touch()
        return Listener(), None
    monkeypatch.setattr(relay, "listen", listen)
    if statistics_failure:
        def broken_statistics(*args):
            raise KeyError("statistics failure must not replace the original outcome")
        monkeypatch.setattr(relay.TurnTiming, "observe", broken_statistics)
    with pytest.raises(StopIteration):
        relay.serve(SimpleNamespace(evidence=tmp_path/'evidence', socket=tmp_path/'socket', offline=True))
    assert first.reply["state"] == "outcome_unknown"
    assert second.reply["state"] == "not_submitted"
    assert process.stdin.getvalue() == "turn end\n"
    assert not process.stdin.closed
    receipt = json.loads(Path(second.reply["original_receipt"]).read_text())
    assert receipt["command"] == "turn end" and receipt["state"] == "outcome_unknown"


@pytest.mark.parametrize('tcp', [False, True])
@pytest.mark.parametrize('inherited_encoding', ['utf-8', 'cp936'])
@pytest.mark.usefixtures('isolated_subprocess_journal')
def test_real_offline_relay_preserves_unicode_identity_and_authentication(tmp_path, tcp, inherited_encoding):
    script = Path(__file__).resolve().parents[1] / 'scripts/civ6_cli_relay.py'
    # AF_UNIX has a much shorter path limit than the pytest temp directory.
    endpoint = Path(tempfile.gettempdir()) / ('c6-' + uuid.uuid4().hex)
    proof = tmp_path / 'proof'
    command = [sys.executable, str(script), 'serve', '--socket', str(endpoint),
               '--evidence', str(proof), '--offline', *(['--tcp', '--compact'] if tcp else [])]
    # Simulate Windows redirected stdin even when running this test on POSIX.
    process = subprocess.Popen(command, cwd=script.parents[1], stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding='utf-8',
        env=dict(os.environ, PYTHONUTF8='0', PYTHONIOENCODING=inherited_encoding))
    ready = queue.Queue()
    threading.Thread(target=lambda: ready.put(process.stdout.readline()), daemon=True).start()
    try:
        line = ready.get(timeout=60)
        assert line, process.stderr.read()
        value = json.loads(line)
        assert value['event'] == 'relay_ready'
        assert json.loads((proof/'ready.json').read_text(encoding='utf-8'))['compact'] is tcp
        token = None
        if endpoint.is_file():
            token = json.loads(endpoint.read_text(encoding='utf-8'))['token']
            client, _ = relay.connect(endpoint)
            with client:
                client.sendall(b'{"token":"wrong","command":"quit"}\n')
                rejected = json.loads(client.makefile('r', encoding='utf-8').readline())
            assert rejected['state'] == 'not_submitted'
            assert not list((proof / 'requests').glob('*.json'))

        def send(line, request_id=None):
            call = [sys.executable, str(script), 'send', '--socket', str(endpoint),
                    '--actor', 'test', '--command', line]
            if request_id:
                call += ['--request-id', request_id]
            result = subprocess.run(call, cwd=script.parents[1], capture_output=True,
                                    text=True, encoding='utf-8', timeout=60,
                                    env=dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8'))
            assert result.returncode == 0, result.stderr
            if token:
                assert token not in result.stdout + result.stderr
            return json.loads(result.stdout)

        identity = 'ad1f6590-2ec4-4352-9939-41cf48af5517'
        original = send('pending', identity)
        assert send('pending', identity) == original
        assert send('pending', identity.replace("-", "").upper()) == original
        assert send('turn end', identity.upper())["state"] == "not_submitted"
        assert len(list((proof / 'requests').glob('*.json'))) == 1
        blocked = send('turn end --execute')
        assert [event['event'] for event in blocked['events']] == [
            'command', 'dry_run', 'command_blocked']
        assert blocked['events'][-1]['code'] == 'OFFLINE_ONLY'
        search = 'knowledge search 写作 --topic technologies --limit 1'
        response = send(search)
        assert response['state'] == 'response_received', response
        echoed = next(event['input'] for event in response['events'] if event['event'] == 'command')
        assert echoed == search
        started = next(event for event in response['events'] if event['event'] == 'tool_started')
        assert started['arguments']['query'] == '写作'
        before = original['events'][-1]['runtime']
        after = send('pending')['events'][-1]['runtime']
        assert (after['session_id'], after['process_id']) == (before['session_id'], before['process_id'])
        send('quit')
        process.communicate(timeout=30)
        assert process.returncode == 0 and not endpoint.exists()
        assert json.loads((proof/'cli/summary.json').read_text(encoding='utf-8'))['status'] == 'PASS'
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
        endpoint.unlink(missing_ok=True)
