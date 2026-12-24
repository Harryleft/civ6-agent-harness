"""MCP tool dispatch and protocol tests with isolated game transport and logs."""

from __future__ import annotations
from civ_api import patch_runtime

import asyncio
import json
from types import SimpleNamespace

import pytest

from civ_api import server, game_launcher, game_lifecycle
from civ_api import LuaError
from civ_api import GameOverview, GameOverStatus, PathingEstimate, TileInfo, UnitInfo

run = asyncio.run


def _json_frame(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows})]


def _load_overview(turn, score=45, categories=()):
    rows = [["OVERVIEW", turn, 0, "Rome", "Trajan", 100, 5, 3, 2, 10,
             "Pottery", "Code of Laws", 1, 1, score, 0, 0, 0, 100, 0], *categories]
    if categories:
        rows.append(["SCORECATEGORIES", len(categories), turn, 0])
    return _json_frame("OVERVIEW_JSON", rows)


def _unit_row():
    return [
        "UNIT", 65536, 0, "Warrior", "UNIT_WARRIOR", 10, 20, 2.0, 2.0,
        100, 100, 0, 0, 0, [], False, False, "", 0, [], "", None,
    ]


def _load_units():
    return _json_frame("UNITS_JSON", [_unit_row()])


def _load_cities():
    return _json_frame("CITY_JSON", [
        ["CITY", 123, "Capital", 10, 20, 2, 4, 3, 2, 1, 1, 0.5, 6, 1,
         5, "BUILDING_MONUMENT", 3, 0, 0, 0, 0, 0, [], [], [],
         0, 0, 0, 0, 0, 0, 0, [], ""],
        ["CITYFACTS", 123, 0, "CIVILIZATION_ROME", 4242, []],
        ["CITYRELIGION", 123, 0, 0, "CIVILIZATION_ROME", 4242, None, None],
        ["CITY_COUNT", 1],
    ])


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeConn:
    def __init__(self, gamecore_index=0):
        self.gamecore_index = gamecore_index
        self.ingame_index = 1
        self.lua_states = {24: "MainMenu", 1: "InGame"}
        self.frontend = gamecore_index is None
        self.exit_response = ["MCP_MENU_EXIT|SUBMITTED"]
        self.reconnect_calls = 0
        self.disconnect_calls = 0
        self.read_queries = []
        self.state_calls = []
        self.reconnect_states = []
        self.load_response = ["MCP_FRONTEND_AUTOSTART|true", "MCP_FRONTEND_LOAD|true"]

    @property
    def load_calls(self):
        return [(idx, code) for idx, code in self.state_calls if "Network.LoadGame" in code]

    def world_rows(self, turn=12):
        civ, seed = getattr(self, "identity", ("rome", 4242))
        return [f"TURN_WORLD|CIVILIZATION_{civ.upper()}|{seed}|0|{turn}"]

    async def execute_read(self, query, timeout=None):
        self.read_queries.append(query)
        if "TURN_STATE|" in query:
            return ["TURN_STATE|12|1|1"] + self.world_rows()
        return []

    async def execute_write(self, query, timeout=None):
        if "TURN_UI_READY|" in query:
            return ["TURN_UI_READY|12|1|0|1|0|1"] + self.world_rows()
        return []

    async def execute_in_state(self, index, code, timeout=None):
        self.state_calls.append((index, code))
        if "MCP_FRONTEND_STATUS" in code:
            return ["MCP_FRONTEND|" + ("UNKNOWN" if self.frontend is None else str(self.frontend).lower())]
        if "MCP_MENU_EXIT:" in code:
            self.frontend = True
            if isinstance(self.exit_response, BaseException):
                raise self.exit_response
            return self.exit_response
        if "MCP_SAVE_QUERY_START" in code:
            return ["MCP_SAVE_QUERY_STARTED"]
        if "MCP_SAVE_QUERY_STATUS" in code:
            return ["MCP_SAVE_QUERY|" + getattr(self, "query_status", "READY")]
        self.frontend = False
        if isinstance(self.load_response, Exception):
            raise self.load_response
        return self.load_response

    async def rediscover_states(self, timeout=5.0):
        await self.reconnect()

    async def reconnect(self):
        self.reconnect_calls += 1
        if self.reconnect_states:
            self.gamecore_index = self.reconnect_states.pop(0)

    async def disconnect(self):
        self.disconnect_calls += 1


class FakeGameState:
    """Scripted stand-in for GameState.

    Every public async method is auto-stubbed: the call is recorded and the
    scripted value returned (or raised, if the scripted value is an exception).
    Unscripted methods return "<name>" so `_logged`'s result summarising works.
    `check_game_over` defaults to None (game running), the common case.
    """

    def __init__(self) -> None:
        self.conn = FakeConn()
        self._game_identity = None
        self.reset_calls = 0
        self.diplomacy_pending = False
        self.handoff_pending = False
        self.popup_pending = False
        self._pending_end_turn = False
        self._pending_end_turn_from = None
        self.calls: list[tuple[str, tuple, dict]] = []
        self.script: dict = {"check_game_over": None}

    @property
    def replacement_pending(self) -> bool:
        return getattr(self, "_pending_load", False)

    @property
    def save_pending(self) -> bool:
        return getattr(self, "_pending_save", False)

    @property
    def turn_pending(self) -> bool:
        return self._pending_end_turn

    def reset_session(self):
        self.reset_calls += 1

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        async def stub(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            value = self.script.get(name, f"<{name}>")
            if isinstance(value, Exception):
                raise value
            return value

        return stub

    def called(self, name: str) -> list[tuple[str, tuple, dict]]:
        return [c for c in self.calls if c[0] == name]

    def last_args(self, name: str) -> tuple:
        calls = self.called(name)
        assert calls, f"expected {name} to be called"
        return calls[-1][1]


class FakeLogger:
    def __init__(self):
        self.tool_calls = []

    async def log_tool_call(self, tool, params, result, ms):
        self.tool_calls.append((tool, params, result, ms))


def make_ctx(**overrides) -> SimpleNamespace:
    """Build a Context stand-in: request_context.lifespan_context.<service>."""
    app = server.AppContext(game=FakeGameState(), logger=FakeLogger())
    for key, value in overrides.items():
        setattr(app, key, value)
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))


