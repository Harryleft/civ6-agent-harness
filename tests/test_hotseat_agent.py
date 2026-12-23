"""Fixed-seat experiment: ownership, unknown outcomes, and native handoff."""
import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_delayed_congress_handoff_only_reads_original_request(agent):
    class Game:
        congress_pending = True
        confirmations = 0

        async def confirm_hotseat_congress_handoff(self):
            self.confirmations += 1
            if self.confirmations == 3:
                self.congress_pending = False
                return 'HS_HANDOFF|from:1|to:0|turn:218'
            return 'ERR:OUTCOME_UNKNOWN|Native handoff not ready'

    game = Game()
    result = asyncio.run(agent.wait_for_congress_handoff(game, timeout=1, interval=0))
    assert result.startswith('HS_HANDOFF|')
    assert game.confirmations == 3 and not game.congress_pending


def test_congress_confirmation_timeout_preserves_original_gate(agent):
    class Game:
        congress_pending = True
        confirmations = 0

        async def confirm_hotseat_congress_handoff(self):
            self.confirmations += 1
            return 'ERR:OUTCOME_UNKNOWN|Original votes remain pending'

    game = Game()
    result = asyncio.run(agent.wait_for_congress_handoff(game, timeout=0))
    assert 'OUTCOME_UNKNOWN' in result
    assert game.confirmations == 1 and game.congress_pending


@pytest.fixture
def agent(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("hotseat_agent_test", Path(__file__).parents[1] / "scripts/hotseat_agent.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "evidence").mkdir()
    module.run = tmp_path
    module.seat = 0

    async def logged(_ctx, _tool, _params, fn):
        return await fn()

    monkeypatch.setattr(module, "original_logged", logged)
    async def no_blockers(_game, _turn):
        return None
    monkeypatch.setattr(module, "_check_blockers", no_blockers)
    async def match_status(conn):
        return {"terminal": getattr(conn, "terminal", False), "turn": 1, "winner_team": 3,
                "victory_type": "VICTORY_CULTURE", "winners": [{"id": 3}], "alive": [True, True]}
    monkeypatch.setattr(module, "match_status", match_status)
    return module


class Connection:
    def __init__(self, *, local=0, human=True):
        self.local = local
        self.human = human
        self.closed = 0
        self.sent = 0

    async def execute_write(self, code):
        if 'print("HS|' in code:
            return [f"HS|true|{self.local}|1|false|true|{str(self.human).lower()}|true|-1896272000|CIVILIZATION_SUMERIA|CIVILIZATION_SWEDEN"]
        if 'print("CAN_END|' in code:
            return ["CAN_END|true"]
        if "UI.RequestAction" in code:
            self.sent += 1
            self.local = 1
            return ["HS_END_SENT"]
        raise AssertionError(code)

    async def disconnect(self):
        self.closed += 1


def context(conn):
    game = SimpleNamespace(conn=conn, pending_action_summary=None, save_pending=False,
                           replacement_pending=False, turn_pending=False, popup_pending=False,
                           pending_action_confirmation_entry=None, pending_recovery_facts={})
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=SimpleNamespace(game=game)))


def test_wrong_seat_does_not_invoke_action_or_create_pending(agent):
    conn = Connection(local=1)

    async def forbidden():
        pytest.fail("wrong-seat action ran")

    result = asyncio.run(agent.guarded_logged(context(conn), "unit_action", {"action": "fortify"}, forbidden))
    assert result.startswith("WAIT|")
    assert not agent.pending_path().exists()
    assert conn.closed == 1


def test_builtin_ai_seat_fails_closed(agent):
    conn = Connection(human=False)

    async def forbidden():
        pytest.fail("action ran with an AI-controlled seat")

    result = asyncio.run(agent.guarded_logged(context(conn), "unit_action", {"action": "fortify"}, forbidden))
    assert "Expected original four-leaf" in result
    assert not agent.pending_path().exists()
    assert conn.closed == 1


def test_lost_action_response_blocks_another_server_session(agent):
    conn = Connection()

    async def lost():
        raise OSError("response lost after submission")

    result = asyncio.run(agent.guarded_logged(context(conn), "unit_action", {"action": "fortify"}, lost))
    assert "OUTCOME_UNKNOWN" in result
    original_pending = agent.pending_path().read_text()
    agent.session_id = "replacement-server"

    async def forbidden():
        pytest.fail("an uncertain action was replayed")

    result = asyncio.run(agent.guarded_logged(context(conn), "unit_action", {"action": "fortify"}, forbidden))
    assert "OUTCOME_UNKNOWN" in result
    assert agent.pending_path().read_text() == original_pending
    assert conn.closed == 2


