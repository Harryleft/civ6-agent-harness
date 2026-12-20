"""Real GameState and Lua 5.1 with deferred native diplomacy event delivery."""
import asyncio
from copy import deepcopy
import pytest
from test_diplomacy_context_lua import DiplomacyConn
from civ_api import GameState


class AsyncDiplomacyConn(DiplomacyConn):
    def __init__(self):
        super().__init__()
        self.setup('''
GameConfiguration={GetValue=function() return 7 end}
PlayerConfigurations[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}
Game.GetCurrentGameTurn=function() return 78 end
Players[1].IsHuman=function() return false end
Players[2].IsHuman=function() return false end
local function event()
 local listeners={}
 return {Add=function(fn) listeners[fn]=true end, Remove=function(fn) listeners[fn]=nil end,
         Emit=function(...) for fn in pairs(listeners) do fn(...) end end}
end
Events.DiplomacyStatement=event(); Events.DiplomacySessionClosed=event(); Events.DiplomacyIncomingDeal=event()
DiplomacyManager.GetKeyName=function(key) return key end
DiplomacyManager.HasQueuedSession=function() return false end
DealManager.HasPendingDeal=function() return false end
GetStatementMood=function(_, mood) return mood end
native_selections={{Key="CHOICE_POSITIVE"},{Key="CHOICE_NEGATIVE"}}
local handler={ExtractStatement=function() return {Selections=native_selections} end,
 RemoveInvalidSelections=function() end}
handler.OnSelectionButtonClicked=function(key)
 if key=="CHOICE_EXIT" then DiplomacyManager.CloseSession(71); infos[71]=nil
 else DiplomacyManager.AddResponse(71,0,key) end
end
GetStatementHandler=function() return handler end
local original=ContextPtr
ContextPtr.GetID=function() return "DiplomacyActionView" end
ContextPtr.IsHidden=function() return controls["/InGame/DiplomacyActionView"].hidden end
''')

    async def execute_in_named_state(self, name, source, timeout=5):
        assert name in {"DiplomacyActionView", "DiplomacyDealView"}
        return await self.execute_write(source)

    def statement(self, subtype="INITIAL"):
        self.setup('''Events.DiplomacyStatement.Emit(1,0,{SessionID=71,StatementType="MAKE_DEAL",
 StatementSubType="''' + subtype + '''",FromPlayer=1,FromPlayerMood=0,Initiator=0,
 RespondingToDealAction=0,DealAction=0,ResponseType=1})''')


class TradeConn(AsyncDiplomacyConn):
    def __init__(self):
        super().__init__()
        self.queue = []
        self.deliver_events = True
        self.lua.globals().queue_open = lambda: self.queue.append(self.open_event())
        self.lua.globals().queue_response = lambda action: self.queue.append(self.response_event(int(action)))
        self.lua.globals().queue_close = lambda sid: self.queue.append(f'sessions={{}}; controls["/InGame/DiplomacyDealView"].hidden=true; Events.DiplomacySessionClosed.Emit({int(sid)})')
        self.setup('''
sessions={}; infos={}; requests=0; inspect_count=0; close_callbacks=0; sent_actions={}; pending=false
working_outgoing={}; working_incoming={}
controls["/InGame/DiplomacyActionView"].hidden=true
local function item(kind,owner)
 local value={kind=kind,owner=owner,amount=0,duration=0,value=-1,subtype=-1}
 value.GetFromPlayerID=function(self) return self.owner end; value.GetType=function(self) return self.kind end
 value.GetValueType=function(self) return self.value end; value.GetSubType=function(self) return self.subtype end
 value.GetAmount=function(self) return self.amount end; value.GetDuration=function(self) return self.duration end
 value.GetValueTypeID=function() return "" end; value.GetSubTypeID=function() return "" end
 value.SetAmount=function(self,n) self.amount=n end; value.SetDuration=function(self,n) self.duration=n end
 value.SetValueType=function(self,n) self.value=n end; value.SetSubType=function(self,n) self.subtype=n end
 value.SetParameterValue=function(self,key,n) self.parameters=self.parameters or {};self.parameters[key]=n end
 value.GetParameterValue=function(self,key) return self.parameters and self.parameters[key] end
 return value
end
function dealFor(direction)
 local function entries() return direction==DealDirection.OUTGOING and working_outgoing or working_incoming end
 return {GetItemCount=function() return #entries() end, IsValid=function() return true end, Validate=function() return 0 end,
 Items=function() local n=0; return function() n=n+1; return entries()[n] end end,
 AddItemOfType=function(_,kind,owner) local value=item(kind,owner); table.insert(entries(),value); return value end}
end
DealManager.GetWorkingDeal=function(direction) return dealFor(direction) end
function moneyChoices(owner,other,kind,deal)
 assert(owner==1-other and deal:GetItemCount()>=0)
 if kind==DealItemTypes.GOLD then
  return {{Type=kind,Duration=0,IsValid=true,MaxAmount=owner==0 and 238 or 661},
          {Type=kind,Duration=30,IsValid=true,MaxAmount=owner==0 and 4 or 181}}
 end
 assert(kind==DealItemTypes.FAVOR)
 return {{Type=kind,Duration=0,IsValid=true,MaxAmount=owner==0 and 86 or 52}}
end
DealManager.GetPossibleDealItems=moneyChoices
DealManager.ClearWorkingDeal=function(direction) if direction==DealDirection.OUTGOING then working_outgoing={} end end
DealManager.HasPendingDeal=function() return pending end
DealManager.SendWorkingDeal=function(action) sent_items=working_outgoing; table.insert(sent_actions,action); if action==9 then inspect_count=inspect_count+1 end; queue_response(action) end
DealManager.AreWorkingDealsEqual=function() return true end
DealProposalAction={ACCEPTED=1,REJECTED=2,EQUALIZE=3,PROPOSED=4,ADJUSTED=5,PENDING=6,EQUALIZE_FAILED=7,INSPECT=9}
DealValidationResult={VALID=0}
DiplomacyManager.RequestSession=function() requests=requests+1; queue_open() end
DiplomacyManager.CloseSession=function(sid) table.insert(mutations,"close"); queue_close(sid) end
ContextPtr.IsHidden=function() return controls["/InGame/"..context_name].hidden end
ContextPtr.GetID=function() return context_name end
controls["/InGame/DiplomacyDealView"].hidden=true
UI={IsProcessingMessages=function() return false end}
Controls={AcceptDeal={IsHidden=function() return false end,IsDisabled=function() return false end}}
function Close() close_callbacks=close_callbacks+1; controls["/InGame/DiplomacyActionView"].hidden=true end
function OnRefuseDeal() DiplomacyManager.CloseSession(71) end
function OnProposeOrAcceptDeal() DealManager.SendWorkingDeal(DealProposalAction.ACCEPTED,0,1) end
function nativeAutoInspect()
 local pDeal=DealManager.GetWorkingDeal(DealDirection.OUTGOING,0,1)
 pDeal:Validate()
 if pDeal:IsValid() and not DealManager.HasPendingDeal(0,1) and pDeal:GetItemCount()>0 then
  DealManager.SendWorkingDeal(DealProposalAction.INSPECT,0,1)
 end
end
''')

    def open_event(self):
        return '''sessions={[1]=71}; infos={[71]={FromPlayer=0,ToPlayer=1}};
ms_OtherPlayerID=1; ms_InitiatedByPlayerID=0; g_LocalPlayer={GetID=function() return 0 end};g_OtherPlayer={GetID=function() return 1 end};
controls["/InGame/DiplomacyActionView"].hidden=false;controls["/InGame/DiplomacyDealView"].hidden=false;
controls["/InGame/DiplomacyActionView/ConversationContainer"].hidden=true;nativeAutoInspect();
Events.DiplomacyStatement.Emit(0,1,{SessionID=71,StatementType="MAKE_DEAL",StatementSubType="NONE",FromPlayer=0,FromPlayerMood=0,Initiator=0,RespondingToDealAction=0,DealAction=0,ResponseType=1})'''

    def response_is_final(self, action):
        return action in (1, 4)

    def response_event(self, action):
        final = self.response_is_final(action)
        subtype="HUMAN_ACCEPT_DEAL" if action==1 else "AI_ACCEPT_DEAL"
        responding=0 if action==1 else action
        incoming_action=0 if action==1 else 1
        return '''working_incoming=working_outgoing;
''' + ('controls["/InGame/DiplomacyDealView"].hidden=true; controls["/InGame/DiplomacyActionView/ConversationContainer"].hidden=false; native_selections={{Key="CHOICE_EXIT"}};\n' if final else '') + f'''Events.DiplomacyStatement.Emit(1,0,{{SessionID=71,StatementType="MAKE_DEAL",StatementSubType="{subtype}",FromPlayer=1,FromPlayerMood=0,Initiator=0,RespondingToDealAction={responding},DealAction={incoming_action},ResponseType=1}})'''

    async def execute_in_named_state(self, name, source, timeout=5):
        if self.deliver_events and self.queue:
            self.setup(self.queue.pop(0))
        self.lua.globals().context_name = name
        return await super().execute_in_named_state(name, source, timeout)


