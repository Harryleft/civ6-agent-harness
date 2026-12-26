import asyncio

import pytest

from civ_api import GameState, parse_command, patch_runtime, server
from test_server import app_of, make_ctx
from test_unit_status import ScoutConn


class CancelScout(ScoutConn):
    def __init__(self):
        super().__init__()
        self.core.lua.execute("op=-1676983098;pending=true;moves=0")
        self.lua.globals().stop_core = lambda: self.core.lua.execute("op=-1;pending=false")
        self.lua.execute("""
u.pending=true;u.ready=false;u.activity=3;u.moves=0
u.HasPendingOperations=function()return u.pending end
UnitManager.GetQueuedDestination=function()return u.queue end
GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Hash=-1676983098
GameInfo.UnitCommands={UNITCOMMAND_CANCEL={Hash=533311341}}
UnitCommandTypes={CANCEL=533311341}
Events.UnitCommandStarted=event()
Events.UnitOperationDeactivated=event()
Events.UnitOperationsCleared=event()
commands=0
UnitManager.CanStartCommand=function(actor,cmd,loose,details)
 assert(actor==u and cmd==533311341 and loose==false and details==true)
 return u.pending and u.allowed
end
function finish()
 u.pending=false;u.activity=0
 if not keepCore then stop_core() end
 if not noOpEvent then Events.UnitOperationDeactivated.Fire(0,u.id,opHash or -1676983098,0) end
 if not noCmdEvent then Events.UnitCommandStarted.Fire(0,cmdActor or u.id,cmdHash or 533311341,0,0) end
end
UnitManager.RequestCommand=function(actor,cmd)
 commands=commands+1
 assert(actor==u and cmd==533311341)
 if not deferred then finish() end
 if refused then return false end
end
""")
        self.during_core = ""
        self.core_reads = 0
        self.lose_reply = False

    async def execute_write(self, source):
        before = self.lua.eval("commands")
        rows = await super().execute_write(source)
        if self.lose_reply and self.lua.eval("commands") > before:
            self.lose_reply = False
            raise OSError("missing acknowledgement")
        return rows

    async def execute_read(self, source):
        self.core_reads += 1
        rows = await self.execute_in_named_state("GameCore_Tuner", source)
        if self.core_reads == 1:
            self.lua.execute(self.during_core)
        return rows


@pytest.fixture
def game(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .02)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    return GameState(CancelScout())


def cancel(game, uid=196608):
    ctx = make_ctx()
    app_of(ctx).game = game
    return asyncio.run(server.unit_action(ctx, uid, "cancel_explore"))


def test_scout_cancel_from_cli_to_native_when_moves_exhausted(game):
    command = parse_command("unit cancel-explore 196608 --dry-run")
    assert command.tool == "unit_action" and command.arguments == {"unit_id": 196608, "action": "cancel_explore"}
    result = cancel(game)
    assert result.startswith("EXPLORATION_CANCELLED|unit:196608"), result
    assert result.outcome["status"] == "confirmed" and game.pending_action_summary is None
    assert game.conn.lua.eval("commands==1 and u.moves==0 and not u.ready and #submissions==0")
    assert asyncio.run(game.get_unit_status(196608))["data"]["auto_exploring"] is False
    assert cancel(game).outcome["status"] == "not_submitted"
    assert game.conn.lua.eval("commands") == 1


@pytest.mark.parametrize("change", [
    "u.queue=0", "u.queue=8", "u.queue=false", "UnitManager.GetQueuedDestination=nil",
    "GameInfo.Units[1].UnitType='UNIT_WARRIOR'", "u.id=262144", "u.GetOwner=function()return 1 end",
    "u.pending=false", "u.pending=nil", "u.allowed=false", "u.allowed=nil", "busy=true",
    "u.activity=0", "UnitManager.CanStartCommand=nil", "UnitManager.RequestCommand=nil",
    "UnitCommandTypes.CANCEL=4", "Events.UnitCommandStarted=nil", "Events.UnitOperationDeactivated=nil",
])
def test_refuse_other_queues_units_or_unavailable_ui_before_dispatch(game, change):
    game.conn.lua.execute(change)
    result = cancel(game)
    assert result.outcome["status"] == "not_submitted" and game.pending_action_summary is None
    assert game.conn.lua.eval("commands==0 and #submissions==0")


@pytest.mark.parametrize("change", [
    "op=-1;pending=false", "op=10;GameInfo.UnitOperations[10]={Hash=10}", "pending=false",
    "unit.GetOperationType=nil", "fullid=262144", "owner=1", "x=10", "turn=42", "seed=0",
])
def test_generic_activity_never_substitutes_for_current_exploration(game, change):
    game.conn.core.lua.execute(change)
    assert cancel(game).outcome["status"] == "not_submitted"
    assert game.conn.lua.eval("commands") == 0


@pytest.mark.parametrize("change", [
    "u.queue=2", "turn=42", "u.id=262144", "u.moves=3", "u.allowed=false",
    "Events.UnitOperationAdded.Fire(0,u.id,0,5)", "Events.UnitOperationDeactivated.Fire(0,u.id,-1676983098,0)",
])
def test_recheck_after_core_read_before_generic_cancel(game, change):
    game.conn.during_core = change
    assert cancel(game).outcome["status"] == "not_submitted"
    assert game.conn.lua.eval("commands") == 0


@pytest.mark.parametrize("change", [
    "noOpEvent=true", "noCmdEvent=true", "opHash=10", "cmdHash=11", "cmdActor=262144",
    "keepCore=true", "refused=true", "local f=finish;function finish() f();u.queue=1 end",
    "local f=finish;function finish() f();u.moves=1 end",
])
def test_incomplete_evidence_cannot_confirm_or_replay(game, change):
    game.conn.lua.execute(change)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in cancel(game)
    assert game.conn.lua.eval("commands") == 1 and game.pending_action_summary


def test_delayed_native_events_confirm_only_original_request(game):
    game.conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in cancel(game)
    game.conn.lua.execute("finish()")
    assert cancel(game).startswith("EXPLORATION_CANCELLED|unit:196608")
    assert game.conn.lua.eval("commands") == 1 and game.pending_action_summary is None


def test_slot_id_cannot_cancel_a_different_generation(game):
    assert cancel(game, 0).outcome["status"] == "not_submitted"
    assert game.conn.lua.eval("commands") == 0


def test_lost_cancel_reply_checks_both_contexts_without_another_command(game):
    game.conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in cancel(game)
    assert cancel(game).startswith("EXPLORATION_CANCELLED|unit:196608")
    assert game.conn.lua.eval("commands") == 1


def test_replacement_operation_does_not_count_as_an_empty_queue(game):
    game.conn.lua.globals().stop_core = lambda: game.conn.core.lua.execute(
        "op=10;pending=true;GameInfo.UnitOperations[10]={Hash=10}")
    assert "OUTCOME_UNKNOWN" in cancel(game)
    assert game.conn.lua.eval("commands") == 1