def test_handoff_completes_without_global_turn_growth_and_never_resends(agent):
    conn = Connection()
    ctx = context(conn)
    result = asyncio.run(agent.end_hotseat_turn(ctx))
    assert result == "HS_HANDOFF|from:0|to:1|turn:1|both_human:true"
    assert conn.sent == 1
    assert not agent.pending_path().exists()
    assert asyncio.run(agent.end_hotseat_turn(ctx)).startswith("WAIT|")
    assert conn.sent == 1


def test_cheat_action_not_exposed(agent):
    conn = Connection()

    async def forbidden():
        pytest.fail("unsupported action ran")

    result = asyncio.run(agent.guarded_logged(context(conn), "unit_action", {"action": "teleport"}, forbidden))
    assert result.startswith("REFUSED|")
    assert not agent.pending_path().exists()


def test_transient_listener_rearm_retries_only_read_preflight(agent):
    class Rearming(Connection):
        reads = 0

        async def execute_write(self, code):
            if 'print("HS|' in code:
                self.reads += 1
                if self.reads == 1:
                    raise ConnectionRefusedError("listener retiring old client")
            return await super().execute_write(code)

    conn = Rearming()
    actions = []

    async def confirmed():
        actions.append("submitted")
        return "FORTIFIED|unit:131073|ready:false"

    result = asyncio.run(agent.guarded_logged(context(conn), "unit_action", {"action": "fortify"}, confirmed))
    assert result.startswith("FORTIFIED|")
    assert conn.reads == 2 and actions == ["submitted"]


def test_read_only_queries_do_not_clear_an_uncertain_action(agent):
    prior = {"session": "older", "seat": 0, "tool": "unit_action", "params": {"action": "fortify"}, "phase": "submitted"}
    agent.write_pending(prior)

    async def read():
        return "fresh native facts"

    result = asyncio.run(agent.guarded_logged(context(Connection()), "get_units", {}, read))
    assert result == "fresh native facts"
    assert json.loads(agent.pending_path().read_text()) == prior


def test_popup_owner_survives_intermediate_hotseat_result(agent):
    ctx = context(Connection())
    async def waiting():
        ctx.request_context.lifespan_context.game.popup_pending = True
        return "Waiting for native confirmation"

    asyncio.run(agent.guarded_logged(ctx, "dismiss_popup", {}, waiting))
    assert json.loads(agent.pending_path().read_text())["domains"] == ["popup"]


def test_native_choice_blocks_end_without_submitting(agent, monkeypatch):
    async def blocked(_game, _turn):
        return "Choose research before ending"
    monkeypatch.setattr(agent, "_check_blockers", blocked)
    conn = Connection()
    result = asyncio.run(agent.end_hotseat_turn(context(conn)))
    assert result == "BLOCKED|Choose research before ending"
    assert conn.sent == 0
    assert not agent.pending_path().exists()


def test_action_group_stops_after_unknown_receipt(agent, monkeypatch):
    calls = []
    async def call(name, arguments, context):
        calls.append((name, arguments))
        return "ERR:OUTCOME_UNKNOWN|first action not confirmed"
    monkeypatch.setattr(agent.server.mcp._tool_manager, "call_tool", call)
    commands = [{"tool": "unit_action", "arguments": {"unit_id": 10, "action": "fortify"}},
                {"tool": "set_research", "arguments": {"tech_or_civic": "TECH_MINING"}}]
    result = asyncio.run(agent.hotseat_actions(json.dumps(commands), context(Connection())))
    assert "OUTCOME_UNKNOWN" in result
    assert calls == [("unit_action", commands[0]["arguments"])]


@pytest.mark.parametrize("tool", ["run_lua", "ack_runtime_result", "probe_runtime_action", "return_to_main_menu"])
def test_action_group_rejects_unsafe_tool_before_any_action(agent, monkeypatch, tool):
    async def forbidden(*args, **kwargs):
        pytest.fail("invalid group invoked a tool")
    monkeypatch.setattr(agent.server.mcp._tool_manager, "call_tool", forbidden)
    commands = [{"tool": "get_units"}, {"tool": tool, "arguments": {}}]
    assert asyncio.run(agent.hotseat_actions(json.dumps(commands), context(Connection()))).startswith("REFUSED|")


