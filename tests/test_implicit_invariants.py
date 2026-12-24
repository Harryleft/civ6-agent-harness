"""Offline regression tests for implicit cross-module invariants I-1 through I-6."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from civ_api import CongressProgress, CongressRequest
from civ_api import DebugSession
from civ_api import Evidence
from civ_api import TurnProgress, TurnStatus
from civ_api import GameState
from civ_api import GameLogger
from civ_api import RuntimeJournal
from civ_api import AppContext, _logged


def _ready_turn_status(world: tuple[str, int, int], turn: int) -> TurnStatus:
    return TurnStatus(
        world=world,
        observed_turn=turn,
        local_turn_active=True,
        local_turn_complete=True,
        ui_processing=False,
        has_sent_turn_complete=False,
        errors=[],
    )


# ---------------------------------------------------------------------------
# I-1: Journal-Owner Consistency when end_turn observes external advance
# ---------------------------------------------------------------------------


def test_i1_external_turn_advance_retains_journal_row_and_pending_status(tmp_path, monkeypatch):
    from civ_api import end_turn as et_mod

    journal = RuntimeJournal(tmp_path / "runtime")
    conn = SimpleNamespace(send_attempts=0, controller_epoch=None, is_connected=True)
    game = GameState(conn)
    game.record_native_action = journal.record_native_action

    world = ("CIVILIZATION_SUMERIA", 719665280, 0)
    statuses = [_ready_turn_status(world, 5), _ready_turn_status(world, 6), _ready_turn_status(world, 6)]

    async def fake_read(_gs, world_observer=None, row_observer=None):
        return statuses.pop(0) if statuses else _ready_turn_status(world, 6)

    game.check_game_over = AsyncMock(return_value=None)
    game.capture_turn_snapshot = AsyncMock(return_value=None)
    game._diplomacy_progress.ensure_observer = AsyncMock(return_value=True)
    conn.execute_read = AsyncMock(return_value=["GAME_OVER|" + json.dumps({"schema_version": 1, "rows": [["GAME_ACTIVE"]]}), "TURN_WORLD|0|CIVILIZATION_SUMERIA|719665280"])

    monkeypatch.setattr(et_mod, "read_turn_status", fake_read)
    monkeypatch.setattr(et_mod, "_check_blockers", AsyncMock(return_value=None))
    monkeypatch.setattr(et_mod, "_check_congress_phase", AsyncMock(return_value=None))
    monkeypatch.setattr(et_mod, "visible_information_popups", AsyncMock(return_value=["EraCompletePopup"]))
    monkeypatch.setattr(et_mod, "_check_mid_turn_diplomacy", AsyncMock(return_value=(None, False)))

    logger = GameLogger(path=tmp_path / "actions.jsonl")
    app = AppContext(game=game, logger=logger, journal=journal)
    ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app, meta=None))
    try:
        result = asyncio.run(_logged(ctx, "end_turn", {}, lambda: game.end_turn()))
        active_rows = journal.requests()

        assert game.turn_pending is True
        assert game._turn_progress.journal_id is not None
        assert len(active_rows) == 1
        assert active_rows[0]["journal_id"] == game._turn_progress.journal_id
        assert active_rows[0]["state"] == "unknown"
        assert result.outcome["status"] == "pending"
        assert result.outcome["data"].get("blocked_by") == "popup"
    finally:
        journal.close()


@pytest.mark.parametrize("rows", [
    ["WC_SCOPE|1|CIVILIZATION_SWEDEN|999999|30|STAGE1"],
    ["WC_SCOPE|0|CIVILIZATION_SUMERIA|719665280|29|?"],
    ["WC_SCOPE|?|CIVILIZATION_SUMERIA|999999|30|STAGE1"],
    ["WC_SCOPE|1|CIVILIZATION_SWEDEN|719665280|30|STAGE1",
     "WC_SCOPE|0|CIVILIZATION_SUMERIA|999999|30|STAGE1"],
])
def test_i2_congress_scope_conflict_blocks_later_hotseat_handoff(rows):
    cp = CongressProgress()
    cp.request = CongressRequest(
        kind="votes",
        token="abcd1234",
        intent='{"a":1}',
        world=("0", "CIVILIZATION_SUMERIA", "719665280"),
        turn=30,
        stage="STAGE1",
        journal_id=7,
    )
    foreign_conn = SimpleNamespace(execute_write=AsyncMock(return_value=rows))
    assert asyncio.run(cp.confirm(foreign_conn)).startswith("ERR:OUTCOME_UNKNOWN|")
    assert cp.request.world_invalidated is True

    # Even if a matching handoff receipt appears later, it must be rejected without I/O.
    handoff_conn = SimpleNamespace(
        execute_write=AsyncMock(
            return_value=["HS_HANDOFF|from:0|to:1|turn:30|both_human:true|via:WORLD_CONGRESS|token:abcd1234"]
        )
    )
    assert asyncio.run(cp.confirm_hotseat_handoff(handoff_conn)).startswith("ERR:OUTCOME_UNKNOWN|")
    assert cp.pending is True
    assert handoff_conn.execute_write.await_count == 0


# ---------------------------------------------------------------------------
# I-3: TurnProgress latches _scope_invalid on turn regression
# ---------------------------------------------------------------------------


def test_i3_turn_regression_latches_scope_invalid_permanently(monkeypatch):
    from civ_api import end_turn as et_mod

    world = ("CIVILIZATION_SUMERIA", 719665280, 0)
    tp = TurnProgress()
    tp.pending = True
    tp.from_turn = 10
    tp.world = world
    tp.submission_confirmed = True

    gs = SimpleNamespace(
        pending_action_summary=None,
        conn=SimpleNamespace(
            execute_read=AsyncMock(return_value=["GAME_OVER|" + json.dumps({"schema_version": 1, "rows": [["GAME_ACTIVE"]]}), "TURN_WORLD|0|CIVILIZATION_SUMERIA|719665280"])
        ),
        report_turn_advance=AsyncMock(return_value="Turn 10 -> 11"),
    )

    # Step 1: Observe turn regression in the same world (e.g. earlier save loaded).
    monkeypatch.setattr(et_mod, "read_turn_status", AsyncMock(return_value=_ready_turn_status(world, 3)))
    first = asyncio.run(tp.execute(gs))
    assert first.outcome["status"] == "unknown"
    assert tp._scope_invalid is True
    assert tp.pending is True

    # Step 2: Even if an alternate timeline later reaches turn 11, confirmation stays refused.
    monkeypatch.setattr(et_mod, "read_turn_status", AsyncMock(return_value=_ready_turn_status(world, 11)))
    monkeypatch.setattr(et_mod, "visible_information_popups", AsyncMock(return_value=[]))
    second = asyncio.run(tp.execute(gs))
    assert second.outcome["status"] == "unknown"
    assert second.outcome["code"] == "OUTCOME_UNKNOWN"
    assert tp.pending is True
    assert gs.report_turn_advance.await_count == 0


# ---------------------------------------------------------------------------
# I-4: DebugSession retains transport_unknown if recovery proof cannot be written
# ---------------------------------------------------------------------------


def test_i4_pending_retains_transport_unknown_when_evidence_write_fails(tmp_path):
    ev = Evidence(tmp_path, "test-run")
    runtime_payload = {
        "schema_version": 1,
        "scope": "server_memory",
        "session_id": "sess1",
        "process_id": 12345,
        "connected": True,
        "pending": {k: False for k in ("action", "turn", "diplomacy", "congress", "save", "replacement", "popup", "handoff")},
        "has_pending": False,
        "pending_requests": [],
        "supports_client_request_id": True,
        "last_action_confirmation": {
            "version": 1,
            "kind": "action",
            "status": "confirmed",
            "code": None,
            "data": {"request_id": "a" * 32, "submitted": True},
        },
        "crash_recovery": None,
    }
    fake_result = SimpleNamespace(
        isError=False,
        content=[SimpleNamespace(type="text", text=json.dumps(runtime_payload))],
    )
    client = SimpleNamespace(call_tool=AsyncMock(return_value=fake_result))
    events = []
    sess = DebugSession(client, ev, {"tool_calls": 0}, events.append, offline=False)
    sess.identity = ("sess1", 12345)
    original_unknown = {"tool": "get_units", "arguments": {}, "action_request_id": "a" * 32}
    sess.transport_unknown = original_unknown
    sess.state["transport_unknown"] = original_unknown

    orig_record = sess._record_receipt

    def failing_record(name, value):
        if name == "transport-recovered":
            return sess._evidence_error(name + ".json", OSError("disk full"))
        return orig_record(name, value)

    sess._record_receipt = failing_record

    asyncio.run(sess.command("pending"))
    ev_pending = [event for event in events if event["event"] == "pending"][-1]

    assert ev_pending["evidence_error"]["file"] == "transport-recovered.json"
    assert ev_pending["recovered_confirmation"] is None
    assert sess.transport_unknown == original_unknown
    assert sess.state["transport_unknown"] == original_unknown