def app_of(ctx) -> SimpleNamespace:
    return ctx.request_context.lifespan_context


def make_overview(turn: int = 12, player_id: int = 0) -> GameOverview:
    return GameOverview(
        turn=turn,
        player_id=player_id,
        civ_name="Rome",
        leader_name="Trajan",
        gold=100.0,
        gold_per_turn=5.0,
        science_yield=10.0,
        culture_yield=8.0,
        faith=3.0,
        current_research="TECH_POTTERY",
        current_civic="CIVIC_CRAFTSMANSHIP",
        num_cities=2,
        num_units=5,
    )


def make_gameover(defeat: bool = True) -> GameOverStatus:
    return GameOverStatus(
        is_game_over=True,
        is_defeat=defeat,
        winner_name="Egypt",
        winner_leader="Cleopatra",
        victory_type="VICTORY_RELIGIOUS",
        player_alive=not defeat,
    )


# ---------------------------------------------------------------------------
# get_units / get_cities / get_spies (query + narrate wiring)
# ---------------------------------------------------------------------------


def test_visible_threat_scan_uses_the_native_unit_visibility_context():
    class VisibilityConn(FakeConn):
        async def execute_read(self, source):
            raise RuntimeError("GameCore has no IsUnitVisible")

        async def execute_write(self, source):
            return _json_frame("THREATS_JSON", [
                ["THREAT", "UNIT_PRIVATEER", 41, 6, 86, 100, 40, 50, 2, 63, "Barbarian", False, 1179654],
            ])

    threats = run(server.GameState(VisibilityConn()).get_threat_scan())
    assert [(t.owner_id, t.unit_type) for t in threats] == [(63, "UNIT_PRIVATEER")]


def test_generated_strategy_readers_return_named_reports():
    class StrategyConn(FakeConn):
        async def execute_read(self, source, timeout=None):
            assert "STRATEGIC_JSON|" in source
            return _json_frame("STRATEGIC_JSON", [
                ["FOG", "Capital", 10, 20, [4, -1, 6, -1, -1, -1]],
                ["UNCLAIMED", "RESOURCE_SILK", 12, 20, "RESOURCECLASS_LUXURY"],
            ]) + ["MAP_SCOPE_OK"]

        async def execute_write(self, source, timeout=None):
            if "MAP_RESOURCE_TYPES|" in source:
                return ["MAP_RESOURCE_TYPES|CIVILIZATION_TEST|1|0|20|2"]
            assert "GetPlayerCommemorateChoices" in source
            return _json_frame("DEDICATION_JSON", [
                ["STATUS", "Golden", 8, 42, 35, 50, 1, "未来时代", 0, 1],
                ["CHOICE", 3, "Monumentality", "Normal", "Golden bonus", "Dark"],
            ])

    ctx = make_ctx(game=server.GameState(StrategyConn()))
    strategic = run(server.get_strategic_map(ctx))
    assert "Capital (10,20): NE:4" in strategic and "SILK+ at (12,20)" in strategic
    dedications = run(server.get_dedications(ctx))
    assert "Golden Age — 未来时代" in dedications and "[3] Monumentality: Golden bonus" in dedications


@pytest.mark.parametrize("damage", ["missing", "truncated", "conflicting", "no_choices"])
def test_incomplete_dedication_state_cannot_report_an_ancient_normal_age_or_no_choice(damage):
    from civ_api import lua as lq
    status = ["STATUS", "Normal", 7, 13, 11, 22, 0, "信息时代", 0, 0]
    rows = {"missing": [], "truncated": [status[:4]], "conflicting": [status, status],
            "no_choices": [["STATUS", "Golden", 8, 39, 57, 68, 1, "未来时代", 0, 0]]}[damage]
    with pytest.raises(ValueError, match="Dedication"):
        lq.parse_dedications_response(_json_frame("DEDICATION_JSON", rows))


class TestGetSpies:
    def test_no_spies_yet(self):
        ctx = make_ctx()
        app_of(ctx).game.script["get_spies"] = []

        async def go():
            return await server.get_spies(ctx)

        assert "No spies" in run(go())


# ---------------------------------------------------------------------------
# propose_trade — item list construction
# ---------------------------------------------------------------------------


