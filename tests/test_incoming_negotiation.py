"""Current incoming negotiations through GameState and native Lua 5.1 events."""
import asyncio
import pytest
from test_trade_progress import TradeConn, quick_trade
from civ_api import GameState
from civ_api import narrate

run = asyncio.run


class IncomingConn(TradeConn):
    def __init__(self):
        super().__init__()
        self.setup('''
sessions={[1]=71}; infos={[71]={FromPlayer=1,ToPlayer=0}};
ms_OtherPlayerID=1; ms_InitiatedByPlayerID=1;
g_LocalPlayer={GetID=function() return 0 end}; g_OtherPlayer={GetID=function() return 1 end};
controls["/InGame/DiplomacyDealView"].hidden=false;
controls["/InGame/DiplomacyActionView"].hidden=false;
controls["/InGame/DiplomacyActionView/ConversationContainer"].hidden=true;
ms_bIsDemand=false;DealAgreementTypes={OPEN_BORDERS=1,JOINT_WAR=2,ALLIANCE=3};accept_visible=true
Controls.AcceptDeal.IsHidden=function() return not accept_visible end
controls["/InGame/DiplomacyDealView/AcceptDeal"]=Controls.AcceptDeal
local out=DealManager.GetWorkingDeal(DealDirection.OUTGOING,0,1)
local peace=out:AddItemOfType(DealItemTypes.AGREEMENTS,0);peace:SetSubType(12);peace:SetDuration(9)
peace=out:AddItemOfType(DealItemTypes.AGREEMENTS,1);peace:SetSubType(12);peace:SetDuration(9)
local work=out:AddItemOfType(DealItemTypes.GREATWORK,1);work:SetValueType(83);work:SetAmount(1)
local gold=out:AddItemOfType(DealItemTypes.GOLD,1);gold:SetAmount(3)
local gpt=out:AddItemOfType(DealItemTypes.GOLD,1);gpt:SetAmount(2);gpt:SetDuration(30)
for i,item in ipairs(working_outgoing) do
 item.IsLocked=function() return false end; item.GetMaxAmount=function() return 500 end
end
working_incoming=working_outgoing
''')


def test_query_exposes_bound_original_current_and_acceptance_phase():
    state = GameState(IncomingConn())
    context = run(state.get_pending_deals())
    assert context.negotiation_fingerprint
    text = narrate.narrate_pending_deals(context)
    assert "ACCEPTABLE" in text
    assert "incoming_terms=" in text and "current_terms=" in text
    assert "9" in text and "+ Great Work (id=83)" in text


def test_manually_edited_draft_cannot_be_finally_accepted():
    conn = IncomingConn()
    conn.setup('DealManager.AreWorkingDealsEqual=function() return false end')
    state = GameState(conn)
    context = run(state.get_pending_deals())
    assert "EDITED_UNSENT" in narrate.narrate_diplomacy_sessions(run(state.get_diplomacy_sessions()))
    assert "NOT_ACCEPTABLE" in run(state.respond_to_deal(1, True))
    assert not list(conn.lua.globals().sent_actions.values())


@pytest.mark.parametrize('change', [
    'working_outgoing[4]:SetAmount(4)',
    'GameConfiguration.GetValue=function() return 99 end',
    'sessions={[1]=72};infos[72]={FromPlayer=1,ToPlayer=0}',
    'controls["/InGame/DiplomacyDealView"].hidden=true',
    'accept_visible=false',
])
def test_changed_quote_or_world_fails_without_native_submission(change):
    conn = IncomingConn()
    state = GameState(conn)
    quote = run(state.get_pending_deals())
    conn.setup(change)
    assert "NOT_SUBMITTED" in run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint, their_gold=100))
    assert not list(conn.lua.globals().sent_actions.values())


@pytest.mark.parametrize('edits', [{'our_gold': 10}, {'their_gold': 501}, {'their_gold': 0}, {'their_gold': True}, {'their_gold': 1.5}])
def test_unavailable_or_invalid_gold_does_not_mutate_any_terms(edits):
    conn = IncomingConn()
    state = GameState(conn)
    quote = run(state.get_pending_deals())
    assert "NOT_SUBMITTED" in run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint, **edits))
    assert not state.diplomacy_pending
    assert quote.negotiation_fingerprint == run(state.get_pending_deals()).negotiation_fingerprint
    assert not list(conn.lua.globals().sent_actions.values())


