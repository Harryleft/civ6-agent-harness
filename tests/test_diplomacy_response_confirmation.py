"""Diplomacy response confirmation: polling and confirmation-only semantics.

The live T50→T100 run exposed two behaviours worth pinning down:

* a lost/unread confirmation was judged on a single frame, so a native
  statement that advanced a moment later still looked unconfirmed;
* a follow-up call that only confirmed the pending response was reported like
  a fresh submission, hiding that the requested choice was never sent.
"""

from __future__ import annotations

import asyncio

import pytest

from civ_api import diplomacy
from civ_api import DiplomacyProgress

SCOPE_ROWS = ["DIPLO_OBSERVER|READY", "DIPLO_SCOPE|0|CIVILIZATION_SUMERIA|7"]
CHOICES_ROWS = ["DIPLO_CHOICES|KNOWN|5", "DIPLO_CHOICE|CHOICE_POSITIVE", "DIPLO_CHOICE|CHOICE_EXIT"]


class ScriptedConn:
    """Answer each named-context query by its native intent, in scripted order."""

    def __init__(self, response_rows: list[list[str]], choices_rows=None):
        self.response_rows = [list(row) for row in response_rows]
        self.choices_rows = CHOICES_ROWS if choices_rows is None else list(choices_rows)
        self.calls: list[str] = []
        self.response_queries = 0

    async def execute_in_named_state(self, name, source, timeout=5):
        assert name == "DiplomacyActionView"
        self.calls.append(source)
        if "OnSelectionButtonClicked" in source:
            return ["DIPLO_RESPONSE|REQUESTED"]
        if "DiplomacyManager.IsSessionIDOpen" in source:
            self.response_queries += 1
            if len(self.response_rows) > 1:
                return self.response_rows.pop(0)
            return list(self.response_rows[0])
        if "readChoices" in source:
            return list(self.choices_rows)
        return list(SCOPE_ROWS)


@pytest.fixture(autouse=True)
def fast_confirmation(monkeypatch):
    monkeypatch.setattr(diplomacy, "RESPONSE_CONFIRM_SECONDS", 0.5)
    monkeypatch.setattr(diplomacy, "RESPONSE_POLL_SECONDS", 0.01)


def test_closed_session_is_confirmed_without_resubmission():
    conn = ScriptedConn([["DIPLO_RESPONSE|CLOSED"]])
    progress = DiplomacyProgress()
    progress.response = ("token", 2, 1, 5)

    result = asyncio.run(progress.respond(conn, 2, 1, "EXIT"))

    assert result.startswith("OK:CONFIRMED|SESSION_CLOSED")
    assert progress.response is None


@pytest.mark.parametrize("header", [
    "DIPLO_CHOICES|KNOWN|0", "DIPLO_CHOICES|KNOWN|5|trailing", "DIPLO_CHOICES|KNOWN|-1",
    "DIPLO_CHOICES|KNOWN|5\nDIPLO_CHOICES|UNKNOWN", "DIPLO_CHOICES|KNOWN|5\nDIPLO_CHOICE",
])
def test_invalid_statement_identifier_or_mixed_menu_cannot_authorize_a_click(header):
    conn = ScriptedConn([["DIPLO_RESPONSE|CLOSED"]], header.splitlines()+CHOICES_ROWS[1:])
    result = asyncio.run(DiplomacyProgress().respond(conn, 2, 1, "EXIT"))
    assert "UNKNOWN" in result and not any("OnSelectionButtonClicked" in s for s in conn.calls)


def dialogue():
    from test_trade_progress import AsyncDiplomacyConn
    from civ_api import GameState

    conn = AsyncDiplomacyConn()
    game = GameState(conn)
    asyncio.run(game.get_diplomacy_sessions())
    conn.setup('native_selections={{Key="CHOICE_EXIT"}}')
    conn.statement()
    return conn, game


@pytest.mark.parametrize("change", [
    'native_selections[3]={Key="CHOICE_NEGATIVE"}',
    'ContextPtr.IsHidden=function()return nil end',
    'GetStatementHandler().RemoveInvalidSelections=function() sessions[1]=nil end',
    'GetStatementHandler().RemoveInvalidSelections=function() __civmcp_diplomacy.records[71]=nil end',
    'GetStatementHandler().RemoveInvalidSelections=function() GameConfiguration.GetValue=function()return 99 end end',
    'GetStatementHandler().RemoveInvalidSelections=function() GetSelectedPlayerID=function()return 2 end end',
])
def test_incomplete_or_superseded_native_menu_does_not_publish_choices(change):
    conn, game = dialogue()
    conn.setup(change)
    context = asyncio.run(game.get_diplomacy_sessions())
    assert not any(s.choice_keys for s in context.sessions)
    assert list(conn.lua.globals().mutations.values()) == []


