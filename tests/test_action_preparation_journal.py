"""Zero-submission refusals and the native submission boundary, with real SQLite."""

import asyncio

from mcp.types import RequestParams
import pytest

from civ_api import server
from civ_api import GameState
from civ_api import RuntimeJournal
from test_royal_contribution import ContributionConn
from test_server import app_of, make_ctx


@pytest.mark.parametrize("failure", ["prepare-timeout", "prepare-empty", "after-native-effect"])
def test_lost_reply_retains_only_potentially_submitted_action(tmp_path, monkeypatch, failure):
    conn = ContributionConn()
    game = GameState(conn)
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(game=game, journal=journal)
    execute = conn.execute_write

    async def lose_reply(code):
        rows = await execute(code)
        prefix = "OK:CONTRIBUTION_REQUESTED" if failure == "after-native-effect" else "CONTRIBUTION_PREPARED"
        if any(row.startswith(prefix) for row in rows):
            if failure == "prepare-empty":
                return []
            raise ConnectionError("reply lost")
        return rows

    monkeypatch.setattr(conn, "execute_write", lose_reply)
    try:
        original = asyncio.run(server.unit_action(ctx, 196608, "sacrifice_charges"))
        if failure == "after-native-effect":
            assert original.outcome["status"] == "unknown"
            assert conn.lua.eval("#submissions") == 1
            assert game.pending_action_entity is not None
            assert len(journal.requests()) == 1 and journal.delivery() is None
        else:
            assert original.outcome["status"] == "not_submitted"
            assert original.outcome["data"]["submitted"] is False
            assert conn.lua.eval("#submissions") == 0 and game.pending_action_entity is None
            assert journal.requests() == [] and journal.delivery()["journal_id"] == original.runtime_receipt
            ack = asyncio.run(server.ack_runtime_result(ctx, original.runtime_receipt))
            assert ack.outcome["data"]["acknowledged"] == original.runtime_receipt
            monkeypatch.setattr(conn, "execute_write", execute)
            corrected = asyncio.run(server.unit_action(ctx, 196608, "sacrifice_charges"))
            assert corrected.outcome["status"] == "confirmed" and conn.lua.eval("#submissions") == 1
    finally:
        journal.close()


def test_invalid_commands_leave_same_stdio_session_available(tmp_path):
    from test_debug_cli import run_fake

    status, _, events, engine, _ = run_fake(tmp_path,
        "unit sacrifice-charges -1 --execute\nspy action -1 escape:DISTRICT_HARBOR 0 0 --execute\n"
        "pending\nunit move 0 22 9 --execute\nunit move 0 22 9 --execute\nquit\n")
    assert status == "PASS" and engine["submissions"] == 1
    assert [e["code"] for e in events if e["event"] == "command_blocked"] == ["INVALID_DEBUG_ARGUMENT"] * 2
    runtime, = [e["runtime"] for e in events if e["event"] == "pending"]
    assert not runtime["has_pending"] and runtime["crash_recovery"] is None


def test_batch_write_cannot_be_signed_off_by_confirming_a_single_unit(tmp_path, fast_action_confirmation):
    from test_unit_readiness import ReadyConn

    conn = ReadyConn()
    conn.lua.execute("deferred=true")
    journal = RuntimeJournal(tmp_path)
    try:
        ctx = make_ctx(game=GameState(conn), journal=journal)
        ctx.request_context.meta = RequestParams.Meta.model_validate({"civ6/requestId": "e" * 32})
        asyncio.run(server.skip_remaining_units(ctx))
        assert conn.lua.eval("#submissions") == 1
        assert app_of(ctx).game.pending_action_kind == "skip"
        row, = journal.requests()
        assert row["client_request_id"] == "e" * 32 and "action_request_id" not in row
    finally:
        journal.close()


