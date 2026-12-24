"""Unit tests for `civ_mcp.game_lifecycle` and the process-lifecycle
orchestrators it delegates to in `civ_mcp.game_launcher`.

The connection is a `FakeConn` that records every Lua chunk and replays
scripted response lines, so the tests can assert on the generated Lua itself
(save names, indexes, popup names) without a live game. Process and
filesystem seams (`game_launcher` module attributes, `asyncio.sleep`) are
monkeypatched — no game is launched and no real save directory is touched.

"""

from __future__ import annotations
from civ_api import patch_runtime

import asyncio
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from civ_api import checkpoints
from civ_api import game_launcher
from civ_api import game_lifecycle as gl

run = asyncio.run


@pytest.fixture(autouse=True)
def isolated_lifecycle(monkeypatch, tmp_path):
    """Prevent process/transport access and keep every scan in a temp tree."""
    def external_call(*args, **kwargs):
        raise AssertionError("Test attempted an external process or socket call")

    monkeypatch.setattr(subprocess, "run", external_call)
    monkeypatch.setattr(subprocess, "Popen", external_call)
    # 隔离被测模块，不替换 Windows 事件循环依赖的全局 socket 类型。
    monkeypatch.setattr(game_launcher, "socket", SimpleNamespace(
        socket=external_call, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM,
    ))
    auto = tmp_path / "Single" / "auto"
    auto.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(game_launcher, "SAVE_DIR", str(auto))
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(auto.parent))
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    assert checkpoints.begin_baseline_run() is None
    no_crash_dialogs(monkeypatch)


# ---------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------


async def _no_sleep(_seconds):
    return None


class FakeConn:
    """Stands in for GameConnection.

    `on_write(lua) -> list[str]` and `on_state(idx, lua) -> list[str]` are
    handlers that script the game's answers; raising from them simulates a
    dead socket / Lua error. Every chunk is recorded for assertion.
    """

    def __init__(
        self,
        *,
        gamecore_index=0,
        ingame_index=1,
        lua_states=None,
        on_write=None,
        on_state=None,
        on_read=None,
    ):
        self.gamecore_index = gamecore_index
        self.ingame_index = ingame_index
        self.lua_states = dict(lua_states or {})
        self.on_write = on_write
        self.on_state = on_state
        self.on_read = on_read
        self.native_completion = True
        self.writes: list[str] = []
        self.state_calls: list[tuple[int, str]] = []
        self.reads: list[str] = []
        self.discoveries = 0
        self.discovered_states = None

    @property
    def load_calls(self):
        return [(idx, code) for idx, code in self.state_calls if "Network.LoadGame" in code]

    async def rediscover_states(self, timeout=5.0):
        self.discoveries += 1
        if self.discovered_states is not None:
            self.lua_states = self.discovered_states

    async def ensure_connected(self):
        """No-op — the fake is always 'connected'; tests set indexes directly."""

    async def execute_write(self, lua, timeout=5.0):
        self.writes.append(lua)
        if "MCP_SAVE_COMPLETION_CLEANUP" in lua:
            return []
        if "MCP_SAVE_COMPLETION_STATUS" in lua:
            done = self.native_completion() if callable(self.native_completion) else self.native_completion
            return ["MCP_SAVE_COMPLETE|" + str(done).lower()]
        if self.on_write is None:
            return []
        return self.on_write(lua)

    async def execute_in_named_state(self, name, lua, timeout=5.0):
        from civ_api import LuaStateUnavailable
        raise LuaStateUnavailable("native context not present in this fixture")

    async def execute_in_state(self, state_index, lua, timeout=5.0):
        self.state_calls.append((state_index, lua))
        if "MCP_SAVE_QUERY_START" in lua:
            return ["MCP_SAVE_QUERY_STARTED"]
        if "MCP_SAVE_QUERY_STATUS" in lua:
            return ["MCP_SAVE_QUERY|" + getattr(self, "query_status", "READY")]
        if self.on_state is None:
            return []
        return self.on_state(state_index, lua)

    async def execute_read(self, lua, timeout=5.0):
        self.reads.append(lua)
        if self.on_read is None:
            return []
        return self.on_read(lua)