@pytest.fixture
def quick_trade(monkeypatch):
    from civ_api import diplomacy
    monkeypatch.setattr(diplomacy, "TRADE_CONFIRM_SECONDS", .04)
    monkeypatch.setattr(diplomacy, "TRADE_POLL_SECONDS", .001)


@pytest.mark.parametrize("phase", ["DIALOGUE", "CLEANUP"])
@pytest.mark.parametrize("change", ["target", "mode", "offer", "request"])
def test_pending_trade_requires_the_original_structured_request(phase,change,quick_trade):
    class CountedConn(TradeConn):
        calls=0
        lost_close=False
        async def execute_in_named_state(self,name,source,timeout=5):
            self.calls+=1
            rows=await super().execute_in_named_state(name,source,timeout)
            if phase=="CLEANUP" and "DIPLOMACY_NATIVE_CLOSE" in source and not self.lost_close:
                self.lost_close=True
                raise TimeoutError("native close reply lost")
            return rows
    async def scenario():
        conn=CountedConn(); state=GameState(conn)
        offer=[{"type":"FAVOR","amount":20}]
        request=[{"type":"GOLD","amount":10,"duration":30}]
        assert "ACCEPTED|" in await state.propose_trade(1,offer,request)
        if phase=="CLEANUP":
            assert "SESSION_CLOSED" in await state.diplomacy_respond(1,"EXIT")
            assert "cleanup unknown" in await state.dismiss_popup()
        attempt=state._diplomacy_progress.trade
        assert attempt.phase==phase
        before=deepcopy(attempt)
        calls=conn.calls
        cleanup_pending=state._diplomacy_cleanup.pending
        target=2 if change=="target" else 1
        changed_offer=[{"type":"FAVOR","amount":21}] if change=="offer" else deepcopy(offer)
        changed_request=[{"type":"GOLD","amount":11,"duration":30}] if change=="request" else deepcopy(request)
        operation=state.test_trade if change=="mode" else state.propose_trade
        result=await operation(target,changed_offer,changed_request)
        assert "PENDING_TRADE_MISMATCH" in result and "ACCEPTED" not in result
        assert "player 1" in result and "propose_trade" in result
        assert "new request not submitted" in result.lower()
        assert conn.calls==calls
        assert state._diplomacy_progress.trade is attempt and attempt==before
        assert state._diplomacy_cleanup.pending==cleanup_pending
        assert state.diplomacy_pending
    asyncio.run(scenario())


def test_mcp_new_trade_cannot_claim_the_previous_receipt_or_release_its_gate(monkeypatch,tmp_path,quick_trade):
    import anyio
    from mcp import ClientSession
    from civ_api import server
    from civ_api import GameLogger

    class CountedConn(TradeConn):
        calls=0
        async def execute_in_named_state(self,name,source,timeout=5):
            self.calls+=1
            return await super().execute_in_named_state(name,source,timeout)
        async def disconnect(self):
            pass

    conn=CountedConn()
    monkeypatch.setattr(server,"GameConnection",lambda:conn)
    log_path=tmp_path/"trade-identity.jsonl"
    monkeypatch.setattr(server,"GameLogger",lambda:GameLogger(log_path))

    async def scenario():
        client_write,server_read=anyio.create_memory_object_stream(10)
        server_write,client_read=anyio.create_memory_object_stream(10)
        lowlevel=server.mcp._mcp_server
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lowlevel.run,server_read,server_write,lowlevel.create_initialization_options())
            async with ClientSession(client_read,client_write) as session:
                await session.initialize()
                original={"other_player_id":1,"offer_gold":20,"mode":"send"}
                accepted=await session.call_tool("propose_trade",original)
                assert "ACCEPTED|" in accepted.content[0].text
                calls=conn.calls
                mismatch=await session.call_tool("propose_trade",{"other_player_id":2,"offer_gold":30,"mode":"test"})
                assert "PENDING_TRADE_MISMATCH" in mismatch.content[0].text
                assert "ACCEPTED" not in mismatch.content[0].text and conn.calls==calls
                blocked=await session.call_tool("save_game",{"save_name":"identity_guard"})
                assert "OUTCOME_UNKNOWN" in blocked.content[0].text and conn.calls==calls
                repeated=await session.call_tool("propose_trade",original)
                assert "ACCEPTED|" in repeated.content[0].text
                assert conn.lua.globals().requests==1
            tasks.cancel_scope.cancel()
    anyio.run(scenario)


def test_pending_preparation_blocks_turn_save_and_menu_replacement_without_submission(quick_trade):
    conn = TradeConn(); conn.deliver_events=False
    state = GameState(conn)
    asyncio.run(state.test_trade(1, [{"type":"GOLD","amount":20}], []))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.end_turn())
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.save_game("offline_trade"))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.reload_game_save("checkpoint"))
    assert conn.lua.globals().requests == 1


