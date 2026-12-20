"""Public Congress ownership with real Lua and a native-engine/transport adapter."""
import asyncio
import json

import pytest

from civ_api import server
from civ_api import LuaError
from civ_api import GameState
from test_congress_eligibility import CongressConn, proposal_status
from test_server import app_of, make_ctx


class LifecycleCongressConn(CongressConn):
    def __init__(self):
        super().__init__(proposal_status(), stage="STAGE1", resolutions=[{"Type": 13}])
        self.drop = False
        self.cancel = False
        self.fail_read = False
        self.lua.execute('''
turn,seed=67,719665280
Game.GetCurrentGameTurn=function() return turn end
GameConfiguration.GetValue=function() return seed end
native_operation=UI.RequestPlayerOperation
native_action=UI.RequestAction
requests=0
UI.RequestPlayerOperation=function(owner,op,params)
 requests=requests+1
 native_operation(owner,op,params)
 if refuse_at==requests then return false end
 if error_at==requests then error('native operation failed after entry') end
end
UI.RequestAction=function(action)
 requests=requests+1
 native_action(action)
 if refuse_at==requests then return false end
 if error_at==requests then error('native action failed after entry') end
end
''')

    async def execute_write(self, code):
        if self.fail_read:
            raise OSError('native context read unavailable')
        before = (len(self.operations), len(self.actions), len(self.opens))
        try:
            rows = await super().execute_write(code)
        except Exception as exc:
            raise LuaError(str(exc)) from exc
        if before != (len(self.operations), len(self.actions), len(self.opens)):
            if self.cancel:
                self.cancel = False
                raise asyncio.CancelledError()
            if self.drop:
                self.drop = False
                raise OSError('native entered; transport response lost')
        return rows

    async def execute_read(self, code):
        return await self.execute_write(code)


PLAN = [{"hash": 13, "option": 1, "target": 0, "votes": 1}]


def setup():
    conn = LifecycleCongressConn()
    state = GameState(conn)
    ctx = make_ctx()
    app_of(ctx).game = state
    return conn, state, ctx


@pytest.mark.parametrize("method,args", [("vote_world_congress", (13, 1, 0, 1)), ("submit_congress", ())])
def test_direct_partial_vote_or_submit_cannot_bypass_explicit_plan(method, args):
    conn, state, _ = setup()
    result = asyncio.run(getattr(state, method)(*args))
    assert "WC_EXPLICIT_PLAN_REQUIRED" in result
    assert conn.operations == conn.actions == []


def test_lost_vote_reply_retains_plan_blocks_other_entrypoints_and_repeated_call_only_reads():
    conn, state, ctx = setup()
    conn.drop = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
    assert state.congress_pending
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.set_research('TECH_MINING'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.run_lua(ctx, 'write_without_plan=true'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.queue_wc_votes([PLAN[0] | {'option': 2}]))
    result = asyncio.run(state.queue_wc_votes(PLAN))
    assert 'CONTINUE_REQUESTED' in result
    assert state.congress_pending
    assert len(conn.operations) == 2
    assert conn.actions == ['continue']


@pytest.mark.parametrize('failure', ['false', 'error'])
@pytest.mark.parametrize('step', [1, 2, 3])
def test_native_failure_stops_remaining_phases_and_never_replays_even_after_stage_change(step, failure):
    conn, state, ctx = setup()
    conn.lua.execute(f'{"refuse_at" if failure == "false" else "error_at"}={step}')
    result = asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
    assert 'OUTCOME_UNKNOWN' in result
    assert len(conn.operations) + len(conn.actions) == step
    conn.lua.execute('turn=68; in_session=false; segment="TURNSEG_NORMAL"')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.queue_wc_votes(PLAN))
    assert state.congress_pending
    assert len(conn.operations) + len(conn.actions) == step


def test_open_already_visible_is_a_confirmed_noop():
    conn, state, _ = setup()
    assert 'WC_VOTING_OPEN' in asyncio.run(state.open_world_congress())
    assert 'WC_VOTING_ALREADY_OPEN' in asyncio.run(state.open_world_congress())
    assert not state.congress_pending
    assert conn.opens == ['open']


