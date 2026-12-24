"""Persistent request transitions and the zero-send boundary on real SQLite."""
import asyncio
import json
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock, patch

from hypothesis import given, settings, strategies as st
import pytest

from civ_api import server, tuner_client
from civ_api import GameState
from civ_api import GameConnection
from civ_api import RuntimeJournal
from civ_api import ResultText
from civ_api import begin_preparation, enter_submission
from test_server import app_of, make_ctx


@pytest.mark.parametrize("damaged", ["null", "{}", '{"journal_id":true}', '{"journal_id":2}'])
def test_damaged_delivery_blocks_dispatch_and_ack(tmp_path, damaged):
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(journal=journal)
    app_of(ctx).game = GameState(GameConnection())
    try:
        journal.claim()
        number = journal.record("session", "unit_action", {})
        journal.submitting(number)
        journal.deliver("unit_action", "done", {number})
        with journal._db:
            journal._db.execute("UPDATE delivery SET receipt=?", (damaged,))
        send = AsyncMock(return_value="applied")
        result = asyncio.run(server._logged(ctx, "set_research", {}, send))
        send.assert_not_awaited()
        assert result.outcome["status"] == "not_submitted"
        status = json.loads(asyncio.run(server.get_runtime_status(ctx)))
        assert status["crash_recovery"]["status"] == "unavailable"
        ack = asyncio.run(server.ack_runtime_result(ctx, number))
        assert ack.outcome["status"] == "not_submitted"
        assert journal._db.execute("SELECT receipt FROM delivery").fetchone() == (damaged,)
    finally:
        journal.close()


@pytest.mark.parametrize("failure", ["zero", "sent", "lua-reply", "read-only-preflight", "external"])
def test_error_retains_only_possible_submission(tmp_path, failure):
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(journal=journal)
    conn = GameConnection()
    app_of(ctx).game.conn = conn
    conn._reader = object()
    conn._writer = object()

    async def broken():
        if failure == "lua-reply":
            reply = tuner_client.Message(tuner_client.TAG_COMMAND, "ERR:failed after dispatch")
            with patch.object(tuner_client, "send_message", new_callable=AsyncMock) as send, \
                 patch.object(tuner_client, "recv_message", AsyncMock(return_value=reply)):
                try:
                    await conn._locked_execute(7, 'print("CHECK")', 1)
                finally:
                    send.assert_awaited_once()
        if failure == "external":
            enter_submission(external=True)
        if failure in {"read-only-preflight", "sent"}:
            if failure == "read-only-preflight":
                begin_preparation()
            async def send(*args):
                assert conn.send_attempts == 1
                raise OSError("wire unavailable")
            with patch.object(tuner_client, "send_message", send):
                await conn._locked_execute(7, 'print("CHECK")', 1)
        raise ValueError("preflight failed")

    async def corrected():
        return "OK"

    async def scenario():
        result = await server._logged(ctx, "unit_action", {}, broken)
        uncertain = failure in {"sent", "lua-reply", "external"}
        assert (result.outcome["data"]["submitted"] is None) == uncertain
        assert bool(journal.requests()) == uncertain
        if uncertain:
            assert journal.requests()[0]["state"] == "unknown"
            assert (await server._logged(ctx, "unit_action", {}, corrected)).outcome["data"]["submitted"] is False
        else:
            assert result.outcome["status"] == "not_submitted" and journal.delivery() is None
            assert await server._logged(ctx, "unit_action", {}, corrected) == "OK"
            assert journal.acknowledge(journal.delivery()["journal_id"])
        journal.close()
        fresh = RuntimeJournal(tmp_path)
        try:
            fresh_ctx = make_ctx(journal=fresh, game=GameState(GameConnection()))
            status = json.loads(await server.get_runtime_status(fresh_ctx))
            assert bool(status["crash_recovery"]) == uncertain
        finally:
            fresh.close()
    try:
        asyncio.run(scenario())
    finally:
        journal.close()


@given(st.lists(st.sampled_from(["enter", "unknown", "discard", "settle", "ack", "restart"]),
                min_size=1, max_size=24))
