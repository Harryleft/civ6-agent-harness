"""Unit tests for `civ_mcp.connection.GameConnection`.

The class talks to the game through five module-level functions in
`tuner_client`; those are the only things replaced here. Everything else — Lua
state discovery, output parsing, the send/collect loop, reconnect-on-dead-socket
— is the real code running against an in-memory stream.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from civ_api import tuner_client
from civ_api import GameConnection, LuaError, _parse_output
from fake_tuner import FakeWriter, frame, make_connection, make_reader, run

TAG = tuner_client.TAG_COMMAND


@pytest.fixture(autouse=True)
def request_tokens(monkeypatch):
    tokens = iter(f"request{i}" for i in range(1, 100))
    monkeypatch.setattr(uuid, "uuid4", lambda: SimpleNamespace(hex=next(tokens)))


# ---------------------------------------------------------------------------
# Lua state discovery
# ---------------------------------------------------------------------------


class TestStateDiscovery:
    @pytest.mark.parametrize("name", ["GameCore_Tuner", "InGame"])
    def test_ambiguous_game_context_never_selects_first_index(self, monkeypatch, name):
        async def go():
            states = ("0", "GameCore_Tuner", "1", "InGame", "2", name)
            with pytest.raises(ConnectionError, match="ambiguous"):
                await make_connection(monkeypatch, states=states)

        run(go())

    def test_resyncs_past_an_entry_that_is_not_an_index(self, monkeypatch):
        """A malformed entry must not shift every following index by one."""

        async def go():
            return await make_connection(
                monkeypatch, states=("0", "GameCore_Tuner", "bogus", "1", "InGame")
            )

        conn, _ = run(go())
        assert conn.lua_states == {0: "GameCore_Tuner", 1: "InGame"}
        assert (conn.gamecore_index, conn.ingame_index) == (0, 1)


class TestConnectionLifecycle:
    def test_cancelled_handshake_clears_half_connected_socket(self, monkeypatch):
        async def go():
            conn = GameConnection()
            writer = FakeWriter()
            async def connect(*args):
                return make_reader(), writer
            async def cancelled(*args):
                raise asyncio.CancelledError
            monkeypatch.setattr(tuner_client, "connect", connect)
            monkeypatch.setattr(tuner_client, "handshake", cancelled)
            with pytest.raises(asyncio.CancelledError):
                await conn.connect()
            assert writer.closed and not conn.is_connected and writer.messages() == []
        run(go())

    def test_ensure_game_states_raises_when_sitting_at_the_main_menu(self, monkeypatch):
        """Connected but with no game loaded — reconnecting cannot invent the states."""

        async def go():
            conn, _ = await make_connection(
                monkeypatch, states=("0", "FrontEnd", "1", "GameCore")
            )
            await conn._ensure_game_states()

        with pytest.raises(ConnectionError, match="main menu"):
            run(go())


# ---------------------------------------------------------------------------
# The send/collect loop
# ---------------------------------------------------------------------------


class TestFramedResponses:
    def test_wraps_code_in_the_explicit_state_and_preserves_a_trailing_return(self, monkeypatch):
        async def go():
            conn, writer = await make_connection(
                monkeypatch, incoming=(frame(TAG, "O\x00c: CIVMCP|request1|END"),)
            )
            await conn.execute_in_state(2, "return 1 -- trailing comment", timeout=1.0)
            return writer

        messages = run(go()).messages()
        assert len(messages) == 1
        assert messages[0][1].startswith("CMD:2:do\n")
        assert "(function()\nreturn 1 -- trailing comment\nend)()" in messages[0][1]


class TestRequestOwnership:

    def test_another_request_completion_cannot_turn_an_incomplete_reply_into_success(self, monkeypatch):
        async def go():
            conn, writer = await make_connection(monkeypatch, incoming=tuple(
                frame(TAG, "O\x00ctx: " + value) for value in [
                    "---END---", "CIVMCP|old-request|OUT|STALE",
                    "CIVMCP|old-request|END", "CIVMCP|request1|OUT|SUBMITTED",
                ]
            ))
            with pytest.raises(TimeoutError, match="outcome is unknown"):
                await conn.execute_write("submit_once()", timeout=0.01)
            assert len(writer.messages()) == 1
            assert writer.closed
            assert not conn.is_connected
        run(go())


class TestBoundedStateRediscovery:

    def test_timeout_retires_partial_discovery_without_gameplay_submission(self, monkeypatch):
        from fake_tuner import FakeWriter, make_reader
        async def go():
            conn, old_writer = await make_connection(monkeypatch)
            new_writer = FakeWriter()
            async def fresh_connect(*args):
                return make_reader(), new_writer
            async def stuck_handshake(*args):
                await asyncio.Event().wait()
            monkeypatch.setattr(tuner_client, "connect", fresh_connect)
            monkeypatch.setattr(tuner_client, "handshake", stuck_handshake)
            with pytest.raises(TimeoutError):
                await conn.rediscover_states(timeout=0.01)
            assert old_writer.closed and new_writer.closed
            assert not conn.is_connected and conn.lua_states == {}
            assert old_writer.messages() == [] and new_writer.messages() == []
        run(go())


def test_named_context_resolves_exact_discovered_index(monkeypatch):
    async def go():
        conn, writer = await make_connection(monkeypatch,
            states=("0", "GameCore_Tuner", "1", "InGame", "47", "DiplomacyActionView"),
            incoming=(frame(TAG, "O\x00c: CIVMCP|request1|END"),))
        assert await conn.execute_in_named_state("DiplomacyActionView", "print('native close')") == []
        return writer.messages()
    messages = run(go())
    assert len(messages) == 1 and messages[0][1].startswith("CMD:47:")


@pytest.mark.parametrize("states", [
    ("0", "GameCore_Tuner", "1", "InGame"),
    ("0", "GameCore_Tuner", "1", "InGame", "47", "DiplomacyActionView", "48", "DiplomacyActionView"),
])
def test_unknown_or_ambiguous_named_context_sends_no_command(monkeypatch, states):
    from civ_api import LuaStateUnavailable
    async def go():
        conn, writer = await make_connection(monkeypatch, states=states)
        with pytest.raises(LuaStateUnavailable):
            await conn.execute_in_named_state("DiplomacyActionView", "Close()")
        return writer.messages()
    assert run(go()) == []


@pytest.mark.parametrize("body", ["note: a: b  ", "literal: CIVMCP|request1|END", "title: 城市", " ---END--- "])
def test_contextless_output_preserves_colons_and_does_not_steal_completion(monkeypatch, body):
    async def go():
        conn, writer = await make_connection(monkeypatch, incoming=tuple(
            frame(TAG, "O\x00" + value) for value in [
                "CIVMCP|request1|OUT|" + body, "CIVMCP|request1|OUT|tail", "CIVMCP|request1|END",
            ]
        ))
        assert await conn.execute_read("read_once()") == [body, "tail"]
        assert len(writer.messages()) == 1
    run(go())


@pytest.mark.parametrize("noise", [
    " CIVMCP|request1|END ",
    "  CIVMCP|old|OUT|text: CIVMCP|request1|END",
    "line CIVMCP|old|OUT|text: CIVMCP|request1|OUT|stale",
])
def test_malformed_prefix_cannot_end_command_or_insert_data(monkeypatch, noise):
    async def go():
        conn, writer = await make_connection(monkeypatch, incoming=tuple(
            frame(TAG, "O\x00" + value) for value in [
                noise, "ctx: CIVMCP|request1|OUT|actual", "CIVMCP|request1|END",
            ]
        ))
        assert await conn.execute_read("read_once()") == ["actual"]
        assert len(writer.messages()) == 1
    run(go())