@pytest.mark.parametrize("marker", ["observer.trade.stage=\"OPEN_REQUESTED\"", 'print("TRADE|SENT")', "TRADE_EXIT|REQUESTED", "DIPLOMACY_NATIVE_CLOSE"])
def test_cancellation_after_each_native_phase_retains_one_owned_attempt(marker, quick_trade):
    class CancelConn(TradeConn):
        cancelled=False
        async def execute_in_named_state(self,name,source,timeout=5):
            rows=await super().execute_in_named_state(name,source,timeout)
            if marker in source and not self.cancelled:
                self.cancelled=True
                raise asyncio.CancelledError()
            return rows
    async def scenario():
        conn=CancelConn(); state=GameState(conn)
        with pytest.raises(asyncio.CancelledError):
            await state.test_trade(1,[{"type":"GOLD","amount":20}],[])
        assert state.diplomacy_pending
        result=await state.test_trade(1,[{"type":"GOLD","amount":20}],[])
        assert "cleanup confirmed" in result
        assert conn.lua.globals().requests==1
        assert list(conn.lua.globals().sent_actions.values())==[3]
        assert list(conn.lua.globals().mutations.values())==["close"]
        assert not state.diplomacy_pending
    asyncio.run(scenario())


@pytest.mark.parametrize("setup", ['DiplomacyManager.HasQueuedSession=function() return true end', 'pending=true'])
def test_queued_or_pending_trade_is_not_overwritten(setup, quick_trade):
    conn=TradeConn(); conn.setup(setup)
    state=GameState(conn)
    result=asyncio.run(state.propose_trade(1,[{"type":"GOLD","amount":20}],[]))
    assert "NOT_SUBMITTED" in result and conn.lua.globals().requests==0
    assert list(conn.lua.globals().sent_actions.values())==[]


def test_incoming_deal_diagnostic_does_not_complete_or_accept_trade(quick_trade):
    async def scenario():
        conn=TradeConn(); conn.response_event=lambda action: ''; state=GameState(conn)
        await state.propose_trade(1,[{"type":"GOLD","amount":20}],[])
        conn.setup('''Events.DiplomacyIncomingDeal.Emit(2,0,5)
Events.DiplomacyIncomingDeal.Emit(1,0,1)''')
        async def only_status(gs): return "LOCAL_READY"
        state._turn_progress.get_status=only_status
        result=await state.get_turn_status()
        assert "diplomacy_incoming: event_seq=1 event_from=1 event_to=0 session_id=71 deal_action=ACCEPTED(1) diagnostic_only=true" in result
        assert "statement=NONE" in result and "response_recorded=false" in result
        assert state._diplomacy_progress.trade.phase=="RESPONSE_WAIT"
        assert state.diplomacy_pending and list(conn.lua.globals().sent_actions.values())==[9]
    asyncio.run(scenario())


def test_observation_ignores_unowned_statement_and_read_failure_is_unknown(quick_trade):
    async def scenario():
        conn=TradeConn(); conn.response_event=lambda action: ''; state=GameState(conn)
        await state.propose_trade(1,[{"type":"GOLD","amount":20}],[])
        conn.setup('''infos[72]={FromPlayer=0,ToPlayer=1}; Events.DiplomacyStatement.Emit(1,0,{SessionID=72,StatementType="MAKE_DEAL",StatementSubType="UNOWNED",FromPlayer=2,RespondingToDealAction=4,DealAction=1,ResponseType=7})''')
        async def only_status(gs): return "LOCAL_READY"
        state._turn_progress.get_status=only_status
        result=await state.get_turn_status()
        assert "statement=NONE" in result and "UNOWNED" not in result
        async def failed(*args,**kwargs): raise TimeoutError()
        conn.execute_in_named_state=failed
        assert "UNKNOWN reason=READ_FAILED" in await state.get_turn_status()
        assert state.diplomacy_pending and list(conn.lua.globals().sent_actions.values())==[9]
    asyncio.run(scenario())


@pytest.mark.parametrize("accept_hidden", [True, False])
def test_inspect_refusal_is_evaluation_and_can_be_explicitly_declined(quick_trade, accept_hidden):
    class RefusedConn(TradeConn):
        def response_event(self, action):
            source=super().response_event(action)
            if action==9:
                source=source.replace('StatementSubType="AI_ACCEPT_DEAL"','StatementSubType="AI_REFUSE_DEAL"').replace('DealAction=1,','DealAction=2,')
                if accept_hidden:
                    source='Controls.AcceptDeal.IsHidden=function() return true end;' + source
            return source
    conn=RefusedConn(); state=GameState(conn)
    result=asyncio.run(state.propose_trade(1,[{"type":"GOLD","amount":20}],[]))
    assert "EVALUATION_REJECTED" in result and "ACCEPTED|" not in result
    assert state._diplomacy_progress.trade.phase=="COUNTER"
    assert conn.lua.eval('controls["/InGame/DiplomacyDealView"].hidden') is False
    assert list(conn.lua.globals().sent_actions.values())==[9]
    pending = asyncio.run(state.get_pending_deals())
    from civ_api import narrate
    advice = narrate.narrate_pending_deals(pending)
    assert "--reject" in advice and "--accept" not in advice and "counteroffer" not in advice
    fingerprint = pending.outgoing_summary.rsplit("fingerprint=", 1)[1]
    assert "NOT_SUBMITTED" in asyncio.run(state.respond_to_deal(1,True,fingerprint))
    assert "cleanup confirmed" in asyncio.run(state.respond_to_deal(1,False))
    assert list(conn.lua.globals().sent_actions.values())==[9]
    assert not state.diplomacy_pending


class WarTradeConn(TradeConn):
    def __init__(self):
        super().__init__()
        self.setup('''
DealAgreementTypes={JOINT_WAR=594401930,THIRD_PARTY_WAR=-1258934878}
DealValidationResult.MISSING_DEPENDENCY=2
war_options={ [0]={[594401930]={},[-1258934878]={}},
              [1]={[594401930]={},[-1258934878]={
                {SubType=-1258934878,ForType=2,Parameters={WarType=1941490022}},
              }} }
DealManager.GetPossibleDealItems=function(from,to,kind,subtype,forDeal)
 assert(to==(from==0 and 1 or 0) and kind==DealItemTypes.AGREEMENTS)
 if forDeal==nil then
  return {{SubType=DealAgreementTypes.JOINT_WAR,Duration=25,IsValid=false,ValidationResult=2},
          {SubType=DealAgreementTypes.THIRD_PARTY_WAR,Duration=25,IsValid=false,ValidationResult=2}}
 end
 return war_options[from][subtype]
end
''')


