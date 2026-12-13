"""Real MCP/GameState/generated Lua; only native game and transport are simulated."""
from civ_api import patch_runtime
import asyncio

import pytest
from civ_api import GameState
from test_unit_readiness import ReadyConn


class EnvoyConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.lua.execute('''
Game.GetWinningTeam=function()return -1 end
GameConfiguration.IsPaused=function() return false end
Players[0].IsTurnActive=function() return true end
tokens, allowed, met, bonus = 3, true, true, 1
GameConfiguration.GetValue=function() return in_core and core_seed or seed end
received = {[3]=2,[4]=0}
Players[0].IsAlive=function() return true end
Players[0].IsMajor=function() return true end
GameInfo.Leaders={}

local influence = {
 GetTokensToGive=function() return cache_lag and not in_core and uiTokens or tokens end,
 CanGiveInfluence=function() assert(not in_core,"UI-only eligibility API");return true end,
 CanGiveTokensToPlayer=function() assert(not in_core,"UI-only eligibility API");return allowed end,
}
Players[0].GetInfluence=function() return influence end
Players[0].GetDiplomacy=function() return {HasMet=function() return met end} end
for _,id in ipairs({3,4}) do
 local target=id
 Players[target]={IsAlive=function() return true end,IsMajor=function() return false end,
  IsBarbarian=function() return false end,
  GetInfluence=function() return {CanReceiveInfluence=function() return true end,GetSuzerain=function() return -1 end,
   GetTokensReceived=function(_,owner) assert(owner==0);return cache_lag and not in_core and uiReceived[target] or received[target] end} end}
 PlayerConfigurations[target]={GetPlayerName=function() return 'Kabul' end,GetLeaderTypeName=function() return '' end,
  GetCivilizationTypeName=function() return 'CIVILIZATION_CITYSTATE_'..target end}
end
Locale={Lookup=function(s) return s end}
PlayerOperations={PARAM_PLAYER_ONE=75700508,PARAM_FLAGS='flags',GIVE_INFLUENCE_TOKEN=7}
function applyEnvoy(id) tokens=tokens-1;received[id]=received[id]+bonus end
UI.RequestPlayerOperation=function(owner,op,params)
 assert(owner==0 and op==7)
 table.insert(submissions,params[75700508])
 if not deferred then applyEnvoy(params[75700508]) end
 if fail_request then error('native failure after entry') end
end
''')

    async def execute_read(self, code):
        ui = self.lua.globals().UI
        self.lua.globals().UI = None
        self.lua.execute('in_core=true')
        try:
            return await super().execute_write(code)
        finally:
            self.lua.execute('in_core=false')
            self.lua.globals().UI = ui

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions') > before:
            self.lose_reply = False
            raise OSError('native request ran; response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize('change', [
    '__civmcpEnvoy=nil', '__civmcpEnvoy.token="other"', '__civmcpEnvoy.target=4',
    '__civmcpEnvoy.returned=false', 'busy=true', 'busy=nil', 'seed=99', 'turn=42',
    'Players[3]=nil', 'received[3]=nil',
    'PlayerConfigurations[3].GetCivilizationTypeName=function() return "OTHER" end',
    'Game.GetLocalPlayer=function() return 1 end;PlayerConfigurations[1]=PlayerConfigurations[0]',
])
def test_missing_receipt_scope_or_facts_never_release_pending(change):
    conn = EnvoyConn(); state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.send_envoy(3))
    conn.lua.execute('applyEnvoy(3);'+change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.send_envoy(3))
    assert state.pending_action_kind == 'envoy'
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('setup', [
    'tokens=0', 'tokens=nil', 'allowed=false', 'allowed=nil', 'met=false',
    'busy=true', 'busy=nil', 'Players[3]=nil',
    'Players[3].IsMajor=function() return true end',
    'Players[3].IsAlive=function() return false end',
    'Players[3].IsBarbarian=function() return true end',
    'UI.RequestPlayerOperation=nil', 'PlayerOperations.GIVE_INFLUENCE_TOKEN=nil',
    'received[3]=-1', '__civmcpEnvoy="invalid"',
])
def test_refusal_is_pre_submission_and_does_not_leave_pending(setup):
    conn = EnvoyConn(); state = GameState(conn); conn.lua.execute(setup)
    assert asyncio.run(state.send_envoy(3)).startswith('Error: ENVOY_REFUSED|')
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 0


