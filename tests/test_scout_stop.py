"""Normal turn advancement is separate from the same-turn reopening path."""
import asyncio

import pytest

from civ_api import GameState, lua
from test_end_turn import GameStateConn, clock, unit_frame
from test_turn_reopened import ReopenedConn


class ScoutTurn(ReopenedConn):
    def __init__(self, change=""):
        super().__init__()
        self.native.lua.execute("""
GameInfo.Units={[5]={UnitType="UNIT_SCOUT"}}
unit.GetType=function() return 5 end
function stop(id,op)
 Events.UnitOperationDeactivated.Fire(0,262146,op or -1676983098,1)
 Events.UnitOperationsCleared.Fire(0,id or 262146,0,0)
end
""")
        self.change = change

    async def execute_write(self, source):
        if source == lua.build_units_query():
            uid = self.native.lua.eval("unit.id")
            ready = self.turn == 58 and self.native.lua.eval("unit.ready")
            return unit_frame([["UNIT", uid, uid % 65536, "Scout", "UNIT_SCOUT", 35, 18, 3, 3,
                                95, 100, 10, 0, 0, [], False, False, "", 0, [], "", ready]])
        if "ACTION_ENDTURN" in source:
            rows = self.run_native(source)
            self.native.lua.execute("Events.LocalPlayerTurnEnd.Fire();unit.ready=true")
            self.native.lua.execute(self.change)
            self.turn += 1
            self.native.lua.execute("turn=58;Events.LocalPlayerTurnBegin.Fire()")
            if self.lose_reply:
                raise OSError("missing response")
            return rows
        if "COMBAT_DEATH|" in source:
            return self.run_native(source)
        return await GameStateConn.execute_write(self, source)


@pytest.mark.parametrize("events", ["stop()", "turn=58;stop()", "stop();Events.UnitOperationsCleared.Fire(1,262146,0,0)"])
def test_exploration_stopped_before_next_turn_without_resubmission(events, clock):
    conn = ScoutTurn(events)
    conn.lose_reply = True
    game = GameState(conn)
    assert "result unknown" in asyncio.run(game.end_turn())
    report = asyncio.run(game.end_turn())
    assert "Turn 57 -> 58" in report
    assert report.count("Auto-exploration stopped") == 1 and "id:262146" in report
    assert conn.native.lua.eval("requests") == 1


@pytest.mark.parametrize("events", [
    "stop(327682)", "stop(nil,10)", "stop();unit.id=327682", "stop();unit.ready=false",
    "stop();Events.LocalPlayerChanged.Fire()", "seed=4;stop();seed=-1896272000",
    "Events.UnitOperationDeactivated.Fire(0,262146,-1676983098,1)",
    "Events.UnitOperationsCleared.Fire(0,262146,0,0)",
    "stop();GameInfo.Units[5].UnitType='UNIT_SKIRMISHER'",
    "stop();Events.UnitOperationDeactivated.Fire(0,262146,10,1)",
])
def test_unknown_or_changed_operation_is_not_a_stop(events, clock):
    report = asyncio.run(GameState(ScoutTurn(events)).end_turn())
    assert "Turn 57 -> 58" in report and "Auto-exploration stopped" not in report