class TestProposeTrade:

    @pytest.mark.parametrize("extra", [
        {"mode": "preview"}, {"offer_gold": -1}, {"request_gold_per_turn": -1}, {"offer_favor": -1},
    ])
    def test_invalid_trade_intent_never_dispatches_partial_deal(self, extra):
        ctx = make_ctx()
        result = run(server.propose_trade(ctx, 2, request_gold=10, **extra))
        assert app_of(ctx).game.calls == []
        assert result.outcome["data"]["submitted"] is False

    def test_zero_player_can_be_the_explicit_joint_war_target(self):
        ctx = make_ctx()
        run(server.propose_trade(ctx, 2, joint_war_target=0, joint_war_type=1941490022, mode="test"))
        _, _, request = app_of(ctx).game.last_args("test_trade")
        assert request == [{"type": "WAR_AGREEMENT", "target": 0, "war_type": 1941490022}]

    def test_explicit_native_war_type_is_preserved_with_target(self):
        ctx=make_ctx();gs=app_of(ctx).game
        run(server.propose_trade(ctx,2,joint_war_target=5,joint_war_type=1941490022,mode="test"))
        _pid,offer,request=gs.last_args("test_trade")
        assert offer==[]
        assert request==[{"type":"WAR_AGREEMENT","target":5,"war_type":1941490022}]


# ---------------------------------------------------------------------------
# set_policies — string parsing
# ---------------------------------------------------------------------------


class TestSetPolicies:

    @pytest.mark.parametrize("assignments", [
        "0=POLICY_DISCIPLINE,bad", "0=POLICY_DISCIPLINE,00=POLICY_AGOGE",
    ])
    def test_partial_or_conflicting_assignments_do_not_dispatch(self, assignments):
        ctx = make_ctx()
        result = run(server.set_policies(ctx, assignments))
        assert app_of(ctx).game.calls == []
        assert result.outcome["data"]["submitted"] is False

    def test_no_valid_assignments_is_an_error(self):
        ctx = make_ctx()
        gs = app_of(ctx).game

        async def go():
            return await server.set_policies(ctx, "no equals signs here")

        text = run(go())
        assert text.startswith("Error: no valid assignments")
        assert gs.calls == []

    def test_a_non_numeric_slot_is_mapped_to_an_error_string(self, tmp_path):
        from civ_api import RuntimeJournal

        journal = RuntimeJournal(tmp_path)
        ctx = make_ctx(journal=journal)

        async def go():
            return await server.set_policies(ctx, "abc=POLICY_AGOGE")

        text = run(go())
        assert text.startswith("Error:") and text.outcome["data"]["submitted"] is False
        assert not journal.path.exists()


# ---------------------------------------------------------------------------
# get_map_area / get_settle_advisor / get_pathing_estimate
# ---------------------------------------------------------------------------


class TestGetMapArea:

    def test_tiles_are_narrated(self):
        ctx = make_ctx()
        gs = app_of(ctx).game
        gs.script["get_map_area"] = [
            TileInfo(
                x=10,
                y=11,
                terrain="TERRAIN_GRASS",
                feature=None,
                resource=None,
                is_hills=True,
                is_river=False,
                is_coastal=False,
                improvement=None,
                owner_id=0,
            )
        ]

        async def go():
            return await server.get_map_area(ctx, 10, 11, radius=1)

        text = run(go())
        assert "GRASS" in text


class TestGetWonderAdvisor:
    def test_a_string_result_becomes_an_error(self):
        ctx = make_ctx()
        app_of(ctx).game.script["get_wonder_advisor"] = "wonder already built"

        async def go():
            return await server.get_wonder_advisor(ctx, 1, "BUILDING_PYRAMIDS")

        assert run(go()) == "Error: wonder already built"


class TestGetGpAdvisor:
    def test_none_result_produces_a_guidance_message(self):
        ctx = make_ctx()
        app_of(ctx).game.script["get_gp_advisor"] = None

        async def go():
            return await server.get_gp_advisor(ctx, 7)

        assert run(go()) == "Could not get GP advisor info. Is this a Great Person unit?"


@pytest.fixture(autouse=True)
def isolated_server(monkeypatch, tmp_path):
    """Tools must not reach real process controls, sockets or save paths."""
    import socket
    import subprocess

    def external_call(*args, **kwargs):
        raise AssertionError("Test attempted an external process or socket call")

    async def external_process():
        raise AssertionError("Test attempted a real game lifecycle action")

    # 只拦截游戏通信与启动器，保留 Windows 事件循环的内部套接字类型。
    monkeypatch.setattr(game_launcher, "socket", SimpleNamespace(
        socket=external_call, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM,
    ))
    async def external_connection(*args, **kwargs):
        return external_call(*args, **kwargs)
    monkeypatch.setattr(server.GameConnection, "connect", external_connection)
    monkeypatch.setattr(subprocess, "run", external_call)
    monkeypatch.setattr(subprocess, "Popen", external_call)
    monkeypatch.setattr(game_launcher, "kill_game", external_process)
    monkeypatch.setattr(game_launcher, "launch_game", external_process)
    monkeypatch.setattr(game_launcher, "stop_game", external_process)
    monkeypatch.setattr(game_launcher, "start_game", external_process)
    monkeypatch.setattr(game_launcher, "get_latest_autosave", lambda: None)
    monkeypatch.setattr(game_launcher, "SAVE_DIR", str(tmp_path / "auto"))
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))

    from civ_api import checkpoints
    from pathlib import Path
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setitem(checkpoints._BASELINES, "test_origin", ("0" * 64, ("rome", 4242, 1)))
    assert checkpoints.begin_baseline_run("test_origin") is None
    class SaveBoundary:
        async def execute_write(self, code, timeout=None):
            if "Network.SaveGame" in code:
                (tmp_path / "MySave.Civ6Save").write_bytes(b"known completed checkpoint")
                return ["MCP_SAVE|true"]
            return ["MCP_SAVE_COMPLETE|true"]
    assert run(game_lifecycle.save_game(SaveBoundary(), "MySave")).startswith("Saved:")
    assert checkpoints.record_checkpoint("MySave", ("rome", 4242), 12) is None


