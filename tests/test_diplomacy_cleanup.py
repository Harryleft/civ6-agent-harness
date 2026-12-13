"""Native diplomacy Close pairs event ownership without diplomatic responses."""
import asyncio
import pytest
from lupa.lua51 import LuaRuntime
from civ_api import DiplomacyViewCleanup


class NativeDiplomacy:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows, self.calls = [], []
        self.lose_reply = False
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
me, queued, pending, open_sid, hidden, initialized, locks, closes, responses = 0, false, false, -1, true, true, 1, 0, 0
world_seed=7
GameConfiguration={GetValue=function() return world_seed end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}}
Game={GetLocalPlayer=function() return me end}
Players={[0]={},[1]={}}
DiplomacyManager={FindOpenSessionID=function() return open_sid end,
 HasQueuedSession=function() return queued end,
 AddResponse=function() responses=responses+1 end,
 CloseSession=function() responses=responses+1 end}
DealManager={HasPendingDeal=function() return pending end}
ContextPtr={GetID=function() return "DiplomacyActionView" end, IsHidden=function() return hidden end}
UI={IsProcessingMessages=function() return false end}
function Close()
 closes=closes+1
 if initialized then locks=locks-1; initialized=false end
 hidden=true
end
''')

    async def execute_in_named_state(self, name, source, timeout=5):
        assert name == "DiplomacyActionView"
        self.calls.append(source)
        self.rows.clear()
        self.lua.execute(source)
        if self.lose_reply:
            self.lose_reply = False
            raise TimeoutError("native response lost")
        return [row for row in self.rows if row != "---END---"]


@pytest.mark.parametrize("setup", ["open_sid=71", "queued=true", "pending=true", "DealManager.HasPendingDeal=nil"])
def test_current_or_unknown_diplomacy_is_not_force_closed(setup):
    conn = NativeDiplomacy()
    conn.lua.execute(setup)
    result = asyncio.run(DiplomacyViewCleanup().close(conn))
    assert result.status == "not_submitted"
    assert conn.lua.globals().locks == 1 and conn.lua.globals().closes == 0
    assert conn.lua.globals().responses == 0


def test_observed_identity_change_latches_cleanup_unknown_until_replacement():
    conn = NativeDiplomacy()
    cleanup = DiplomacyViewCleanup()
    conn.lose_reply = True
    assert asyncio.run(cleanup.close(conn)).status == "unknown"
    cleanup.invalidate_scope()
    assert asyncio.run(cleanup.close(conn)).status == "unknown"
    assert len(conn.calls) == 1 and cleanup.pending


def test_hidden_empty_view_without_this_nonce_cannot_confirm_unknown_close():
    conn = NativeDiplomacy()
    original = conn.execute_in_named_state
    async def lose_before_dispatch(*args, **kwargs):
        raise TimeoutError("dispatch outcome unknown")
    conn.execute_in_named_state = lose_before_dispatch
    cleanup = DiplomacyViewCleanup()
    assert asyncio.run(cleanup.close(conn)).status == "unknown"
    conn.execute_in_named_state = original
    assert asyncio.run(cleanup.close(conn)).status == "unknown"
    assert cleanup.pending and conn.lua.globals().closes == 0
    assert conn.lua.globals().hidden and conn.lua.globals().locks == 1


class CancelledTradeConn(NativeDiplomacy):
    def __init__(self):
        super().__init__()
        self.proposals = 0
        self.cancel_close_reply = True

    async def execute_write(self, source):
        if "DealManager.SendWorkingDeal" in source:
            self.proposals += 1
            if "EQUALIZE" in source:
                return ["CIV|1|Canada", "PROPOSED_ITEMS", "ITEM|US|GOLD|20|0||", "AI_COUNTER", "ITEM|THEM|GOLD|10|30||"]
            return ["OK:ACCEPTED|Trade accepted with Canada"]
        if "DIPLOMACY_VIEW_PRESENT" in source:
            return ["DIPLOMACY_VIEW_PRESENT"]
        if "INFORMATION_POPUPS" in source:
            return ["INFORMATION_POPUPS|DONE"]
        raise AssertionError("Unexpected game boundary call")

    async def execute_in_named_state(self, name, source, timeout=5):
        rows = await super().execute_in_named_state(name, source, timeout)
        if self.cancel_close_reply:
            self.cancel_close_reply = False
            raise asyncio.CancelledError()
        return rows


@pytest.mark.parametrize("entry", ["propose_trade", "test_trade"])
def test_unrelated_dismiss_cancel_only_confirms_cleanup_before_any_new_trade(entry):
    from civ_api import GameState
    async def scenario():
        conn = CancelledTradeConn()
        state = GameState(conn)
        with pytest.raises(asyncio.CancelledError):
            await state.dismiss_popup()
        result = await getattr(state, entry)(1, [], [])
        assert "No new trade submitted" in result and "cleanup confirmed" in result
        assert conn.proposals == 0 and conn.lua.globals().closes == 1
    asyncio.run(scenario())


def test_unconfirmed_unrelated_cleanup_keeps_gameplay_save_and_turn_gates():
    from civ_api import GameState
    async def scenario():
        conn = CancelledTradeConn()
        state = GameState(conn)
        with pytest.raises(asyncio.CancelledError):
            await state.dismiss_popup()
        assert state.diplomacy_pending
        for operation in (state.end_turn, lambda: state.save_game("cleanup_gate"),
                          lambda: state.reload_game_save("checkpoint")):
            assert "OUTCOME_UNKNOWN" in await operation()
        assert conn.lua.globals().closes == 1 and conn.proposals == 0
        assert "Dismissed: DiplomacyActionView (native Close)" == await state.dismiss_popup()
        assert not state.diplomacy_pending
    asyncio.run(scenario())


@pytest.mark.parametrize("setup", [
    "open_sid=0/0", "open_sid=-2", "open_sid=-0.5", "world_seed=7.25", "world_seed=math.huge",
    "PlayerConfigurations[0].GetCivilizationTypeName=function() return '' end",
    "Players[64]=Players[0];PlayerConfigurations[64]=PlayerConfigurations[0];me=64",
    "Players[0.5]=Players[0];PlayerConfigurations[0.5]=PlayerConfigurations[0];me=0.5",
])
def test_invalid_diplomacy_scope_or_session_never_enters_close(setup):
    conn = NativeDiplomacy()
    conn.lua.execute(setup)
    result = asyncio.run(DiplomacyViewCleanup().close(conn))
    assert result.status == "not_submitted"
    assert conn.lua.globals().closes == 0


@pytest.mark.parametrize("effect", [
    "world_seed=8", "return false", "__civmcp_diplo_close={token='other',scope='x'}",
    "ContextPtr.GetID=function()return 'Other' end",
])
def test_changed_world_or_replaced_callback_cannot_be_confirmed(effect):
    conn = NativeDiplomacy()
    conn.lua.execute("local close=Close;function Close() close(); " + effect + " end")
    cleanup = DiplomacyViewCleanup()
    assert asyncio.run(cleanup.close(conn)).status == "unknown"
    conn.lua.execute("world_seed=7;ContextPtr.GetID=function()return 'DiplomacyActionView' end")
    assert asyncio.run(cleanup.close(conn)).status == "unknown"
    assert cleanup.pending and conn.lua.globals().closes == 1


def test_previous_close_receipt_does_not_retire_a_new_request():
    conn = NativeDiplomacy()
    cleanup = DiplomacyViewCleanup()
    assert asyncio.run(cleanup.close(conn)).status == "confirmed"
    stale = list(conn.rows)
    async def delayed(*args):
        return stale
    conn.execute_in_named_state = delayed
    assert asyncio.run(cleanup.close(conn)).status == "unknown"
    assert cleanup.pending and conn.lua.globals().closes == 1


@pytest.mark.parametrize("damage", ["hidden", "processing", "extra", "unexpected_refusal"])
def test_invalid_native_close_receipt_preserves_original_request(damage):
    conn = NativeDiplomacy()
    cleanup = DiplomacyViewCleanup()
    execute = conn.execute_in_named_state
    async def corrupt(*args):
        line, = await execute(*args)
        if damage == "hidden":
            line = line.replace("hidden=true", "hidden=false")
        elif damage == "processing":
            line = line.replace("ui_processing=false", "ui_processing=true")
        elif damage == "extra":
            line += "|stale"
        else:
            line = line.replace("CONFIRMED", "NOT_SUBMITTED")
        return [line]
    conn.execute_in_named_state = corrupt
    assert asyncio.run(cleanup.close(conn)).status == "unknown"
    conn.execute_in_named_state = execute
    assert asyncio.run(cleanup.close(conn)).status == "confirmed"
    assert not cleanup.pending and conn.lua.globals().closes == 1