def test_equalize_returns_native_counter_without_acceptance(quick_trade):
    conn = IncomingConn()
    base_event = conn.response_event
    conn.response_event = lambda action: 'working_outgoing[4]:SetAmount(50);\n' + base_event(action)
    state = GameState(conn)
    quote = run(state.get_pending_deals())
    result = run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint, their_gold=100, mode='equalize'))
    assert "COUNTER_OFFER" in result and "not concluded" in result
    assert list(conn.lua.globals().sent_actions.values()) == [3]


@pytest.mark.parametrize("boundary", ["zero_finish", "zero_confirm_finish", "response", "finish"])
@pytest.mark.parametrize("native_seed", ["99", "nil", "0.5"])
def test_every_incoming_confirmation_boundary_preserves_observed_world(boundary, native_seed, quick_trade):
    conn = IncomingConn()
    if boundary.startswith("zero"):
        conn.setup('''
local original=DealManager.GetWorkingDeal
DealManager.GetWorkingDeal=function(...)
 local deal=original(...)
 deal.Validate=function() return working_outgoing[4]:GetAmount()==3 and 0 or -1 end
 return deal
end
''')
    state = GameState(conn)
    quote = run(state.get_pending_deals())
    execute = conn.execute_in_named_state
    if boundary == "zero_confirm_finish":
        async def lose_zero(name, source, timeout=5):
            rows = await execute(name, source, timeout)
            if "INCOMING|NOT_SUBMITTED|INVALID_TERMS" in rows:
                raise OSError("zero acknowledgement lost")
            return rows
        conn.execute_in_named_state = lose_zero
        assert "UNKNOWN" in run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint, their_gold=100))
    switched = False

    async def transient_world_at_native_boundary(name, source, timeout=5):
        nonlocal switched
        marker = 'print("TRADE_RESPONSE|KNOWN|' if boundary == "response" else 'print("INCOMING_FINISH|CONFIRMED")'
        if not switched and marker in source:
            switched = True
            conn.setup(f'GameConfiguration.GetValue=function() return {native_seed} end')
            rows = await execute(name, source, timeout)
            # The next native read already sees the old world. Only this
            # boundary's actual observation can preserve the foreign evidence.
            conn.setup('GameConfiguration.GetValue=function() return 7 end')
            return rows
        return await execute(name, source, timeout)

    conn.execute_in_named_state = transient_world_at_native_boundary
    assert "UNKNOWN" in run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint, their_gold=100))
    assert switched and state.diplomacy_pending
    result = run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint))
    if native_seed == "99":
        assert "world changed" in result and state.diplomacy_pending
    else:
        assert result.startswith("ERR:NOT_SUBMITTED|" if boundary.startswith("zero") else "WILLING|")
        assert not state.diplomacy_pending
    assert list(conn.lua.globals().sent_actions.values()) == ([] if boundary.startswith("zero") else [9])


@pytest.mark.parametrize("native_seed", ["99", "nil", "0.5"])
def test_unconfirmed_incoming_arm_preserves_world_evidence_and_never_sends(native_seed):
    conn = IncomingConn()
    state = GameState(conn)
    quote = run(state.get_pending_deals())
    execute = conn.execute_in_named_state

    async def transient_world_at_arm(name, source, timeout=5):
        if 'print("INCOMING|ARMED")' in source:
            conn.setup(f'GameConfiguration.GetValue=function() return {native_seed} end')
            rows = await execute(name, source, timeout)
            conn.setup('GameConfiguration.GetValue=function() return 7 end')
            return rows
        return await execute(name, source, timeout)

    conn.execute_in_named_state = transient_world_at_arm
    assert "UNKNOWN" in run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint, their_gold=100))
    result = run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint))
    assert "UNKNOWN" in result and state.diplomacy_pending
    assert ("world changed" in result) is (native_seed == "99")
    assert not list(conn.lua.globals().sent_actions.values())


def test_pending_turn_invalidation_during_evaluation_keeps_both_owners_pending(quick_trade):
    conn = IncomingConn()
    state = GameState(conn)
    state._pending_end_turn = True
    state._pending_end_turn_from = 78
    state._turn_progress.world = ("CIVILIZATION_SUMERIA", 7, 0)
    quote = run(state.get_pending_deals())
    conn.deliver_events = False
    assert "UNKNOWN" in run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint, their_gold=100))
    state._turn_progress.invalidate_scope()
    assert run(state.get_game_identity()) == ("sumeria", 7)
    conn.deliver_events = True
    assert "UNKNOWN" in run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint))
    assert state.turn_pending and state.diplomacy_pending
    assert state._pending_end_turn_from == 78
    assert list(conn.lua.globals().sent_actions.values()) == [9]


