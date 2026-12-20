"""原生明确拒绝使团时完成请求，缺少证据时保留不确定状态。"""
from civ_api import patch_runtime

import asyncio

import pytest

from civ_api import GameState
from test_access_confirmation_lua import AccessConn


class RefusalConn(AccessConn):
    def __init__(self, action):
        super().__init__()
        self.lua.globals().refusal_action = action
        self.lua.execute('''
charge_access=false
refusal={SessionID=80,StatementType=refusal_action,StatementSubType="AI_REFUSE_DEAL",ResponseType="NEGATIVE",FromPlayer=1}
local listeners={}
Events.DiplomacyStatement={Add=function(fn) listeners[fn]=true end,Remove=function(fn) listeners[fn]=nil end}
DiplomacyManager.GetKeyName=function(value) return value end
local close=DiplomacyManager.CloseSession
DiplomacyManager.CloseSession=function(sid)
 close(sid)
 for fn in pairs(listeners) do fn(1,0,refusal) end
 infos[sid]=nil
end
''')


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", 0.02)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", 0.001)


@pytest.mark.parametrize("action", ["DIPLOMATIC_DELEGATION", "RESIDENT_EMBASSY"])
def test_explicit_native_refusal_with_closed_session_and_unchanged_gold_completes(action):
    conn = RefusalConn(action)
    state = GameState(conn)
    result = asyncio.run(state.send_diplomatic_action(1, action))
    assert result.startswith("REJECTED|Sweden refused your ")
    assert not state.pending_action_summary
    assert conn.lua.globals().gold == 100
    assert len(conn.lua.globals().friendship_requests) == 1


@pytest.mark.parametrize("setup", [
    "refusal.SessionID=81",
    "refusal.FromPlayer=2",
    'refusal.StatementType="DECLARE_FRIENDSHIP"',
    'refusal.StatementSubType="AI_ACCEPT_DEAL"',
    'refusal.ResponseType="POSITIVE"',
    "charge_access=true",
    "access_steps={true}",
])
def test_unrelated_or_conflicting_refusal_does_not_retire_or_resubmit(setup):
    conn = RefusalConn("DIPLOMATIC_DELEGATION")
    conn.lua.execute(setup)
    state = GameState(conn)
    first = asyncio.run(state.send_diplomatic_action(1, "DIPLOMATIC_DELEGATION"))
    second = asyncio.run(state.send_diplomatic_action(1, "DIPLOMATIC_DELEGATION"))
    assert "OUTCOME_UNKNOWN" in first and "OUTCOME_UNKNOWN" in second
    assert state.pending_action_summary
    assert len(conn.lua.globals().friendship_requests) == 1


def test_friendship_refusal_uses_native_declare_friend_key_and_unchanged_bilateral_states():
    conn = RefusalConn("DECLARE_FRIEND")
    state = GameState(conn)
    result = asyncio.run(state.send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert result == "REJECTED|Sweden refused your friendship"
    assert not state.pending_action_summary
    assert len(conn.lua.globals().friendship_requests) == 1


def test_refusal_without_a_session_before_request_cannot_resolve_later_embassy():
    conn = RefusalConn("RESIDENT_EMBASSY")
    conn.lua.execute("""
    local add=Events.DiplomacyStatement.Add
    Events.DiplomacyStatement.Add=function(fn)
     refusal.SessionID=nil
     fn(1,0,refusal)
     refusal.StatementType='UNRELATED'
     refusal.SessionID=80
     add(fn)
    end
    """)
    game = GameState(conn)
    for _ in range(2):
        reply = asyncio.run(game.send_diplomatic_action(1, "RESIDENT_EMBASSY"))
        assert "OUTCOME_UNKNOWN" in reply and game.pending_action_summary
        assert conn.lua.eval("#friendship_requests==1")