class TestLogged:

    def test_local_log_failure_does_not_replay_action(self):
        ctx = make_ctx()
        calls = []

        async def action():
            calls.append(1)
            return "confirmed"

        async def full_disk(*args):
            raise OSError("disk full")

        app_of(ctx).logger.log_tool_call = full_disk
        assert run(server._logged(ctx, "action", {}, action)) == "confirmed"
        assert calls == [1]


class TestGetGameOverview:

    @pytest.mark.parametrize("defeat, label", [(True, "DEFEAT"), (False, "VICTORY")])
    def test_game_outcome_is_visible(self, defeat, label):
        ctx = make_ctx()
        gs = app_of(ctx).game
        gs.script["get_game_overview"] = make_overview()
        gs.script["check_game_over"] = make_gameover(defeat)
        assert f"GAME OVER: {label}" in run(server.get_game_overview(ctx))


class TestSaveTools:

    def test_load_reports_native_aggregate_refresh_with_unchanged_categories(self):
        from civ_api import checkpoints
        ctx, gs = self.prepare_real_menu_load()
        saved_score = {"official": 72, "categories": {
            "CATEGORY_CIVICS": 21, "CATEGORY_EMPIRE": 18,
            "CATEGORY_TECH": 16, "CATEGORY_ERA_SCORE": 21,
        }}
        checkpoints.mark_complete("MySave")
        assert checkpoints.record_checkpoint("MySave", ("rome", 4242), 12, saved_score) is None
        write = gs.conn.execute_write

        async def native_score(query, timeout=None):
            if "local tr = p:GetTreasury()" in query:
                return _load_overview(12, 76, [
                    ["SCORECATEGORY", "CATEGORY_CIVICS", "Civics", 1, 21],
                    ["SCORECATEGORY", "CATEGORY_EMPIRE", "Empire", 1, 18],
                    ["SCORECATEGORY", "CATEGORY_TECH", "Technology", 1, 16],
                    ["SCORECATEGORY", "CATEGORY_ERA_SCORE", "Era Score", 1, 21],
                ])
            return await write(query, timeout)

        gs.conn.execute_write = native_score
        result = run(server.load_game_save(ctx, "MySave"))
        assert result.startswith("Loaded MySave:")
        assert "official GetScore: 72 -> 76" in result
        assert "positive-weight categories unchanged" in result
        assert "full world-state equality" in result
        assert gs.replacement_pending is False
        assert len(gs.conn.load_calls) == 1

    def prepare_real_menu_load(self, failed_query=None):
        """Run real GameState over the existing isolated transport seam."""
        from civ_api import GameState

        ctx = make_ctx()
        conn = FakeConn(gamecore_index=None)
        conn.reconnect_states = [None, 0]
        conn.state_queries = []
        conn.identity = ("rome", 4242)
        conn.overview_turn = 12

        async def write(query, timeout=None):
            conn.state_queries.append(query)
            if "TURN_UI_READY|" in query:
                return ["TURN_UI_READY|12|1|0|1|0|1"] + conn.world_rows()
            if "GAMESEED|" in query:
                return [f"GAMESEED|CIVILIZATION_{conn.identity[0].upper()}|{conn.identity[1]}"]
            if "local tr = p:GetTreasury()" in query:
                return _load_overview(conn.overview_turn)
            if "local nm = Locale.Lookup(u:GetName())" in query:
                if failed_query == "units":
                    raise LuaError("unit facts unavailable")
                return _load_units()
            if 'emit("CITYFACTS"' in query:
                if failed_query == "cities":
                    raise ConnectionRefusedError("city facts unavailable")
                return _load_cities()
            if "STOCKPILE_JSON|" in query:
                return _json_frame("STOCKPILE_JSON", [])
            return []

        conn.execute_write = write
        gs = GameState(conn)
        app_of(ctx).game = gs
        return ctx, gs

    @pytest.mark.parametrize("changed_fact", ["identity", "turn", "readiness"])
    def test_load_does_not_release_barrier_if_state_changes_during_snapshot(self, monkeypatch, changed_fact):
        ctx, gs = self.prepare_real_menu_load()
        write, read = gs.conn.execute_write, gs.conn.execute_read
        identities, turns = [], []

        async def change_identity(query, timeout=None):
            if "GAMESEED|" in query:
                identities.append(1)
                if len(identities) > 1 and changed_fact == "identity":
                    return ["GAMESEED|CIVILIZATION_EGYPT|4242"]
            return await write(query, timeout)

        async def change_turn(query, timeout=None):
            if "TURN_STATE|" in query:
                turns.append(1)
                if len(turns) > 1:
                    if changed_fact == "turn":
                        return ["TURN_STATE|13|1|1"] + gs.conn.world_rows(13)
                    if changed_fact == "readiness":
                        return ["TURN_STATE|12|0|0"] + gs.conn.world_rows()
            return await read(query, timeout)

        gs.conn.execute_write, gs.conn.execute_read = change_identity, change_turn
        patch_runtime(monkeypatch, "game_state.LOAD_TIMEOUT", 0.01)
        result = run(server.load_game_save(ctx, "MySave"))
        assert result.startswith("ERR:OUTCOME_UNKNOWN")
        assert gs.replacement_pending is True
        assert len(gs.conn.load_calls) == 1

    def test_index_load_uses_the_same_confirmed_checkpoint_loader(self):
        ctx, gs = self.prepare_menu_load()
        game_lifecycle._filesystem_save_names[:] = ["MySave"]
        result = run(server.load_save(ctx, 1))
        assert result.startswith("Loaded MySave:")
        assert len(gs.conn.load_calls) == 1

    def test_invalid_native_listing_clears_previous_displayed_indices(self, monkeypatch, tmp_path):
        ctx, gs = self.prepare_menu_load()
        async def list_real():
            return await game_lifecycle.list_saves(gs.conn)
        gs.list_saves = list_real
        assert "1. MySave" in run(server.list_saves(ctx))
        monkeypatch.setattr(game_launcher, "SAVE_DIR", str(tmp_path / "empty" / "auto"))
        async def invalid_native(code, timeout=None):
            if "MCPSaveQueryDone then" in code:
                return ["COUNT|1", "SAVE|3|MySave"]
            return ["QUERY_SENT"]
        gs.conn.execute_write = invalid_native
        assert "No saves found" in run(server.list_saves(ctx))
        assert "No matching cached save index" in run(server.load_save(ctx, 1))
        assert gs.conn.load_calls == []

    def prepare_menu_load(self):
        return self.prepare_real_menu_load()

    def test_loading_while_in_game_is_refused(self):
        ctx, gs = TestSaveTools().prepare_real_menu_load()
        gs.conn.frontend = False
        result = run(server.load_game_save(ctx, "MySave"))
        assert result.startswith("Error: A game is loaded")
        assert app_of(ctx).game.conn.load_calls == []