class WarPopupTradeConn(WarTradeConn):
    def __init__(self, *, enemy=2):
        super().__init__()
        self.setup('''
controls["/InGame/DeclareWarPopup"]={hidden=true}
local callbacks={}
LuaEvents={DiplomacyActionView_ConfirmWarDialog={
 Add=function(fn) callbacks[fn]=true end,
 Remove=function(fn) callbacks[fn]=nil end,
}}
function OnClose() controls["/InGame/DeclareWarPopup"].hidden=true end
function OnProposeOrAcceptDeal()
 controls["/InGame/DeclareWarPopup"].hidden=false
 for fn in pairs(callbacks) do
  fn(0,war_popup_enemy,1941490022,function()
   DealManager.SendWorkingDeal(DealProposalAction.ACCEPTED,0,1)
  end)
 end
end
''')
        self.lua.globals().war_popup_enemy = enemy

    async def execute_in_named_state(self, name, source, timeout=5):
        if name == "DeclareWarPopup":
            if self.deliver_events and self.queue:
                self.setup(self.queue.pop(0))
            self.lua.globals().context_name = name
            return await self.execute_write(source)
        return await super().execute_in_named_state(name, source, timeout)


def test_outgoing_war_trade_confirms_the_original_native_popup_once(quick_trade):
    conn = WarPopupTradeConn()
    state = GameState(conn)
    request = [{"type": "WAR_AGREEMENT", "target": 2}]
    result = asyncio.run(state.propose_trade(1, [], request))
    assert "ACCEPTED|" in result
    assert "HUMAN_ACCEPT_DEAL" in result
    assert conn.lua.eval('controls["/InGame/DeclareWarPopup"].hidden')
    assert list(conn.lua.globals().sent_actions.values()) == [9, 1]
    assert conn.lua.globals().requests == 1


def test_outgoing_war_trade_does_not_confirm_a_different_popup(quick_trade):
    conn = WarPopupTradeConn(enemy=3)
    state = GameState(conn)
    request = [{"type": "WAR_AGREEMENT", "target": 2}]
    result = asyncio.run(state.propose_trade(1, [], request))
    assert "OUTCOME_UNKNOWN" in result
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.propose_trade(1, [], request))
    assert list(conn.lua.globals().sent_actions.values()) == [9]
    assert conn.lua.globals().requests == 1


def test_native_ongoing_war_agreement_binds_counterpart_target_type_and_duration(quick_trade):
    conn=WarTradeConn();state=GameState(conn)
    result=asyncio.run(state.test_trade(1,[],[{'type':'WAR_AGREEMENT','target':2}]))
    assert 'cleanup confirmed' in result and 'NOT_SUBMITTED' not in result
    assert conn.lua.eval('#sent_items')==1
    assert conn.lua.eval('sent_items[1]:GetFromPlayerID()')==1
    assert conn.lua.eval('sent_items[1]:GetSubType()')==-1258934878
    assert conn.lua.eval('sent_items[1]:GetValueType()')==2
    assert conn.lua.eval('sent_items[1]:GetDuration()')==25
    assert conn.lua.eval('sent_items[1]:GetParameterValue("WarType")')==1941490022
    assert list(conn.lua.globals().sent_actions.values())==[3]


def test_unbound_legacy_joint_war_item_is_not_evaluated(quick_trade):
    conn=WarTradeConn();state=GameState(conn)
    result=asyncio.run(state.test_trade(1,[],[{'type':'AGREEMENT','subtype':'JOINT_WAR'}]))
    assert 'NOT_SUBMITTED' in result and 'cleanup confirmed' in result
    assert list(conn.lua.globals().sent_actions.values())==[]


def test_native_mutual_new_war_requires_both_sides_with_same_war_type(quick_trade):
    conn=WarTradeConn();state=GameState(conn)
    conn.setup('''
war_options[1][DealAgreementTypes.THIRD_PARTY_WAR]={}
for _,owner in ipairs({0,1}) do
 war_options[owner][DealAgreementTypes.JOINT_WAR]={{SubType=DealAgreementTypes.JOINT_WAR,ForType=2,Parameters={WarType=1941490022}}}
end
''')
    result=asyncio.run(state.test_trade(1,[],[{'type':'WAR_AGREEMENT','target':2}]))
    assert 'cleanup confirmed' in result and 'NOT_SUBMITTED' not in result
    assert conn.lua.eval('#sent_items')==2
    assert conn.lua.eval('sent_items[1]:GetFromPlayerID()')==0
    assert conn.lua.eval('sent_items[2]:GetFromPlayerID()')==1
    for index in (1,2):
        assert conn.lua.eval(f'sent_items[{index}]:GetValueType()')==2
        assert conn.lua.eval(f'sent_items[{index}]:GetParameterValue("WarType")')==1941490022
        assert conn.lua.eval(f'sent_items[{index}]:GetDuration()')==25
    assert list(conn.lua.globals().sent_actions.values())==[3]


@pytest.mark.parametrize('patch,reason',[
    ('war_options[1][DealAgreementTypes.THIRD_PARTY_WAR]={}','WAR_OPTIONS_NONE'),
    ('war_options[1][DealAgreementTypes.THIRD_PARTY_WAR]=nil','WAR_OPTIONS_UNREADABLE'),
    ('DealManager.GetPossibleDealItems=nil','WAR_OPTIONS_UNAVAILABLE'),
    ('DealManager.GetPossibleDealItems=function() error("native choices read failed") end','WAR_OPTIONS_UNREADABLE'),
    ('war_options[1][DealAgreementTypes.THIRD_PARTY_WAR][1].Parameters=nil','WAR_OPTIONS_UNREADABLE'),
    ('war_options[1][DealAgreementTypes.THIRD_PARTY_WAR][1].ForType=7','WAR_OPTIONS_NONE'),
    ('war_options[1][DealAgreementTypes.THIRD_PARTY_WAR][1].Parameters.WarType="unknown"','WAR_OPTIONS_UNREADABLE'),
    ('war_options[1][DealAgreementTypes.THIRD_PARTY_WAR]={};war_options[1][DealAgreementTypes.JOINT_WAR]={{SubType=DealAgreementTypes.JOINT_WAR,ForType=2,Parameters={WarType=1941490022}}}','WAR_OPTIONS_NONE'),
])
def test_unavailable_or_changed_native_war_options_never_evaluate_and_cleanup_owned_draft(patch,reason,quick_trade):
    conn=WarTradeConn();state=GameState(conn);conn.setup(patch)
    result=asyncio.run(state.test_trade(1,[],[{'type':'WAR_AGREEMENT','target':2}]))
    assert reason in result and 'NOT_SUBMITTED' in result and 'cleanup confirmed' in result
    assert list(conn.lua.globals().sent_actions.values())==[]
    assert not state.diplomacy_pending