@pytest.mark.parametrize("receipt", [None, 17])
def test_group_stops_on_structured_unknown_or_undelivered_child(agent, monkeypatch, receipt):
    from mcp.types import CallToolResult

    calls = []
    async def call(name, arguments, context):
        calls.append(name)
        data = {"outcome": {"version": 1, "kind": "action", "status": "confirmed" if receipt else "unknown",
                            "data": {}, "code": None}}
        if receipt:
            data["runtime_receipt"] = receipt
        return CallToolResult(content=[], structuredContent=data)

    monkeypatch.setattr(agent.server.mcp._tool_manager, "call_tool", call)
    commands = [{"tool": "unit_action"}, {"tool": "set_research"}]
    result = asyncio.run(agent.hotseat_actions(json.dumps(commands), context(Connection())))
    assert calls == ["unit_action"]
    assert getattr(result, "runtime_receipt", None) == receipt
    assert json.loads(result)[0]["result"]["structuredContent"]["outcome"]["kind"] == "action"


def test_confirmed_begin_survives_bundled_read_failure(agent, monkeypatch):
    class Beginning(Connection):
        async def execute_in_named_state(self, name, code):
            assert name == "PlayerChange"
            self.sent += 1
            return ["HS_BEGIN_SENT"]
    async def unavailable(*args, **kwargs):
        raise OSError("read failed after confirmed begin")
    monkeypatch.setattr(agent.server.mcp._tool_manager, "call_tool", unavailable)
    conn = Beginning()
    result = asyncio.run(agent.begin_hotseat_turn(context(conn)))
    assert result.startswith("HS_READY|")
    assert "read failed" in result and "OUTCOME_UNKNOWN" not in result
    assert conn.sent == 1
    assert not agent.pending_path().exists()


def test_unknown_diplomacy_child_preserves_parent_and_never_allows_a_new_choice(agent):
    ctx = context(Connection())
    game = ctx.request_context.lifespan_context.game
    game.diplomacy_pending = False
    sent = []
    async def proposal():
        game.diplomacy_pending = True
        return "ACCEPTED|dialogue still open"
    async def response():
        if not sent:
            sent.append("EXIT submitted once")
            raise OSError("reply lost")
        return "OK:RESPONDED|SESSION_CLOSED"
    async def forbidden():
        pytest.fail("an unknown child was replaced by another intent")
    async def scenario():
        args = {"other_player_id": 3}
        await agent.guarded_logged(ctx, "propose_trade", args, proposal)
        choice = {"other_player_id": 3, "response": "EXIT"}
        assert "OUTCOME_UNKNOWN" in await agent.guarded_logged(ctx, "respond_to_diplomacy", choice, response)
        active = json.loads(agent.pending_path().read_text())
        assert active["tool"] == "respond_to_diplomacy" and active["parent"]["tool"] == "propose_trade"
        assert "OUTCOME_UNKNOWN" in await agent.guarded_logged(ctx, "propose_trade", args, forbidden)
        assert "OUTCOME_UNKNOWN" in await agent.guarded_logged(ctx, "respond_to_diplomacy", {**choice, "response": "ACCEPT"}, forbidden)
        await agent.guarded_logged(ctx, "respond_to_diplomacy", choice, response)
        assert json.loads(agent.pending_path().read_text())["tool"] == "propose_trade"
    asyncio.run(scenario())
    assert sent == ["EXIT submitted once"]


def test_votes_native_handoff_retires_only_exact_congress_owner(agent, monkeypatch):
    from civ_api import GameState
    from test_congress_hotseat import hotseat_connection
    conn=hotseat_connection()
    async def disconnect():
        pass
    conn.disconnect=disconnect
    async def read_phase(_):
        return ['HS','true',str(conn.lua.eval('Game.GetLocalPlayer()')), '67','false',
                'true','true','true','719665280','CIVILIZATION_SUMERIA','CIVILIZATION_SWEDEN']
    monkeypatch.setattr(agent,'phase',read_phase)
    game=GameState(conn)
    ctx=SimpleNamespace(request_context=SimpleNamespace(lifespan_context=SimpleNamespace(game=game)))
    result=asyncio.run(agent.guarded_logged(ctx,'queue_wc_votes',{'votes':'[]'},lambda:game.queue_wc_votes([])))
    assert result.startswith('HS_HANDOFF|from:0|to:1|turn:67')
    assert not agent.pending_path().exists() and not game.congress_pending
    assert conn.operations==[(0,'submit',{})] and conn.actions==['continue']