@settings(max_examples=100, deadline=None)
def test_transition_sequences_keep_original_until_discard_or_ack(steps):
    from pathlib import Path
    from tempfile import TemporaryDirectory

    result = ResultText("OK", kind="action", status="confirmed", data={"submitted": True})
    with TemporaryDirectory() as directory:
        journal = RuntimeJournal(Path(directory))
        journal.claim()
        number = journal.record("session", "unit_action", {})
        state, own = "recorded", True
        try:
            for step in steps:
                if step == "restart":
                    journal.close()
                    journal.claim()
                    if state in {"recorded", "submitting"}:
                        state = "unknown"
                    own = False
                elif step == "ack":
                    assert journal.acknowledge(number) == (state == "settled")
                    if state == "settled":
                        state = None
                else:
                    valid = {"enter": own and state == "recorded", "unknown": own and state == "submitting",
                             "discard": own and state == "recorded",
                             "settle": state in {"submitting", "unknown"}}[step]
                    def attempt():
                        if step == "settle":
                            journal.deliver("unit_action", result, {number}, probe=not own)
                        else:
                            {"enter": journal.submitting, "unknown": journal.unknown,
                             "discard": journal.discard}[step](number)
                    if valid:
                        attempt()
                        state = {"enter": "submitting", "unknown": "unknown", "discard": None,
                                 "settle": "settled"}[step]
                    else:
                        with pytest.raises(ValueError):
                            attempt()
                with closing(sqlite3.connect(journal.path)) as check:
                    row = check.execute("SELECT state FROM pending WHERE id=?", (number,)).fetchone()
                assert row == ((state,) if state else None)
        finally:
            journal.close()


@pytest.mark.parametrize(("tool", "data", "status"), [
    ("restart_and_load", {"checkpoint_verified": True}, "confirmed"),
    ("restart_run", {"run_restarted": False}, "confirmed"),
    ("restart_run", {"run_restarted": True}, "unknown"),
])
def test_retirement_rejects_mismatched_recovery_evidence(tmp_path, tool, data, status):
    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        original = journal.record("prior", "end_turn", {})
        journal.close()
        journal.claim()
        recovery = journal.record("current", tool, {})
        journal.submitting(recovery)
        requests = journal.requests()
        evidence = ResultText("Recovery", kind="action", status=status, data=data)
        with pytest.raises(ValueError, match="verified result"):
            journal.deliver(tool, evidence, {original, recovery}, retirement_reason="abandoned_run")
        assert journal.requests() == requests
        assert journal.delivery() is None
    finally:
        journal.close()


def test_existing_item_witness_binds_its_dispatch_even_with_a_newer_identical_intent(tmp_path):
    from civ_api import _ActionScope
    from civ_api import NativePurchaseWitness
    from civ_api import SubmissionTracker, track_submission

    journal = RuntimeJournal(tmp_path)
    args = {"city_id": 3, "item_type": "unit", "item_name": "UNIT_SCOUT", "yield_type": "gold"}
    try:
        journal.claim()
        first, second = [journal.record("session", "purchase_item", args) for _ in range(2)]
        witness = NativePurchaseWitness("purchase_item", (3, "UNIT", "UNIT_SCOUT", "GOLD"), "a" * 32)
        scope = _ActionScope("CIVILIZATION_SUMERIA", 1, 41, 0)
        with track_submission(SubmissionTracker(first)):
            journal.record_native_action(witness, "b" * 32, scope)
        assert journal.native_action(first)["request_id"] == "b" * 32
        assert journal.native_action(second) is None
    finally:
        journal.close()


@pytest.mark.parametrize("interrupted", ["recorded", "submitting"])
def test_interrupted_finalization_blocks_next_mutation_in_same_epoch(tmp_path, interrupted):
    journal = RuntimeJournal(tmp_path)
    state = GameState(GameConnection())
    ctx = make_ctx(journal=journal, game=state)
    try:
        async def original_call():
            if interrupted == "submitting":
                enter_submission()
            return "OK"

        with patch.object(journal, "deliver", side_effect=sqlite3.OperationalError("disk full")):
            failure = asyncio.run(server._logged(ctx, "end_turn", {}, original_call))
        assert failure.outcome["data"]["submitted"] is None
        original, = journal.requests()
        assert original["state"] == interrupted
        status = json.loads(asyncio.run(server.get_runtime_status(ctx)))
        assert status["crash_recovery"]["requests"] == [original]
        execute = AsyncMock(return_value="OK")
        blocked = asyncio.run(server._logged(ctx, "unit_action", {}, execute))
        assert blocked.outcome["data"]["blocked_by"] == "runtime_journal"
        execute.assert_not_awaited()
        row, = journal.requests()
        assert row == dict(original, state="unknown")
    finally:
        journal.close()


@given(initial=st.sampled_from(["recorded", "submitting", "unknown"]),
       restart_before=st.booleans(), restart_after=st.booleans(), abandon=st.booleans())
