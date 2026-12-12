"""`game menu` must confirm the native main menu and keep the replacement gate."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from civ_api import game_lifecycle
from civ_api import GameState


def run(coro):
    return asyncio.run(coro)


def state():
    return GameState(SimpleNamespace())


def patch_result(monkeypatch, transition):
    async def result(conn, timeout=30.0):
        return transition

    monkeypatch.setattr(game_lifecycle, "return_to_main_menu_result", result)
    monkeypatch.setattr(game_lifecycle, "clear_save_listing", lambda: None)


def test_confirmed_menu_clears_the_replacement_gate(monkeypatch):
    patch_result(monkeypatch, game_lifecycle.NativeTransition("confirmed", "Main menu confirmed.", submitted=False))
    game = state()

    result = run(game.return_to_main_menu())

    assert result.startswith("MAIN_MENU|")
    assert result.outcome["status"] == "confirmed"
    assert result.outcome["data"]["submitted"] is False
    assert game.replacement_pending is False


def test_unconfirmed_exit_retains_the_gate(monkeypatch):
    patch_result(monkeypatch, game_lifecycle.NativeTransition(
        "unknown",
        "ERR:OUTCOME_UNKNOWN|Return to main menu was attempted once but not confirmed; do not resend.",
    ))
    game = state()

    result = run(game.return_to_main_menu())

    assert result.startswith("ERR:OUTCOME_UNKNOWN|")
    assert result.count("ERR:OUTCOME_UNKNOWN|") == 1
    assert result.outcome["status"] == "unknown"
    assert game.replacement_pending is True