def test_city_state_readback_uses_engine_counts_when_ui_cache_is_stale():
    conn = EnvoyConn(); state = GameState(conn)
    conn.lua.execute("cache_lag=true;uiTokens=3;uiReceived={[3]=2,[4]=0}")
    assert asyncio.run(state.send_envoy(3)).startswith("ENVOY_SENT|")
    status = asyncio.run(state.get_city_states())
    assert status.tokens_available == 2
    assert next(city for city in status.city_states if city.player_id == 3).effective_envoys == 3
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("context", ["write", "read"])
@pytest.mark.parametrize("damage", ["drop", "repeat", "truncate", "negative"])
def test_city_state_listing_rejects_corrupt_observations(context, damage):
    class Corrupted(EnvoyConn):
        def change(self, rows, where):
            if where != context or not any(r.startswith("CS|") for r in rows):
                return rows
            row = next(r for r in rows if r.startswith("CS|3|"))
            other = [r for r in rows if r != row]
            if damage == "drop":
                return other
            if damage == "repeat":
                return rows + [row]
            fields = row.split("|")
            fields[4] = "-2"
            return [r if r != row else row.rsplit("|", 1)[0] if damage == "truncate"
                    else "|".join(fields) for r in rows]

        async def execute_write(self, code):
            return self.change(await super().execute_write(code), "write")

        async def execute_read(self, code):
            return self.change(await super().execute_read(code), "read")

    with pytest.raises(ValueError):
        asyncio.run(GameState(Corrupted()).get_city_states())


def test_missing_ui_eligibility_does_not_manufacture_a_native_refusal():
    from civ_api import narrate_city_states

    conn = EnvoyConn()
    conn.lua.execute("allowed=nil")
    status = asyncio.run(GameState(conn).get_city_states())
    assert all(c.can_send_envoy is None for c in status.city_states)
    text = narrate_city_states(status)
    assert "eligibility unknown" in text and "Use send_envoy" not in text


def test_stale_empty_ui_cannot_prove_ineligibility_with_positive_core_balance():
    conn = EnvoyConn()
    conn.lua.execute("cache_lag=true;uiTokens=0;uiReceived={[3]=2,[4]=0}")
    status = asyncio.run(GameState(conn).get_city_states())
    assert status.tokens_available == 3
    assert all(c.can_send_envoy is None for c in status.city_states)


def test_bonus_influence_is_not_a_second_spent_token():
    from civ_api import narrate_city_states

    conn = EnvoyConn()
    conn.lua.execute("bonus=2")
    state = GameState(conn)
    receipt = asyncio.run(state.send_envoy(3))
    assert "spent:1|effective_envoys:2->4" in receipt
    status = asyncio.run(state.get_city_states())
    assert status.tokens_available == 2
    assert "4 effective envoys" in narrate_city_states(status)


@pytest.mark.parametrize('token_count,expected', [(2, [None, None]), (3, [None, True])])
def test_positive_but_stale_ui_does_not_authorize_sending(token_count, expected):
    conn = EnvoyConn()
    conn.lua.execute(f'cache_lag=true;uiTokens={token_count};uiReceived={{[3]=1,[4]=0}}')
    status = asyncio.run(GameState(conn).get_city_states())
    assert status.tokens_available == 3
    assert [c.can_send_envoy for c in status.city_states] == expected


def test_false_envoy_request_is_not_proved_by_a_coinciding_delta():
    conn = EnvoyConn()
    conn.lua.execute("""
    UI.RequestPlayerOperation=function(owner,op,params)
        table.insert(submissions,params[75700508])
        applyEnvoy(params[75700508])
        return false
    end
    """)
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.send_envoy(3))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.send_envoy(3))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('extra', ['ENVOY_OBSERVED|busy', 'ENVOY_CORE_COUNTS|wrong', 'ERR:ENVOY_REFUSED|stale'])
def test_conflicting_envoy_evidence_does_not_retire_the_request(extra):
    class Ambiguous(EnvoyConn):
        async def execute_read(self, code):
            rows = await super().execute_read(code)
            if any(r.startswith('ENVOY_CONFIRMED|') for r in rows):
                return rows + [extra]
            return rows
    conn = Ambiguous()
    game = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.send_envoy(3))
    assert game.pending_action_kind == 'envoy' and conn.lua.eval('#submissions') == 1