class TestLifecycleTools:
    def test_kill_disconnects_and_resets_session(self, monkeypatch):
        ctx, gs = TestSaveTools().prepare_real_menu_load()

        gs._last_snapshot = object()
        game_lifecycle._filesystem_save_names[:] = ["MySave"]

        async def kill():
            assert gs.conn.disconnect_calls == 1
            return game_launcher.ProcessResult(True, "killed")

        monkeypatch.setattr(game_launcher, "stop_game", kill)
        assert run(server.kill_game(ctx)) == "killed"
        assert gs.replacement_pending is False
        assert gs._last_snapshot is None
        assert "No matching cached save index" in run(gs.load_save(1))

    @pytest.mark.parametrize(("when", "loads"), [("startup", 0), ("metadata", 0), ("after_load", 1)])
    def test_cold_restart_binds_original_file_even_if_replacement_has_same_world(
            self, tmp_path, monkeypatch, when, loads):
        from civ_api import checkpoints

        ctx, gs = TestSaveTools().prepare_real_menu_load()
        def replace_file_and_record():
            (tmp_path / "MySave.Civ6Save").write_bytes(b"other checkpoint with the same identity and turn")
            checkpoints.mark_complete("MySave")
            assert checkpoints.record_checkpoint("MySave", ("rome", 4242), 12) is None

        async def stop():
            return game_launcher.ProcessResult(True, "stopped")

        async def launch():
            if when == "startup":
                replace_file_and_record()
            return game_launcher.ProcessResult(True, "launched")

        execute = gs.conn.execute_in_state
        async def native(index, code, timeout=5.0):
            result = await execute(index, code, timeout)
            if ((when == "metadata" and "MCP_SAVE_QUERY_STATUS" in code)
                    or (when == "after_load" and "Network.LoadGame" in code)):
                replace_file_and_record()
            return result

        monkeypatch.setattr(game_launcher, "stop_game", stop)
        monkeypatch.setattr(game_launcher, "start_game", launch)
        gs.conn.execute_in_state = native
        result = run(server.restart_and_load(ctx, "MySave"))
        assert "OUTCOME_UNKNOWN" in result and "changed" in result
        assert gs.replacement_pending and len(gs.conn.load_calls) == loads

    def test_failed_launch_does_not_load(self, monkeypatch):
        ctx, gs = TestSaveTools().prepare_real_menu_load()

        async def kill():
            return game_launcher.ProcessResult(True, "killed")

        async def launch():
            return game_launcher.ProcessResult(False, "FAILED: process not detected")

        monkeypatch.setattr(game_launcher, "stop_game", kill)
        monkeypatch.setattr(game_launcher, "start_game", launch)
        assert run(server.restart_and_load(ctx, "MySave")).startswith("Error:")
        assert app_of(ctx).game.conn.state_calls == []

    def test_failed_shutdown_does_not_launch_or_load(self, monkeypatch):
        ctx, gs = TestSaveTools().prepare_real_menu_load()

        async def kill():
            return game_launcher.ProcessResult(False, "WARNING: Game process is still running.")

        async def launch():
            raise AssertionError("Shutdown failure must not launch another process")

        monkeypatch.setattr(game_launcher, "stop_game", kill)
        monkeypatch.setattr(game_launcher, "start_game", launch)
        assert run(server.restart_and_load(ctx, "MySave")).startswith("Error:")
        assert app_of(ctx).game.conn.state_calls == []
        assert gs.replacement_pending is True
        assert run(server.set_research(ctx, "TECH_MINING")).startswith("ERR:OUTCOME_UNKNOWN")