def dismiss_router(*, phase1=(), precheck=(), phase3=()):
    """Route overlay and complete information visibility responses."""

    def on_write(lua):
        if "INFORMATION_POPUPS" in lua:
            return list(precheck) + ["INFORMATION_POPUPS|DONE"]
        return list(phase1)

    return on_write


def no_crash_dialogs(monkeypatch):
    async def fake():
        return []

    monkeypatch.setattr(game_launcher, "dismiss_crash_dialogs", fake)


# ---------------------------------------------------------------------------
# save_game
# ---------------------------------------------------------------------------


class TestSaveGame:
    @pytest.fixture(autouse=True)
    def fast_confirmation(self, monkeypatch):
        monkeypatch.setattr(gl, "SAVE_CONFIRM_TIMEOUT", 0.1 if sys.platform == "win32" else 0.03)
        monkeypatch.setattr(gl, "SAVE_POLL_INTERVAL", 0.001)

    @pytest.mark.parametrize("relation", ["case", "hardlink"])
    @pytest.mark.parametrize("outcome", ["unknown", "refused", "confirmed"])
    def test_overwrite_disarms_all_legacy_spellings_before_save(self, relation, outcome):
        from civ_api import GameState
        directory = Path(game_launcher.SINGLE_SAVE_DIR)
        original = directory / "Round21.Civ6Save"
        original.write_bytes(b"old checkpoint")
        alias = directory / ("round21.Civ6Save" if relation == "case" else "Alternate.Civ6Save")
        if relation == "case" and not alias.exists():
            pytest.skip("case-sensitive save directory")
        if relation == "hardlink":
            alias.hardlink_to(original)
        assert original.samefile(alias)
        other = directory / "Independent.Civ6Save"
        other.write_bytes(original.read_bytes())
        identity = ("sumeria", 719665280)
        for path in (alias, original, other):
            checkpoints.mark_complete(path.stem)
            assert checkpoints.record_checkpoint(path.stem, identity, 21) is None
        def native(code):
            assert checkpoints.expected_checkpoint(original.stem) is None
            assert checkpoints.expected_checkpoint(alias.stem) is None
            assert checkpoints.expected_checkpoint(other.stem) == (*identity, 21)
            if outcome == "refused":
                return ["MCP_SAVE_TERMINAL"]
            if outcome == "confirmed":
                alias.write_bytes(b"new checkpoint")
            return ["MCP_SAVE|true"]
        conn = FakeConn(on_write=native)
        result = run(gl.save_game_result(conn, alias.stem))
        assert sum("Network.SaveGame" in code for code in conn.writes) == 1
        if outcome == "refused":
            assert result.status == "not_submitted"
            assert checkpoints.expected_checkpoint(alias.stem) == (*identity, 21)
            assert checkpoints.expected_checkpoint(original.stem) == (*identity, 21)
        else:
            assert result.status == outcome
            if outcome == "confirmed":
                assert checkpoints.record_checkpoint(alias.stem, identity, 22) is None
                assert checkpoints.expected_checkpoint(alias.stem) == (*identity, 22)
            # FakeConn has no disconnect method. An unsafe recovery cannot pass unnoticed.
            recovery = run(GameState(conn).restart_and_load(original.stem))
            assert recovery.outcome["status"] == "not_submitted"
            assert original.stem not in checkpoints.registered_names()

    @pytest.mark.parametrize("link", ["symlink", "hardlink"])
    @pytest.mark.parametrize("destination", ["original", "outside"])
    def test_save_cannot_follow_an_alias_to_a_protected_target(self, link, destination, tmp_path):
        directory = Path(game_launcher.SINGLE_SAVE_DIR)
        target = directory / "benchmark_turn_1.Civ6Save" if destination == "original" else tmp_path / "outside.Civ6Save"
        target.write_bytes(b"preserved")
        alias = directory / "ordinary.Civ6Save"
        if link == "hardlink":
            alias.hardlink_to(target)
        else:
            try:
                alias.symlink_to(target)
            except OSError as exc:
                if getattr(exc, "winerror", None) == 1314:
                    pytest.skip("creating symlinks requires Windows developer mode")
                raise
        conn = FakeConn()
        refusal = run(gl.save_game_result(conn, alias.stem))
        assert refusal.status == "not_submitted" and refusal.submitted is False
        assert conn.writes == [] and target.read_bytes() == b"preserved"

    @pytest.mark.parametrize("original", ["benchmark_turn_1", "benchmark_gold_tun_1"])
    @pytest.mark.parametrize("variant", ["plain", "extension", "uppercase", "spaces", "extension_spaces"])
    def test_original_baseline_cannot_be_overwritten(self, original, variant):
        name = {
            "plain": original,
            "extension": original + ".Civ6Save",
            "uppercase": original.upper() + ".CIV6SAVE",
            "spaces": original + " . ",
            "extension_spaces": original + ".Civ6Save ",
        }[variant]
        conn = FakeConn()
        assert run(gl.save_game(conn, name)).startswith("Error:")
        assert conn.writes == []

    @pytest.mark.parametrize("name", ["", "a/b", "a\\b", "bad\x01name", ".", "..", ".Civ6Save"])
    def test_invalid_name_never_reaches_game(self, name):
        conn = FakeConn()
        assert run(gl.save_game(conn, name)).startswith("Error:")
        assert conn.writes == []


