"""Run game-facing envoy packets with one native fact changing at a time."""

import asyncio

import pytest

from civ_api import GameState, patch_runtime
from test_envoy_confirmation import EnvoyConn, review_state


@pytest.fixture(autouse=True)
def short_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .012)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


def refuse(conn, game, operation):
    reply = asyncio.run(getattr(game, operation)(3))
    assert conn.lua.eval("(reviews or 0)+#submissions") == 0
    assert reply.outcome["status"] == "not_submitted"
    assert not game.pending_action_summary


@pytest.mark.parametrize("change", [
    "met=false", "allowed=false",
    "Players[0]:GetInfluence().CanGiveInfluence=function() return false end",
    "Players[3].IsAlive=function() return false end",
    "tokens=2", "received[3]=3",
    "PlayerOperations.GIVE_INFLUENCE_TOKEN=false",
    "PlayerOperations.PARAM_PLAYER_ONE=false",
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
])
def test_reading_the_recipient_can_invalidate_prior_authorization(change):
    conn = EnvoyConn()
    conn.lua.execute("""
    local old=PlayerConfigurations[3].GetCivilizationTypeName
    PlayerConfigurations[3].GetCivilizationTypeName=function()
        if not in_core then """ + change + """ end
        return old()
    end
    """)
    refuse(conn, GameState(conn), "send_envoy")


@pytest.mark.parametrize("change", [
    "busy=true", "seed=321", "turn=42",
    "Game.GetWinningTeam=function()return 1 end",
    "blocker=0", "considered=true", "tokens=2",
    "EndTurnBlockingTypes.ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN=8;blocker=8",
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
])
def test_keep_does_not_clear_a_changed_reminder(change):
    conn, game = review_state("""
    Players[0]:GetInfluence().GetTokensToGive=function()
        local n=tokens
        if not in_core then """ + change + """ end
        return n
    end
    """)
    refuse(conn, game, "keep_envoys")


@pytest.mark.parametrize("operation,object_name,method", [
    ("keep_envoys", "Players[0]:GetInfluence()", "SetGivingTokensConsidered"),
    ("send_envoy", "UI", "RequestPlayerOperation"),
])
def test_invalid_native_result_never_proves_a_coincidental_delta(operation, object_name, method):
    conn, game = review_state(f"""
    local object={object_name}
    local submit=object.{method}
    object.{method}=function(...) submit(...);return 0 end
    """)
    for _ in range(2):
        reply = asyncio.run(getattr(game, operation)(3))
        assert "OUTCOME_UNKNOWN" in reply
        assert game.pending_action_summary
    assert conn.lua.eval("reviews+#submissions") == 1


@pytest.mark.parametrize("change", [
    "__civmcpEnvoy.targetCiv='CIVILIZATION_OTHER'",
    "PlayerConfigurations[3].GetCivilizationTypeName=function()return in_core and 'CIVILIZATION_CITYSTATE_3' or 'CIVILIZATION_OTHER' end",
    "local other='CIVILIZATION_OTHER';__civmcpEnvoyCore.targetCiv=other;PlayerConfigurations[3].GetCivilizationTypeName=function()return other end",
    "__civmcpEnvoy.tokens='3'", "__civmcpEnvoyCore.tokens='3'",
])
def test_receipt_must_still_identify_the_prepared_recipient_and_typed_baseline(change):
    conn = EnvoyConn()
    game = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.send_envoy(3))
    conn.lua.execute("applyEnvoy(3);" + change)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.send_envoy(3))
    assert game.pending_action_summary and conn.lua.eval("#submissions==1")


@pytest.mark.parametrize("change", [
    "EndTurnBlockingTypes.ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN=12;blocker=7",
    "Players[0]:GetInfluence().IsGivingTokensConsidered=function() busy=true;return true end",
    "Players[0]:GetInfluence().IsGivingTokensConsidered=function() turn=42;return true end",
    "Players[0]:GetInfluence().IsGivingTokensConsidered=function() blocker=7;return true end",
])
def test_keep_confirmation_still_refers_to_the_same_reminder(change):
    conn, game = review_state("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.keep_envoys(3))
    # Inject during the closing UI read, after GameCore supplied its balance.
    conn.lua.execute("considered=true;blocker=0;reads=0;" + change.replace(
        "function() ", "function() reads=reads+1;if reads%2==1 then return true end;"))

    assert "OUTCOME_UNKNOWN" in asyncio.run(game.keep_envoys(3))
    assert game.pending_action_summary and conn.lua.eval("reviews==1")


@pytest.mark.parametrize("value", ["'CIVILIZATION_'", "'CIVILIZATION_bad name'"])
def test_bad_recipient_key_is_refused_even_when_both_native_layers_agree(value):
    conn = EnvoyConn()
    conn.lua.execute("PlayerConfigurations[3].GetCivilizationTypeName=function() return "+value+" end")
    refuse(conn, GameState(conn), "send_envoy")


def test_keep_refusal_does_not_publish_a_positive_acknowledgement():
    conn, game = review_state("refused=true")
    result = asyncio.run(game.keep_envoys(3))
    assert "OUTCOME_UNKNOWN" in result and game.pending_action_summary
    assert result.outcome["data"]["acknowledged"] is False