class TestMcpProtocol:
    def test_session_initializes_calls_game_tools_and_closes_lifespan(self, monkeypatch, tmp_path):
        """Use real MCP client/server messages over memory streams, with fake FireTuner.

        This exercises initialization, schemas, tool dispatch, GameState, action
        logging and lifespan cleanup without opening a game or HTTP listener.
        """
        import anyio
        from mcp import ClientSession
        from civ_api import GameLogger

        conn = FakeConn()
        conn.is_connected = True

        async def read(query, timeout=None):
            conn.read_queries.append(query)
            return ["42"]

        conn.execute_read = read
        log_path = tmp_path / "actions.jsonl"
        monkeypatch.setattr(server, "GameConnection", lambda: conn)
        monkeypatch.setattr(server, "GameLogger", lambda: GameLogger(log_path))

        async def go():
            client_write, server_read = anyio.create_memory_object_stream(10)
            server_write, client_read = anyio.create_memory_object_stream(10)
            lowlevel = server.mcp._mcp_server
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(
                    lowlevel.run, server_read, server_write,
                    lowlevel.create_initialization_options(),
                )
                async with ClientSession(client_read, client_write) as session:
                    initialization = await session.initialize()
                    assert initialization.serverInfo.name == "Civilization VI"
                    tools = (await session.list_tools()).tools
                    names = {tool.name for tool in tools}
                    from civ_api import OPERATIONS
                    hotseat = {"begin_hotseat_turn", "end_hotseat_turn", "hotseat_actions"}
                    assert names == set(OPERATIONS) - hotseat and len(names) == len(tools)
                    assert {"restart_run", "send_envoy", "keep_envoys"} <= names
                    keep = next(tool for tool in tools if tool.name == "keep_envoys")
                    assert not keep.annotations.readOnlyHint
                    assert keep.inputSchema["required"] == ["expected_tokens"]
                    ack_schema = next(tool.inputSchema for tool in tools if tool.name == "ack_runtime_result")
                    assert ack_schema["required"] == ["receipt_id"]
                    assert {"search_research", "get_public_report", "get_unit_formations", "set_unit_formation", "get_combat_preview"} <= names
                    assert {"get_artifact_choices", "choose_artifact"} <= names
                    artifact_choices = next(tool for tool in tools if tool.name == "get_artifact_choices")
                    assert artifact_choices.annotations.readOnlyHint is True
                    artifact_choice = next(tool for tool in tools if tool.name == "choose_artifact")
                    assert not artifact_choice.annotations.readOnlyHint
                    assert artifact_choice.inputSchema["required"] == ["unit_id", "artifact_index", "player_id"]
                    preview = next(tool for tool in tools if tool.name == "get_combat_preview")
                    assert preview.annotations.readOnlyHint is True
                    assert preview.inputSchema["required"] == ["unit_id", "target_x", "target_y"]
                    formations = next(tool for tool in tools if tool.name == "get_unit_formations")
                    assert formations.annotations.readOnlyHint is True
                    formation_schema = next(tool.inputSchema for tool in tools if tool.name == "set_unit_formation")
                    assert formation_schema["required"] == ["unit_id", "action"]
                    runtime_tool = next(tool for tool in tools if tool.name == "get_runtime_status")
                    assert runtime_tool.annotations.readOnlyHint is True
                    assert runtime_tool.annotations.idempotentHint is True
                    close_schema = next(tool.inputSchema for tool in tools if tool.name == "close_diplomacy_session")
                    assert close_schema["required"] == ["other_player_id"]
                    defense = next(tool for tool in tools if tool.name == "get_religion_defense")
                    assert defense.annotations.readOnlyHint is True
                    assert "negotiate_incoming_trade" in names
                    negotiation = next(tool.inputSchema for tool in tools if tool.name == "negotiate_incoming_trade")
                    assert negotiation["required"] == ["other_player_id", "expected_fingerprint"]
                    assert negotiation["properties"]["mode"]["default"] == "inspect"
                    unavailable = await session.call_tool("negotiate_incoming_trade", {"other_player_id": 1, "expected_fingerprint": "unverified"})
                    assert not unavailable.isError and "unknown" in unavailable.content[0].text.lower()
                    assert unavailable.content[0].text.startswith("ERR:NOT_SUBMITTED")
                    await session.call_tool("ack_runtime_result", {"receipt_id": unavailable.structuredContent["runtime_receipt"]})
                    assert "get_turn_status" in names
                    status_tool = next(tool for tool in tools if tool.name == "get_turn_status")
                    assert status_tool.annotations.readOnlyHint is True
                    status = await session.call_tool("get_turn_status", {})
                    assert not status.isError and "UNKNOWN" in status.content[0].text
                    assert "get_diary" not in names
                    save_schema = next(tool.inputSchema for tool in tools if tool.name == "save_game")
                    assert save_schema["required"] == ["save_name"]
                    rejected = await session.call_tool("save_game", {"save_name": "a/b"})
                    assert rejected.content[0].text.startswith("Error:")
                    if "runtime_receipt" in (rejected.structuredContent or {}):
                        await session.call_tool("ack_runtime_result", {"receipt_id": rejected.structuredContent["runtime_receipt"]})
                    schema = next(tool.inputSchema for tool in tools if tool.name == "end_turn")
                    assert schema.get("properties", {}) == {}
                    result = await session.call_tool("run_lua", {"code": "print(42)"})
                    assert not result.isError
                    assert result.content[0].text == "42"
                    receipt_id = result.structuredContent["runtime_receipt"]
                    delivery = json.loads((await session.call_tool("get_runtime_status", {})).content[0].text)
                    assert delivery["crash_recovery"]["receipt"]["journal_id"] == receipt_id
                    ack = await session.call_tool("ack_runtime_result", {"receipt_id": receipt_id})
                    assert ack.structuredContent["outcome"]["data"]["acknowledged"] == receipt_id
                    invalid = await session.call_tool("unit_action", {"unit_id": 7, "action": "dance"})
                    assert "Error: Unknown action" in invalid.content[0].text
                tasks.cancel_scope.cancel()

        anyio.run(go)
        assert conn.disconnect_calls == 1
        assert len(conn.read_queries) == 2
        assert 'TURN_STATE|' in conn.read_queries[0]
        assert conn.read_queries[1] == 'print(42)'
        entries = [json.loads(line) for line in log_path.read_text().splitlines()]
        assert [entry["tool"] for entry in entries] == ["negotiate_incoming_trade", "get_turn_status", "save_game", "run_lua", "unit_action"]
        assert all("success" not in entry for entry in entries)