def test_only_unknown_originals_retire_and_survive_ack(initial, restart_before, restart_after, abandon):
    from pathlib import Path
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as directory:
        journal = RuntimeJournal(Path(directory))
        try:
            journal.claim()
            original = journal.record("old", "end_turn", {})
            if initial != "recorded":
                journal.submitting(original)
            if initial == "unknown":
                journal.unknown(original)
            if restart_before:
                journal.close()
                journal.claim()
            tool, reason, flag = (("restart_run", "abandoned_run", "run_restarted") if abandon else
                                  ("restart_and_load", "verified_checkpoint", "checkpoint_verified"))
            current = journal.record("new", tool, {})
            journal.submitting(current)
            result = ResultText("OK", kind="action", status="confirmed", data={flag: True})
            prior = journal.requests()
            if initial != "unknown" and not restart_before:
                with pytest.raises(ValueError):
                    journal.deliver(tool, result, {original, current}, retirement_reason=reason)
                assert journal.delivery() is None and journal.requests() == prior
                return
            journal.deliver(tool, result, {original, current}, retirement_reason=reason)
            if restart_after:
                journal.close()
                journal.claim()
            assert journal.acknowledge(current)
            with closing(sqlite3.connect(journal.path)) as db:
                assert db.execute("SELECT id, state, retirement_reason FROM pending").fetchall() == [
                    (original, "retired", reason)]
                assert json.loads(db.execute("SELECT receipt FROM retirement WHERE id=?", (current,)).fetchone()[0])["requests"] == prior
        finally:
            journal.close()


def test_status_reports_detached_even_when_a_receipt_is_waiting(tmp_path):
    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        orphan = journal.record("session", "unit_action", {})
        journal.submitting(orphan)
        journal.unknown(orphan)
        finished = journal.record("session", "unit_action", {})
        journal.submitting(finished)
        journal.deliver("unit_action", "done", {finished})
        journal.close()
        ctx = make_ctx(game=GameState(GameConnection()), journal=journal)
        recovery = json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]
        assert recovery["receipt"]["journal_id"] == finished
        assert recovery["requests"] == journal.requests()
        assert journal.epoch is None
    finally:
        journal.close()


def test_duplicate_receipt_identity_cannot_be_acknowledged(tmp_path):
    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        number = journal.record("session", "unit_action", {})
        journal.submitting(number)
        journal.deliver("unit_action", "done", {number})
        with journal._db:
            journal._db.execute("""UPDATE delivery SET receipt='{"journal_id":999,' || substr(receipt, 2)""")
        ctx = make_ctx(game=GameState(GameConnection()), journal=journal)
        assert asyncio.run(server.ack_runtime_result(ctx, number)).outcome["status"] == "not_submitted"
        assert journal._db.execute("SELECT id FROM delivery").fetchall() == [(number,)]
    finally:
        journal.close()


def test_caught_gate_error_does_not_hide_later_send(tmp_path):
    journal = RuntimeJournal(tmp_path)
    conn = GameConnection()
    ctx = make_ctx(game=GameState(conn), journal=journal)
    conn._reader = conn._writer = object()

    async def send():
        try:
            with server.audited_observation():
                raise OSError("read failed")
        except OSError:
            pass
        with patch.object(tuner_client, "send_message", AsyncMock(side_effect=asyncio.CancelledError)):
            await conn._locked_execute(7, "write()", 1)

    try:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(server._logged(ctx, "unit_action", {}, send))
        assert conn.send_attempts == 1
        assert [r["state"] for r in journal.requests()] == ["unknown"]
    finally:
        journal.close()


def test_multiple_deliveries_require_current_id_in_order(tmp_path):
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(game=GameState(GameConnection()), journal=journal)
    try:
        journal.claim()
        keys = [journal.record("session", "unit_action", {}) for _ in range(3)]
        for key in reversed(keys):
            journal.submitting(key)
            journal.deliver("unit_action", f"result {key}", {key})
        for current in keys:
            recovery = json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]
            assert recovery["receipt"]["journal_id"] == current
            for wrong in set(keys) - {current}:
                denied = asyncio.run(server.ack_runtime_result(ctx, wrong))
                assert denied.outcome["status"] == "not_submitted"
                assert journal.delivery()["journal_id"] == current
            send = AsyncMock()
            asyncio.run(server._logged(ctx, "unit_action", {}, send))
            send.assert_not_awaited()
            ok = asyncio.run(server.ack_runtime_result(ctx, current))
            assert ok.outcome["data"]["acknowledged"] == current
        assert journal.delivery() is None
        assert journal._db.execute("SELECT id FROM pending").fetchall() == []
    finally:
        journal.close()


def test_status_does_not_join_reads_from_different_commits(tmp_path):
    writer = RuntimeJournal(tmp_path)
    observer = RuntimeJournal(tmp_path)
    try:
        writer.claim()
        writer._db.execute("PRAGMA journal_mode=WAL")
        number = writer.record("session", "unit_action", {})
        writer.submitting(number)
        initial = writer.requests()

        def read_then_retire(db):
            rows = RuntimeJournal._read(db)
            writer.deliver("unit_action", "done", {number})
            return rows

        with patch.object(observer, "_read", read_then_retire):
            assert observer.status_snapshot() == (initial, None, {})
        assert observer.status_snapshot() == ([], writer.delivery(), {})
    finally:
        writer.close()
        observer.close()