def review_state(setup=""):
    conn = EnvoyConn()
    conn.lua.execute("""
considered=false; blocker=7; reviews=0
EndTurnBlockingTypes={ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN=7,NO_ENDTURN_BLOCKING=0}
NotificationManager={GetFirstEndTurnBlocking=function(m) assert(m==0);return blocker end}
local i=Players[0]:GetInfluence()
i.IsGivingTokensConsidered=function() return considered end
i.SetGivingTokensConsidered=function(_,v)
 assert(not in_core and v==true)
 reviews=reviews+1
 if not deferred then considered=true;blocker=0 end
 if refused then return false end
end
""" + setup)
    return conn, GameState(conn)


@pytest.mark.parametrize("setup", [
    "blocker=0", "blocker=nil", "blocker=8", "considered=true", "considered=nil",
    "tokens=2", "tokens=0", "busy=true", "busy=nil", "core_seed=9000",
    "cache_lag=true;uiTokens=2", "cache_lag=true;uiTokens=3;tokens=2",
    "Players[0]:GetInfluence().SetGivingTokensConsidered=nil",
])
def test_keep_envoys_refuses_stale_or_unrelated_review(setup):
    conn, game = review_state(setup)
    assert "KEEP_ENVOYS_REFUSED" in asyncio.run(game.keep_envoys(3))
    assert game.pending_action_summary is None
    assert conn.lua.eval("reviews+#submissions") == 0


def test_keep_envoys_checks_native_balance_without_spending_or_repeating():
    conn, game = review_state()
    assert asyncio.run(game.keep_envoys(3)) == "ENVOYS_KEPT|remaining:3|spent:0"
    assert conn.lua.eval("considered and tokens==3 and reviews==1 and #submissions==0")
    assert "KEEP_ENVOYS_REFUSED" in asyncio.run(game.keep_envoys(3))
    assert conn.lua.eval("reviews")==1


@pytest.mark.parametrize("tamper", [
    "blocker=7", "blocker=nil", "considered=false", "tokens=2",
    "cache_lag=true;uiTokens=3;tokens=2", "turn=42", "core_seed=9000",
    "__civmcpKeepEnvoys=nil", "__civmcpKeepEnvoys.token='stale'",
])
def test_unverified_keep_never_reissues_or_unlocks_other_envoy_actions(tamper):
    conn, game = review_state("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.keep_envoys(3))
    conn.lua.execute("considered=true;blocker=0;" + tamper)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.keep_envoys(3))
    assert game.pending_action_summary
    assert conn.lua.eval("reviews==1 and #submissions==0")