class TestMenuReload:

    def test_no_exit_capability_keeps_old_world_and_releases_replacement_barrier(self):
        ctx, gs = TestSaveTools().prepare_real_menu_load()
        gs.conn.frontend = False
        gs.conn.lua_states = {24: "MainMenu"}  # no current InGame capability
        sentinel_snapshot = object()
        gs._last_snapshot = sentinel_snapshot
        result = run(server.reload_game_save(ctx, "MySave"))
        assert "no exit sent" in result
        assert gs.replacement_pending is False
        assert gs._last_snapshot is sentinel_snapshot
        assert gs.conn.load_calls == []

    @pytest.mark.parametrize("pending", ["action", "save", "load", "end_turn"])
    def test_unresolved_operation_prevents_exit_or_load(self, pending, fast_action_confirmation):
        from civ_api import _PendingAction
        ctx, gs = TestSaveTools().prepare_real_menu_load()
        gs.conn.frontend = False
        if pending == "action":
            gs._pending_action = _PendingAction("move", ("unit", 7), "probe")
        else:
            setattr(gs, "_pending_" + pending, True)
        result = run(server.reload_game_save(ctx, "MySave"))
        assert result.startswith("ERR:OUTCOME_UNKNOWN")
        assert gs.conn.state_calls == []
        assert gs.conn.reconnect_calls == 0

    @pytest.mark.parametrize("name", ["a/b", "missing", "MySave"])
    def test_invalid_or_changed_checkpoint_is_rejected_before_exit(self, name, tmp_path):
        ctx, gs = TestSaveTools().prepare_real_menu_load()
        gs.conn.frontend = False
        sentinel_snapshot = object()
        gs._last_snapshot = sentinel_snapshot
        if name == "MySave":
            (tmp_path / "MySave.Civ6Save").write_bytes(b"changed file")
        result = run(server.reload_game_save(ctx, name))
        assert result.startswith("Error:")
        assert gs.conn.state_calls == []
        assert gs._last_snapshot is sentinel_snapshot
        assert gs.replacement_pending is False

    @pytest.mark.parametrize("tool", ["reload_game_save", "load_game_save", "load_save_from_menu"])
    def test_native_frontend_allows_load_even_when_old_gamecore_index_remains(self, tool):
        ctx, gs = TestSaveTools().prepare_real_menu_load()
        gs.conn.gamecore_index = 0
        gs.conn.reconnect_states = [0]
        result = run(getattr(server, tool)(ctx, "MySave"))
        assert result.startswith("Loaded MySave:")
        assert not any("MCP_MENU_EXIT:" in code for _, code in gs.conn.state_calls)
        assert len(gs.conn.load_calls) == 1

    def test_exit_response_loss_is_confirmed_without_replay(self):
        ctx, gs = TestSaveTools().prepare_real_menu_load()
        gs.conn.frontend = False
        gs.conn.exit_response = ConnectionResetError("exit accepted, reply lost")
        result = run(server.reload_game_save(ctx, "MySave"))
        assert result.startswith("Loaded MySave:")
        assert len(gs.conn.load_calls) == 1
        assert sum("MCP_MENU_EXIT:" in code for _, code in gs.conn.state_calls) == 1

    @pytest.mark.parametrize("stage", ["exit", "load", "snapshot"])
    def test_cancel_during_replacement_preserves_gate(self, stage):
        ctx, gs = TestSaveTools().prepare_real_menu_load()
        gs.conn.frontend = False
        execute = gs.conn.execute_in_state
        async def go():
            submitted = asyncio.Event()
            async def pause_after_exit(index, code, timeout=None):
                result = await execute(index, code, timeout)
                if ((stage == "exit" and "MCP_MENU_EXIT:" in code)
                    or (stage == "load" and "Network.LoadGame" in code)):
                    submitted.set()
                    await asyncio.Event().wait()
                return result
            write = gs.conn.execute_write
            async def pause_snapshot(query, timeout=None):
                result = await write(query, timeout)
                if stage == "snapshot" and "local nm = Locale.Lookup(u:GetName())" in query:
                    submitted.set()
                    await asyncio.Event().wait()
                return result
            gs.conn.execute_in_state = pause_after_exit
            gs.conn.execute_write = pause_snapshot
            task = asyncio.create_task(server.reload_game_save(ctx, "MySave"))
            await submitted.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert gs.replacement_pending is True
            assert (await server.reload_game_save(ctx, "MySave")).startswith("ERR:OUTCOME_UNKNOWN")
        run(go())
        assert len(gs.conn.load_calls) == (0 if stage == "exit" else 1)
        assert sum("MCP_MENU_EXIT:" in code for _, code in gs.conn.state_calls) == 1


