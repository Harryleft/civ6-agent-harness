"""Run the real assignment Lua with changes at native callback boundaries."""
import asyncio

import pytest
from civ_api import GameState
from test_spy_assignments import (
    AssignmentConn,
    OffMapAssignmentConn,
    quick_confirmation,  # noqa: F401 - autouse pytest fixture
)


def order(state, travel=False):
    call = state.spy_travel(196608, 10, 10) if travel else state.spy_mission(196608, "SIPHON_FUNDS", 11, 10)
    return asyncio.run(call)


def refused(conn, travel=False):
    state = GameState(conn)
    result = order(state, travel)
    assert conn.lua.eval("#submissions") == 0
    assert not state.pending_action_summary and result.outcome["status"] == "not_submitted"


ESCAPING = """
NotificationManager.GetList=function() return {91} end
NotificationManager.Find=function() return {
 IsDismissed=function() return false end,GetEndTurnBlocking=function() return 7 end} end
local dip=Players[0]:GetDiplomacy()
dip.GetNextEscapingSpyID=function() return u.id end
Players[0].GetDiplomacy=function() return dip end
"""


@pytest.mark.parametrize("change", [
    "UnitOperationTypes.PARAM_Y=UnitOperationTypes.PARAM_X",
    "GameInfo.UnitOperations[14].Hash=574548564.5",
    "GameInfo.UnitOperations[14]=GameInfo.UnitOperations[13]",
    "Events.UnitOperationStarted.Add=function() return false end",
    "u.finish=math.huge",
    ESCAPING,
    "NotificationManager.GetList=function() error('interrupted') end",
])
def test_incomplete_or_conflicting_assignment_inputs(change):
    conn = AssignmentConn()
    conn.lua.execute("u.x=10;u.y=10;" + change)
    refused(conn)


@pytest.mark.parametrize("change", [
    "u.op=13", "u.id=262144", "u.GetOwner=function() return 1 end", "u.x=11",
    "busy=true", "Game.GetWinningTeam=function() return 1 end", "Players[0].IsAlive=function() return false end",
    "city.owner=2", "city.id=131073", "city.x=11", "district.index=900", "district.x=12",
    "GameInfo.UnitOperations[14].OperationType='UNITOPERATION_SPY_GAIN_SOURCES'",
    "UnitOperationTypes.PARAM_Y='other'", ESCAPING,
])
def test_change_in_last_permission_callback_prevents_dispatch(change):
    conn = AssignmentConn()
    conn.lua.execute("""
u.x=10;u.y=10
local can=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(...)
 local ok,targets=can(...)
 if __civmcpSpyAssignment then """ + change + """ end
 return ok,targets
end
""")
    refused(conn)


@pytest.mark.parametrize("change", [
    "u.x=-9999;u.y=-9999",
    "Events.UnitRemovedFromMap.Add=function() return false end",
    ("local add=Events.UnitRemovedFromMap.Add;Events.UnitRemovedFromMap.Add=function(f) add(f);"
     "offmap={{NameIndex=37,Name=u.name,Level=u.level,XLocation=10,YLocation=10,ReturnTurn=49}} end"),
    ("local can=UnitManager.CanStartOperation;UnitManager.CanStartOperation=function(...) "
     "local ok=can(...);if __civmcpSpyAssignment then PlayersVisibility[0].IsRevealed=function() return false end end;return ok end"),
    ("local can=UnitManager.CanStartOperation;UnitManager.CanStartOperation=function(...) "
     "local ok=can(...);if __civmcpSpyAssignment then Players[1].IsAlive=function()return false end end;return ok end"),
])
def test_travel_cannot_leave_from_transit_or_use_expired_clearance(change):
    conn = OffMapAssignmentConn()
    conn.lua.execute(change)
    refused(conn, True)


@pytest.mark.parametrize("reply", ["0", "'false'", "{}", "false", "nil", "true"])
def test_request_return_requires_native_success_or_void(reply):
    conn = AssignmentConn()
    conn.lua.execute("""
u.x=10;u.y=10
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...) send(...);return """ + reply + """ end
""")
    state = GameState(conn)
    if reply in {"true", "nil"}:
        assert order(state).startswith("SPY_ASSIGNMENT_STARTED")
    else:
        assert "OUTCOME_UNKNOWN" in order(state) and "OUTCOME_UNKNOWN" in order(state)
        assert state.pending_action_summary
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "busy=true", "city.owner=2", "city.id=131073", "district.x=12",
    "u.op=13", "u.id=262144", "u.GetOwner=function() return 1 end",
    "GameInfo.UnitOperations[14].OperationType='UNITOPERATION_SPY_GAIN_SOURCES'",
    "GameInfo.UnitOperations[14].Index=13",
])
def test_change_during_end_turn_read_cannot_prove_assignment(change):
    conn = AssignmentConn()
    conn.lua.execute("""
u.x=10;u.y=10
u.GetSpyOperationEndTurn=function(self)
 if self.op==14 then """ + change + """ end
 return self.finish
end
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in order(state) and "OUTCOME_UNKNOWN" in order(state)
    assert state.pending_action_summary and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", ["u.x=19;u.y=17", "u.x=-9999;u.y=10", "u.x=11;u.y=10"])
def test_on_map_travel_operation_without_transit_position_is_not_evidence(change):
    conn = AssignmentConn()
    conn.lua.execute("local f=applyAssignment;applyAssignment=function(...) f(...);" + change + " end")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in order(state, True)
    assert state.pending_action_summary and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", ["busy=true", "city.owner=2", "units[u.id]=u", "plot.x=11"])
def test_offmap_proof_revalidates_target_and_absence_after_roster_read(change):
    conn = OffMapAssignmentConn()
    conn.lua.execute("""
local dip=Players[0]:GetDiplomacy()
local get=dip.GetNthOffMapSpy
dip.GetNthOffMapSpy=function(...)
 local row=get(...)
 """ + change + """
 return row
end
Players[0].GetDiplomacy=function() return dip end
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in order(state, True)
    assert state.pending_action_summary and conn.lua.eval("#submissions") == 1