# ---------------------------------------------------------------------------
# list_saves — filesystem scan first, Lua query as fallback
# ---------------------------------------------------------------------------


@pytest.fixture
def save_dirs(tmp_path, monkeypatch):
    """Point both save-dir constants at an empty tmp tree.

    SAVE_DIR is the autosave subdir; its parent holds regular saves.
    """
    base = tmp_path / "Single"
    auto = base / "auto"
    auto.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(game_launcher, "SAVE_DIR", str(auto))
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(base))
    return base, auto


@pytest.fixture(autouse=True)
def _reset_filesystem_save_cache():
    """The filesystem listing caches names module-level for load_save(index);
    keep tests isolated from each other."""
    gl._filesystem_save_names.clear()
    yield
    gl._filesystem_save_names.clear()


class TestListSaves:

    def test_falls_back_to_lua_query_when_disk_is_empty(
        self, save_dirs, monkeypatch
    ):
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)

        def on_write(lua):
            if "MCPSaveQueryDone = false" in lua:
                return ["QUERY_SENT"]
            if "MCPSaveQueryDone then" in lua:
                return ["COUNT|2", "SAVE|1|FirstSave", "SAVE|2|SecondSave"]
            raise AssertionError(f"unexpected lua: {lua}")

        out = run(gl.list_saves(FakeConn(on_write=on_write)))
        assert out.splitlines() == [
            "Available saves (use load_save with the index number):",
            "  1. FirstSave",
            "  2. SecondSave",
        ]

    def test_empty_lua_result_returns_the_filesystem_message(
        self, save_dirs, monkeypatch
    ):
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)

        def on_write(lua):
            if "MCPSaveQueryDone = false" in lua:
                return ["QUERY_SENT"]
            return ["EMPTY"]

        out = run(gl.list_saves(FakeConn(on_write=on_write)))
        assert out == "No saves found on filesystem or native enumeration."

    def test_lua_query_that_never_completes_times_out_to_filesystem_message(
        self, save_dirs, monkeypatch
    ):
        """Pins the 20-poll timeout: PENDING forever is treated as no result."""
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)

        def on_write(lua):
            if "MCPSaveQueryDone = false" in lua:
                return ["QUERY_SENT"]
            return ["PENDING"]

        out = run(gl.list_saves(FakeConn(on_write=on_write)))
        assert out == "No saves found on filesystem. Native enumeration unavailable; this is not a complete native save listing."

    def test_connection_error_propagates_instead_of_masquerading_as_empty(
        self, save_dirs
    ):
        """A dead connection is a transport failure, not an empty save dir —
        it must propagate instead of becoming 'No saves found'."""

        def on_write(lua):
            raise ConnectionError("socket dead")

        with pytest.raises(ConnectionError):
            run(gl.list_saves(FakeConn(on_write=on_write)))

    def test_other_lua_errors_still_fall_back_to_the_filesystem_message(
        self, save_dirs
    ):
        """Non-transport errors keep the old behaviour: swallow and report
        the filesystem result."""

        def on_write(lua):
            raise RuntimeError("lua blew up")

        out = run(gl.list_saves(FakeConn(on_write=on_write)))
        assert out == "No saves found on filesystem. Native enumeration unavailable; this is not a complete native save listing."


