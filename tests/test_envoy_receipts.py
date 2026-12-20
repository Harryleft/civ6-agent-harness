"""Race the last native callback in a receipt read, without resending the action."""
import asyncio

import pytest

from civ_api import GameState, patch_runtime
from test_envoy_confirmation import EnvoyConn, review_state


@pytest.fixture(autouse=True)
def short_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .02)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


def test_unmet_recipient_details_are_never_consulted():
    conn = EnvoyConn()
    conn.lua.execute("""
    met=false
    Players[3].GetInfluence=function() touched=true;error("unexpected read") end
    PlayerConfigurations[3].GetCivilizationTypeName=function() touched=true;error("unexpected read") end
    """)
    reply = asyncio.run(GameState(conn).send_envoy(3))
    assert not conn.lua.eval("touched")
    assert reply.outcome["data"]["reason"] == "TARGET_NOT_MET"
    assert conn.lua.eval("#submissions")==0


@pytest.mark.parametrize("target,setup,expected", [
    (0, "", "SELF_TARGET"), (3, "Players[3].IsMajor=function()return true end", "NOT_A_CITY_STATE"),
    (3, "allowed=false", "CANNOT_SEND"), (3, "tokens=0", "NO_ENVOYS"),
    (None, "blocker=0", "NO_ENVOY_REVIEW"),
])
def test_refusal_has_actionable_structured_reason(target, setup, expected):
    conn, game = review_state(setup)
    reply = asyncio.run(game.keep_envoys(3) if target is None else game.send_envoy(target))
    assert reply.outcome["status"] == "not_submitted"
    assert reply.outcome["data"]["reason"] == expected
    assert "stack traceback" not in reply and expected in reply
    assert conn.lua.eval("#submissions+reviews")==0


@pytest.mark.parametrize("change", [
    """local target=Players[3]:GetInfluence()
       target.GetTokensReceived=function()
        if in_core then __civmcpEnvoyCore=nil end
        return received[3] end
       Players[3].GetInfluence=function()return target end""",
    """local target=Players[3]:GetInfluence()
       target.GetTokensReceived=function()
        if in_core then met=false end
        return received[3] end
       Players[3].GetInfluence=function()return target end""",
    "reads=0;UI.IsGameCoreBusy=function() reads=reads+1;if reads==2 then __civmcpEnvoy=nil end;return false end",
    "reads=0;UI.IsGameCoreBusy=function() reads=reads+1;if reads==2 then turn=turn+1 end;return false end",
])
def test_confirmation_requires_current_observation_and_receipt(change):
    conn = EnvoyConn()
    conn.lua.execute("deferred=true")
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.send_envoy(3))
    conn.lua.execute("applyEnvoy(3);" + change)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.send_envoy(3))
    assert game.pending_action_summary and conn.lua.eval("#submissions==1")


def test_review_receipt_replaced_during_final_ui_read():
    conn, game = review_state("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.keep_envoys(3))
    conn.lua.execute("""
    considered=true;blocker=0;reads=0
    Players[0]:GetInfluence().IsGivingTokensConsidered=function()
        reads=reads+1
        if reads==2 then __civmcpKeepEnvoys=nil end
        return true
    end
    """)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.keep_envoys(3))
    assert game.pending_action_summary and conn.lua.eval("reviews==1")