@pytest.mark.parametrize("change", ["settle_and_ack", "invalidate", "open"])
def test_status_binds_native_advice_to_original_snapshot(tmp_path, change):
    writer, reader = RuntimeJournal(tmp_path), RuntimeJournal(tmp_path)
    token = "a" * 32
    ctx = make_ctx(game=GameState(GameConnection()), journal=reader)
    try:
        writer.claim()
        writer._db.execute("PRAGMA journal_mode=WAL")
        key = writer.record("session", "end_turn", {})
        writer.bind_action_request(key, token)
        writer.submitting(key)
        witness = {"request_id": token, "token": "b" * 32}
        with writer._db:
            writer._db.execute("INSERT INTO native_action VALUES (?,?)", (key, json.dumps(witness)))

        def change_after_read(db):
            result = RuntimeJournal._read_delivery(db)
            if change == "settle_and_ack":
                writer.deliver("end_turn", "done", {key})
                assert writer.acknowledge(key)
            elif change == "invalidate":
                writer.invalidate_native_action(key)
            else:
                writer.begin_probe(key, witness)
            return result

        def status():
            return json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]

        with patch.object(reader, "_read_delivery", change_after_read):
            prior = status()
        assert prior["next_command"] == f"pending --probe {key}"
        assert "witness" not in prior["requests"][0] and witness["token"] not in str(prior)
        later = status()
        if change == "settle_and_ack":
            assert later is None
        else:
            assert later["next_command"] == "save list"
    finally:
        writer.close()
        reader.close()


@pytest.mark.parametrize("fault", ["collision", "wrong_epoch", "wrong_token", "wrong_session", "matching"])
def test_status_only_enriches_the_original_live_action(tmp_path, fault):
    journal = RuntimeJournal(tmp_path)
    token = "a" * 32
    game = GameState(GameConnection())
    ctx = make_ctx(game=game, journal=journal, session_id="current")
    try:
        journal.claim()
        other = journal.record("current", "unit_action", {}, "b" * 32)
        journal.bind_action_request(other, token)
        if fault == "wrong_epoch":
            journal.close()
            journal.claim()
        key = journal.record("old" if fault == "wrong_session" else "current", "unit_action", {}, "c" * 32)
        journal.bind_action_request(key, "d" * 32 if fault == "wrong_token" else token)
        journal.submitting(key)
        if fault == "matching":
            journal.discard(other)
        owner = {"owner": "action", "journal_id": other if fault == "wrong_epoch" else key, "request_id": token}
        with patch.object(server, "pending_requests", return_value=[dict(owner)]):
            row, = json.loads(asyncio.run(server.get_runtime_status(ctx)))["pending_requests"]
        if fault in {"collision", "matching"}:
            assert row == {**owner, "client_request_id": "c" * 32, "state": "submitting"}
        else:
            assert row == owner
    finally:
        journal.close()


def test_status_does_not_commit_callers_transaction(tmp_path):
    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        number = journal.record("session", "end_turn", {})
        journal._db.execute("UPDATE pending SET state='submitting' WHERE id=?", (number,))
        rows, delivery, witnesses = journal.status_snapshot()
        assert rows[0]["state"] == "submitting" and delivery is None and not witnesses
        assert journal._db.in_transaction
        journal._db.rollback()
        assert journal.requests()[0]["state"] == "recorded"
        journal.status_snapshot()
        assert not journal._db.in_transaction
    finally:
        journal.close()


@pytest.mark.parametrize("invalid", ['{"request_id":null,"request_id":"%s"}' % ("a" * 32), '[]', 'not JSON'])
def test_status_lazily_reads_only_needed_witnesses(tmp_path, invalid):
    writer, reader = RuntimeJournal(tmp_path), RuntimeJournal(tmp_path)
    ctx = make_ctx(game=GameState(GameConnection()), journal=reader)
    try:
        writer.claim()
        first, second = [writer.record("session", "end_turn", {}) for _ in range(2)]
        for key in (first, second):
            writer.bind_action_request(key, "a" * 32)
            writer.submitting(key)
        with writer._db:
            writer._db.executemany("INSERT INTO native_action VALUES (?,?)", [
                (first, json.dumps({"request_id": "a" * 32})), (second, invalid)
            ])

        def status():
            return json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]

        assert status()["next_command"] == f"pending --probe {first}"
        writer.invalidate_native_action(first)
        assert status()["status"] == "unavailable"
        writer.deliver("end_turn", "done", {first})
        assert status()["next_command"] == f"pending --ack {first}"
        assert writer.acknowledge(first)
        assert status()["status"] == "unavailable"
        assert [r["journal_id"] for r in writer.requests()] == [second]
    finally:
        writer.close()
        reader.close()