# ---------------------------------------------------------------------------
# load_game_save — native FrontEnd API from the MainMenu state (no OCR)
# ---------------------------------------------------------------------------


def menu_conn(**kwargs):
    """A FakeConn sitting at the main menu: no GameCore/InGame, MainMenu at 24."""
    kwargs.setdefault("gamecore_index", None)
    kwargs.setdefault("ingame_index", None)
    kwargs.setdefault("lua_states", {24: "MainMenu"})
    frontend = kwargs.pop("frontend", "true")
    callback = kwargs.get("on_state")
    def route(idx, lua):
        if "MCP_FRONTEND_STATUS" in lua:
            return ["MCP_FRONTEND|" + frontend]
        return callback(idx, lua) if callback else []
    kwargs["on_state"] = route
    return FakeConn(**kwargs)


def frontend_ok(idx, lua):
    return ["MCP_FRONTEND_AUTOSTART|true", "MCP_FRONTEND_LOAD|true"]


class TestFrontendFact:
    def test_ambiguous_menu_cannot_start_load(self):
        conn = FakeConn(lua_states={1: "MainMenu", 2: "MainMenu"})
        result = run(gl.load_save_from_frontend_result(conn, "test"))
        assert result.status == "not_submitted"
        assert conn.state_calls == []

    def test_persistent_discovery_refusal_expires_inside_shared_budget(self):
        conn = FakeConn(lua_states={24: "MainMenu"})

        async def refused(timeout=5.0):
            raise ConnectionRefusedError("still unavailable")

        conn.rediscover_states = refused

        async def check():
            async with asyncio.timeout(0.5):
                return await gl.is_in_frontend(conn, timeout=0.03)

        assert run(check()) is None
        assert conn.state_calls == []


class TestReturnToMainMenu:

    @pytest.mark.parametrize("response", [[], ["MCP_FRONTEND|UNKNOWN"], ["MCP_FRONTEND|true", "MCP_FRONTEND|false"]])
    def test_unknown_before_exit_preserves_the_world(self, response):
        conn = FakeConn(lua_states={24: "MainMenu", 1: "InGame"}, on_state=lambda idx, lua: response)
        result = run(gl.return_to_main_menu(conn))
        assert result.startswith("Error:") and "no exit sent" in result
        assert not any("Events.ExitToMainMenu()" in code for _, code in conn.state_calls)

    def test_unconfirmed_exit_expires_without_a_second_submission_or_loading(self):
        conn = FakeConn(lua_states={24: "MainMenu", 1: "InGame"},
                        on_state=lambda idx, lua: ["MCP_FRONTEND|false"])
        result = run(gl.return_to_main_menu(conn, timeout=0.01))
        assert result.startswith("ERR:OUTCOME_UNKNOWN|")
        assert sum("Events.ExitToMainMenu()" in code for _, code in conn.state_calls) == 1
        assert conn.load_calls == []

    def test_discovery_is_inside_the_callers_budget(self):
        conn = FakeConn(lua_states={24: "MainMenu"})
        async def slow_discovery(timeout=5.0):
            await asyncio.sleep(10)
        conn.rediscover_states = slow_discovery
        result = run(gl.return_to_main_menu(conn, timeout=0.01))
        assert result.startswith("Error:") and "no exit sent" in result
        assert conn.state_calls == []