def skip_context(journal, delayed=196609):
    from test_unit_readiness import ReadyConn
    conn = ReadyConn()
    conn.is_connected = True
    conn.lua.globals().delayed = delayed
    conn.lua.execute("""
        addUnit(196609,true,0)
        addUnit(196610,true,0)
        local send=UnitManager.RequestOperation
        UnitManager.RequestOperation=function(u,op)
            deferred=(u.id==delayed)
            send(u,op)
        end
    """)
    return conn, make_ctx(game=GameState(conn), journal=journal)


@pytest.mark.parametrize("retry", ["batch", "other", "snapshot", "decision", "status"])
def test_pending_child_cannot_admit_new_work_for_its_unresolved_parent(tmp_path, fast_action_confirmation, retry):
    import json
    from contextlib import closing
    from unittest.mock import AsyncMock
    with closing(RuntimeJournal(tmp_path)) as journal:
        conn, ctx = skip_context(journal)
        original = asyncio.run(server.skip_remaining_units(ctx))
        assert original.outcome["status"] == "unknown"
        assert original.outcome["data"]["completed_units"] == [196608]
        conn.lua.execute("units[196609].ready=false;units[196609].activity=2")
        if retry == "batch":
            result = asyncio.run(server.skip_remaining_units(ctx))
            assert conn.lua.eval("#submissions") == 2
            assert result.outcome["status"] == "not_submitted"
        elif retry == "other":
            result = asyncio.run(server.unit_action(ctx, 196610, "fortify"))
            assert conn.lua.eval("#submissions") == 2
            assert result.outcome["status"] == "not_submitted"
        elif retry in ("snapshot", "decision"):
            tool = "get_game_snapshot" if retry == "snapshot" else "get_decision_context"
            domain = AsyncMock(return_value="clean")
            result = asyncio.run(server._logged(ctx, tool, {}, domain))
            domain.assert_not_awaited()
            assert result.outcome["status"] == "blocked"
        recovery = json.loads(asyncio.run(server.get_runtime_status(ctx)))["crash_recovery"]
        assert recovery and recovery["status"] == "pending"
        row, = recovery["requests"]
        assert row["skip_progress"] == {"candidates": [196608,196609,196610], "completed_units": [196608],
                                       "results": original.outcome["data"]["results"][:1]}
        assert journal.delivery() is None and journal.requests() == [row]


@pytest.mark.parametrize("point", [0,1,2])
@pytest.mark.parametrize("after", [False,True])
def test_interrupted_skip_prefix_survives_controller_change(tmp_path, fast_action_confirmation, point, after):
    from contextlib import closing
    ids = [196608,196609,196610]
    with closing(RuntimeJournal(tmp_path)) as journal:
        conn, ctx = skip_context(journal, None)
        execute = conn.execute_write
        async def cancel(source):
            cut = "UnitManager.RequestOperation(" in source and conn.lua.eval("#submissions") == point
            if cut and not after:
                raise asyncio.CancelledError()
            rows = await execute(source)
            if cut:
                raise asyncio.CancelledError()
            return rows
        conn.execute_write = cancel
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(server.skip_remaining_units(ctx))
        assert conn.lua.eval("#submissions") == point + int(after)
    with closing(RuntimeJournal(tmp_path)) as second:
        conn2, ctx2 = skip_context(second, None)
        denied = asyncio.run(server.skip_remaining_units(ctx2))
        assert denied.outcome["status"] == "not_submitted" and conn2.lua.eval("#submissions") == 0
        row, = second.requests()
        assert row["state"] == "unknown" and second.delivery() is None
        assert row["skip_progress"]["candidates"] == ids
        assert row["skip_progress"]["completed_units"] == ids[:point]
        assert [r["unit_id"] for r in row["skip_progress"]["results"]] == ids[:point]


