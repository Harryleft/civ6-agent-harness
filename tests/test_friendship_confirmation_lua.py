"""Execute friendship submission and native-state reads through real GameState/Lua."""
from civ_api import patch_runtime

import asyncio
import sys

import pytest

from civ_api import GameState
from civ_api import LuaError
from test_diplomacy_context_lua import DiplomacyConn


class FriendshipConn(DiplomacyConn):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.lua.execute('''
sessions, infos, friendship_requests, observations = {}, {}, {}, 0
seed=123; turn=78; civilization="CIVILIZATION_SUMERIA"
Game.GetCurrentGameTurn=function() return turn end
GameConfiguration={GetValue=function() return seed end, IsPaused=function() return false end}
PlayerConfigurations[0]={GetCivilizationTypeName=function() return civilization end}
UI={IsGameCoreBusy=function() return false end}
PlayerConfigurations[1].GetCivilizationTypeName=function() return "CIVILIZATION_SWEDEN" end
DealManager.HasPendingDeal=function() return false end
Players[0].IsTurnActive=function() return true end
PlayerConfigurations[2].GetCivilizationTypeName=function() return "CIVILIZATION_ROME" end
valid=true;friendship_baseline=60;friendship_submitted=false
local diplo=Players[0]:GetDiplomacy()
diplo.IsDiplomaticActionValid=function() return valid, {FailureReasons={"native refused"}} end
DiplomacyManager.RequestSession=function(me, target, action)
    table.insert(friendship_requests, {owner=me, target=target, action=action})
    friendship_submitted=true
    sessions[target]=80
    infos[80]={FromPlayer=me,ToPlayer=target}
end
DiplomaticStates={DECLARED_FRIEND=9001}
GameInfo={DiplomaticStates={
    [60]={Hash=7004, StateType="DIPLO_STATE_UNFRIENDLY"},
    [22]={Hash=7002, StateType="DIPLO_STATE_FRIENDLY"},
    [87]={Hash=9001, StateType="DIPLO_STATE_DECLARED_FRIEND"},
    [44]={Hash=7000, StateType="DIPLO_STATE_ALLIED"},
}}
-- Arbitrary indices deliberately differ from the native state hashes/enums.
readbacks={{[0]=60,[1]=60}}
for owner=0,1 do
    local playerOwner=owner
    Players[owner].GetDiplomaticAI=function() return {
        GetDiplomaticStateIndex=function(_, target)
            assert(target==1-playerOwner, "query must read the reciprocal player pair")
            if not friendship_submitted then return friendship_baseline end
            if playerOwner==0 then observations=observations+1 end
            local row=readbacks[math.min(observations,#readbacks)]
            return row[playerOwner]
        end,
    } end
end
''')

    async def execute_write(self, source):
        self.calls.append(source)
        from lupa.lua51 import LuaError as NativeLuaError
        try:
            return await super().execute_write(source)
        except NativeLuaError as err:
            raise LuaError(str(err)) from err


def checked_rows(rows):
    if not isinstance(rows, list) or not all(isinstance(row,str) for row in rows):
        raise LuaError("Malformed native frame")
    return rows


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.fixture(autouse=True)
def short_confirmation(monkeypatch):
    # Windows 的调度粒度可能已超过 15 毫秒，给多次只读观察留出预算。
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", 0.1 if sys.platform == "win32" else 0.015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", 0.001)


@pytest.mark.parametrize("reason", ["native refused", "OUTCOME_UNKNOWN_RULE"])
def test_native_prevalidation_rejection_stays_original_and_has_zero_requests_or_confirmation(reason):
    conn = FriendshipConn()
    conn.lua.globals().valid = False
    conn.lua.globals().native_refusal = reason
    conn.lua.execute('Players[0]:GetDiplomacy().IsDiplomaticActionValid=function() return false, {FailureReasons={native_refusal}} end')
    state = GameState(conn)
    result = run(state.send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert not state.pending_action_summary
    assert result == f"Error: RELATIONSHIP_REFUSED|INVALID|{reason}"
    assert len(conn.lua.globals().friendship_requests) == 0
    assert conn.lua.globals().observations == 0
    assert len(conn.calls) == 2
    assert list(conn.lua.globals().mutations.values()) == []


@pytest.mark.parametrize("value", [0, "false"])
def test_unknown_eligibility_does_not_start_a_friendship_session(value):
    conn = FriendshipConn()
    conn.lua.globals().valid = value
    state = GameState(conn)
    result = run(state.send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert len(conn.lua.globals().friendship_requests) == 0
    assert "RELATIONSHIP_REFUSED" in result and not state.pending_action_summary


def test_native_action_may_be_valid_for_an_unverified_contact():
    conn = FriendshipConn()
    conn.lua.execute('Players[0]:GetDiplomacy().HasMet=function() return 0 end')
    result = run(GameState(conn).send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert len(conn.lua.globals().friendship_requests) == 0
    assert "NOT_MET" in result