def test_observer_before_witness_migration_is_read_only(tmp_path):
    writer, reader = RuntimeJournal(tmp_path), RuntimeJournal(tmp_path)
    ctx = make_ctx(game=GameState(GameConnection()), journal=reader)
    try:
        assert json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"] is None
        assert not writer.path.exists()
        writer.claim()
        number = writer.record("session", "end_turn", {})
        writer.submitting(number)
        writer._db.execute("DROP TABLE native_action")
        recovery = json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]
        assert recovery["requests"] == writer.requests() and recovery["next_command"] == "save list"
        assert not writer._db.execute("SELECT 1 FROM sqlite_master WHERE name='native_action'").fetchone()
    finally:
        writer.close()
        reader.close()


@pytest.mark.parametrize("missing", ["session", "epoch", "arguments", "tool", "skip_results", "skip_units", "retirement_reason"])
def test_incomplete_journal_schema_cannot_hide_or_release_a_request(tmp_path, missing):
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(game=GameState(GameConnection()), journal=journal)
    try:
        journal.claim()
        key = journal.record("current", "skip_remaining_units", {})
        journal.submitting(key)
        if missing == "retirement_reason":
            journal.deliver("skip_remaining_units", "done", {key})
        # Replace only the isolated fixture schema. Avoid ALTER DROP COLUMN
        # so the reproducer works on older SQLite libraries too.
        columns = [r[1] for r in journal._db.execute("PRAGMA table_info(pending)") if r[1] != missing]
        with journal._db:
            journal._db.execute("ALTER TABLE pending RENAME TO saved")
            journal._db.execute(f"CREATE TABLE pending AS SELECT {','.join(columns)} FROM saved")
            if missing == "skip_units":
                journal._db.execute("UPDATE pending SET skip_results='[]'")
        recovery = json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]
        assert recovery["status"] == "unavailable"
        denied = asyncio.run(server.ack_runtime_result(ctx, key))
        assert denied.outcome["status"] == "not_submitted"
        assert journal._db.execute("SELECT id FROM pending").fetchall() == [(key,)]
        assert journal._db.execute("SELECT id FROM delivery").fetchall() == ([(key,)] if missing == "retirement_reason" else [])
    finally:
        journal.close()


@pytest.mark.parametrize("table", ["pending", "native_action"])
def test_duplicate_journal_keys_cannot_produce_ambiguous_advice(tmp_path, table):
    writer, reader = RuntimeJournal(tmp_path), RuntimeJournal(tmp_path)
    ctx = make_ctx(game=GameState(GameConnection()), journal=reader)
    try:
        writer.claim()
        key = writer.record("session", "end_turn", {})
        writer.bind_action_request(key, "a" * 32)
        writer.submitting(key)
        with writer._db:
            writer._db.execute("INSERT INTO native_action VALUES (?,?)", (key, json.dumps({"request_id": "a" * 32})))
            writer._db.execute(f"ALTER TABLE {table} RENAME TO saved")
            writer._db.execute(f"CREATE TABLE {table} AS SELECT * FROM saved UNION ALL SELECT * FROM saved")
        recovery = json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]
        assert recovery["status"] == "unavailable"
        with pytest.raises(ValueError):
            reader.requests() if table == "pending" else reader.native_action(key)
        assert writer._db.execute(f"SELECT count(*) FROM {table}").fetchone() == (2,)
    finally:
        writer.close()
        reader.close()


def test_cancel_inside_gate_observation_discards_only_preflight(tmp_path):
    journal = RuntimeJournal(tmp_path)
    conn = GameConnection()
    ctx = make_ctx(game=GameState(conn), journal=journal)
    conn._reader = conn._writer = object()

    async def inspect():
        with server.audited_observation():
            with patch.object(tuner_client, "send_message", AsyncMock(side_effect=asyncio.CancelledError)):
                await conn._locked_execute(7, "read()", 1)

    try:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(server._logged(ctx, "unit_action", {}, inspect))
        assert conn.send_attempts == 1
        assert journal.requests() == []
    finally:
        journal.close()


@pytest.mark.parametrize("bad_state", ["retired", "settled"])
def test_inconsistent_active_row_is_not_a_clear_ledger(tmp_path, bad_state):
    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        number = journal.record("session", "unit_action", {})
        with journal._db:
            journal._db.execute("UPDATE pending SET state=? WHERE id=?", (bad_state, number))
        ctx = make_ctx(journal=journal, game=GameState(GameConnection()))
        send = AsyncMock(return_value="NEW")
        asyncio.run(server._logged(ctx, "unit_action", {}, send))
        send.assert_not_awaited()
        status = json.loads(asyncio.run(server.get_runtime_status(ctx)))
        assert status["crash_recovery"]["status"] == "unavailable"
    finally:
        journal.close()