def test_queries_do_not_retire_or_resume_a_registered_or_completed_plan():
    conn, state, ctx = setup()
    conn.lua.execute('in_session=false; segment="TURNSEG_NORMAL"')
    assert 'REGISTERED' in asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
    for _ in range(2):
        asyncio.run(server.get_world_congress(ctx))
    assert state.congress_pending
    assert conn.operations == conn.actions == []
    conn.lua.execute('in_session=true; segment="TURNSEG_WORLDCONGRESS_1"; Events.WorldCongressStage1.Fire()')
    conn.lua.execute('in_session=false; segment="TURNSEG_NORMAL"; turn=68')
    asyncio.run(server.get_world_congress(ctx))
    assert state.congress_pending
    assert len(conn.operations) == 2 and conn.actions == ['continue']


def test_world_change_observed_then_restored_cannot_resurrect_original_receipt():
    conn, state, _ = setup()
    asyncio.run(state.get_game_identity())
    asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute('seed=99')
    asyncio.run(state.get_game_identity())
    conn.lua.execute('seed=719665280; in_session=false; segment="TURNSEG_NORMAL"; turn=68')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.queue_wc_votes(PLAN))
    assert state.congress_pending


def test_stage_receipt_is_finished_when_native_continuation_advances_turn():
    conn, state, _ = setup()
    asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute('turn=68; in_session=false; segment="TURNSEG_NORMAL"')
    status = asyncio.run(state.get_world_congress())
    assert status.local_request == 'FINISHED'
    assert state.congress_pending  # Queries describe; explicit mutation entrypoints reconcile.


def install_turn_engine(conn):
    conn.lua.execute('''
Players[0].IsAlive=function() return true end
Players[0].IsTurnActive=function() return true end
Players[0].IsTurnActiveComplete=function() return true end
Players[0].CanUnreadyTurn=function() return false end
Players[0].GetUnits=function() return {GetFirstReadyUnit=function() return nil end,Members=function() return ipairs({}) end} end
Players[0].GetCities=function() return {Members=function() return ipairs({}) end} end
UserConfiguration={IsAutoEndTurn=function() return false end,IsCityRangeAttackTurnBlocking=function() return false end}
Game.IsAllowTacticalCommands=function() return true end
Game.GetWinningTeam=function() return -1 end
UI.IsProcessingMessages=function() return false end
UI.HasSentTurnComplete=function() return false end
UI.CanEndTurn=function() return true end
UI.GetInterfaceMode=function() return 1 end
UI.IsGameCoreBusy=function() return false end
InterfaceModeTypes={SELECTION=1}
NotificationManager={GetList=function() return {} end,GetFirstEndTurnBlocking=function() return 0 end,FindType=function() return nil end}
NotificationTypes={CITY_RANGE_ATTACK=15}
EndTurnBlockingTypes={NO_ENDTURN_BLOCKING=0}
DiplomacyManager={HasQueuedSession=function() return false end,FindOpenSessionID=function() return nil end}
local lookup=ContextPtr.LookUpControl
ContextPtr.LookUpControl=function(self,path)
 if path=="/InGame/DiplomacyActionView" or path=="/InGame/DiplomacyDealView" then return {IsHidden=function() return true end} end
 return lookup(self,path)
end
local action=UI.RequestAction
UI.RequestAction=function(value)
 action(value)
 if not in_session then
  in_session=true;segment="TURNSEG_WORLDCONGRESS_1";Events.WorldCongressStage1.Fire()
 else
  turn=68;in_session=false;segment="TURNSEG_NORMAL"
 end
end
''')


def test_registered_plan_allows_explicit_end_turn_to_trigger_native_handler():
    conn, state, ctx = setup()
    install_turn_engine(conn)
    conn.lua.execute('in_session=false; segment="TURNSEG_NORMAL"')
    assert 'REGISTERED' in asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
    result = asyncio.run(server.end_turn(ctx))
    assert 'result unknown' in result  # The synchronous native event also printed its Congress receipt.
    assert conn.actions == ['continue', 'continue']  # Ordinary end-turn then Congress continuation.
    assert len(conn.operations) == 2
    assert state.congress_pending
    assert 'Turn 67 -> 68' in asyncio.run(server.end_turn(ctx))
    assert not state.congress_pending
    assert len(conn.operations) == 2 and len(conn.actions) == 2


