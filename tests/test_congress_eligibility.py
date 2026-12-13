"""Execute Congress programs at the GameState/FakeConn seam, without Civ6.

Lua 5.1 matches the game's language; only native APIs are faked. In particular,
the fixture does not implement proposal eligibility or vote-plan validation.
"""

import asyncio

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState


class CongressConn:
    def __init__(self, proposals, *, stage="STAGE2", resolutions=None):
        self.lua = LuaRuntime()
        self.rows = []
        self.operations = []
        self.actions = []
        self.opens = []
        self.lose_reply = False
        globals_ = self.lua.globals()
        globals_.print = lambda row: self.rows.append(str(row))
        globals_.record_operation = lambda owner, operation, params: self.operations.append(
            (owner, operation, dict(params))
        )
        globals_.record_action = self.actions.append
        globals_.record_open = lambda: self.opens.append("open")
        globals_.proposals = (
            self.lua.table_from(proposals, recursive=True)
            if isinstance(proposals, (dict, list)) else proposals
        )
        globals_.resolutions = self.lua.table_from(resolutions or [], recursive=True)
        globals_.segment = {
            "STAGE1": "TURNSEG_WORLDCONGRESS_1",
            "STAGE2": "TURNSEG_WORLDCONGRESS_2",
            "RESOLUTION": "TURNSEG_WORLDCONGRESS_RESOLUTION",
        }.get(stage, "TURNSEG_NORMAL")
        self.lua.execute("""
in_session = true
Game = {
    GetWinningTeam = function() return -1 end,
    GetLocalPlayer = function() return 0 end,
    GetCurrentGameTurn = function() return 67 end,
    GetCurrentTurnSegment = function() return segment end,
    GetWorldCongress = function() return {
        IsInSession = function() return in_session end,
        GetMeetingStatus = function() return {TurnsLeft=0} end,
        GetProposals = function() return proposals end,
        GetResolutions = function() return resolutions end,
        GetVotesandFavorCost = function() return {MaxVotes=5, [0]=0, [1]=10, [2]=30, [3]=60, [4]=100} end,
    } end,
}
PlayerConfigurations = {[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}}
GameConfiguration = {GetValue=function() return 719665280 end, IsPaused=function() return false end}
Players = {[0]={IsAlive=function() return true end, GetFavor=function() return 10 end, GetDiplomacy=function() return {HasMet=function() return true end} end}}
Locale = {Lookup=function(value) return tostring(value) end}
DB = {MakeHash=function(value) return value end}
GameInfo = {
    Resolutions = setmetatable({[13]={Hash=13, ResolutionType="TEST", Name="Resolution"}}, {__call=function(self)
        local key = nil
        return function() key = next(self, key); return key and self[key] end
    end}),
    ProposalTypes = {EMERGENCY={}},
    VotingBlockers = {
        BOTH={NoUpvote=true, NoDownvote=true},
        UP={NoUpvote=true, NoDownvote=false},
        DOWN={NoUpvote=false, NoDownvote=true},
    },
}
local intro = {visible=true, IsVisible=function(self) return self.visible end}
local popup = {visible=false, IsVisible=function(self) return self.visible end}
ContextPtr = {LookUpControl=function(_, path)
    if path == "/InGame/WorldCongressIntro" then return intro end
    if path == "/InGame/WorldCongressPopup" then return popup end
end}
UIManager = {DequeuePopup=function(_, control) control.visible=false end}
LuaEvents = {
    WorldCongressIntro_ShowWorldCongress=function() record_open(); popup.visible=true end,
    DiplomacyActionView_HideCongress=function() popup.visible=false end,
    WorldCongressPopup_HideWorldCongressBetweenTurns=function() end,
}
local function event()
    local listeners = {}
    return {
        Add=function(handler) listeners[handler]=true end,
        Remove=function(handler) listeners[handler]=nil end,
        Fire=function() for handler in pairs(listeners) do handler(0) end end,
    }
end
Events = {WorldCongressStage1=event(), WorldCongressStage2=event()}
PlayerOperations = {
    WORLD_CONGRESS_RESOLUTION_VOTE="vote", WORLD_CONGRESS_SUBMIT_TURN="submit",
    PARAM_RESOLUTION_TYPE="hash", PARAM_WORLD_CONGRESS_VOTES="votes",
    PARAM_RESOLUTION_OPTION="option", PARAM_RESOLUTION_SELECTION="target",
}
ActionTypes = {ACTION_ENDTURN="continue"}
UI = {RequestPlayerOperation=function(...) return record_operation(...) end,
      RequestAction=function(...) return record_action(...) end}
""")

    async def execute_write(self, code):
        before = (len(self.operations), len(self.actions), len(self.opens))
        self.rows.clear()
        self.lua.execute(code)
        if self.lose_reply and before != (len(self.operations), len(self.actions), len(self.opens)):
            self.lose_reply = False
            raise ConnectionError("lost after native execution")
        return [row for row in self.rows if row != "---END---"]


def proposal_status(*proposals):
    rows = [({"TypeName": f"FIXTURE_PROPOSAL_{i}", "Target": 100+i,
              "Name": "Fixture proposal", "Description": "Fixture description"} | proposal)
            if isinstance(proposal, dict) else proposal for i, proposal in enumerate(proposals)]
    return {"Proposals": {"EMERGENCY": {"ProposalsOfType": rows}}}


@pytest.mark.parametrize("stage", ["RESOLUTION", "UNKNOWN", "NONE"])
def test_nonvoting_or_unknown_native_stage_cannot_open_or_continue(stage):
    conn = CongressConn(proposal_status(), stage=stage)
    state = GameState(conn)
    assert "WC_OPEN_UNAVAILABLE" in asyncio.run(state.open_world_congress())
    assert "WC_PHASE_UNKNOWN" in asyncio.run(state.queue_wc_votes([]))
    assert conn.opens == conn.operations == conn.actions == []


def test_completed_stage1_receipt_does_not_confirm_or_revote_stage2():
    conn = CongressConn(proposal_status(), stage="STAGE1", resolutions=[{"Type": 13}])
    state = GameState(conn)
    assert "WC_STAGE_CONTINUE_REQUESTED|stage:STAGE1" in asyncio.run(state.queue_wc_votes([
        {"hash": 13, "option": 1, "target": 0, "votes": 1},
    ]))
    conn.lua.globals().segment = "TURNSEG_WORLDCONGRESS_2"
    status = asyncio.run(state.get_world_congress())
    assert status.local_request == "STALE"
    assert status.resolutions == []
    assert "WC_STAGE_CONTINUE_REQUESTED|stage:STAGE2" in asyncio.run(state.queue_wc_votes([]))
    assert [op[1] for op in conn.operations] == ["vote", "submit", "submit"]
    assert conn.actions == ["continue", "continue"]