def test_duplicate_scope_marker_cannot_restore_a_probe(tmp_path):
    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        key = journal.record("session", "unit_action", {"action":"move"})
        journal.submitting(key)
        journal.unknown(key)
        with journal._db:
            journal._db.execute("INSERT INTO native_action VALUES (?,?)",
                                (key, '{"scope_invalid":true,"scope_invalid":false}'))
        with pytest.raises(ValueError, match="Duplicate"):
            journal.native_action(key)
    finally:
        journal.close()


@pytest.mark.parametrize("raw", ["", "null", "{}", "false", '"token"', "[1]", '["not-a-token"]',
                                 json.dumps(["a"*32, "a"*32])])
def test_malformed_confirmation_owners_keep_dispatch_closed(tmp_path, raw):
    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        key = journal.record("session", "purchase_item", {}, "f"*32)
        with journal._db:
            journal._db.execute("UPDATE pending SET confirmation_client_request_ids=? WHERE id=?", (raw, key))
        with pytest.raises(ValueError):
            journal.requests()
    finally:
        journal.close()


@pytest.mark.parametrize("fault", [
    "missing-receipt", "swapped-batch", "omitted-member", "client", "session", "arguments", "controller",
    "recorded", "blob", "surrogate", "retirement",
])
def test_ack_cannot_erase_evidence_outside_the_displayed_batch(tmp_path, fault):
    with closing(RuntimeJournal(tmp_path)) as journal:
        journal.claim()
        ids = [journal.record("a", "unit_action", {"unit_id": 1}, token * 32) for token in "ab"]
        for n in ids:
            journal.submitting(n)
        head = journal.deliver("unit_action", "done", set(ids))
        receipt = journal.delivery()
        row = receipt["requests"][0]
        with journal._db as db:
            if fault == "missing-receipt":
                db.execute("DELETE FROM delivery")
            elif fault == "swapped-batch":
                db.execute("UPDATE pending SET retired_by=99 WHERE id=?", (ids[0],))
            else:
                if fault == "omitted-member": receipt["requests"].pop(0)
                if fault == "controller": row["controller_epoch"] = True
                if fault == "arguments": row["arguments"]["unit_id"] = True
                if fault == "session": row["session_id"] = "different"
                if fault == "client": row["client_request_id"] = "c"*32
                if fault == "recorded": row["state"] = "recorded"
                if fault == "retirement": receipt["retirement_reason"] = "verified_checkpoint"
                if fault == "surrogate": receipt["result"] = "\ud800"
                data = json.dumps(receipt)
                db.execute("UPDATE delivery SET receipt=?", (data.encode() if fault == "blob" else data,))
        ctx = make_ctx(journal=journal, game=GameState(GameConnection()))
        status = json.loads(asyncio.run(server.get_runtime_status(ctx)))
        ack = asyncio.run(server.ack_runtime_result(ctx, head))
        assert ack.outcome["status"] == "not_submitted"
        send = AsyncMock(return_value="NEW")
        asyncio.run(server._logged(ctx, "unit_action", {}, send))
        send.assert_not_awaited()
        assert status["crash_recovery"]["status"] == "unavailable"
        assert journal._db.execute("SELECT id FROM pending ORDER BY id").fetchall() == [(i,) for i in ids]


@pytest.mark.parametrize("state", ["recorded", "submitting", "unknown"])
def test_inconsistent_retirement_does_not_hide_a_request_on_takeover(tmp_path, state):
    with closing(RuntimeJournal(tmp_path)) as journal:
        journal.claim()
        key = journal.record("old", "end_turn", {})
        with journal._db as db:
            db.execute("UPDATE pending SET state=?, retired_by=99 WHERE id=?", (state, key))
        journal.close()
        ctx = make_ctx(journal=journal, game=GameState(GameConnection()))
        send = AsyncMock(return_value="NEW")
        asyncio.run(server._logged(ctx, "unit_action", {}, send))
        send.assert_not_awaited()
        assert json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]["status"] == "unavailable"


def test_failed_acquisition_rolls_back_schema_and_releases_controller(tmp_path):
    real_connect = sqlite3.connect

    def break_claim(*args, **kwargs):
        db = real_connect(*args, **kwargs)
        def deny(action, table, *unused):
            if action == sqlite3.SQLITE_INSERT and table == "epochs":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        db.set_authorizer(deny)
        return db

    with closing(RuntimeJournal(tmp_path)) as journal:
        with patch.object(sqlite3, "connect", break_claim), pytest.raises(sqlite3.Error):
            journal.claim()
        assert journal.epoch is None
        with closing(real_connect(journal.path)) as db:
            assert db.execute("SELECT name FROM sqlite_schema WHERE type='table'").fetchall() == []
        with closing(RuntimeJournal(tmp_path)) as other:
            assert other.claim() == 1