@pytest.mark.parametrize('selected',[None,1941490022,-999])
def test_ambiguous_native_war_types_require_explicit_matching_selector(selected,quick_trade):
    conn=WarTradeConn();state=GameState(conn)
    conn.setup('''table.insert(war_options[1][DealAgreementTypes.THIRD_PARTY_WAR],
 {SubType=DealAgreementTypes.THIRD_PARTY_WAR,ForType=2,Parameters={WarType=2000000000}})''')
    intent={'type':'WAR_AGREEMENT','target':2}
    if selected is not None: intent['war_type']=selected
    result=asyncio.run(state.test_trade(1,[],[intent]))
    if selected==1941490022:
        assert 'NOT_SUBMITTED' not in result
        assert conn.lua.eval('sent_items[1]:GetParameterValue("WarType")')==selected
        assert list(conn.lua.globals().sent_actions.values())==[3]
    else:
        assert ('WAR_OPTIONS_AMBIGUOUS' if selected is None else 'WAR_OPTIONS_NONE') in result
        assert 'THIRD_PARTY_WAR:1941490022' in result and 'THIRD_PARTY_WAR:2000000000' in result
        assert list(conn.lua.globals().sent_actions.values())==[]
    assert 'cleanup confirmed' in result


@pytest.mark.parametrize('change',[
    'working_incoming[1]:SetValueType(7)',
    'working_incoming[1]:SetParameterValue("WarType",2000000000)',
])
def test_war_target_and_type_change_are_counteroffers_never_auto_accepted(change,quick_trade):
    class ChangedWarConn(WarTradeConn):
        def response_event(self,action):
            return super().response_event(action)+';'+change
    conn=ChangedWarConn();state=GameState(conn)
    result=asyncio.run(state.propose_trade(1,[],[{'type':'WAR_AGREEMENT','target':2}]))
    assert 'COUNTER_OFFER|' in result and 'ACCEPTED|' not in result
    assert list(conn.lua.globals().sent_actions.values())==[9]
    assert state.diplomacy_pending


def test_lost_native_war_preview_reply_does_not_repeat_options_or_evaluation(quick_trade):
    class LostWarConn(WarTradeConn):
        lost=False
        async def execute_in_named_state(self,name,source,timeout=5):
            rows=await super().execute_in_named_state(name,source,timeout)
            if 'local prepared,prepareError=pcall' in source and not self.lost:
                self.lost=True;raise TimeoutError('native war preview ran; reply lost')
            return rows
    conn=LostWarConn();state=GameState(conn);intent=[{'type':'WAR_AGREEMENT','target':2}]
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.test_trade(1,[],intent))
    assert 'cleanup confirmed' in asyncio.run(state.test_trade(1,[],intent))
    assert conn.lua.globals().requests==1
    assert list(conn.lua.globals().sent_actions.values())==[3]


class OpenBordersTradeConn(TradeConn):
    def __init__(self):
        super().__init__()
        self.setup('''
DealAgreementTypes={OPEN_BORDERS=-242352742}
agreement_summaries={
 [0]={{SubType=-242352742,Duration=25,ForType=-1,IsValid=true,ValidationResult=0}},
 [1]={{SubType=-242352742,Duration=25,ForType=-1,IsValid=true,ValidationResult=0}},
}
local originalWorkingDeal=DealManager.GetWorkingDeal
DealManager.GetWorkingDeal=function(direction,from,to)
 assert(from==0 and to==1,'working deal pair changed')
 local result=originalWorkingDeal(direction)
 if direction==DealDirection.OUTGOING then boundWorkingDeal=result end
 return result
end
summary_reads=0
DealManager.GetPossibleDealItems=function(from,to,kind,workingDeal,...)
 assert(select('#',...)==0,'native summary needs exactly four arguments')
 assert(to==(from==0 and 1 or 0) and kind==DealItemTypes.AGREEMENTS,'native option pair changed')
 assert(workingDeal==boundWorkingDeal,'native option working deal changed')
 summary_reads=summary_reads+1
 return agreement_summaries[from]
end
''')


@pytest.mark.parametrize('owner',[0,1])
@pytest.mark.parametrize('change',[
    'agreement_summaries[OWNER]=nil',
    'agreement_summaries[OWNER]={}',
    'table.insert(agreement_summaries[OWNER],agreement_summaries[OWNER][1])',
    'agreement_summaries[OWNER][1].Duration=nil',
    'agreement_summaries[OWNER][1].Duration="25"',
    'agreement_summaries[OWNER][1].Duration=-1',
    'agreement_summaries[OWNER][1].IsValid=nil',
    'agreement_summaries[OWNER][1].IsValid=false',
    'agreement_summaries[OWNER][1].ForType="unknown"',
    'agreement_summaries[OWNER][1].ForType=9',
])
def test_open_borders_unavailable_native_direction_refuses_evaluation_and_closes(change,owner,quick_trade):
    conn=OpenBordersTradeConn();state=GameState(conn);conn.setup(change.replace('OWNER',str(owner)))
    terms=[{'type':'AGREEMENT','subtype':'OPEN_BORDERS'}]
    result=asyncio.run(state.test_trade(1,terms,terms))
    assert 'NOT_SUBMITTED' in result and 'cleanup confirmed' in result
    assert list(conn.lua.globals().sent_actions.values())==[]
    assert not state.diplomacy_pending


@pytest.mark.parametrize("change,expected", [
    ("", "TERMS_MATCH"), ("working_incoming[1].amount=25", "counter-offer"),
    ("working_incoming={}", "no comparable terms"),
])
def test_trade_preview_compares_original_with_returned_terms(quick_trade, change, expected):
    class Preview(TradeConn):
        def response_event(self, action):
            return super().response_event(action) + "\n" + change

    state = GameState(Preview())
    report = asyncio.run(state.test_trade(1, [{"type": "FAVOR", "amount": 20}], [{"type": "GOLD", "amount": 10}]))
    assert expected in report and "ACCEPTED|" not in report
    assert "ACCEPTABLE" not in report
    if not change:
        assert "20 diplomatic favor" in report and "10 gold" in report


class ResourceConn(TradeConn):
    def __init__(self):
        super().__init__()
        self.setup("""
GameInfo=GameInfo or {}
GameInfo.Resources={RESOURCE_NITER={Index=44},RESOURCE_JADE={Index=40}}
for name,idx in pairs({RESOURCE_NITER=44,RESOURCE_JADE=40}) do
 GameInfo.Resources[name].ResourceType=name
 GameInfo.Resources[idx]={Index=idx,ResourceType=name}
end
supply={Type=DealItemTypes.RESOURCES,ForType=44,IsValid=true,MaxAmount=25,Duration=0}
options={[0]={supply},[1]={{Type=DealItemTypes.RESOURCES,ForType=40,IsValid=true,MaxAmount=1,Duration=25}}}
DealManager.GetPossibleDealItems=function(owner,other,kind,deal)
 if kind~=DealItemTypes.RESOURCES then return moneyChoices(owner,other,kind,deal) end
 assert(other==1-owner and kind==DealItemTypes.RESOURCES and deal:GetItemCount()==#working_outgoing)
 return options[owner]
end
""")


def test_resource_native_duration_per_supplier(quick_trade):
    from civ_api import server
    conn = ResourceConn()
    result = asyncio.run(GameState(conn).test_trade(
        1, server._trade_items(0, 0, "RESOURCE_NITER", 0, False),
        server._trade_items(0, 0, "RESOURCE_JADE", 0, False)))
    assert "TERMS_MATCH" in result
    assert conn.lua.eval("working_incoming[1].duration, working_incoming[2].duration") == (0, 25)


