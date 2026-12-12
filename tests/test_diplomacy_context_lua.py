"""GameState queries/actions execute Lua 5.1 against isolated native API fixtures."""

import asyncio

import pytest

from lupa.lua51 import LuaRuntime

from civ_api import GameState
from civ_api import narrate


class DiplomacyConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
Game = {GetWinningTeam=function()return -1 end,GetLocalPlayer=function() return 0 end}
Locale = {Lookup=function(value) return value end}
local diplo = {IsAtWarWith=function() return false end, HasMet=function() return true end}
local function player()
    return {IsAlive=function() return true end, IsMajor=function() return true end,
            GetDiplomacy=function() return diplo end}
end
Players = {[0]=player(), [1]=player(), [2]=player()}
local function config(name)
    return {GetCivilizationShortDescription=function() return name end,
            GetLeaderName=function() return name .. " leader" end}
end
PlayerConfigurations = {[1]=config("Sweden"), [2]=config("Rome")}
sessions = {[1]=71}
infos = {[71]={FromPlayer=1, ToPlayer=0}}
mutations, reads = {}, 0
DiplomacyManager = {
    FindOpenSessionID=function(me, other) return sessions[other] end,
    HasQueuedSession=function() return false end,
    GetSessionInfo=function(sid) return infos[sid] end,
    IsSessionIDOpen=function(sid) return infos[sid] ~= nil end,
    AddResponse=function() table.insert(mutations, "response") end,
    CloseSession=function(sid)
        table.insert(mutations, "close")
        for other, value in pairs(sessions) do if value == sid then sessions[other]=nil end end
    end,
}
local function control(hidden, text)
    return {hidden=hidden, text=text, IsHidden=function(self) return self.hidden end,
            GetText=function(self) return self.text end,
            GetParent=function(self) return self end}
end
controls = {
    ["/InGame/DiplomacyActionView"]=control(false),
    ["/InGame/DiplomacyDealView"]=control(true),
    ["/InGame/DiplomacyActionView/ConversationContainer"]=control(false),
    ["/InGame/DiplomacyActionView/LeaderResponseText"]=control(false, "May we establish an embassy?"),
    ["/InGame/DiplomacyActionView/LeaderReasonText"]=control(false, ""),
    ["/InGame/DiplomacyActionView/SelectionStack/Selection1Button/SelectionText"]=control(false, "Welcome"),
    ["/InGame/DiplomacyDealView/LeaderResponseText"]=control(false, "Old great work proposal"),
}
ContextPtr = {LookUpControl=function(_, path) return controls[path] end}
DealDirection = {INCOMING=1, OUTGOING=2}
DealItemTypes = {GOLD=1, RESOURCES=2, AGREEMENTS=3, FAVOR=4, CITIES=5, GREATWORK=6}
DealProposalAction = {ACCEPTED=1, REJECTED=2}
local item = {
    GetFromPlayerID=function() return 1 end, GetType=function() return DealItemTypes.GREATWORK end,
    GetValueTypeID=function() return "GREATWORK_OLD" end,
    GetSubTypeID=function() return "" end, GetValueType=function() return 9 end,
    GetSubType=function() return 0 end, GetAmount=function() return 1 end,
    GetDuration=function() return 0 end,
}
deal = {GetItemCount=function() return 1 end, IsValid=function() return true end,
        Items=function() local used=false; return function()
            if not used then used=true; return item end
        end end}
DealManager = {
    GetWorkingDeal=function(direction, me, other) reads=reads+1; return deal end,
    SendWorkingDeal=function(action, me, other) table.insert(mutations, "send:" .. action .. ":" .. other) end,
    ClearWorkingDeal=function() table.insert(mutations, "clear") end,
    CopyIncomingToOutgoingWorkingDeal=function() table.insert(mutations, "copy") end,
}
LuaEvents = {DiplomacyActionView_ShowIngameUI=function() table.insert(mutations, "show") end}
Events = {HideLeaderScreen=function() table.insert(mutations, "hide") end}
''')

    def setup(self, source):
        self.lua.execute(source)

    async def execute_write(self, source):
        self.rows.clear()
        self.lua.execute(source)
        return [row for row in self.rows if row != "---END---"]


def run(awaitable):
    return asyncio.run(awaitable)


def incoming(conn):
    conn.setup('''