@pytest.mark.parametrize("refusal", [False,True])
def test_skip_receipt_and_ack_cover_the_durable_prefix(tmp_path, fast_action_confirmation, refusal):
    from contextlib import closing
    with closing(RuntimeJournal(tmp_path)) as journal:
        conn, ctx = skip_context(journal, None)
        if refusal:
            conn.lua.execute("""
              local send=UnitManager.RequestOperation
              UnitManager.RequestOperation=function(u,op) send(u,op); units[196609].allowed=false end
            """)
        result = asyncio.run(server.skip_remaining_units(ctx))
        ids = [196608,196609,196610]
        assert result.outcome["status"] == ("stopped" if refusal else "confirmed")
        done = ids[:1] if refusal else ids
        assert conn.lua.eval("#submissions") == len(done)
        receipt = journal.delivery()
        row, = receipt["requests"]
        assert row["skip_progress"] == {"candidates": ids, "completed_units": done,
                                       "results": result.outcome["data"]["results"][:len(done)]}
        assert receipt["outcome"]["data"]["completed_units"] == done
        assert journal.acknowledge(receipt["journal_id"])
        assert not journal.requests() and journal.delivery() is None


@pytest.mark.parametrize("field", ["completed_units", "unit_id", "entity", "request_id", "action", "stopped_unit", "kind", "version"])
def test_corrupt_skip_delivery_does_not_release_the_batch(tmp_path, fast_action_confirmation, field):
    import json
    from contextlib import closing
    with closing(RuntimeJournal(tmp_path)) as journal:
        conn, ctx = skip_context(journal, None)
        result = asyncio.run(server.skip_remaining_units(ctx))
        receipt = journal.delivery()
        flow = receipt["outcome"]["data"]
        step = flow["results"][0]
        if field == "completed_units":
            flow[field].pop()
        elif field == "unit_id":
            step[field] += 1
        elif field == "stopped_unit":
            flow[field] = 196610
        elif field in ("kind", "version"):
            step["outcome"][field] = True
        else:
            step["outcome"]["data"][field] = "a"*32 if field == "request_id" else None
        with journal._db as db:
            db.execute("UPDATE delivery SET receipt=?", (json.dumps(receipt),))
        denied = asyncio.run(server.ack_runtime_result(ctx, result.runtime_receipt))
        assert denied.outcome["status"] == "not_submitted"
        assert db.execute("SELECT COUNT(*) FROM pending").fetchone() == (1,)


@pytest.mark.parametrize("fail_at", [0,1,2,3])
def test_failed_skip_checkpoint_cannot_start_another_child(tmp_path, fast_action_confirmation, fail_at):
    from contextlib import closing
    with closing(RuntimeJournal(tmp_path)) as journal:
        conn, ctx = skip_context(journal, None)
        journal.claim()
        column = "skip_results" if fail_at else "skip_units"
        journal._db.execute(f"""CREATE TRIGGER full BEFORE UPDATE OF {column} ON pending
            WHEN json_array_length(NEW.skip_results)={fail_at} BEGIN SELECT RAISE(ABORT, 'disk full'); END""")
        result = asyncio.run(server.skip_remaining_units(ctx))
        assert result.outcome["status"] != "confirmed"
        assert conn.lua.eval("#submissions") == fail_at and journal.delivery() is None
        if fail_at:
            row, = journal.requests()
            assert row["state"] == "unknown"
            assert row["skip_progress"]["completed_units"] == [196608,196609][:fail_at-1]
            assert asyncio.run(server.skip_remaining_units(ctx)).outcome["status"] == "not_submitted"
            assert conn.lua.eval("#submissions") == fail_at
        else:
            assert journal.requests() == []


