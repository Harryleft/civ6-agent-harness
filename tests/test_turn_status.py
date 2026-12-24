"""Public turn observation preserves uncertainty and never retires a request."""
import asyncio

from civ_api import GameState
from test_end_turn import GameStateConn, clock, _game_active


import pytest
from lupa.lua51 import LuaRuntime


class NativeStatusConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.writes = 0
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
PlayerConfigurations={[0]={GetCivilizationTypeName=function() return 'CIVILIZATION_SUMERIA' end}}
GameConfiguration={GetValue=function() return 1 end}
active, complete, processing, sent, allowed, unready, mode = true, true, false, false, true, false, 1
Game={GetLocalPlayer=function() return 0 end, GetCurrentGameTurn=function() return 78 end}
Players={[0]={IsTurnActive=function() return active end, IsTurnActiveComplete=function() return complete end,
              CanUnreadyTurn=function() return unready end}}
UserConfiguration={IsAutoEndTurn=function() return false end,IsCityRangeAttackTurnBlocking=function() return false end}
Game.IsAllowTacticalCommands=function() return true end
Players[0].GetUnits=function() return {GetFirstReadyUnit=function() return nil end,Members=function() return ipairs({}) end} end
NotificationManager={GetFirstEndTurnBlocking=function() return 0 end,FindType=function() return nil end}
NotificationTypes={CITY_RANGE_ATTACK=15};EndTurnBlockingTypes={NO_ENDTURN_BLOCKING=0}
UI={IsGameCoreBusy=function() return false end,IsProcessingMessages=function() return processing end, HasSentTurnComplete=function() return sent end,
    CanEndTurn=function() return allowed end, GetInterfaceMode=function() return mode end,
    RequestAction=function() error("query attempted mutation") end, SetInterfaceMode=function() error("query attempted mode change") end}
