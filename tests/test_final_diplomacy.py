"""End-of-match races with unchanged native dialogue, quotes, and session IDs."""
import asyncio

import pytest

from civ_api import GameState
from test_incoming_negotiation import IncomingConn
from test_trade_progress import AsyncDiplomacyConn, TradeConn, quick_trade

run = asyncio.run
FINAL = 'Game.GetWinningTeam=function() return 2 end'
OFFER = [{"type": "FAVOR", "amount": 20}]
ASK = [{"type": "GOLD", "amount": 10, "duration": 30}]


def test_dialogue_choice_cannot_survive_end_of_match():
    conn = AsyncDiplomacyConn()
    game = GameState(conn)
    run(game.get_diplomacy_sessions())
    conn.statement()
    conn.setup(FINAL)
    result = run(game.diplomacy_respond(1, "POSITIVE"))
    assert not list(conn.lua.globals().mutations.values())
    assert "GAME_OVER" in result and not game.diplomacy_pending


@pytest.mark.parametrize("outcome", [FINAL, "Game.GetWinningTeam=nil"])
def test_trade_cannot_open_after_terminal_or_unobservable_outcome(outcome, quick_trade):
    conn = TradeConn()
    conn.setup(outcome)
    game = GameState(conn)
    result = run(game.propose_trade(1, OFFER, ASK))
    assert conn.lua.globals().requests == 0
    assert "NOT_SUBMITTED" in result and not game.diplomacy_pending


@pytest.mark.parametrize("stage,expected", [("open", []), ("evaluated", [9])])
def test_trade_rechecks_after_each_native_event(stage, expected, quick_trade):
    class Race(TradeConn):
        def open_event(self):
            return super().open_event() + ("\n" + FINAL if stage == "open" else "")

        def response_event(self, action):
            return super().response_event(action) + ("\n" + FINAL if action == 9 else "")

    conn = Race()
    game = GameState(conn)
    run(game.propose_trade(1, OFFER, ASK))
    assert conn.lua.globals().requests == 1
    assert list(conn.lua.globals().sent_actions.values()) == expected


@pytest.mark.parametrize("operation", ["edit", "accept", "reject"])
def test_incoming_final_unchanged_quote_cannot_be_sent(operation, quick_trade):
    conn = IncomingConn()
    game = GameState(conn)
    quote = run(game.get_pending_deals()).negotiation_fingerprint
    conn.setup(FINAL)
    if operation == "edit":
        result = run(game.negotiate_incoming_trade(1, quote, their_gold=100))
    else:
        result = run(game.respond_to_deal(1, operation == "accept", quote if operation == "accept" else None))
    assert not list(conn.lua.globals().sent_actions.values())
    assert "GAME_OVER" in result and not game.diplomacy_pending