@pytest.mark.parametrize('changed_world', [False, True])
def test_explicit_congress_plan_can_resolve_only_its_pending_turn_world(changed_world):
    conn, state, ctx = setup()
    install_turn_engine(conn)
    conn.lua.execute('in_session=false; segment="TURNSEG_NORMAL"')
    assert 'World Congress voting stage active' in asyncio.run(server.end_turn(ctx))
    assert state.turn_pending
    assert conn.actions == ['continue'] and conn.operations == []
    if changed_world:
        conn.lua.execute('seed=999')
    result = asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
    if changed_world:
        assert 'OUTCOME_UNKNOWN' in result
        assert conn.operations == [] and conn.actions == ['continue']
    else:
        assert 'WC_STAGE_FINISHED' in result
        assert len(conn.operations) == 2 and len(conn.actions) == 2
        assert 'Turn 67 -> 68' in asyncio.run(server.end_turn(ctx))
        assert not state.turn_pending and not state.congress_pending


def test_registered_receipt_read_failure_does_not_allow_end_turn_from_cached_registration():
    conn, state, _ = setup()
    conn.lua.execute('in_session=false; segment="TURNSEG_NORMAL"')
    assert 'REGISTERED' in asyncio.run(state.queue_wc_votes(PLAN))
    conn.fail_read = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    assert state.congress_pending
    assert conn.operations == conn.actions == []


def test_completed_plan_recheck_after_end_turn_gate_never_registers_a_future_vote():
    conn, state, ctx = setup()
    asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
    conn.lua.execute('turn=68; in_session=false; segment="TURNSEG_NORMAL"')
    assert asyncio.run(state.congress_gate()) is None
    assert not state.congress_pending
    token = conn.lua.globals().__civmcp_wc_request.token
    for _ in range(2):
        assert 'WC_STAGE_FINISHED' in asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
        assert not state.congress_pending
        assert conn.lua.globals().__civmcp_wc_request.token == token
    assert len(conn.operations) == 2 and conn.actions == ['continue']


def test_completed_plan_can_be_submitted_at_a_new_native_voting_stage():
    conn, state, _ = setup()
    asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute('turn=68; in_session=false; segment="TURNSEG_NORMAL"')
    asyncio.run(state.congress_gate())
    conn.lua.execute('in_session=true; segment="TURNSEG_WORLDCONGRESS_1"')
    assert 'CONTINUE_REQUESTED' in asyncio.run(state.queue_wc_votes(PLAN))
    assert len(conn.operations) == 4 and conn.actions == ['continue', 'continue']


def test_registered_plan_native_rejection_after_turn_change_releases_without_voting():
    conn, state, _ = setup()
    conn.lua.execute('in_session=false; segment="TURNSEG_NORMAL"')
    assert 'REGISTERED' in asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute('turn=68; in_session=true; segment="TURNSEG_WORLDCONGRESS_1"; Events.WorldCongressStage1.Fire()')
    assert 'WC_VOTE_PREFERENCES' in asyncio.run(state.queue_wc_votes(PLAN))
    assert not state.congress_pending
    assert conn.operations == conn.actions == []


@pytest.mark.parametrize("patch", ["in_session=nil", "Game.GetWorldCongress=function() return nil end"])
def test_transient_missing_session_facts_cannot_finish_ballot(patch):
    conn, state, _ = setup()
    asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute("savedWorld=Game.GetWorldCongress; turn=68; segment='TURNSEG_NORMAL';" + patch)
    uncertain = asyncio.run(state.queue_wc_votes(PLAN))
    assert "OUTCOME_UNKNOWN" in uncertain and state.congress_pending
    conn.lua.execute("Game.GetWorldCongress=savedWorld; in_session=false")
    confirmed = asyncio.run(state.queue_wc_votes(PLAN))
    assert "WC_STAGE_FINISHED" in confirmed and not state.congress_pending
    assert len(conn.actions) == 1


def test_deferred_ballot_rechecks_pause_when_the_stage_arrives():
    conn, state, _ = setup()
    conn.lua.execute("in_session=false; segment='TURNSEG_NORMAL'")
    assert "REGISTERED" in asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute("""
GameConfiguration.IsPaused=function() return true end
in_session=true; segment='TURNSEG_WORLDCONGRESS_1'; Events.WorldCongressStage1.Fire()
""")
    assert conn.operations == [] and conn.actions == []
    result = asyncio.run(state.queue_wc_votes(PLAN))
    assert "WC_VOTE_PREFERENCES" in result and not state.congress_pending