@pytest.mark.parametrize("change", [
    "options[0]={}", "supply.IsValid=false", "supply.IsValid=1", "supply.Type=DealItemTypes.GOLD",
    "supply.Duration=-1", "supply.Duration=nil", "supply.MaxAmount=1", "supply.MaxAmount=2.5",
    "options[0][2]=supply", "options[0][3]=supply", "supply.ForType=40",
])
def test_invalid_resource_terms_prevent_partial_trade(change, quick_trade):
    conn = ResourceConn()
    conn.setup(change)
    state = GameState(conn)
    result = asyncio.run(state.propose_trade(1, [{"type":"GOLD","amount":5},
        {"type":"RESOURCE","name":"RESOURCE_NITER","amount":2}], []))
    assert "NOT_SUBMITTED" in result and "cleanup confirmed" in result
    assert conn.lua.eval("#sent_actions") == 0 and not state.diplomacy_pending


@pytest.mark.parametrize("terms", [
    [{"type":"RESOURCE","name":"RESOURCE_NITER","duration":30}],
    [{"type":"RESOURCE","name":"RESOURCE_NITER"}]*2,
])
def test_stale_or_repeated_resource_rejected(terms, quick_trade):
    conn = ResourceConn()
    result = asyncio.run(GameState(conn).test_trade(1, terms, []))
    assert "NOT_SUBMITTED" in result and conn.lua.eval("#sent_actions") == 0


@pytest.mark.parametrize("field", ["amount", "duration", "owner", "value"])
def test_validate_cannot_silently_replace_prepared_terms(quick_trade, field):
    conn = ResourceConn()
    conn.setup("""local base=dealFor
dealFor=function(direction)
 local d=base(direction)
 d.Validate=function() if #working_outgoing>0 then working_outgoing[1].FIELD=99 end;return 0 end
 return d
end""".replace("FIELD", field))
    state = GameState(conn)
    result = asyncio.run(state.propose_trade(1, [{"type":"RESOURCE","name":"RESOURCE_NITER"}], []))
    assert "NOT_SUBMITTED" in result and "cleanup confirmed" in result
    assert conn.lua.eval("#sent_actions") == 0 and not state.diplomacy_pending


@pytest.mark.parametrize("field", ["offer_resources", "request_resources"])
@pytest.mark.parametrize("names", ["RESOURCE_JADE,", " ", "RESOURCE_JADE, RESOURCE_JADE", "JADE", 7])
def test_resource_list_must_be_unambiguous(field, names):
    from civ_api import validate_arguments
    assert validate_arguments("propose_trade", {field: names, "offer_gold": 5})


def test_repeat_evaluation_with_same_terms_requires_fresh_review(quick_trade):
    class Changed(TradeConn):
        def response_event(self, action):
            return super().response_event(action) + ";working_incoming[1].amount=4"
    conn = Changed()
    state = GameState(conn)
    assert "COUNTER_OFFER" in asyncio.run(state.propose_trade(1, [{"type":"GOLD","amount":5}], []))
    first = asyncio.run(state.get_pending_deals()).outgoing_summary.split("fingerprint=")[1]
    conn.setup(conn.response_event(9))
    result = asyncio.run(state.respond_to_deal(1, True, first))
    assert "TRADE_QUOTE_CHANGED" in result and conn.lua.eval("#sent_actions") == 1
    second = asyncio.run(state.get_pending_deals()).outgoing_summary.split("fingerprint=")[1]
    assert first != second
    assert "cleanup confirmed" in asyncio.run(state.respond_to_deal(1, False))


@pytest.mark.parametrize("change", ["HasMet=function() return 0 end", "IsAtWarWith=function() return nil end"])
def test_trade_unknown_partner_preserves_working_deal(change, quick_trade):
    conn = TradeConn()
    conn.setup("Players[0]:GetDiplomacy()." + change + "; working_outgoing={{}}")
    state = GameState(conn)
    result = asyncio.run(state.propose_trade(1, [{"type": "GOLD", "amount": 20}], []))
    assert conn.lua.eval("requests")==0 and conn.lua.eval("#working_outgoing")==1
    assert "TARGET" in result


def test_open_borders_preview_identifies_both_directions_from_native_enum(quick_trade):
    conn = OpenBordersTradeConn()
    terms = [{"type": "AGREEMENT", "subtype": "OPEN_BORDERS"}]
    result = asyncio.run(GameState(conn).test_trade(1, terms, terms))
    assert "TERMS_MATCH" in result
    assert "We give: Open Borders (duration=25 turns)" in result
    assert "They give: Open Borders (duration=25 turns)" in result


def test_preview_uses_returned_resource_not_the_offer(quick_trade):
    class ChangedResource(ResourceConn):
        def response_event(self, action):
            return super().response_event(action) + "\nworking_incoming[1].value=40"

    conn = ChangedResource()
    conn.setup('GameInfo.Resources[40]={Index=40,ResourceType="RESOURCE_JADE"}')
    result = asyncio.run(GameState(conn).test_trade(1, [{"type": "RESOURCE", "name": "RESOURCE_NITER"}], []))
    assert "counter-offer" in result and "We give: Jade" in result and "Niter" not in result


def test_preview_reads_displayed_amount_from_the_fingerprinted_items(quick_trade):
    class Unstable(TradeConn):
        def response_event(self, action):
            return super().response_event(action) + """
local item=working_incoming[1]
reads=0
item.GetAmount=function(self)
 reads=reads+1
 if reads==1 then return self.amount end
 return 999
end"""

    state = GameState(Unstable())
    result = asyncio.run(state.test_trade(1, [{"type": "GOLD", "amount": 10}], []))
    assert "999 gold" not in result
    assert "TERMS_MATCH" not in result or "We give: 10 gold" in result


def test_unrelated_player_in_counter_is_not_the_counterparty(quick_trade):
    class Unrelated(TradeConn):
        def response_event(self, action):
            return super().response_event(action) + "\nworking_incoming[1].owner=3"

    conn = Unrelated()
    state = GameState(conn)
    for _ in range(2):
        result = asyncio.run(state.test_trade(1, [{"type": "GOLD", "amount": 10}], []))
        assert "OUTCOME_UNKNOWN" in result and "They give:" not in result
    assert state.diplomacy_pending and conn.lua.eval("#sent_actions") == 1


@pytest.mark.parametrize("role", ["false", "0", "nil"])
def test_trade_with_a_city_state_cannot_clear_the_working_deal(role, quick_trade):
    conn = TradeConn()
    conn.setup("working_outgoing={{}};Players[1].IsMajor=function() return " + role + " end")
    answer = asyncio.run(GameState(conn).test_trade(1, [{"type": "GOLD", "amount": 1}], []))
    assert "NOT_SUBMITTED" in answer
    assert conn.lua.eval("requests==0 and #sent_actions==0 and #working_outgoing==1")