''')

    async def execute_read(self, code):
        self.rows.clear()
        self.lua.execute(code)
        return [row for row in self.rows if row != "---END---"]

    async def execute_write(self, code):
        if "DIPLOMACY_PROBE" in code:
            return ["DIPLOMACY_NONE"]
        if "WC_PHASE|" in code:
            return ["WC_PHASE|false|NONE|78|NONE"]
        if "INFORMATION_POPUPS" in code:
            return ["INFORMATION_POPUPS|DONE"]
        return await self.execute_read(code)


def test_ambiguous_atomic_receipt_preserves_pending_and_never_resends(clock):
    conn = GameStateConn()
    original = conn.execute_write
    submissions = []
    async def lost_receipt(code):
        if "ACTION_ENDTURN" in code:
            submissions.append(code)
            return ["unexpected receipt"]
        return await original(code)
    conn.execute_write = lost_receipt
    state = GameState(conn)
    assert "result unknown" in asyncio.run(state.end_turn())
    assert state.turn_pending
    conn.turn = 51
    assert "Turn 50 -> 51" in asyncio.run(state.end_turn())
    assert len(submissions) == 1


def test_already_sent_native_request_has_unknown_original_submission_time(clock):
    conn = GameStateConn()
    original = conn.execute_write
    async def native_sent(code):
        if "ACTION_ENDTURN" in code:
            return ["END_TURN|NOT_SUBMITTED|ALREADY_SENT"]
        return await original(code)
    conn.execute_write = native_sent
    state = GameState(conn)
    result = asyncio.run(state.end_turn())
    assert "elapsed=unknown" in result
    assert state.turn_pending and not conn.requests


def test_higher_turn_with_unknown_native_processing_cannot_retire_pending(clock):
    class PollingStatusConn(NativeStatusConn):
        async def execute_read(self, code):
            if "Game.GetWinningTeam" in code:
                return [*_game_active(), "TURN_WORLD|CIVILIZATION_SUMERIA|1|0|78"]
            return await super().execute_read(code)
    conn = PollingStatusConn()
    conn.lua.execute('UI.IsProcessingMessages=function() return nil end')
    state = GameState(conn)
    state._pending_end_turn = True
    state._pending_end_turn_from = 77
    state._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    result = asyncio.run(state.end_turn())
    assert state.turn_pending
    assert "Turn 77 -> 78" not in result
    assert "ui_processing=unknown" in result


def test_native_queued_move_preflight_returns_specific_decision_with_zero_request(clock):
    from civ_api import build_turn_readiness_query
    from test_end_turn_native import NativeTurn
    native=NativeTurn();native.lua.execute('turn=50;units={makeUnit(2228231,21,18,2)};queued_targets[2228231]=2;paths[2228231]={plots={1,2},turns={1,1}}')
    native.lua.execute(build_turn_readiness_query())
    conn=GameStateConn();conn.local_readiness=list(native.rows)
    state=GameState(conn)
    result=asyncio.run(state.end_turn())
    assert 'NOT_SUBMITTED (QUEUED_MOVE_CURRENT)' in result
    assert 'unit_id=2228231' in result and 'goal=20,18' in result
    assert not state.turn_pending and not conn.requests
    assert native.lua.eval('queued_targets[2228231]')==2


@pytest.mark.parametrize("evidence", [
    "TURN_WORLD_SEEN|CIVILIZATION_SUMERIA|1|0|49",
    "TURN_WORLD_SEEN|CIVILIZATION_SUMERIA|2|?|50",
    "TURN_WORLD|CIVILIZATION_SUMERIA|1|0|49",
])
def test_turn_status_latches_regression_or_partial_conflict(evidence):
    conn = GameStateConn()
    state = GameState(conn)
    conn.send_error = ConnectionError("lost reply")
    asyncio.run(state.end_turn())
    original = conn.execute_read

    async def read(code):
        rows = await original(code)
        return [*rows, evidence] if "TURN_STATE|" in code else rows

    conn.execute_read = read
    asyncio.run(state.get_turn_status())
    conn.execute_read = original
    assert state._turn_progress._scope_invalid
    assert asyncio.run(state.end_turn()).outcome["code"] == "OUTCOME_UNKNOWN"
    assert state.turn_pending and len(conn.requests) == 1


@pytest.mark.parametrize("observation", ["core", "ui"])
@pytest.mark.parametrize("operation", ["end_turn", "get_turn_status"])
@pytest.mark.parametrize("interruption", ["budget", "client_cancel"])
@pytest.mark.parametrize("identity", ["foreign", "unknown"])
def test_world_evidence_survives_later_read_cancellation(monkeypatch, observation, operation, interruption, identity):
    from civ_api import end_turn as et

    async def scenario():
        conn = GameStateConn()
        state = GameState(conn)
        conn.send_error = ConnectionError("reply lost")
        assert "result unknown" in await state.end_turn()
        conn.send_error = None
        original_read, original_write = conn.execute_read, conn.execute_write
        baseline, submitted = state._turn_progress.baseline, state._turn_progress.submitted_at
        blocked = asyncio.Event()
        unknown_core_seen = False

        def changed_world(rows):
            return [row for row in rows if not row.startswith("TURN_WORLD|")] + [
                "TURN_WORLD|CIVILIZATION_SUMERIA|2|0|51" if identity == "foreign" else "TURN_WORLD|UNKNOWN"
            ]

        async def read(code):
            nonlocal unknown_core_seen
            rows = await original_read(code)
            if observation == "core" and "TURN_STATE|" in code:
                rows = changed_world(rows)
                unknown_core_seen = identity == "unknown"
            return rows

        async def write(code):
            # These waits occur only after the preceding foreign/unknown
            # native response has been returned to the production reader.
            if ((observation == "core" and "TURN_UI_READY|" in code)
                    or (observation == "ui" and "TURN_LOCAL|" in code)
                    or (unknown_core_seen and ("DIPLOMACY_PROBE" in code or "WC_PHASE|" in code))):
                blocked.set()
                await asyncio.Event().wait()
            rows = await original_write(code)
            if observation == "ui" and "TURN_UI_READY|" in code:
                rows = changed_world(rows)
            return rows

        conn.execute_read, conn.execute_write = read, write
        if interruption == "client_cancel":
            task = asyncio.create_task(getattr(state, operation)())
            await asyncio.wait_for(blocked.wait(), 0.5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        elif operation == "end_turn":
            monkeypatch.setattr(et, "END_TURN_TIMEOUT_SECONDS", 0.01)
            first = await state.end_turn()
            assert ("OUTCOME_UNKNOWN" if identity == "foreign" else "WAITING:") in first
        else:
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.01):
                    await state.get_turn_status()
        assert state.turn_pending and state._turn_progress.baseline is baseline
        assert state._turn_progress.submitted_at == submitted and len(conn.requests) == 1
        conn.execute_read, conn.execute_write = original_read, original_write
        result = await state.end_turn()
        if identity == "foreign":
            assert "OUTCOME_UNKNOWN" in result
            assert "Turn 50 -> 51" not in result
            assert state.turn_pending
            assert "End-turn outcome is pending" in await state.save_game("preserved_after_cancel")
        else:
            assert "Turn 50 -> 51" in result
            assert not state.turn_pending
        assert len(conn.requests) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("result", ["victory", "defeat", "active", "stale", "unreadable", "pending"])
@pytest.mark.parametrize("local_active", [True, False])
def test_winner_overrides_local_turn_flags(result, local_active):
    from test_end_turn import _json_frame

    conn = GameStateConn()
    conn.ready = local_active
    state = GameState(conn)
    if result != "active":
        side = "VICTORY" if result == "victory" else "DEFEAT"
        conn.game_over_status = _json_frame("GAME_OVER", [
            ["GAME_OVER", side, "Georgia", "VICTORY_DIPLOMATIC", "alive", "Tamar", 3],
        ])
    if result == "stale":
        def replace_world(c):
            c.seed += 1
            return _json_frame("GAME_OVER", [
                ["GAME_OVER", "DEFEAT", "Egypt", "VICTORY_SCORE", "alive", "Ramses", 2],
            ])
        conn.game_over_status = replace_world
    if result == "unreadable":
        conn.game_over_status = []
    if result == "pending":
        state._pending_end_turn = True
        state._pending_end_turn_from = conn.turn
        state._turn_progress.world = (conn.civ, conn.seed, conn.player)

    report = asyncio.run(state.get_turn_status())
    facts = report.outcome["data"]
    assert not conn.requests and facts["submitted"] is False
    if result == "active":
        assert facts["phase"] == ("LOCAL_READY" if local_active else "WAITING_FOR_PLAYERS")
    elif result in ("stale", "unreadable"):
        assert report.outcome["status"] == "unknown"
        assert facts["phase"] == "UNKNOWN"
    else:
        assert facts["phase"] == "GAME_OVER" and facts["terminal"]
        assert facts["victory_type"] == "VICTORY_DIPLOMATIC"
        assert facts["is_defeat"] is (result != "victory")
        assert "WAITING_FOR_PLAYERS" not in report and "GAME OVER" in report
        assert state.turn_pending is (result == "pending")
        assert (facts["next_command"] == "turn end") is state.turn_pending


@pytest.mark.parametrize("damage", ["incomplete", "unknown", "contradiction", "duplicate", "wrong_turn", "error"])
def test_unreliable_local_read_cannot_certify_turn_or_retire_pending(clock, damage):
    conn = GameStateConn()
    original = conn.execute_write

    async def changed(code):
        rows = await original(code)
        if "TURN_LOCAL|" not in code:
            return rows
        header, done = rows
        return {
            "incomplete": [header],
            "unknown": [header.replace("|NONE|", "|READINESS_UNKNOWN|").replace("native_blocker=0", "native_blocker=?"), done],
            "contradiction": [header.replace("native_blocker=0", "native_blocker=1"), done],
            "duplicate": [header, done, done],
            "wrong_turn": [header.replace("|50|", "|5_0|"), done],
            "error": [header, "ERR:READ_FAILED", done],
        }[damage]

    conn.execute_write = changed
    state = GameState(conn)
    state._pending_end_turn = True
    state._pending_end_turn_from = 49
    state._turn_progress.world = (conn.civ, conn.seed, conn.player)
    report = asyncio.run(state.get_turn_status())
    result = asyncio.run(state.end_turn())
    assert state.turn_pending and not conn.requests and "Turn 49 -> 50" not in result
    assert report.outcome["status"] == "unknown" and report.outcome["data"]["phase"] == "UNKNOWN"
    conn.execute_write = original
    assert "Turn 49 -> 50" in asyncio.run(state.end_turn())
    assert not state.turn_pending and not conn.requests


@pytest.mark.parametrize("which", ["TURN_STATE", "TURN_UI_READY"])
@pytest.mark.parametrize("value", ["5_0", "５０", "+50", "50 "])
def test_turn_indices_follow_native_decimal_protocol(clock, which, value):
    conn = GameStateConn()
    method = "execute_read" if which == "TURN_STATE" else "execute_write"
    original = getattr(conn, method)

    async def changed(code):
        return [line.replace(which + "|50|", which + "|" + value + "|") for line in await original(code)]

    setattr(conn, method, changed)
    result = asyncio.run(GameState(conn).get_turn_status())
    assert result.outcome["data"]["phase"] == "UNKNOWN"


@pytest.mark.parametrize("extra", ["ERR:PARTIAL", "TURN_WORLD_SEEN|CIVILIZATION_SUMERIA|2|0|50",
                                   "TURN_WORLD_SEEN|CIVILIZATION_SUMERIA|1|0|51"])
def test_inconsistent_world_packet_cannot_certify_readiness(extra):
    conn = GameStateConn()
    original = conn.execute_read

    async def changed(code):
        rows = await original(code)
        return rows + [extra] if "TURN_STATE|" in code else rows

    conn.execute_read = changed
    report = asyncio.run(GameState(conn).get_turn_status())
    assert report.outcome["data"]["phase"] == "UNKNOWN"


@pytest.mark.parametrize("when", ["before", "during"])
def test_local_readiness_cannot_mix_worlds_at_the_same_turn(when):
    from civ_api import end_turn as et

    class Switching(NativeStatusConn):
        async def execute_write(self, code):
            if "TURN_LOCAL|" in code:
                switch = "GameConfiguration.GetValue=function() return 2 end"
                self.lua.execute(switch if when == "before" else
                                 "UserConfiguration.IsAutoEndTurn=function() " + switch + ";return false end")
            return await super().execute_write(code)

    state = GameState(Switching())
    state._pending_end_turn = True
    progress = state._turn_progress
    progress.from_turn = 77
    progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    status = asyncio.run(et.read_turn_status(state, row_observer=progress._observe_rows))
    assert status.phase == "UNKNOWN" and status.ready is not True
    assert progress._scope_invalid


@pytest.mark.parametrize(("setting", "signal"), [
    ("auto_end_turn", "first_ready_unit_present"),
    ("city_range_turn_blocking", "city_range_notification"),
])
@pytest.mark.parametrize("observed", ["1", "?"])
def test_contradictory_local_clearance_never_releases_the_turn(clock, setting, signal, observed):
    conn = GameStateConn()
    original = conn.execute_write

    async def changed(code):
        rows = await original(code)
        if "TURN_LOCAL|" in code:
            rows[0] = rows[0].replace(setting + "=0", setting + "=1").replace(signal + "=0", signal + "=" + observed)
        return rows

    conn.execute_write = changed
    state = GameState(conn)
    status = asyncio.run(state.get_turn_status())
    assert status.outcome["data"]["phase"] == "UNKNOWN"
    asyncio.run(state.end_turn())
    assert not conn.requests