controls["/InGame/DiplomacyDealView"].hidden=false
controls["/InGame/DiplomacyActionView/ConversationContainer"].hidden=true
controls["/InGame/DiplomacyDealView/LeaderResponseText"].text="Current demand"
controls["/InGame/DiplomacyDealView/AcceptDeal"]={IsHidden=function() return false end,IsDisabled=function() return false end}
DealManager.HasPendingDeal=function() return false end
DealManager.AreWorkingDealsEqual=function() return true end
''')


@pytest.mark.parametrize("setup, reason", [
    ('sessions[2]=72; infos[72]={FromPlayer=2, ToPlayer=0}', "MULTIPLE_SESSIONS"),
    ('infos[71]=nil', "SESSION_PARTICIPANTS_UNKNOWN"),
    ('infos[71]={FromPlayer=2, ToPlayer=0}', "SESSION_PARTICIPANTS_UNKNOWN"),
    ('infos[71]={FromPlayer=1}', "SESSION_PARTICIPANTS_UNKNOWN"),
    ('infos[71]={FromPlayer=1, ToPlayer=2}', "SESSION_PARTICIPANTS_UNKNOWN"),
    ('infos[71]={FromPlayer=0, ToPlayer=1}', "OUTGOING_SESSION"),
    ('controls["/InGame/DiplomacyDealView"]=nil', "VIEW_UNAVAILABLE"),
    ('controls["/InGame/DiplomacyActionView"].IsHidden=function() error("transition") end', "VIEW_UNAVAILABLE"),
    ('controls["/InGame/DiplomacyActionView/ConversationContainer"].hidden=false', "CONFLICTING_VIEWS"),
    ('deal.IsValid=function() return false end', "INCOMING_UNAVAILABLE"),
    ('deal.GetItemCount=function() return 0 end', "INCOMING_UNAVAILABLE"),
    ('deal=nil', "INCOMING_UNAVAILABLE"),
    ('DealManager.GetWorkingDeal=function() error("unavailable") end', "INCOMING_UNAVAILABLE"),
])
def test_ambiguous_context_is_unknown_in_both_tools_and_cannot_send_or_close(setup, reason):
    conn = DiplomacyConn()
    incoming(conn)
    conn.setup(setup)
    state = GameState(conn)
    sessions = run(state.get_diplomacy_sessions())
    deals = run(state.get_pending_deals())
    assert sessions.status == deals.status == "UNKNOWN"
    assert sessions.reason == deals.reason == reason
    assert deals.deals == []
    assert all(not (s.dialogue_text or s.reason_text or s.buttons or s.deal_summary) for s in sessions.sessions)
    for text in (narrate.narrate_diplomacy_sessions(sessions), narrate.narrate_pending_deals(deals)):
        assert "UNKNOWN" in text and "Current demand" not in text
        assert "No pending" not in text
    for accept in (True, False):
        assert run(state.respond_to_deal(1, accept)).startswith("ERR:")
    assert list(conn.lua.globals().mutations.values()) == []


def test_unchanged_text_never_auto_closes_native_dialogue_without_new_statement(monkeypatch):
    async def instant_sleep(_):
        pass
    monkeypatch.setattr(asyncio, "sleep", instant_sleep)
    from test_trade_progress import AsyncDiplomacyConn
    conn = AsyncDiplomacyConn()
    state = GameState(conn)
    run(state.get_diplomacy_sessions())
    conn.statement()
    assert "OUTCOME_UNKNOWN" in run(state.diplomacy_respond(1, "POSITIVE"))
    assert "OUTCOME_UNKNOWN" in run(state.diplomacy_respond(1, "POSITIVE"))
    assert list(conn.lua.globals().mutations.values()) == ["response"]