def test_empty_offer_does_not_leave_a_ghost_request():
    from civ_api import server
    from test_server import make_ctx
    answer = asyncio.run(server.propose_trade(make_ctx(), 1, mode="test"))
    assert answer.outcome["status"] == "not_submitted"
    assert answer.outcome["data"]["submitted"] is False


def test_trade_refuses_an_existing_draft_before_requesting_session(quick_trade):
    conn = TradeConn()
    conn.setup("prior=dealFor(DealDirection.OUTGOING):AddItemOfType(DealItemTypes.GOLD,0); prior:SetAmount(17)")
    result = asyncio.run(GameState(conn).test_trade(1, [{"type":"GOLD","amount":5}], []))
    assert "EXISTING_DRAFT" in result
    assert conn.lua.eval("requests==0 and #working_outgoing==1 and working_outgoing[1]==prior and prior.amount==17")


@pytest.mark.parametrize("case", ["match", "counter", "invalid", "external", "ignored", "retry"])
def test_closed_trade_only_discards_its_own_terms(case, quick_trade):
    class DraftConn(TradeConn):
        lost = False

        def response_event(self, action):
            return super().response_event(action) + (";working_incoming[1].amount=4" if case=="counter" else "")

        async def execute_in_named_state(self, name, source, timeout=5):
            result = await super().execute_in_named_state(name, source, timeout)
            if case=="retry" and "TRADE_FINISH|" in source and not self.lost:
                self.lost = True
                self.setup("dealFor(DealDirection.OUTGOING):AddItemOfType(DealItemTypes.GOLD,0):SetAmount(5)")
                raise TimeoutError()
            return result

    conn = DraftConn()
    conn.setup("""
    clears=0
    local clear=DealManager.ClearWorkingDeal
    DealManager.ClearWorkingDeal=function(dir,...)
      assert(dir==DealDirection.OUTGOING)
      clears=clears+1
      if not ignore_clear then clear(dir,...) end
    end
    """)
    if case=="invalid":
        conn.setup("local get=dealFor; DealManager.GetWorkingDeal=function(dir) local d=get(dir);d.Validate=function() return 8 end;return d end")
    if case=="external":
        conn.setup("Events.DiplomacySessionClosed.Add(function() working_outgoing[1].amount=19 end)")
    if case=="ignored":
        conn.setup("ignore_clear=true")
    state = GameState(conn)
    result = asyncio.run(state.test_trade(1, [{"type":"GOLD","amount":5}], []))
    if case=="retry":
        assert conn.lost
        result = asyncio.run(state.test_trade(1, [{"type":"GOLD","amount":5}], []))
    assert "cleanup confirmed" in result and not state.diplomacy_pending
    if case in ("external","ignored"):
        assert "DRAFT_PRESERVED" in result
        assert conn.lua.eval("working_outgoing[1].amount") == (19 if case=="external" else 5)
    elif case=="retry":
        assert conn.lua.eval("clears==1 and #working_outgoing==1 and #sent_actions==1")
    else:
        assert conn.lua.eval("clears==1 and #working_outgoing==0")
        if case!="invalid":
            assert conn.lua.eval("#working_incoming==1")


@pytest.mark.parametrize("owner,kind,turns,cap", [
    (0,"GOLD",0,238), (0,"GOLD",30,4), (0,"FAVOR",0,86),
    (1,"GOLD",0,661), (1,"GOLD",30,181), (1,"FAVOR",0,52),
])
def test_trade_native_caps_are_directional_and_duration_specific(owner, kind, turns, cap, quick_trade):
    conn = TradeConn()
    state = GameState(conn)
    items = [{"type":kind,"duration":turns,"amount":cap+1}]
    args = ([],items) if owner else (items,[])
    refusal = asyncio.run(state.test_trade(1,*args))
    assert "NOT_SUBMITTED" in refusal and f"max={cap}" in refusal
    assert conn.lua.eval("#sent_actions==0 and #working_outgoing==0")
    items[0]["amount"] = cap
    assert "TERMS_MATCH" in asyncio.run(state.test_trade(1,*args))


@pytest.mark.parametrize("change", [
    "v[1].IsValid=1", "v[1].Type=DealItemTypes.FAVOR", "v[1].MaxAmount=5.5",
    "v[1].Duration=30", "v[3]=v[1]", "v[1]=nil",
])
def test_ambiguous_cash_option_cannot_authorize_a_trade(change, quick_trade):
    conn = TradeConn()
    conn.setup("DealManager.GetPossibleDealItems=function(...) local v=moneyChoices(...);"+change+";return v end")
    result = asyncio.run(GameState(conn).propose_trade(1,[{"type":"GOLD","amount":5}],[]))
    assert "NOT_SUBMITTED" in result and conn.lua.eval("#sent_actions==0")


@pytest.mark.parametrize("change", ["amount=1", "duration=30", "kind=DealItemTypes.FAVOR", "owner=1"])
def test_adding_second_currency_cannot_rewrite_first(change, quick_trade):
    conn = TradeConn()
    conn.setup("""local base=dealFor
    dealFor=function(dir)
      local d=base(dir)
      local add=d.AddItemOfType
      d.AddItemOfType=function(...)
        local entry=add(...)
        if #working_outgoing==2 then working_outgoing[1].CHANGE end
        return entry
      end
      return d
    end""".replace("CHANGE",change))
    result = asyncio.run(GameState(conn).propose_trade(1,[{"type":"GOLD","amount":5}],[{"type":"FAVOR","amount":3}]))
    assert "NOT_SUBMITTED" in result and conn.lua.eval("#sent_actions==0")


@pytest.mark.parametrize("change", [
    "Game.GetWinningTeam=function() return 2 end",
    "Players[1].IsAlive=function() return false end",
    "Players[1].IsMajor=function() return nil end",
    "Players[1].IsHuman=function() return true end",
    "Players[0]:GetDiplomacy().HasMet=function() return false end",
    "Players[0]:GetDiplomacy().IsAtWarWith=function() return true end",
])
def test_trade_validate_cannot_invalidate_partner_or_match(change, quick_trade):
    conn = TradeConn()
    conn.setup("""local base=dealFor
    dealFor=function(dir)
      local d=base(dir)
      d.Validate=function() CHANGE;return 0 end
      return d
    end""".replace("CHANGE",change))
    result = asyncio.run(GameState(conn).propose_trade(1,[{"type":"GOLD","amount":5}],[]))
    assert "NOT_SUBMITTED" in result and conn.lua.eval("#sent_actions==0 and #working_outgoing==0")


@pytest.mark.parametrize("change", [
    "Game.GetWinningTeam=function() return 2 end",
    "Players[1].IsHuman=function() return true end",
    "Players[0]:GetDiplomacy().IsAtWarWith=function() return true end",
    "working_outgoing[1].amount=8",
    "__civmcp_trade_deal.sid=72",
    "__civmcp_trade_deal.sent=false",
    "__civmcp_trade_deal.acceptEntered=true",
    "ms_OtherPlayerID=2",
])
def test_native_accept_button_probe_cannot_authorize_a_changed_evaluation(change, quick_trade):
    conn = TradeConn()
    conn.setup("Controls.AcceptDeal.IsDisabled=function() "+change+";return false end")
    asyncio.run(GameState(conn).propose_trade(1,[{"type":"GOLD","amount":5}],[]))
    assert list(conn.lua.globals().sent_actions.values())==[9]