class TestLoadGameSave:
    """load_game_save is intentionally main-menu-only: it drives Civ VI's
    native FrontEnd API (Network.LoadGame + Automation.SetAutoStartEnabled)
    from the MainMenu Lua state — never OCR, never an in-game reload."""

    def test_in_game_load_is_refused_without_touching_the_game(self):
        """An in-game load would invalidate the FireTuner world; refuse it
        explicitly instead of silently restarting or navigating the GUI."""

        async def go():
            conn = FakeConn(lua_states={1: "InGame"}, on_state=lambda idx, lua: ["MCP_FRONTEND|false"])
            return conn, await gl.load_game_save(conn, "0_MCP_0042")

        conn, result = run(go())
        assert "a game is already loaded" in result
        assert conn.load_calls == []
        assert all("MCP_FRONTEND_STATUS" in code for _, code in conn.state_calls)
        assert conn.writes == []

    def test_invalid_save_names_are_rejected_before_any_lua(self):
        async def go():
            conn = menu_conn()
            results = [
                await gl.load_game_save(conn, ""),
                await gl.load_game_save(conn, "a/b"),
                await gl.load_game_save(conn, "bad\x01name"),
            ]
            return conn, results

        conn, results = run(go())
        assert all(r.startswith("Error:") for r in results)
        assert conn.state_calls == []

    def test_missing_mainmenu_state_is_an_error_not_an_ocr_fallback(self):
        async def go():
            conn = menu_conn(lua_states={})
            return await gl.load_game_save(conn, "0_MCP_0042")

        assert "frontend state unavailable" in run(go())

    @pytest.mark.parametrize("status", ["MISSING", "AMBIGUOUS"])
    def test_unresolved_native_entry_never_loads_another_save(self, status):
        async def go():
            conn = menu_conn(on_state=frontend_ok)
            conn.query_status = status
            result = await gl.load_game_save(conn, "benchmark_turn_1")
            return conn, result
        conn, result = run(go())
        assert result.startswith("Error:")
        assert "no load sent" in result
        assert conn.load_calls == []

    def test_civ6_rejecting_the_save_is_an_error(self):
        async def go():
            conn = menu_conn(
                on_state=lambda idx, lua: [
                    "MCP_FRONTEND_AUTOSTART|true",
                    "MCP_FRONTEND_LOAD|false",
                ]
            )
            return await gl.load_game_save(conn, "ghost")

        assert "Civ VI rejected save" in run(go())

    @pytest.mark.parametrize("frontend", ["false", "UNKNOWN"])
    def test_frontend_changed_in_load_chunk_is_explicitly_not_submitted(self, frontend):
        conn = menu_conn(on_state=lambda idx, lua: ["MCP_FRONTEND_NOT_READY|" + frontend])
        result = run(gl.load_save_from_frontend(conn, "checkpoint"))
        assert result.startswith("Error:") and "no load sent" in result
        assert "Civ VI rejected" not in result
        code = conn.load_calls[0][1]
        assert code.index("UI.IsInFrontEnd()") < code.index("Network.LoadGame")
        assert 'type(frontend) ~= "boolean"' in code
        assert 'frontend ~= true' in code

    def test_no_confirmation_means_outcome_unknown(self):
        async def go():
            conn = menu_conn(on_state=lambda idx, lua: ["garbage"])
            return await gl.load_game_save(conn, "0_MCP_0042")

        assert run(go()).startswith("ERR:OUTCOME_UNKNOWN")

    def test_autostart_unavailable_after_load_starts_is_unknown(self):
        async def go():
            conn = menu_conn(
                on_state=lambda idx, lua: [
                    "MCP_FRONTEND_AUTOSTART|false",
                    "MCP_FRONTEND_LOAD|true",
                ]
            )
            return await gl.load_game_save(conn, "0_MCP_0042")

        result = run(go())
        assert result.startswith("ERR:OUTCOME_UNKNOWN")
        assert "auto-start was unavailable" in result

    @pytest.mark.parametrize("failure", [ConnectionError, OSError, TimeoutError])
    def test_connection_loss_mid_load_is_outcome_unknown_not_an_exception(self, failure):
        """Civ VI may close FireTuner while accepting a load — that is an
        unknown outcome to report, not a crash, and never a resend."""

        async def go():
            def on_state(idx, lua):
                raise failure("socket closed")

            conn = menu_conn(on_state=on_state)
            return conn, await gl.load_game_save(conn, "0_MCP_0042")

        conn, result = run(go())
        assert result.startswith("ERR:OUTCOME_UNKNOWN")
        assert len(conn.load_calls) == 1