@pytest.mark.parametrize("failure", ["delivery", "native_action", "pending", "commit"])
def test_transaction_failure_preserves_entire_ack_and_retry(tmp_path, failure):
    with closing(RuntimeJournal(tmp_path)) as journal:
        journal.claim()
        key = journal.record("old", "unit_action", {})
        journal.submitting(key)
        with journal._db as db:
            db.execute("INSERT INTO native_action VALUES (?,?)", (key, "{}"))
        journal.deliver("unit_action", "ok", {key})
        def deny(action, target, *unused):
            if ((action == sqlite3.SQLITE_DELETE and target == failure)
                    or (action == sqlite3.SQLITE_TRANSACTION and target == "COMMIT" and failure == "commit")):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        ctx = make_ctx(journal=journal, game=GameState(GameConnection()))
        journal._db.set_authorizer(deny)
        ack = asyncio.run(server.ack_runtime_result(ctx, key))
        journal._db.set_authorizer(None)
        assert ack.outcome["status"] == "not_submitted"
        assert not journal._db.in_transaction
        with closing(sqlite3.connect(journal.path)) as db:
            for table in ("delivery", "pending", "native_action"):
                assert db.execute(f"SELECT id FROM {table}").fetchall() == [(key,)]
        assert journal.acknowledge(key)
        for table in ("delivery", "pending", "native_action"):
            assert not journal._db.execute(f"SELECT id FROM {table}").fetchall()


def test_new_controller_never_inherits_an_existing_epoch(tmp_path):
    with closing(RuntimeJournal(tmp_path)) as journal:
        old = journal.claim()
        key = journal.record("a", "end_turn", {})
        journal.submitting(key)
        with journal._db as db:
            db.execute("DELETE FROM sqlite_sequence WHERE name='epochs'")
        journal.close()
        with pytest.raises(ValueError, match="epoch"):
            journal.claim()
        assert journal.epoch is None
        with closing(sqlite3.connect(journal.path)) as db:
            assert db.execute("SELECT epoch,state FROM pending").fetchone() == (old, "submitting")


def test_batch_check_and_delete_share_one_sqlite_transaction(tmp_path):
    with closing(RuntimeJournal(tmp_path)) as journal:
        journal.claim()
        key = journal.record("a", "end_turn", {})
        journal.submitting(key)
        journal.deliver("end_turn", "ok", {key})
        transactions = []
        def trace(sql):
            if sql.startswith(("SELECT", "DELETE")):
                transactions.append(journal._db.in_transaction)
        journal._db.set_trace_callback(trace)
        assert journal.acknowledge(key)
        assert transactions and all(transactions) and not journal._db.in_transaction


def _receipt_pair(journal):
    journal.claim()
    for n in (1, 2):
        key = journal.record("session", "end_turn", {"turn": n})
        journal.submitting(key)
        with journal._db as db:
            db.execute("INSERT INTO native_action VALUES (?,?)", (key, '{"probe_open":false}'))
        journal.deliver("end_turn", "done", {key})


def _stored_batches(db):
    return {table: db.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            for table in ("delivery", "pending", "native_action", "retirement")}


@pytest.mark.parametrize("damage", [
    "duplicate-receipt", "duplicate-witness", "shared-request", "invalid-stage",
    "ignore-witness", "ignore-request", "delete-sibling", "rewrite-sibling",
])
def test_ack_never_commits_partial_cleanup(tmp_path, damage):
    with closing(RuntimeJournal(tmp_path)) as journal:
        _receipt_pair(journal)
        with journal._db as db:
            if damage.startswith("duplicate"):
                table = "delivery" if damage == "duplicate-receipt" else "native_action"
                db.execute(f"ALTER TABLE {table} RENAME TO saved")
                db.execute(f"CREATE TABLE {table} AS SELECT * FROM saved UNION ALL SELECT * FROM saved WHERE id=1")
            elif damage in {"shared-request", "invalid-stage"}:
                db.execute("ALTER TABLE pending RENAME TO saved")
                db.execute("CREATE TABLE pending AS SELECT * FROM saved")
                if damage == "shared-request":
                    db.execute("UPDATE pending SET id=1 WHERE id=2")
                else:
                    db.execute("UPDATE pending SET state=NULL WHERE id=2")
            elif damage.startswith("ignore"):
                table = "native_action" if damage == "ignore-witness" else "pending"
                db.execute(f"CREATE TRIGGER skip BEFORE DELETE ON {table} BEGIN SELECT RAISE(IGNORE); END")
            elif damage == "delete-sibling":
                db.execute("CREATE TRIGGER cascade AFTER DELETE ON delivery BEGIN DELETE FROM delivery WHERE id=2; END")
            else:
                db.execute("CREATE TRIGGER corrupt AFTER DELETE ON pending BEGIN UPDATE native_action SET witness='{}' WHERE id=2; END")
        before = _stored_batches(db)
        ctx = make_ctx(game=GameState(GameConnection()), journal=journal)
        ack = asyncio.run(server.ack_runtime_result(ctx, 1))
        with closing(sqlite3.connect(journal.path)) as observer:
            assert _stored_batches(observer) == before
        assert ack.outcome["status"] == "not_submitted"
        assert not db.in_transaction