def test_keep_envoys_late_native_review_confirms_original_request_only():
    conn, game = review_state("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.keep_envoys(3))
    conn.lua.execute("considered=true;blocker=0")
    assert asyncio.run(game.keep_envoys(3)) == "ENVOYS_KEPT|remaining:3|spent:0"
    assert game.pending_action_summary is None and conn.lua.eval("reviews")==1


def test_keep_envoys_explicit_false_cannot_confirm_even_if_state_changed():
    conn, game = review_state("refused=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.keep_envoys(3))
    assert game.pending_action_summary and conn.lua.eval("reviews")==1


@pytest.mark.parametrize("operation,value", [("keep_envoys", 2), ("keep_envoys", 0), ("send_envoy", 6)])
def test_envoy_preflight_discloses_that_no_native_request_was_sent(operation, value):
    conn, game = review_state()
    refusal = asyncio.run(getattr(game, operation)(value))
    assert refusal.outcome["status"] == "not_submitted"
    assert refusal.outcome["data"]["submitted"] is False
    assert not game.pending_action_summary and conn.lua.eval("reviews+#submissions")==0


@pytest.mark.parametrize("change", [
    "Players[3].IsAlive=function() return false end",
    "Players[3].IsMajor=function() return true end",
    "Players[3].IsBarbarian=function() return true end",
    "Players[3].GetInfluence=function()return {CanReceiveInfluence=function() return false end} end",
])
def test_recipient_must_still_be_a_city_state_when_sending(change):
    class Changed(EnvoyConn):
        async def execute_write(self, code):
            if "OK:ENVOY_REQUESTED" in code:
                self.lua.execute(change)
            return await super().execute_write(code)

    conn = Changed()
    state = GameState(conn)
    result = asyncio.run(state.send_envoy(3))
    assert conn.lua.eval("#submissions") == 0
    assert "ENVOY_REFUSED" in result and state.pending_action_summary is None


@pytest.mark.parametrize("terminal", [
    "Game.GetWinningTeam=function()return 2 end",
    "Players[0].IsAlive=function()return false end",
])
def test_terminal_envoy_report_keeps_balance_without_offering_actions(terminal):
    from civ_api import narrate_city_states
    conn, state = review_state(terminal)
    status = asyncio.run(state.get_city_states())
    assert status.tokens_available == 3 and len(status.city_states) == 2
    assert all(c.can_send_envoy is False for c in status.city_states)
    text = narrate_city_states(status)
    assert "GAME OVER" in text and "city-state keep" not in text and "send_envoy" not in text


@pytest.mark.parametrize("terminal", [
    "Game.GetWinningTeam=function()return 2 end",
    "Players[0].IsAlive=function()return false end",
    "Game.GetWinningTeam=function()return false end",
])
@pytest.mark.parametrize("action", ["send_envoy", "keep_envoys"])
def test_envoy_write_rechecks_terminal_state_even_with_positive_native_permission(action, terminal):
    conn, state = review_state()
    asyncio.run(state.get_city_states())
    conn.lua.execute(terminal)
    result = asyncio.run(getattr(state, action)(3))
    assert "REFUSED" in result and state.pending_action_summary is None
    assert conn.lua.eval("reviews+#submissions") == 0


def test_terminal_transition_during_core_balance_read_closes_ui_permissions():
    class LateOutcome(EnvoyConn):
        async def execute_read(self, code):
            rows = await super().execute_read(code)
            self.lua.execute('Game.GetWinningTeam=function() return 2 end')
            return rows

    status = asyncio.run(GameState(LateOutcome()).get_city_states())
    assert status.game_over and status.tokens_available == 3
    assert all(c.can_send_envoy is False for c in status.city_states)


@pytest.mark.parametrize("tokens_ui,influence_ui", [(2, 2), (3, 1)])
def test_stale_envoy_display_cannot_be_used_to_issue_a_request(tokens_ui, influence_ui):
    conn = EnvoyConn()
    conn.lua.execute(f"cache_lag=true;uiTokens={tokens_ui};uiReceived={{[3]={influence_ui},[4]=0}}")
    game = GameState(conn)
    assert asyncio.run(game.get_city_states()).city_states[0].can_send_envoy is None
    result = asyncio.run(game.send_envoy(3))
    assert "ENVOY_REFUSED" in result and game.pending_action_summary is None
    assert conn.lua.eval("tokens==3 and received[3]==2 and #submissions==0")


def test_keep_cannot_use_string_core_balance_even_with_matching_ui():
    conn, game = review_state("cache_lag=true;uiTokens=3;tokens='3'")
    assert "KEEP_ENVOYS_REFUSED" in asyncio.run(game.keep_envoys(3))
    assert conn.lua.eval("reviews==0 and not considered")


@pytest.mark.parametrize("change", [
    "Game.GetWinningTeam=function()return 1 end", "turn=turn+1", "busy=true",
    "Players[3].IsAlive=function()return false end",
])
def test_envoy_revalidates_after_permission_callback(change):
    conn = EnvoyConn()
    conn.lua.execute("Players[0]:GetInfluence().CanGiveTokensToPlayer=function() " + change + ";return true end")
    state = GameState(conn)
    result = asyncio.run(state.send_envoy(3))
    assert "ENVOY_REFUSED" in result and state.pending_action_summary is None
    assert conn.lua.eval("#submissions==0 and tokens==3")


def test_core_identity_change_inside_envoy_count_read_cannot_prove_delivery():
    conn = EnvoyConn()
    conn.lua.execute("""
local get=Players[3].GetInfluence
Players[3].GetInfluence=function()
 local r=get()
 local original=r.GetTokensReceived
 r.GetTokensReceived=function(...)
  if in_core and #submissions>0 then core_seed=9876 end
  return original(...)
 end
 return r
end
""")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.send_envoy(3))
    assert state.pending_action_summary and conn.lua.eval("#submissions==1")