def test_numeric_native_resource_identity_is_explicit_in_report(quick_trade):
    conn = IncomingConn()
    conn.setup('''GameInfo={Resources={[9]={Name="Iron"}}};
local resource=DealManager.GetWorkingDeal(DealDirection.OUTGOING,0,1):AddItemOfType(DealItemTypes.RESOURCES,1)
resource:SetValueType(9);resource:SetAmount(5);resource:SetDuration(30)''')
    state = GameState(conn)
    quote = run(state.get_pending_deals())
    result = run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint))
    assert "Resource (id=9) x5 (30 turns)" in result


def test_turn_status_reports_incoming_event_without_confirming_or_resending(quick_trade):
    conn = IncomingConn()
    from lupa.lua51 import LuaError as NativeLuaError
    from civ_api import LuaError
    native_write = conn.execute_write

    async def native_transport(source, timeout=None):
        try:
            return await native_write(source)
        except NativeLuaError as exc:
            raise LuaError(str(exc)) from exc

    conn.execute_read = conn.execute_write = native_transport
    conn.setup('UI.GetInterfaceMode=function() return 1 end')
    conn.response_event = lambda sent: '''working_incoming=working_outgoing;
Events.DiplomacyStatement.Emit(1,0,{SessionID=71,StatementType="MAKE_DEAL",StatementSubType="NONE",FromPlayer=1,RespondingToDealAction=9,DealAction=5,ResponseType=7})'''
    state = GameState(conn)
    quote = run(state.get_pending_deals())
    assert "UNKNOWN" in run(state.negotiate_incoming_trade(1, quote.negotiation_fingerprint))
    result = run(state.get_turn_status())
    assert "expected_action=INSPECT(9)" in result
    assert "filter=ACCEPTED_EVENT" in result
    assert "subtype=NONE" in result and "deal_action=ADJUSTED(5)" in result
    assert "response_recorded=true" in result and "response_current=true" in result
    assert "incoming_evaluation_receipt: diagnostic_only=true" in result
    assert "INCOMING_RECEIPT|SENT" in result and "INCOMING_PROPOSAL|" in result
    assert state.diplomacy_pending
    assert list(conn.lua.globals().sent_actions.values()) == [9]


def test_same_incoming_terms_after_second_native_evaluation_need_new_review(quick_trade):
    conn = IncomingConn()
    state = GameState(conn)
    first = run(state.get_pending_deals()).negotiation_fingerprint
    assert run(state.get_pending_deals()).negotiation_fingerprint == first
    report = run(state.negotiate_incoming_trade(1, first))
    assert report.startswith("WILLING|")
    fresh = run(state.get_pending_deals()).negotiation_fingerprint
    assert fresh != first and f"fingerprint={fresh}" in report
    assert "TRADE_QUOTE_CHANGED" in run(state.respond_to_deal(1, True, first))
    assert "NOT_SUBMITTED" in run(state.negotiate_incoming_trade(1, first))
    assert conn.lua.eval("#sent_actions") == 1


def test_incoming_evaluation_is_neither_preview_nor_final(quick_trade):
    state = GameState(IncomingConn())
    fp = run(state.get_pending_deals()).negotiation_fingerprint
    report = run(state.negotiate_incoming_trade(1, fp))
    assert "Native trade response" in report and "not concluded" in report
    assert "Preview" not in report


def test_same_terms_changed_between_review_and_arm_cannot_be_submitted(quick_trade):
    class Race(IncomingConn):
        async def execute_in_named_state(self, name, source, timeout=5):
            if 'print("INCOMING|ARMED")' in source:
                self.setup(self.response_event(9))
            return await super().execute_in_named_state(name, source, timeout)
    conn = Race()
    state = GameState(conn)
    fp = run(state.get_pending_deals()).negotiation_fingerprint
    result = run(state.respond_to_deal(1, True, fp))
    assert "NOT_SUBMITTED" in result
    assert conn.lua.eval("#sent_actions") == 0


def test_incoming_validation_cannot_sign_pre_validation_terms():
    conn = IncomingConn()
    conn.setup('''
local get=DealManager.GetWorkingDeal
DealManager.GetWorkingDeal=function(direction)
 local d=get(direction)
 d.Validate=function() working_outgoing[4]:SetAmount(42); return DealValidationResult.VALID end
 return d
end
''')
    quote = run(GameState(conn).get_pending_deals())
    assert not quote.negotiation_fingerprint
    assert conn.lua.eval("#sent_actions") == 0