@pytest.mark.parametrize("bad", ["missing", "ineligible", "limit", "duplicate", "borders"])
def test_no_partial_draft_if_a_later_quote_is_impossible(quick_trade, bad):
    conn = OpenBordersTradeConn() if bad == "borders" else ResourceConn()
    if bad == "borders":
        conn.setup("agreement_summaries[1][1].IsValid=false")
        give = take = [{"type": "AGREEMENT", "subtype": "OPEN_BORDERS"}]
    else:
        give = [{"type": "GOLD", "amount": 1}]
        take = [{"type": "RESOURCE", "name": "RESOURCE_JADE", "amount": 2 if bad == "limit" else 1}]
        if bad == "missing":
            conn.setup("options[1]={}")
        elif bad == "ineligible":
            conn.setup("options[1][1].IsValid=false")
        elif bad == "duplicate":
            take *= 2
    conn.setup("""
added=0
local create=dealFor
dealFor=function(direction)
 local d=create(direction)
 local add=d.AddItemOfType
 d.AddItemOfType=function(...) added=added+1;return add(...) end
 return d
end
""")
    state = GameState(conn)
    reply = asyncio.run(state.test_trade(1, give, take))
    assert "NOT_SUBMITTED" in reply and "DRAFT_PRESERVED" not in reply
    assert not state.diplomacy_pending and conn.lua.eval("added==0 and #working_outgoing==0 and #sent_actions==0")
    if bad in ("missing", "ineligible", "limit"):
        assert "owner=1" in reply and "RESOURCE_JADE" in reply
        assert reply.outcome["data"]["next_command"] == "trade options 1"
        if bad == "limit":
            assert "max=1 requested=2" in reply and "turns=25" in reply
    assert "TERMS_MATCH" in asyncio.run(state.test_trade(1, give, []))


@pytest.mark.parametrize("change", ["amount=9", "value=40", "duration=25", "owner=1", "kind=DealItemTypes.GOLD"])
def test_resource_terms_survive_the_last_item_in_the_deal(quick_trade, change):
    conn = ResourceConn()
    conn.setup("""
local base=dealFor
dealFor=function(dir)
 local d=base(dir)
 local add=d.AddItemOfType
 d.AddItemOfType=function(...)
  local entry=add(...)
  if #working_outgoing==2 then working_outgoing[1].CHANGE end
  return entry
 end
 return d
end""".replace("CHANGE", change))
    result = asyncio.run(GameState(conn).propose_trade(
        1, [{"type":"RESOURCE", "name":"RESOURCE_NITER", "amount":2}], [{"type":"RESOURCE", "name":"RESOURCE_JADE"}]))
    assert "NOT_SUBMITTED" in result and conn.lua.eval("#sent_actions==0")


@pytest.mark.parametrize("change", [
    "GameInfo.Resources.RESOURCE_NITER.ResourceType='RESOURCE_JADE'",
    "GameInfo.Resources[44]={Index=44,ResourceType='RESOURCE_JADE'}",
])
def test_named_resource_must_identify_the_quoted_index(change, quick_trade):
    conn = ResourceConn()
    conn.setup(change)
    result = asyncio.run(GameState(conn).test_trade(1, [{"type":"RESOURCE","name":"RESOURCE_NITER"}], []))
    assert "NOT_SUBMITTED" in result and conn.lua.eval("#sent_actions==0")


@pytest.mark.parametrize("side", ["offer", "request"])
def test_resource_amount_round_trip_and_limits(side, quick_trade):
    from civ_api import server, validate_arguments
    key = f"{side}_resources"
    for bad in ("0", "-1", "1.5", "1:2", "01", "2147483648", "2e1", "一", "1"*5000):
        assert validate_arguments("propose_trade", {key: "RESOURCE_NITER:" + bad})
    assert validate_arguments("propose_trade", {key: "RESOURCE_NITER:2, RESOURCE_NITER"})
    assert not validate_arguments("propose_trade", {key: "RESOURCE_NITER:25, RESOURCE_JADE"})
    items = server._trade_items(0, 0, "RESOURCE_NITER:25, RESOURCE_JADE", 0, False)
    assert [(item["name"], item["amount"]) for item in items] == [("RESOURCE_NITER", 25), ("RESOURCE_JADE", 1)]
    conn = ResourceConn()
    if side == "request":
        conn.setup("options[1]=options[0]")
    give, take = (items[:1], []) if side == "offer" else ([], items[:1])
    reply = asyncio.run(GameState(conn).test_trade(1, give, take))
    assert "TERMS_MATCH" in reply and "x25" in reply
    assert conn.lua.eval("sent_items[1].amount")==25


def test_native_preview_receipt_is_not_a_settled_trade(quick_trade):
    conn = ResourceConn()
    state = GameState(conn)
    result = asyncio.run(state.test_trade(1, [{"type":"RESOURCE", "name":"RESOURCE_NITER", "amount":2}], []))
    data = result.outcome["data"]
    assert result.outcome["status"] == "confirmed" and data["submitted"] is True
    assert data["trade_status"] == "preview" and data["accepted"] is False
    assert data["target"] == 1 and data["cleanup_confirmed"] is True


def test_acceptance_and_later_cleanup_have_distinct_submission_evidence(quick_trade):
    conn = TradeConn()
    state = GameState(conn)
    args = (1, [{"type":"GOLD", "amount":5}], [])
    result = asyncio.run(state.propose_trade(*args))
    assert "ACCEPTED|" in result
    data = result.outcome["data"]
    assert data["submitted"] and data["accepted"] and not data["cleanup_confirmed"]
    assert data["next_command"] == "diplomacy pending"
    conn.setup("queue_close(71)")
    confirmed = asyncio.run(state.propose_trade(*args))
    other = confirmed.outcome["data"]
    assert other["submitted"] is False and other["accepted"] and other["cleanup_confirmed"]
    assert other["request_id"] == data["request_id"] and conn.lua.eval("#sent_actions")==2


def test_equalize_failure_is_not_a_formal_trade_refusal(quick_trade):
    class NoAdjustment(TradeConn):
        def response_event(self, action):
            event = super().response_event(action)
            return event.replace("DealAction=1,", "DealAction=7,").replace("AI_ACCEPT_DEAL", "AI_REFUSE_DEAL")

    conn = NoAdjustment()
    state = GameState(conn)
    preview = asyncio.run(state.test_trade(1, [{"type": "GOLD", "amount": 20}], []))
    assert "EQUALIZE_FAILED" in preview and "REJECTED" not in preview
    assert "Acceptance unknown" in preview and "TERMS_MATCH" not in preview
    assert not state.diplomacy_pending
    assert list(conn.lua.globals().sent_actions.values()) == [3]