def test_ack_cannot_rollback_enclosing_transaction(tmp_path):
    with closing(RuntimeJournal(tmp_path)) as journal:
        _receipt_pair(journal)
        db = journal._db
        db.execute("BEGIN")
        db.execute("UPDATE native_action SET witness='{}' WHERE id=2")
        before = _stored_batches(db)
        ctx = make_ctx(game=GameState(GameConnection()), journal=journal)
        ack = asyncio.run(server.ack_runtime_result(ctx, 1))
        assert ack.outcome["status"] == "not_submitted"
        assert db.in_transaction and _stored_batches(db) == before
        db.rollback()
        assert journal.acknowledge(1)
        assert journal.delivery()["journal_id"] == 2


@pytest.mark.parametrize("stage", ["delivery", "native_action", "pending", "commit"])
def test_ack_interruption_reopens_at_transaction_boundary(tmp_path, stage):
    import subprocess
    import sys

    with closing(RuntimeJournal(tmp_path)) as journal:
        _receipt_pair(journal)
        before = _stored_batches(journal._db)
    # Terminate a separate controller after each actual SQLite DELETE, or
    # after COMMIT before it can send the success message back to a client.
    child = """
from pathlib import Path
import os, sys
from civ_api import RuntimeJournal
journal = RuntimeJournal(Path(sys.argv[1]))
journal.claim()
stage = sys.argv[2]
if stage != "commit":
    db = journal._db
    db.create_function("interrupt_ack", 0, lambda: os._exit(51))
    db.execute(f"CREATE TEMP TRIGGER stop AFTER DELETE ON {stage} BEGIN SELECT interrupt_ack(); END")
if journal.acknowledge(1):
    os._exit(52)
"""
    from pathlib import Path
    run = subprocess.run([sys.executable, "-B", "-c", child, str(tmp_path), stage],
                         cwd=Path(__file__).parent, timeout=20)
    assert run.returncode == (52 if stage == "commit" else 51)
    with closing(RuntimeJournal(tmp_path)) as restarted:
        restarted.claim()
        if stage == "commit":
            assert not restarted.acknowledge(1)
        else:
            assert _stored_batches(restarted._db) == before
            assert restarted.acknowledge(1)
        assert _stored_batches(restarted._db) == {
            table: [row for row in values if row[0] != 1] for table, values in before.items()
        }
        assert restarted.delivery()["journal_id"] == 2


def test_ack_commit_failure_rolls_back_all_effects(tmp_path):
    with closing(RuntimeJournal(tmp_path)) as journal:
        _receipt_pair(journal)
        db = journal._db
        before = _stored_batches(db)

        def reject_commit(op, arg, *rest):
            if op == sqlite3.SQLITE_TRANSACTION and arg == "COMMIT":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(reject_commit)
        ctx = make_ctx(game=GameState(GameConnection()), journal=journal)
        ack = asyncio.run(server.ack_runtime_result(ctx, 1))
        assert ack.outcome["status"] == "not_submitted"
        assert not db.in_transaction and _stored_batches(db) == before
        db.set_authorizer(None)
        assert journal.acknowledge(1)


@pytest.mark.parametrize("damage", ["mixed-token", "negative-batch", "active-alias", "delivery-id", "native-id"])
def test_ack_refuses_invalid_storage_keys_before_cleanup(tmp_path, damage):
    with closing(RuntimeJournal(tmp_path)) as journal:
        _receipt_pair(journal)
        with journal._db as db:
            if damage in {"delivery-id", "native-id"}:
                table = "delivery" if damage == "delivery-id" else "native_action"
                db.execute(f"ALTER TABLE {table} RENAME TO saved")
                db.execute(f"CREATE TABLE {table} AS SELECT * FROM saved")
                db.execute(f"UPDATE {table} SET id='two' WHERE id=2")
            elif damage == "active-alias":
                db.execute("UPDATE pending SET state='unknown',retired_by=NULL WHERE id=2")
            else:
                db.execute("UPDATE pending SET state='retired',retired_by=? WHERE id=2",
                           ("broken" if damage == "mixed-token" else -1,))
        before = _stored_batches(db)
        ctx = make_ctx(game=GameState(GameConnection()), journal=journal)
        denied = asyncio.run(server.ack_runtime_result(ctx, 1))
        assert denied.outcome["status"] == "not_submitted"
        assert _stored_batches(db) == before