@pytest.mark.parametrize("tool,method", [
    ("get_spies", "get_spies"), ("get_diplomacy", "get_diplomacy"),
    ("get_city_production", "list_city_production"),
])
def test_unsettled_turn_reads_are_diagnostic_and_do_not_finish_turn(tool, method):
    ctx = make_ctx()
    game = app_of(ctx).game
    game._pending_end_turn = True
    game.script[method] = []
    args = (65536,) if tool == "get_city_production" else ()
    response = run(getattr(server, tool)(ctx, *args))
    assert "Provisional" in response and "turn status" in response
    assert response.outcome["status"] == "unknown"
    assert response.outcome["data"]["submitted"] is False
    assert game.turn_pending and not game.called("end_turn")
    game._pending_end_turn = False
    settled = run(getattr(server, tool)(ctx, *args))
    assert "Provisional" not in settled and str(settled) in str(response)


def test_provisional_city_options_stay_machine_readable():
    import json
    ctx = make_ctx()
    game = app_of(ctx).game
    game._pending_end_turn = True
    game.script["list_city_production"] = []
    response = run(server.get_city_production(ctx, 65536, view="structured"))
    assert json.loads(response)["options"] == []
    assert json.loads(response)["provisional"] and response.outcome["data"]["next_command"] == "turn status"


@pytest.mark.parametrize("stage,local,provisional", [
    ("STAGE1", "NONE", False), ("STAGE2", "NONE", False),
    ("NONE", "CONTINUE_REQUESTED", False), ("NONE", "FINISHED", False),
    ("NONE", "NONE", True),
])
def test_turn_wait_does_not_hide_congress_vote_or_review(stage, local, provisional):
    from civ_api import lua as lq
    ctx = make_ctx()
    game = app_of(ctx).game
    game._pending_end_turn = True
    game.script["get_world_congress"] = lq.WorldCongressStatus(
        stage != "NONE", 0, 10, 2, [0, 4], [], [], native_stage=stage, local_request=local,
    )
    report = run(server.get_world_congress(ctx))
    assert ("Provisional" in report) is provisional
    assert game.turn_pending and not game.called("end_turn")


def test_governor_arrival_waits_for_turn_confirmation():
    from civ_api import lua as lq
    ctx = make_ctx()
    game = app_of(ctx).game
    game._pending_end_turn = True
    amani = lq.AppointedGovernor("GOVERNOR_THE_AMBASSADOR", "Amani", 65536, "Geneva", False, 1, assigned_city_owner=9)
    game.script["get_governors"] = lq.GovernorStatus(0, 10, False, [amani])
    report = run(server.get_governors(ctx))
    assert "1 turn to establish" in report and "Provisional" in report
    assert report.outcome["status"] == "unknown" and game.turn_pending
    game._pending_end_turn = False
    amani.is_established = True
    settled = run(server.get_governors(ctx))
    assert "established" in settled and "Provisional" not in settled


def test_unconfirmed_turn_cannot_publish_final_great_person_prices_or_city_yields():
    from civ_api import lua as lq
    ctx = make_ctx()
    game = app_of(ctx).game
    game._pending_end_turn = True
    game.script["get_great_people_report"] = lq.GreatPeopleReport([])
    game.script["get_gp_advisor"] = lq.GPAdvisorResult(
        "Bentz", "GREAT_PERSON_CLASS_MERCHANT", "DISTRICT_COMMERCIAL_HUB", 19, 28, 1,
        [lq.GPAdvisorCity("Niani", 65536, 21, 28, False, 2, 27.2890625)],
    )
    advisor = run(server.get_gp_advisor(ctx, 4))
    timeline = run(server.get_great_people(ctx))
    assert "27.2890625" in advisor
    for report in (advisor, timeline):
        assert "Provisional" in report and report.outcome["status"] == "unknown"
        assert report.outcome["data"]["next_command"] == "turn status"
    assert game.turn_pending and not game.called("end_turn")


def test_turn_pending_trade_options_cannot_mix_an_old_balance_with_new_favor():
    from civ_api import lua as lq
    ctx = make_ctx()
    game = app_of(ctx).game
    game._pending_end_turn = True
    game.script["get_deal_options"] = lq.DealOptions(3, "Spain", 1026.2109375, 42.42578125, 5)
    report = run(server.get_trade_options(ctx, 3))
    assert "1026.2109375" in report and "Provisional" in report
    assert report.outcome["status"] == "unknown" and game.turn_pending
    assert not game.called("end_turn")


@pytest.mark.parametrize("missing", ["CIVILIZATION_ROME", "LEADER_TRAJAN"])
def test_report_missing_cached_rule_names_only_its_source(monkeypatch, missing):
    from civ_api import knowledge

    async def report(**_):
        return {"status": "ready", "data": {"civilizations": [
            {"civilization": "CIVILIZATION_ROME", "leader": "LEADER_TRAJAN"}]}}

    async def lookup(key, level):
        return json.dumps({"status": "error" if key == missing else "ready"})

    ctx = make_ctx()
    app_of(ctx).game.get_public_report = report
    monkeypatch.setattr(knowledge, "get", lookup)
    result = json.loads(run(server.get_public_report(ctx, "encountered", include_rules=True)))
    assert result["status"] == "partial"
    assert result["unknown_fields"] == ["cached_rules." + missing]