def test_native_terminal_completes_original_end_without_another_submission(agent):
    class Winning(Connection):
        async def execute_write(self, code):
            if 'UI.RequestAction' in code:
                self.sent+=1;self.terminal=True
                return ['HS_END_SENT']
            return await super().execute_write(code)
    conn=Winning()
    result=asyncio.run(agent.end_hotseat_turn(context(conn)))
    assert result.startswith('HS_GAME_OVER|') and conn.sent==1
    assert not agent.pending_path().exists()


def test_native_terminal_refuses_new_mutation_and_preserves_unknown_intent(agent):
    conn=Connection();conn.terminal=True
    prior={'tool':'unit_action','session':'old','phase':'submitted','params':{'action':'attack'}}
    agent.write_pending(prior)
    async def forbidden():
        pytest.fail('terminal game received another native action')
    result=asyncio.run(agent.guarded_logged(context(conn),'unit_action',{'action':'move'},forbidden))
    assert result.startswith('GAME_OVER|No new action submitted')
    assert json.loads(agent.pending_path().read_text())==prior and conn.sent==0



def test_hotseat_refuses_invalid_ballot_before_native_or_shared_request(agent, monkeypatch):
    from civ_api import server
    from civ_api import RuntimeJournal
    from test_server import make_ctx

    ctx = make_ctx(journal=RuntimeJournal(agent.run / "runtime"))
    monkeypatch.setattr(agent, "original_logged", server._logged)
    monkeypatch.setattr(server, "_logged", agent.guarded_logged)
    refused = asyncio.run(server.queue_wc_votes(ctx, '[{"option":1}]'))
    assert refused.outcome["data"]["submitted"] is False
    assert not agent.pending_path().exists()
    assert not ctx.request_context.lifespan_context.journal.path.exists()


@pytest.mark.parametrize("tool", ["begin_hotseat_turn", "end_hotseat_turn"])
def test_real_journal_allows_only_original_handoff_observation(agent, tmp_path, monkeypatch, tool):
    from civ_api import server
    from civ_api import GameState
    from civ_api import RuntimeJournal
    from test_server import make_ctx

    class LostHandoff(Connection):
        async def execute_in_named_state(self, context, code):
            assert context == "PlayerChange" and "OnOk()" in code
            self.sent += 1
            raise OSError("lost native PlayerChange reply")

        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if "UI.RequestAction" in code:
                raise OSError("lost native end-turn reply")
            return rows

    conn = LostHandoff()
    journal = RuntimeJournal(tmp_path / "journal")
    monkeypatch.setattr(agent, "original_logged", server._logged)
    async def facts(*args, **kwargs):
        return "offline facts"
    monkeypatch.setattr(server.mcp._tool_manager, "call_tool", facts)
    try:
        state = GameState(conn)
        ctx = make_ctx(game=state, journal=journal)
        entry = getattr(agent, tool)
        assert "OUTCOME_UNKNOWN" in asyncio.run(entry(ctx))
        original, = journal.requests()
        assert conn.sent == 1
        foreign = make_ctx(game=GameState(conn), journal=journal)
        assert "OUTCOME_UNKNOWN" in asyncio.run(entry(foreign))
        assert journal.requests() == [original] and conn.sent == 1
        confirmed = asyncio.run(entry(ctx))
        assert confirmed.startswith("HS_READY|" if tool == "begin_hotseat_turn" else "HS_HANDOFF|")
        assert conn.sent == 1 and journal.requests() == []
        receipt = journal.delivery()
        assert receipt["journal_id"] == original["journal_id"]
        acknowledged = asyncio.run(server.ack_runtime_result(ctx, confirmed.runtime_receipt))
        assert acknowledged.outcome["data"]["acknowledged"] == confirmed.runtime_receipt
        assert journal.delivery() is None
    finally:
        journal.close()


@pytest.mark.parametrize("reply", ["OUTCOME_UNKNOWN", "no structured receipt", "error_code"])
def test_batch_stops_before_new_write_without_clean_confirmation(agent, monkeypatch, reply):
    from mcp.types import CallToolResult

    calls = []

    async def call(name, arguments, context):
        calls.append(name)
        if reply == "error_code":
            return CallToolResult(content=[], structuredContent={"outcome": {
                "version": 1, "kind": "action", "status": "confirmed", "data": {}, "code": "OUTCOME_UNKNOWN"}})
        return reply

    monkeypatch.setattr(agent.server.mcp._tool_manager, "call_tool", call)
    commands = [{"tool": "unit_action"}, {"tool": "set_research"}]
    result = asyncio.run(agent.hotseat_actions(json.dumps(commands), context(Connection())))
    assert calls == ["unit_action"]
    assert len(json.loads(result)) == 1
