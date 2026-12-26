"""Observed T69 interrupted movement through public GameState and Lua 5.1."""
from civ_api import patch_runtime

import asyncio

import pytest
from lupa.lua51 import LuaError as NativeLuaError

from civ_api import LuaError
from civ_api import GameState
from test_move_target_lua import TargetMovementConn


@pytest.fixture(autouse=True)
def short_confirmation(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", 0.015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", 0.001)


class InterruptedMoveConn(TargetMovementConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
x,y,turn,seed=41,27,69,-1896272000
can_target=true
unit.GetID=function() return 786437 end
unit.GetOwner=function() return 0 end
unit.GetMovesRemaining=function() return moves end
unit.GetMovementMovesRemaining=function() return moves end
unit.IsReadyToMove=function() return true end
moves=2
UnitOperationTypes.MOVE_TO=1477390184
GameInfo.UnitOperations={UNITOPERATION_MOVE_TO={Hash=1477390184,Index=19}}
UI.IsProcessingMessages=function() return false end
queued=nil
UnitManager.GetQueuedDestination=function() return queued end
move_listeners={}
for _,name in ipairs({"UnitOperationAdded","UnitMoveComplete","UnitOperationDeactivated","UnitOperationsCleared"}) do
 local handlers={};move_listeners[name]=handlers
 Events[name]={Add=function(handler) handlers[handler]=true end,
  Remove=function(handler) handlers[handler]=nil end,
  Fire=function(...)
   local copy={};for handler in pairs(handlers) do table.insert(copy,handler) end
   for _,handler in ipairs(copy) do handler(unpack(arg)) end
  end}
end
function interruptedMove(u)
 -- Old ALERT cleanup precedes the operation this request actually adds.
 Events.UnitOperationDeactivated.Fire(0,u:GetID(),-448283625,1)
 Events.UnitOperationsCleared.Fire(0,u:GetID(),0,0)
 Events.UnitOperationAdded.Fire(0,u:GetID(),0,19)
 x,y,moves=42,27,1
 Events.UnitMoveComplete.Fire(0,u:GetID(),42,27)
 Events.UnitOperationDeactivated.Fire(0,u:GetID(),1477390184,1)
 Events.UnitOperationsCleared.Fire(0,u:GetID(),0,0)
end
UnitManager.RequestOperation=function(u,operation,params)
 submissions=submissions+1
 interruptedMove(u)
end
function moveListenerCount()
 local count=0
 for _,handlers in pairs(move_listeners) do for _ in pairs(handlers) do count=count+1 end end
 return count
end
''')

    async def execute_write(self, code):
        try:
            return await super().execute_write(code)
        except NativeLuaError as exc:
            raise LuaError(str(exc)) from exc


class StationaryMoveConn(InterruptedMoveConn):
    """T43 的位置和行动力变化。清空事件链由测试明确提供，旧日志本身不能证明它发生。"""

    def __init__(self):
        super().__init__()
        self.lua.execute('''
x,y,turn,seed,moves,ready=27,30,43,20260403,2,false
PlayerConfigurations[0].GetCivilizationTypeName=function() return "CIVILIZATION_ROME" end
unit.GetID=function() return 131073 end
unit.IsReadyToMove=function() return ready end
function interruptedMove(u)
 Events.UnitOperationAdded.Fire(0,u:GetID(),0,19)
 moves,ready=1,true
 Events.UnitOperationDeactivated.Fire(0,u:GetID(),1477390184,1)
 Events.UnitOperationsCleared.Fire(0,u:GetID(),0,0)
end
''')


@pytest.mark.parametrize("change", [
    None, "moves=2", "ready=false", "queued=28026", "turn=44", "x=28",
    "UI.IsProcessingMessages=function() return true end",
    "Events.UnitOperationAdded.Fire=function() end",
    "Events.UnitMoveComplete.Add=function() return false end",
    "Events.UnitOperationDeactivated.Fire=function() end",
    "Events.UnitOperationsCleared.Fire=function() end",
])
def test_stationary_move_requires_spent_moves_and_original_clear_events(change):
    conn = StationaryMoveConn()
    if change and change.startswith("Events."):
        conn.lua.execute(change)
    elif change:
        conn.lua.execute("local perform=interruptedMove; function interruptedMove(u) perform(u); " + change + " end")
    state = GameState(conn)
    result = asyncio.run(state.move_unit(131073, 26, 28))
    if change is None:
        # 正常注册不返回值（nil），只有显式 false 表示失败。
        assert conn.lua.eval("moveListenerCount()") == 4
        assert "BLOCKED" in result and "now_at:27,30" in result
        assert state.pending_action_summary is None
        assert conn.lua.eval("__civmcpMoveSegment.closed")
    else:
        assert "OUTCOME_UNKNOWN" in result
        assert state.pending_action_summary is not None
        if change.startswith("Events.UnitMoveComplete.Add"):
            assert conn.lua.eval("moveListenerCount()") == 0
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("change", [
    "__civmcpMoveSegment.token='old-request'",
    "__civmcpMoveSegment.fromY=26",
    "__civmcpMoveSegment.targetY=28",
    "__civmcpMoveSegment.owner=1",
    "__civmcpMoveSegment.id=851973",
    "__civmcpMoveSegment.entered=false",
    "__civmcpMoveSegment.moveX=nil",
    "x,y=41,27",  # No lasting displacement.
    "unit.GetID=function() return 851973 end",  # Same low index, new generation.
])
def test_original_request_entity_origin_and_intent_are_required(change):
    conn = InterruptedMoveConn()
    conn.lua.execute('''
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 request(unpack(arg))
 CHANGE
end
'''.replace("CHANGE", change))
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.move_unit(786437, 42, 29))
    assert state.pending_action_summary is not None
    assert conn.lua.eval("submissions") == 1


def test_next_explicit_move_replaces_only_retired_native_observers():
    conn = InterruptedMoveConn()
    state = GameState(conn)
    assert "PATH_INTERRUPTED" in asyncio.run(state.move_unit(786437, 42, 29))
    token = conn.lua.globals().__civmcpMoveSegment.token
    conn.lua.execute('''
UnitManager.RequestOperation=function(u,operation,params)
 submissions=submissions+1
 x,y=params[2],params[3]
 Events.UnitOperationSegmentComplete.Fire(0,u:GetID())
end
''')
    result = asyncio.run(state.move_unit(786437, 43, 27))
    assert "now_at:43,27" in result
    assert conn.lua.eval("submissions") == 2
    assert conn.lua.eval("moveListenerCount()") == 4
    assert conn.lua.globals().__civmcpMoveSegment.token != token


@pytest.mark.parametrize("corrupt", [
    lambda row: None,
    lambda row: "MOVE_INTERRUPTED|truncated",
    lambda row: row.replace("entered:true", "entered:false"),
    lambda row: row.replace("returned:true", "returned:unknown"),
    lambda row: row.replace("chain:CLEARED", "chain:ADDED"),
    lambda row: row.replace("queue:nil", "queue:unknown"),
    lambda row: row.replace("|42|27|entered", "|NaN|27|entered"),
])
def test_incomplete_native_receipt_cannot_retire_owner(corrupt):
    class CorruptReplyConn(InterruptedMoveConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            result = []
            for row in rows:
                value = corrupt(row) if row.startswith("MOVE_INTERRUPTED|") else row
                if value is not None:
                    result.append(value)
            return result

    conn = CorruptReplyConn()
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.move_unit(786437, 42, 29))
    assert state.pending_action_summary is not None
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("missing", [
    "UnitOperationAdded", "UnitMoveComplete", "UnitOperationDeactivated", "UnitOperationsCleared",
])
def test_unavailable_alternative_observer_keeps_existing_segment_confirmation(missing):
    conn = InterruptedMoveConn()
    conn.lua.execute(f"Events.{missing}.Add=function() error('observer unavailable') end")
    conn.lua.execute('''
UnitManager.GetQueuedDestination=function() return 29042 end
UnitManager.RequestOperation=function(u)
 submissions=submissions+1
 x,y,moves=42,27,1
 Events.UnitOperationSegmentComplete.Fire(0,u:GetID())
end
''')
    state = GameState(conn)
    result = asyncio.run(state.move_unit(786437, 42, 29))
    assert "native segment complete" in result and "now_at:42,27" in result
    assert conn.lua.eval("submissions") == 1
    assert conn.lua.eval("moveListenerCount()") == 0