def test_pause_after_first_ballot_blocks_submit_and_turn_continuation():
    conn, state, _ = setup()
    conn.lua.execute("""
local request=UI.RequestPlayerOperation
UI.RequestPlayerOperation=function(...)
 request(...)
 GameConfiguration.IsPaused=function() return true end
end
""")
    result = asyncio.run(state.queue_wc_votes(PLAN))
    assert [op for _,op,_ in conn.operations] == ["vote"]
    assert conn.actions == []
    assert "OUTCOME_UNKNOWN" in result and state.congress_pending


def test_unknown_native_pause_cannot_authorize_votes():
    conn, state, _ = setup()
    conn.lua.execute("GameConfiguration.IsPaused=function() return nil end")
    result = asyncio.run(state.queue_wc_votes(PLAN))
    assert conn.operations == [] and conn.actions == []
    assert "WC_PAUSED" in result and not state.congress_pending


@pytest.mark.parametrize('corrupt', [
    lambda r: r.split('|resolution:')[0]+'|',
    lambda r: r.replace('resolution:13 ', 'resolution:14 '),
    lambda r: r.replace('option=1', 'option=2'),
    lambda r: r.replace('votes=1', 'votes=2'),
    lambda r: r.replace('cost=0', 'cost=999'),
    lambda r: r.replace('favor=0/', 'favor=999/'),
    lambda r: r.replace('|FINISHED|', '|FAILED|'),
])
def test_transition_cannot_retire_an_unrelated_or_impossible_allocation(corrupt):
    conn, state, _ = setup()
    result = asyncio.run(state.queue_wc_votes(PLAN))
    assert "CONTINUE_REQUESTED" in result
    conn.lua.execute('turn=68; in_session=false; segment="TURNSEG_NORMAL"')
    original = conn.execute_write

    async def damaged(code):
        rows = await original(code)
        return [corrupt(r) if r.startswith('WC_RECEIPT|') else r for r in rows]

    conn.execute_write = damaged
    result = asyncio.run(state.queue_wc_votes(PLAN))
    assert 'OUTCOME_UNKNOWN' in result and state.congress_pending
    conn.execute_write = original
    assert 'WC_STAGE_FINISHED' in asyncio.run(state.queue_wc_votes(PLAN))
    assert len(conn.operations) == 2 and conn.actions == ['continue']


@pytest.mark.parametrize("damage,restore", [
    ("__civmcp_wc_request.votes[1].t=42", "__civmcp_wc_request.votes[1].t=0"),
    ("__civmcp_wc_request.votes[1].v=2", "__civmcp_wc_request.votes[1].v=1"),
])
def test_stage_change_requires_the_original_target_and_requested_votes(damage, restore):
    conn, state, _ = setup()
    assert 'CONTINUE_REQUESTED' in asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute('turn=68; in_session=false; segment="TURNSEG_NORMAL";'+damage)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.queue_wc_votes(PLAN))
    assert state.congress_pending
    conn.lua.execute(restore)
    assert 'WC_STAGE_FINISHED' in asyncio.run(state.queue_wc_votes(PLAN))
    assert len(conn.actions) == 1


@pytest.mark.parametrize("winner", ["2", "false"])
def test_new_ballot_cannot_cross_game_end_even_if_native_stage_is_unchanged(winner):
    conn, state, _ = setup()
    conn.lua.execute(f'Game.GetWinningTeam=function() return {winner} end')
    result = asyncio.run(state.queue_wc_votes(PLAN))
    assert "WC_SCOPE_REFUSED" in result
    assert not state.congress_pending
    assert not conn.operations and not conn.actions


@pytest.mark.parametrize("method", ["open_world_congress", "queue_wc_votes"])
def test_congress_preflight_declines_are_explicit(method):
    conn, state, _ = setup()
    if method == "open_world_congress":
        conn.lua.execute('in_session=false; segment="TURNSEG_NORMAL"')
        result = asyncio.run(state.open_world_congress())
        code = "WC_OPEN_UNAVAILABLE"
    else:
        result = asyncio.run(state.queue_wc_votes([]))
        code = "WC_VOTE_PREFERENCES"
    assert not conn.operations and not conn.actions and not conn.opens and not state.congress_pending
    assert code in result
    assert result.outcome["status"] == "not_submitted" and result.outcome["code"] == code
    assert result.outcome["data"] == {"submitted": False, "next_command": "congress show"}