# ---------------------------------------------------------------------------
# dismiss_popup
# ---------------------------------------------------------------------------


class TestDismissPopup:

    @pytest.mark.parametrize("queued", [0, 2])
    def test_only_the_camera_owner_restores_the_lens(self, queued):
        from lupa.lua51 import LuaRuntime

        lua = LuaRuntime()
        lua.globals().queued = queued
        lua.execute("""
            mode, restores, stops, closes = 2, 0, 0, 0
            Game = {GetLocalPlayer = function() return 0 end}
            NotificationManager = {GetList = function() return {} end}
            EndTurnBlockingTypes = {}
            InterfaceModeTypes = {CINEMATIC = 2, SELECTION = 1}
            UI = {GetInterfaceMode = function() return mode end,
                  SetInterfaceMode = function(m) mode = m end,
                  ClearTemporaryPlotVisibility = function() end}
            UILens = {RestoreActiveLens = function() restores = restores + 1 end}
            Events = {StopAllCameraAnimations = function() stops = stops + 1 end}
            ContextPtr = {
                GetID = function() return "NaturalWonderPopup" end,
                IsHidden = function() return queued == 0 end,
                LookUpControl = function(_, path)
                    if path == "/InGame/NaturalWonderPopup" then return ContextPtr end
                end
            }
            function Close()
                closes, queued = closes + 1, queued - 1
                Events.StopAllCameraAnimations()
                if queued == 0 then
                    UI.SetInterfaceMode(InterfaceModeTypes.SELECTION)
                    UILens.RestoreActiveLens()
                end
            end
        """)

        def execute(source):
            rows = []
            lua.globals().print = rows.append
            lua.execute(source)
            return rows

        conn = FakeConn(lua_states={5: "NaturalWonderPopup"}, on_write=execute,
                        on_state=lambda _, source: execute(source))
        result = run(gl.dismiss_popup_result(conn))
        assert result.status == "confirmed", result.message
        assert lua.globals().closes == queued
        assert lua.globals().mode == 1 and lua.globals().restores == 1
        assert lua.globals().stops == max(1, queued)

    def test_pending_diplomacy_is_reported_not_dismissed(self, monkeypatch):

        async def go():
            conn = FakeConn(
                on_write=dismiss_router(phase1=["PENDING|DiplomacyActionView"])
            )
            return await gl.dismiss_popup(conn)

        result = run(go())
        assert "Diplomacy UI cleanup" in result
        assert "diplomacy pending" in result and "respond_to_diplomacy" not in result

    def test_deal_overlay_is_not_proof_of_a_pending_trade(self):
        conn = FakeConn(on_write=dismiss_router(phase1=["PENDING|DiplomacyDealView"]))
        message = run(gl.dismiss_popup(conn))
        assert "trade pending" in message and "incoming trade deal pending" not in message

    def test_phase1_connection_error_propagates(self, monkeypatch):
        """A dead socket during Phase 1 is a transport failure — it
        propagates instead of being reported as 'No popups to dismiss.'"""

        def on_write(lua):
            if "EXCL_VISIBLE" in lua or "STILL_VISIBLE" in lua:
                return []
            raise ConnectionError("socket dead")

        with pytest.raises(ConnectionError):
            run(gl.dismiss_popup(FakeConn(on_write=on_write)))

    def test_visible_native_queue_has_a_limit_without_false_success(self):
        conn = FakeConn(
            lua_states={5: "NaturalDisasterPopup"},
            on_write=dismiss_router(precheck=["INFORMATION_POPUPS|VISIBLE|NaturalDisasterPopup"]),
            on_state=lambda idx, lua: ["POPUP_VISIBLE|NaturalDisasterPopup"],
        )
        result = run(gl.dismiss_popup(conn))
        assert "queue remains; outcome unknown" in result
        assert "Dismissed:" not in result
        assert len(conn.state_calls) == 20

    @pytest.mark.parametrize("visibility", [[], ["INFORMATION_POPUPS|UNKNOWN"],
        ["INFORMATION_POPUPS|VISIBLE|UnknownPopup", "INFORMATION_POPUPS|DONE"]])
    def test_unknown_visibility_does_not_scan_or_report_none(self, visibility):
        conn = FakeConn(on_write=lambda lua: visibility if "INFORMATION_POPUPS" in lua else [])
        assert "visibility unavailable; outcome unknown" in run(gl.dismiss_popup(conn))
        assert conn.state_calls == [] and conn.discoveries == 0