def test_skip_checkpoint_is_bound_to_roster_request_and_epoch(tmp_path):
    from contextlib import closing
    with closing(RuntimeJournal(tmp_path)) as j:
        j.claim()
        number = j.record("test", "skip_remaining_units", {})
        other = j.record("test", "unit_action", {})
        def confirmed(uid):
            return {"unit_id":uid,"outcome":{"kind":"action","version":1,"code":None,"status":"confirmed",
                    "data":{"action":"skip","entity":["unit",uid],"submitted":True,"request_id":str(uid)*32}}}
        one = [confirmed(1)]
        both = [*one, confirmed(2)]
        for bad in ([1,65537],[True],[3,2],[4294967296]):
            with pytest.raises(ValueError):
                j.checkpoint_skips(number,bad,[])
        with pytest.raises(ValueError):
            j.checkpoint_skips(other,[1,2],[])
        j.checkpoint_skips(number,[1,2],[])
        with pytest.raises(ValueError):
            j.checkpoint_skips(number,[1,2],one)
        j.submitting(number)
        for ids,count in (([1,2],both),([1,2],[]),([1,3],one),([1,2],True)):
            with pytest.raises(ValueError):
                j.checkpoint_skips(number,ids,count)
        j.checkpoint_skips(number,[1,2],one)
        with pytest.raises(ValueError):
            j.checkpoint_skips(number,[1,2],one)
        j.close()
        j.claim()
        with pytest.raises(ValueError):
            j.checkpoint_skips(number,[1,2],both)
        assert j.requests()[0]["skip_progress"]["completed_units"] == [1]


@pytest.mark.parametrize("field", ["entity", "request_id", "action", "submitted", "version"])
def test_mismatched_child_receipt_never_advances_the_batch(tmp_path, fast_action_confirmation, monkeypatch, field):
    from contextlib import closing
    with closing(RuntimeJournal(tmp_path)) as journal:
        conn,ctx = skip_context(journal,None)
        game = app_of(ctx).game
        real = game._set_unit_readiness
        async def altered(*args,**kwargs):
            result = await real(*args,**kwargs)
            if field == "version":
                result.outcome["version"] = True
            else:
                result.outcome["data"][field] = ["unit",196610] if field == "entity" else None
            return result
        monkeypatch.setattr(game, "_set_unit_readiness", altered)
        result = asyncio.run(server.skip_remaining_units(ctx))
        assert conn.lua.eval("#submissions") == 1
        assert result.outcome["status"] == "unknown"
        assert journal.delivery() is None
        assert journal.requests()[0]["skip_progress"]["completed_units"] == []


def test_abrupt_process_exit_preserves_batch_until_verified_recovery(tmp_path):
    import json
    import subprocess
    import sys
    from contextlib import closing
    from pathlib import Path
    from civ_api import ResultText

    # Terminate the isolated interpreter inside the second child, before
    # control can unwind through _logged or a Python context manager.
    crash = """
import os,sys,asyncio
from pathlib import Path
sys.path.insert(0, "tests")
sys.path.insert(0, "src")
from test_action_preparation_journal import skip_context,RuntimeJournal,server
conn,ctx = skip_context(RuntimeJournal(Path(sys.argv[1])), None)
execute = conn.execute_write
async def exit_after_send(code):
    rows = await execute(code)
    if conn.lua.eval("#submissions") == 2:
        os._exit(81)
    return rows
conn.execute_write = exit_after_send
asyncio.run(server.skip_remaining_units(ctx))
"""
    child = subprocess.run([sys.executable, "-B", "-c", crash, str(tmp_path)], timeout=20,
                           cwd=Path(__file__).resolve().parents[1])
    assert child.returncode == 81
    with closing(RuntimeJournal(tmp_path)) as journal:
        journal.claim()
        pending, = journal.requests()
        assert pending["state"] == "unknown"
        assert pending["skip_progress"]["completed_units"] == [196608]
        assert pending["skip_progress"]["candidates"] == [196608,196609,196610]
        recover = journal.record("new", "restart_and_load", {})
        journal.submitting(recover)
        prior = journal.requests()
        result = ResultText("OK", kind="action", status="confirmed", data={"checkpoint_verified": True})
        journal.deliver("restart_and_load", result, {pending["journal_id"],recover},
                        retirement_reason="verified_checkpoint")
        journal.close()
        journal.claim()
        assert journal.acknowledge(recover)
        assert journal.requests() == [] and journal.delivery() is None
        archived, = journal._db.execute("SELECT receipt FROM retirement WHERE id=?", (recover,)).fetchone()
        assert json.loads(archived)["requests"] == prior
