"""Isolated checks for one-shot turn advancement and explicit uncertainty."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from civ_api import end_turn as et
from civ_api import lua as lq
from civ_api import LuaError
from civ_api import GameState
from test_units_json_wire import frame as unit_frame


def _json_frame(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows})]


def _game_active():
    return _json_frame("GAME_OVER", [["GAME_ACTIVE"]])


def _victory_rows(turn):
    return [
        ["VICTORY_CONTEXT", turn, 0], ["VICTORY_ENABLED_KNOWN", True],
        ["VENABLED", "VICTORY_TECHNOLOGY"], ["DIPLO_REQUIRED", 25],
        ["VFACT", 0, "Babylon", 0, 33.5, 0, 0, 0, 0, 1, 0, 0, 3, 0],
        ["VFACT", 1, "Known rival", 0, 33.5, 1, 2, 0, 1, 41, 0, 0, 3, 0],
        ["VICTORY_COMPLETE"],
    ]


class FakeConn:
    """Only returns scripted memory state; never connects to a game."""

    def __init__(self):
        self.turn = 50
        self.seed = 1
        self.civ = "CIVILIZATION_SUMERIA"
        self.player = 0
        self.calls = []
        self.advance = True
        self.send_error = None
        self.send_reply = ["END_TURN|SUBMITTED"]
        self.read_error = None
        self.blocking = ["NONE"]
        self.handler = ["HANDLER_SET"]
        self.congress_phase = None
        self.game_over_status = _game_active()
        self.ready = True
        self.readiness = None
        self.diplomacy_probe = ["DIPLOMACY_NONE"]
        self.ui_processing = False
        self.local_readiness = None
        self.information_popups = ["INFORMATION_POPUPS|DONE"]

    def world_rows(self):
        return [f"TURN_WORLD|{self.civ}|{self.seed}|{self.player}|{self.turn}"]

    async def execute_read(self, lua):
        self.calls.append(lua)
        if self.read_error:
            raise self.read_error
        if "Game.GetWinningTeam" in lua:
            return (self.game_over_status(self) if callable(self.game_over_status) else self.game_over_status) + self.world_rows()
        if "TURN_STATE|" in lua:
            ready = self.readiness(self) if self.readiness else self.ready
            return [f"TURN_STATE|{self.turn}|{"?" if ready is None else int(ready)}|{"?" if ready is None else int(ready)}"] + self.world_rows()
        return [str(self.turn)]

    async def execute_write(self, lua):
        self.calls.append(lua)
        if lua == lq.build_victory_proximity_query():
            return _json_frame("VICTORY_JSON", [
                ["VICTORY_CONTEXT", self.turn, 0],
                ["VICTORY_ENABLED_KNOWN", True], ["VICTORY_COMPLETE"],
            ])
        if "TURN_LOCAL|" in lua:
            if self.local_readiness is not None:
                return self.local_readiness(self) if callable(self.local_readiness) else self.local_readiness
            return [f"TURN_LOCAL|{self.turn}|NONE|auto_end_turn=0|city_range_turn_blocking=0|allow_tactical_commands=1|core_busy=0|first_ready_unit_present=0|city_range_notification=0|native_blocker=0|units_have_moves=0|city_range_attack=0|queued_move_current=0", "TURN_LOCAL_DONE"]
        if "TURN_UI_READY|" in lua:
            processing = self.ui_processing(self) if callable(self.ui_processing) else self.ui_processing
            return [f"TURN_UI_READY|{self.turn}|{int(not processing)}|0|1|0|1"] + self.world_rows()
        if "INFORMATION_POPUPS" in lua:
            return self.information_popups
        if "DIPLOMACY_PROBE" in lua:
            return self.diplomacy_probe(self) if callable(self.diplomacy_probe) else self.diplomacy_probe
        if "WC_PHASE|" in lua:
            if self.congress_phase is None: return [f"WC_PHASE|false|NONE|{self.turn}|NONE"]
            return self.congress_phase(self) if callable(self.congress_phase) else self.congress_phase
        if "TURN_REOPENED|" in lua:
            return ["TURN_REOPENED|UNKNOWN"]
        if "ACTION_ENDTURN" in lua:
            if self.advance:
                self.turn += 1
            if self.send_error:
                raise self.send_error
            return self.send_reply
        if "BLOCKING|" in lua:
            return self.blocking
        if "__civmcp_wc_handler" in lua:
            return self.handler
        if "NOTIF|" in lua:
            return _json_frame("NOTIF", [
                ["NOTIF", "NOTIFICATION_CHOOSE_TECH", "Choose research", 51, -1, -1, ""],
                ["TOTAL", 1, 1],
            ])
        raise AssertionError(f"Unexpected write: {lua}")

    @property
    def requests(self):
        return [c for c in self.calls if "ACTION_ENDTURN" in c]


class FakeGameState:
    save_pending = False
    handoff_pending = False
    popup_pending = False
    _pending_end_turn = GameState._pending_end_turn
    _pending_end_turn_from = GameState._pending_end_turn_from
    turn_pending = GameState.turn_pending
    capture_turn_snapshot = GameState.capture_turn_snapshot
    report_turn_advance = GameState.report_turn_advance
    end_turn = GameState.end_turn

    def __init__(self):
        self._turn_progress = et.TurnProgress()
        self.conn = FakeConn()
        self._pending_end_turn = False
        self._pending_end_turn_from = None
        self._last_snapshot = None
        self._local_player_id = 0
        self.sessions = []
        self.sessions_calls = 0
        self.sessions_error = None
        self.deals = []
        self.wc = SimpleNamespace(is_in_session=False, turns_until_next=5, resolutions=[])
        self.game_over = None
        self.snapshot_error = False
        self.diff_baselines = []
        self.pending_action_summary = None
        self.action_confirmed = False

    async def confirm_pending_action(self):
        if self.action_confirmed:
            self.pending_action_summary = None
            return "CONFIRMED|move"
        return "ERR:OUTCOME_UNKNOWN|move unit 123"

    async def get_diplomacy_sessions(self):
        self.sessions_calls += 1
        if self.sessions_error:
            raise self.sessions_error
        return lq.DiplomacyContext(status="DIALOGUE" if self.sessions else "NONE", sessions=self.sessions)

    async def get_pending_deals(self):
        return lq.DiplomacyContext(status="INCOMING" if self.deals else "NONE", deals=self.deals)

    async def get_world_congress(self):
        return self.wc

    async def check_game_over(self):
        return self.game_over

    async def _take_snapshot(self):
        if self.snapshot_error:
            raise LuaError("Snapshot unavailable")
        return lq.TurnSnapshot(self.conn.turn, {}, {}, "", "")

    def _diff_snapshots(self, before, after, notices=()):
        self.diff_baselines.append((before.turn, after.turn))
        return [lq.TurnEvent(2, "city", "Rome population increased")]

    def _build_turn_report(self, before, after, events, notifications, stockpiles=None):
        lines = [f"Turn {before} -> {after}"]
        lines += [event.message for event in events]
        lines += [notification.message for notification in notifications]
        return "\n".join(lines)


@pytest.fixture
def clock(monkeypatch):
    """Advance a local clock so timeout paths run without real waiting."""
    timer = SimpleNamespace(now=0.0, sleeps=[])

    async def sleep(seconds):
        timer.sleeps.append(seconds)
        timer.now += seconds

    monkeypatch.setattr(et.time, "monotonic", lambda: timer.now)
    monkeypatch.setattr(et.asyncio, "sleep", sleep)
    return timer


def play(gs):
    return asyncio.run(gs.end_turn())


def session(**changes):
    defaults = dict(session_id=71, buttons="", other_civ_name="Rome", other_leader_name="Trajan", other_player_id=2,
                    dialogue_text="Proposal", reason_text="", deal_summary="", is_at_war=False)
    return SimpleNamespace(**(defaults | changes))


def test_known_native_refusal_with_details_retires_pending_without_submitting(clock):
    gs = FakeGameState()
    gs.conn.advance = False
    gs.conn.send_reply = ["END_TURN_DETAIL|unit_id=6", "END_TURN|NOT_SUBMITTED|UNITS_HAVE_MOVES"]
    result = play(gs)
    assert result.outcome["status"] == "not_submitted"
    assert "unit_id=6" in result
    assert not gs.turn_pending


@pytest.mark.parametrize("blocker", [
    "CONSIDER_RAZE_CITY", "CONSIDER_DISLOYAL_CITY", "UNIT_PROMOTION",
    "WORLD_CONGRESS_SESSION", "GIVE_INFLUENCE_TOKEN", "PRODUCTION", "UNKNOWN",
])
def test_strategy_blockers_do_not_trigger_automatic_choices(clock, blocker):
    gs = FakeGameState()
    gs.conn.blocking = [f"BLOCKING|ENDTURN_BLOCKING_{blocker}|Player choice required"]
    assert "Cannot end turn" in play(gs)
    assert not gs.conn.requests
    assert not gs._pending_end_turn
    assert len([c for c in gs.conn.calls if "BLOCKING|" not in c and "GetCurrentGameTurn" not in c]) == 0


def test_diplomacy_requires_explicit_response(clock):
    gs = FakeGameState()
    gs.sessions = [session()]
    assert "diplomacy pending" in play(gs)
    assert not gs.conn.requests


def test_world_congress_requires_registered_player_votes(clock):
    gs = FakeGameState()
    gs.wc.is_in_session = True
    gs.conn.handler = ["NO_HANDLER"]
    gs.conn.congress_phase = ["WC_PHASE|true|STAGE1|50|NONE"]
    assert "congress votes" in play(gs)
    assert not gs.conn.requests


@pytest.mark.parametrize("error", [ConnectionError("offline"), LuaError("unknown"), TimeoutError("timeout")])
def test_failed_prerequisites_do_not_send_request(clock, error):
    gs = FakeGameState()
    gs.sessions_error = error
    assert "Cannot confirm" in play(gs)
    assert not gs.conn.requests


@pytest.mark.parametrize(("ready_at", "confirmed_at"), [(0.4, 0.5), (1.9, 2.0), (3.8, 4.0)])
def test_early_probe_preserves_regular_turn_checks(clock, ready_at, confirmed_at):
    gs = FakeGameState()
    gs.conn.readiness = lambda conn: conn.turn == 50 or clock.now >= ready_at
    assert "Turn 50 -> 51" in play(gs)
    assert clock.now == confirmed_at
    assert len(gs.conn.requests) == 1


def test_early_probe_keeps_diplomacy_due_after_slow_initial_read(clock):
    gs = FakeGameState()
    gs.conn.advance = False

    def phase(conn):
        clock.now += 0.03
        return [f"WC_PHASE|false|NONE|{conn.turn}|NONE"]

    gs.conn.congress_phase = phase
    gs.conn.diplomacy_probe = lambda conn: ["DIPLOMACY_QUEUED" if clock.now > 1 else "DIPLOMACY_NONE"]
    assert "diplomacy response required" in play(gs)
    assert 2 <= clock.now < 3
    assert len(gs.conn.requests) == 1


def test_timeout_budget_is_three_minutes_and_pending_is_never_resent(clock):
    gs = FakeGameState()
    gs.conn.advance = False
    first = play(gs)
    assert "WAITING:" in first
    assert "after 180s" in first
    assert clock.now == 180
    assert clock.sleeps[-3:-1] == [et.POLL_INTERVAL_SECONDS] * 2
    assert gs._pending_end_turn
    assert gs._pending_end_turn_from == 50
    assert len(gs.conn.requests) == 1
    assert gs.sessions_calls == 1  # Full UI dialogue only during preflight.
    second = play(gs)
    assert "WAITING:" in second
    assert clock.now == 360
    assert len(gs.conn.requests) == 1


def test_winner_declared_after_readiness_replaces_normal_turn_advice(clock):
    gs = FakeGameState()
    replies = iter([_game_active(), _json_frame("GAME_OVER", [
        ["GAME_OVER", "DEFEAT", "Egypt", "VICTORY_SCORE", "alive", "Ramses", 2]
    ])])
    gs.conn.game_over_status = lambda _: next(replies)
    report = play(gs)
    assert "GAME OVER — DEFEAT" in report and "Egypt" in report
    assert report.outcome["data"]["to_turn"] == 51 and report.outcome["data"]["terminal"]
    assert "Action Required" not in report and len(gs.conn.requests) == 1


def test_game_over_returns_without_sending_request(clock):
    gs = FakeGameState()
    gs.game_over = SimpleNamespace(victory_type="VICTORY_CULTURE", is_defeat=False)
    assert "GAME OVER — VICTORY" in play(gs)
    assert not gs.conn.requests


@pytest.mark.parametrize("probe, rows", [
    ("congress_phase", ["WC_PHASE|true|STAGE1|51|NONE"]),
    ("congress_phase", []),
    ("diplomacy_probe", ["DIPLOMACY_QUEUED"]),
    ("diplomacy_probe", []),
])
def test_ready_turn_requires_fresh_interaction_evidence(clock, probe, rows):
    gs = FakeGameState()
    clear = getattr(gs.conn, probe)
    initial = ["WC_PHASE|false|NONE|50|NONE"] if probe == "congress_phase" else clear
    setattr(gs.conn, probe, lambda conn: rows if conn.turn > 50 else initial)
    play(gs)
    assert gs.turn_pending and not gs.diff_baselines
    setattr(gs.conn, probe, clear)
    assert "Turn 50 -> 51" in play(gs)
    assert not gs.turn_pending and len(gs.conn.requests) == 1


@pytest.mark.parametrize(("fresh_phase", "status", "next_command"), [
    ("WC_PHASE|false|NONE|51|NONE", "confirmed", "state decision"),
    ("WC_PHASE|true|STAGE1|51|NONE", "pending", "congress show"),
    ("WC_PHASE|false|NONE|52|NONE", "unknown", "turn status"),
])
def test_congress_crossing_turn_boundary_rechecks_current_turn(clock, fresh_phase, status, next_command):
    gs = FakeGameState()
    gs.conn.advance = False

    def phase(conn):
        if not conn.requests:
            return ["WC_PHASE|false|NONE|50|NONE"]
        if conn.turn == 50:
            # 核心状态仍是旧回合，查询国会时游戏恰好进入下一回合。
            conn.turn = 51
            return ["WC_PHASE|false|NONE|51|NONE"]
        return [fresh_phase]

    gs.conn.congress_phase = phase
    result = play(gs)
    assert result.outcome["status"] == status
    assert result.outcome["data"]["next_command"] == next_command
    assert gs.turn_pending == (status != "confirmed")
    assert len(gs.conn.requests) == 1 and not clock.sleeps
    assert sum("WC_PHASE|" in code for code in gs.conn.calls) == 3


@pytest.mark.parametrize(("condition", "status"), [
    ("stalled", "unknown"), ("foreign_world", "unknown"), ("deadline", "pending"),
])
def test_congress_ahead_cannot_override_turn_evidence_or_deadline(clock, condition, status):
    gs = FakeGameState()
    gs.conn.advance = False

    def phase(conn):
        if not conn.requests:
            return ["WC_PHASE|false|NONE|50|NONE"]
        if condition == "foreign_world":
            conn.turn, conn.seed = 51, 2
        elif condition == "deadline":
            conn.turn, clock.now = 51, et.END_TURN_TIMEOUT_SECONDS
        return ["WC_PHASE|false|NONE|51|NONE"]

    gs.conn.congress_phase = phase
    result = play(gs)
    assert result.outcome["status"] == status and gs.turn_pending
    assert len(gs.conn.requests) == 1 and not clock.sleeps
    assert sum("WC_PHASE|" in code for code in gs.conn.calls) == 2
    if condition == "foreign_world":
        assert result.outcome["code"] == "OUTCOME_UNKNOWN"


def test_advanced_ready_turn_popup_probe_timeout_does_not_fall_through_to_confirmation(clock):
    gs = FakeGameState()
    original = gs.conn.execute_write

    async def timeout_popup_query(lua):
        if "INFORMATION_POPUPS" in lua and gs.conn.turn > 50:
            clock.now += et.END_TURN_TIMEOUT_SECONDS + 1
            raise TimeoutError("popup visibility timed out")
        return await original(lua)

    gs.conn.execute_write = timeout_popup_query
    assert "WAITING:" in play(gs)
    assert gs.turn_pending and len(gs.conn.requests) == 1
    assert gs.diff_baselines == []


@pytest.mark.parametrize(("popup_rows", "next_command"), [
    (["INFORMATION_POPUPS|VISIBLE|NaturalWonderPopup", "INFORMATION_POPUPS|DONE"], "popup dismiss"),
    (["INFORMATION_POPUPS|UNKNOWN"], "turn status"),
])
def test_end_turn_checks_information_popup_before_submission(clock, popup_rows, next_command):
    gs = FakeGameState()
    gs.conn.information_popups = popup_rows
    result = play(gs)
    assert not gs.conn.requests
    assert not gs.turn_pending
    assert next_command in result
    gs.conn.information_popups = ["INFORMATION_POPUPS|DONE"]
    assert "Turn 50 -> 51" in play(gs)
    assert len(gs.conn.requests) == 1


@pytest.mark.parametrize("phase", ["WC_PHASE|true|UNKNOWN|67|NONE", "WC_PHASE|true|STAGE1|67|SUBMIT_REQUESTED", "WC_PHASE|true|STAGE1|67|FAILED"])
def test_uncertain_congress_phase_is_reported_without_replaying_or_guessing(phase, clock):
    gs = FakeGameState()
    gs.conn.ready = False
    gs.conn.turn = 67
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 67
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.congress_phase = [phase]
    assert "World Congress phase/result unknown" in play(gs)
    assert clock.now < 10 and not gs.conn.requests


def test_requested_congress_continuation_only_observes_original_turn_until_ready(clock):
    gs = FakeGameState()
    gs.conn.turn = 67
    gs.conn.ready = False
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 67
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)

    def phase(conn):
        if conn.turn == 68: return ["WC_PHASE|false|NONE|68|FINISHED"]
        conn.turn, conn.ready = 68, True
        return ["WC_PHASE|true|STAGE1|67|CONTINUE_REQUESTED"]

    gs.conn.congress_phase = phase
    assert "Turn 67 -> 68" in play(gs)
    assert not gs.conn.requests
    assert not gs._pending_end_turn


class GameStateConn(FakeConn):
    """The native protocol, exercised through the real GameState interface."""

    def __init__(self):
        super().__init__()
        self.snapshot_turn = None
        self.snapshot_error = False
        self.notification_error = False
        self.victory_error = None
        self.victory_rows = None

    async def execute_write(self, lua):
        if lua == lq.build_overview_query():
            self.calls.append(lua)
            if self.snapshot_error:
                raise LuaError("Snapshot unavailable")
            turn = self.turn if self.snapshot_turn is None else self.snapshot_turn
            research = "Writing" if turn == 50 else "Currency"
            return _json_frame("OVERVIEW_JSON", [[
                "OVERVIEW", turn, 0, "Babylon", "Hammurabi", 100, 5, 10, 5, 0,
                research, "Craftsmanship", 0, 0, 20, 0, 0, 0, 100, 0,
            ]])
        if lua == lq.build_victory_proximity_query():
            self.calls.append(lua)
            if self.victory_error:
                raise self.victory_error
            return _json_frame("VICTORY_JSON", self.victory_rows or _victory_rows(self.turn))
        responses = {
            lq.build_gameover_check(): _game_active(),
            lq.build_diplomacy_session_query(): ["CONTEXT_COMPLETE", *_json_frame(
                "DIPLOMACY_SESSION_JSON",
                [["CONTEXT", "NONE", "NO_OPEN_SESSION"], ["CONTEXT_COMPLETE"]],
            )],
            lq.build_units_query(): unit_frame([]),
            lq.build_cities_query(): _json_frame("CITY_JSON", [["CITY_COUNT", 0]]),
            lq.build_stockpile_query(): _json_frame("STOCKPILE_JSON", []),
        }
        if lua in responses:
            self.calls.append(lua)
            return responses[lua]
        if lua == lq.build_notifications_query() and self.notification_error:
            self.calls.append(lua)
            raise LuaError("Notifications unavailable")
        return await super().execute_write(lua)


@pytest.mark.parametrize("failure", ["snapshot", "notifications", "both"])
def test_real_game_state_report_failure_keeps_confirmed_request_retired(clock, failure):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    conn.snapshot_error = failure in {"snapshot", "both"}
    conn.notification_error = failure in {"notifications", "both"}
    report = asyncio.run(gs.end_turn())
    assert "Turn 50 -> 51" in report
    assert "unavailable" in report
    assert not gs.turn_pending
    conn.ready = False
    assert "not ready" in asyncio.run(gs.end_turn())
    assert len(conn.requests) == 1


def test_dialogue_appearing_during_the_second_context_read_blocks_end_turn(clock):
    gs = FakeGameState()

    async def dialogue_context():
        return lq.DiplomacyContext(status="DIALOGUE", reason="CURRENT_DIALOGUE_VIEW", sessions=[session()])

    gs.get_pending_deals = dialogue_context
    assert "DIALOGUE" in play(gs)
    assert not gs.conn.requests


@pytest.mark.parametrize("invalid", ["wrong_turn", "wrong_player", "incomplete", "duplicate", "malformed"])
def test_unbound_or_incomplete_victory_read_is_unknown_after_confirmed_turn(clock, invalid):
    conn = GameStateConn()
    conn.victory_rows = _victory_rows(51)
    if invalid == "wrong_turn": conn.victory_rows[0] = ["VICTORY_CONTEXT", 52, 0]
    if invalid == "wrong_player": conn.victory_rows[0] = ["VICTORY_CONTEXT", 51, 2]
    if invalid == "incomplete": conn.victory_rows.pop()
    if invalid == "duplicate": conn.victory_rows.insert(0, ["VICTORY_CONTEXT", 51, 0])
    if invalid == "malformed": conn.victory_rows[4] = ["VFACT", 1, "Known rival", "truncated"]
    gs = GameState(conn)
    report = play(gs)
    assert "Turn 50 -> 51" in report and "Victory warnings unavailable" in report
    assert "Known rival: space race observed" not in report
    assert not gs.turn_pending and len(conn.requests) == 1


def test_pending_without_original_world_is_never_bound_to_first_new_read(clock):
    conn = GameStateConn()
    conn.seed, conn.turn = 2, 100
    gs = GameState(conn)
    gs._pending_end_turn, gs._pending_end_turn_from = True, 50
    assert "world_identity=unknown" in asyncio.run(gs.get_turn_status())
    assert "OUTCOME_UNKNOWN" in asyncio.run(gs.end_turn())
    assert gs.turn_pending and not conn.requests


@pytest.mark.parametrize("rows", [[], ["TURN_WORLD|UNKNOWN"], ["TURN_WORLD|CIVILIZATION_SUMERIA|1|not_a_player|50"]])
def test_new_request_requires_original_native_world_identity(clock, rows):
    gs = FakeGameState()
    gs.conn.world_rows = lambda: rows
    assert "world identity unavailable" in play(gs)
    assert not gs.turn_pending and not gs.conn.requests


def test_wonder_and_project_popups_cover_first_contact_until_dismissed(clock):
    gs = FakeGameState()

    def first_contact(conn):
        conn.information_popups = ["INFORMATION_POPUPS|VISIBLE|NaturalWonderPopup", "INFORMATION_POPUPS|DONE"]
        conn.diplomacy_probe = ["DIPLOMACY|1"]
        return conn.diplomacy_probe

    gs.conn.diplomacy_probe = first_contact
    result = play(gs)
    assert "NaturalWonderPopup" in result
    assert result.outcome["data"]["next_command"] == "popup dismiss"
    assert asyncio.run(gs._turn_progress.get_status(gs)).outcome["data"]["next_command"] == "popup dismiss"
    gs.conn.information_popups[0] = "INFORMATION_POPUPS|VISIBLE|ProjectBuiltPopup"
    assert "ProjectBuiltPopup" in play(gs)
    gs.conn.information_popups = ["INFORMATION_POPUPS|DONE"]
    assert play(gs).outcome["data"]["next_command"] == "diplomacy pending"
    assert gs.turn_pending
    gs.conn.diplomacy_probe = ["DIPLOMACY_NONE"]
    assert "Turn 50 -> 51" in play(gs)
    assert len(gs.conn.requests) == 1


def test_idle_governor_blocker_points_to_assignments_without_sending_turn(clock):
    gs = FakeGameState()
    gs.conn.blocking = ["BLOCKING|ENDTURN_BLOCKING_GOVERNOR_IDLE|总督闲置"]
    result = play(gs)
    assert result.outcome["data"]["next_command"] == "governor list"
    assert "governor list" in result
    assert not gs.conn.requests


@pytest.mark.parametrize("channel,rows", [
    ("DIPLOMACY_PROBE", ["DIPLOMACY_NONE", "ERR:PARTIAL"]),
    ("DIPLOMACY_PROBE", ["DIPLOMACY_NONE", "DIPLOMACY_NONE"]),
    ("INFORMATION_POPUPS", ["INFORMATION_POPUPS|DONE", "ERR:PARTIAL"]),
    ("INFORMATION_POPUPS", ["INFORMATION_POPUPS|VISIBLE", "INFORMATION_POPUPS|DONE"]),
    ("INFORMATION_POPUPS", ["INFORMATION_POPUPS|DONE", "INFORMATION_POPUPS|DONE"]),
    ("WC_PHASE|", ["WC_PHASE|false|NONE|50|NONE"]),
    ("WC_PHASE|", ["WC_PHASE|false|NONE|51|FAILED"]),
    ("WC_PHASE|", ["WC_PHASE|true|STAGE1|51|REGISTERED"]),
    ("WC_PHASE|", ["WC_PHASE|false|NONE|51|REGISTERED"]),
    ("WC_PHASE|", ["ERR:PARTIAL", "WC_PHASE|false|NONE|51|NONE"]),
])
def test_bad_clear_packet_keeps_original_turn(clock, channel, rows):
    gs = FakeGameState()
    original = gs.conn.execute_write

    async def broken(lua):
        if channel in lua and gs.conn.turn == 51:
            return rows
        return await original(lua)

    gs.conn.execute_write = broken
    result = play(gs)
    assert gs.turn_pending and not gs.diff_baselines and result.outcome["status"] != "confirmed"
    gs.conn.execute_write = original
    assert "Turn 50 -> 51" in play(gs)
    assert len(gs.conn.requests) == 1 and not gs.turn_pending


@pytest.mark.parametrize("field,value", [("seed", 2), ("ui_processing", True), ("ready", None), ("turn", 49)])
def test_interaction_callback_cannot_retire_stale_advance(clock, field, value):
    gs = FakeGameState()
    original = gs.conn.execute_write

    async def late_change(lua):
        rows = await original(lua)
        if "INFORMATION_POPUPS" in lua and gs.conn.turn == 51:
            setattr(gs.conn, field, value)
        return rows

    gs.conn.execute_write = late_change
    result = play(gs)
    assert gs.turn_pending and not gs.diff_baselines and result.outcome["status"] != "confirmed"
    gs.conn.execute_write = original
    gs.conn.seed, gs.conn.ui_processing, gs.conn.ready, gs.conn.turn = 1, False, True, 51
    retried = play(gs)
    if field in ("seed", "turn"):
        assert "OUTCOME_UNKNOWN" in retried and gs.turn_pending
    else:
        assert "Turn 50 -> 51" in retried and not gs.turn_pending
    assert len(gs.conn.requests) == 1


@pytest.mark.parametrize("queued", ["nil", "0", "'no'"])
def test_unknown_native_diplomacy_queue_cannot_clear(queued):
    from lupa.lua51 import LuaRuntime
    runtime = LuaRuntime()
    runtime.execute("Game={GetLocalPlayer=function() return 0 end};Players={};"
                    "DiplomacyManager={HasQueuedSession=function() return " + queued + " end}")

    async def native(code):
        rows = []
        runtime.globals().print = rows.append
        runtime.execute(code)
        return [r for r in rows if r != lq.SENTINEL]

    gs = SimpleNamespace(conn=SimpleNamespace(execute_write=native))
    with pytest.raises((LuaError, ValueError)):
        asyncio.run(et._check_mid_turn_diplomacy(gs, "", 50))