def test_repeated_save_extension_is_refused_before_native_io():
    conn = FakeConn(lua_states={24: "MainMenu"})
    name = "checkpoint.Civ6Save.Civ6Save"

    saved = run(gl.save_game_result(conn, name))
    loaded = run(gl.load_save_from_frontend_result(conn, name))

    assert saved.status == loaded.status == "not_submitted"
    assert "suffix" in saved.message and "suffix" in loaded.message
    assert conn.writes == conn.state_calls == []


def test_save_whose_digest_changes_stays_unconfirmed(monkeypatch):
    def native_write(_):
        (Path(game_launcher.SINGLE_SAVE_DIR) / "fresh.Civ6Save").write_bytes(b"example")
        return ["MCP_SAVE|true"]

    def unstable(_):
        raise ValueError("Checkpoint changed while reading or is empty")

    monkeypatch.setattr(checkpoints, "_digest", unstable)
    conn = FakeConn(on_write=native_write)
    result = run(gl.save_game_result(conn, "fresh"))

    assert result.status == "unknown"
    assert result.submitted is True
    assert "changed while reading" in result.message
    assert sum("Network.SaveGame(gf)" in code for code in conn.writes) == 1


@pytest.mark.parametrize("states", [{}, {4: "NaturalDisasterPopup", 5: "NaturalDisasterPopup"}])
def test_missing_or_ambiguous_popup_state_never_guesses_indexes(states):
    conn = FakeConn(lua_states=states, on_write=dismiss_router(
        phase1=["EXCL_VISIBLE", "STILL_VISIBLE|NaturalDisasterPopup"],
        precheck=["INFORMATION_POPUPS|VISIBLE|NaturalDisasterPopup"]))
    result = run(gl.dismiss_popup(conn))
    assert "outcome unknown" in result
    assert "NaturalDisasterPopup" in result
    assert conn.discoveries == (0 if states else 1)
    assert conn.state_calls == []