@pytest.mark.parametrize("change", [
    'native_selections[2]=native_selections[1]',
    '__civmcp_diplomacy.records[71]=nil',
    'sessions[1]=nil',
    'GetSelectedPlayerID=function()return 2 end',
    'controls["/InGame/DiplomacyActionView/ConversationContainer"].hidden=true',
    'GameConfiguration.GetValue=function()return 99 end',
])
def test_native_choice_cannot_be_replaced_during_final_selection(change):
    conn, game = dialogue()
    original = conn.execute_in_named_state

    async def interleave(name, source):
        if "OnSelectionButtonClicked" in source:
            conn.setup("GetStatementHandler().RemoveInvalidSelections=function() "+change+" end")
        return await original(name, source)

    conn.execute_in_named_state = interleave
    result = asyncio.run(game.diplomacy_respond(1, "EXIT"))
    assert not list(conn.lua.globals().mutations.values())
    assert result.outcome["data"]["submitted"] is False and not game.diplomacy_pending


@pytest.mark.parametrize("damage", [
    'r.done=0', 'r.seq=r.seq+1', 'r.target=2',
    'DiplomacyManager.IsSessionIDOpen=function() GameConfiguration.GetValue=function()return 999 end;return false end',
])
def test_closed_session_alone_cannot_retire_an_unrelated_response(damage, monkeypatch):
    conn, game = dialogue()
    monkeypatch.setattr(diplomacy, "RESPONSE_CONFIRM_SECONDS", 0)
    original = conn.execute_in_named_state

    async def change_receipt(name, source):
        rows = await original(name, source)
        if rows == ["DIPLO_RESPONSE|REQUESTED"]:
            conn.setup("local r=__civmcp_diplomacy.response;"+damage)
        return rows

    conn.execute_in_named_state = change_receipt
    result = asyncio.run(game.diplomacy_respond(1, "EXIT"))
    assert "OUTCOME_UNKNOWN" in result and game.diplomacy_pending
    assert list(conn.lua.globals().mutations.values()) == ["close"]


def test_public_confirmation_only_preserves_the_original_participant():
    conn, game = dialogue()
    original = conn.execute_in_named_state

    async def lose(name, source):
        rows = await original(name, source)
        if rows == ["DIPLO_RESPONSE|REQUESTED"]:
            raise ConnectionError("lost")
        return rows

    conn.execute_in_named_state = lose
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.diplomacy_respond(1, "EXIT"))
    result = asyncio.run(game.diplomacy_respond(2, "POSITIVE"))
    assert "OK:CONFIRMED|SESSION_CLOSED" in result and "NOT submitted" in result
    assert result.outcome["data"]["submitted"] is False and result.outcome["data"]["player_id"] == 1
    assert not game.diplomacy_pending
    assert list(conn.lua.globals().mutations.values()) == ["close"]


def test_new_submission_closes_dialogue_with_explicit_receipt():
    conn, game = dialogue()
    result = asyncio.run(game.diplomacy_respond(1, "EXIT"))
    assert result == "OK:RESPONDED|SESSION_CLOSED"
    assert result.outcome["status"] == "confirmed" and result.outcome["data"]["submitted"] is True
    assert result.outcome["data"]["player_id"] == 1


@pytest.mark.parametrize("change,continues", [
    ("", True),
    ("infos[71].FromPlayer=2", False),
    ("__civmcp_diplomacy.records[71].closed=true", False),
    ("DiplomacyManager.IsSessionIDOpen=function()return 0 end", False),
])
def test_continuation_requires_the_original_open_session(change, continues, monkeypatch):
    conn, game = dialogue()
    monkeypatch.setattr(diplomacy, "RESPONSE_CONFIRM_SECONDS", 0)
    conn.setup('''
native_selections={{Key="CHOICE_POSITIVE"}}
GetStatementHandler().OnSelectionButtonClicked=function(key)
 DiplomacyManager.AddResponse(71,0,key)
 Events.DiplomacyStatement.Emit(1,0,{SessionID=71,StatementType="MAKE_DEAL",
   StatementSubType="NEXT",FromPlayer=1,FromPlayerMood=0,Initiator=0})
 ''' + change + " end")
    result = asyncio.run(game.diplomacy_respond(1, "POSITIVE"))
    if continues:
        assert "SESSION_CONTINUES" in result and result.outcome["data"]["session_closed"] is False
    else:
        assert "OUTCOME_UNKNOWN" in result
    assert game.diplomacy_pending is not continues
    assert list(conn.lua.globals().mutations.values()) == ["response"]


def test_declined_selection_callback_cannot_be_proved_by_closure(monkeypatch):
    conn, game = dialogue()
    monkeypatch.setattr(diplomacy, "RESPONSE_CONFIRM_SECONDS", 0)
    conn.setup("""
local handler=GetStatementHandler()
local original=handler.OnSelectionButtonClicked
handler.OnSelectionButtonClicked=function(key) original(key);return false end
""")
    result = asyncio.run(game.diplomacy_respond(1, "EXIT"))
    assert "OUTCOME_UNKNOWN" in result and game.diplomacy_pending