@pytest.mark.parametrize("lost", [False, True])
def test_open_confirmation_distinguishes_sent_event_from_visible_popup(lost):
    conn, state, _ = setup()
    conn.drop = lost
    if lost:
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.open_world_congress())
    first = asyncio.run(state.open_world_congress())
    second = asyncio.run(state.open_world_congress())
    assert conn.opens == ["open"] and not state.congress_pending
    assert "WC_VOTING_OPEN|" in first and "WC_VOTING_ALREADY_OPEN|" in second
    assert first.outcome["data"]["submitted"] is True
    assert second.outcome["data"]["submitted"] is False
    assert first.outcome["status"] == second.outcome["status"] == "confirmed"


@pytest.mark.parametrize("extra", ["ERR:OUTCOME_UNKNOWN|read failed", "WC_RECEIPT"])
def test_congress_confirmation_does_not_ignore_damaged_sibling(extra):
    conn, state, _ = setup()
    assert "CONTINUE_REQUESTED" in asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute('turn=68; in_session=false; segment="TURNSEG_NORMAL"')
    original = conn.execute_write

    async def damaged(code):
        return [*await original(code), extra]

    conn.execute_write = damaged
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.queue_wc_votes(PLAN))
    assert state.congress_pending
    conn.execute_write = original
    assert "WC_STAGE_FINISHED" in asyncio.run(state.queue_wc_votes(PLAN))
    assert len(conn.actions) == 1


def test_lost_ballot_cannot_be_declared_unsent_after_continuation():
    conn, state, _ = setup()
    conn.drop = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.queue_wc_votes(PLAN))
    assert conn.actions == ["continue"] and len(conn.operations) == 2
    conn.lua.execute('local q=__civmcp_wc_request; q.state="FAILED"; q.summary=nil')
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.queue_wc_votes(PLAN))
    assert state.congress_pending


@pytest.mark.parametrize("change", [
    "in_session=nil; segment='TURNSEG_NORMAL'",
    "in_session=false; segment='TURNSEG_WORLDCONGRESS_1'",
    "in_session=false; segment='TURNSEG_WORLDCONGRESS_RESOLUTION'",
])
def test_ambiguous_phase_must_not_leave_an_armed_future_vote(change):
    conn, state, _ = setup()
    conn.lua.execute(change)
    reply = asyncio.run(state.queue_wc_votes(PLAN))
    conn.lua.execute("in_session=true; segment='TURNSEG_WORLDCONGRESS_1'; Events.WorldCongressStage1.Fire()")
    assert not conn.operations and not conn.actions
    assert "WC_PHASE_UNKNOWN" in reply and not state.congress_pending


def test_cached_stage_confirmation_never_claims_a_second_submission():
    conn, state, ctx = setup()
    first = asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
    assert "CONTINUE_REQUESTED" in first
    conn.lua.execute('turn=68; in_session=false; segment="TURNSEG_NORMAL"')
    for cached in (False, True, True):
        receipt = asyncio.run(server.queue_wc_votes(ctx, json.dumps(PLAN)))
        assert receipt.outcome["status"] == "confirmed" and "WC_STAGE_FINISHED" in receipt
        data = receipt.outcome["data"]
        assert data["cached"] is cached and data["submitted"] is False
        assert data["stage"] == "STAGE1" and data["turn"] == 67
        assert data["next_command"] == "congress show"
    assert len(conn.operations) == 2 and conn.actions == ["continue"]


def test_synchronous_vote_receipt_marks_clipped_requests_and_signed_proposal_votes():
    from test_congress_proposals_lua import RES_VOTE, PROP_VOTE, ProposalConn
    conn = ProposalConn()
    conn.lua.execute('''local action=UI.RequestAction
UI.RequestAction=function(a) action(a);in_session=false;segment="TURNSEG_NORMAL" end''')
    state = GameState(conn)
    plan = [RES_VOTE, PROP_VOTE | {"option": 2}]
    receipt = asyncio.run(state.queue_wc_votes(plan))
    assert "WC_STAGE_FINISHED" in receipt
    assert receipt.outcome["data"]["submitted"] is True
    assert receipt.outcome["data"]["cached"] is False
    assert receipt.outcome["data"]["reductions"] == [
        {"key": "proposal:" + PROP_VOTE["proposal_key"], "requested": 3, "allocated": 2}]
    assert "3 -> 2" in receipt
    assert "votes=-2" in receipt
    assert asyncio.run(state.queue_wc_votes(plan)).outcome["data"]["submitted"] is False
    assert len(conn.operations) == 3 and conn.actions == ["continue"]