def test_native_load_that_throws_after_submission_keeps_game_state_gate_and_never_replays(monkeypatch):
    from lupa.lua51 import LuaRuntime
    from civ_api import GameState

    class NativeLoadConn(FakeConn):
        def __init__(self):
            super().__init__(gamecore_index=None, ingame_index=None, lua_states={24: "MainMenu"})
            self.lua = LuaRuntime()
            self.rows = []
            self.lua.globals().print = lambda row: self.rows.append(str(row))
            self.lua.execute('''
loads = 0
UI = {IsInFrontEnd=function() return true end,
      QuerySaveGameList=function() return 91 end, CloseFileListQuery=function() end}
local listener
LuaEvents = {FileListQueryResults={
    Add=function(handler) listener=handler end,
    Remove=function(handler) if listener==handler then listener=nil end end,
    Fire=function() listener({{Name="checkpoint.Civ6Save"}}, 91) end,
}}
SaveLocations={LOCAL_STORAGE=0}; SaveTypes={SINGLE_PLAYER=0}; SaveFileTypes={GAME_STATE=0}
SaveLocationOptions={NORMAL=1, AUTOSAVE=2, QUICKSAVE=4, LOAD_METADATA=8}
ServerType={SERVER_TYPE_NONE=0}
Automation={SetAutoStartEnabled=function() end}
Network={LoadGame=function() loads=loads+1; error("engine exception after load dispatch") end}
''')

        async def execute_in_state(self, index, code, timeout=5.0):
            self.state_calls.append((index, code))
            self.rows.clear()
            self.lua.execute(code)
            if "MCP_SAVE_QUERY_START" in code:
                self.lua.execute("LuaEvents.FileListQueryResults.Fire()")
            return [row for row in self.rows if row != "---END---"]

        async def reconnect(self):
            pass  # Loaded contexts remain unavailable; confirmation must time out.

        async def disconnect(self):
            pass

    Path(game_launcher.SINGLE_SAVE_DIR, "checkpoint.Civ6Save").write_bytes(b"offline checkpoint")
    checkpoints.mark_complete("checkpoint")
    assert checkpoints.record_checkpoint("checkpoint", ("sumeria", 719665280), 50) is None
    patch_runtime(monkeypatch, "game_state.LOAD_TIMEOUT", 0.01)
    conn = NativeLoadConn()
    gs = GameState(conn)
    first = run(gs.load_game_save("checkpoint"))
    assert "OUTCOME_UNKNOWN" in first
    assert gs.replacement_pending
    assert "OUTCOME_UNKNOWN" in run(gs.load_game_save("checkpoint"))
    assert conn.lua.globals().loads == 1


def test_developer_frontend_uses_only_the_requested_native_context(monkeypatch):
    conn = FakeConn()
    calls = []

    async def named(name, code):
        calls.append((name, code))
        return ["frontend"]

    monkeypatch.setattr(conn, "execute_in_named_state", named)
    assert asyncio.run(gl.execute_lua(conn, "print(1)", "mainmenu")) == "frontend"
    assert calls == [("MainMenu", "print(1)")]
    assert asyncio.run(gl.execute_lua(conn, "print(2)", "misspelled")).startswith("Error:")
    assert not conn.writes and not conn.reads and not conn.state_calls


@pytest.mark.parametrize("context, code", [("7"*5000, "print(1)"), ("ingame", "print(1)\x00print(2)")], ids=["decimal-limit", "embedded-nul"])
def test_invalid_developer_command_stops_before_submission(monkeypatch, context, code):
    conn = FakeConn()
    if context.isdecimal():
        if sys.get_int_max_str_digits() == 0 or sys.get_int_max_str_digits() >= len(context):
            pytest.skip("Interpreter accepts this decimal length")
    monkeypatch.setattr(gl, "enter_submission", lambda: pytest.fail("crossed submission boundary"))
    assert run(gl.execute_lua(conn, code, context)).startswith("Error:")
    assert not conn.writes and not conn.reads and not conn.state_calls
