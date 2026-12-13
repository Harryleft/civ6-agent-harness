"""Exercise the real voter with changes between registration, selection and delivery."""
import pytest

from civ_api import GameState
from test_congress_confirmation import PLAN, setup
from test_congress_proposals_lua import RES_VOTE, PROP_VOTE, ProposalConn, run

MIXED = [RES_VOTE, PROP_VOTE]


def test_changed_favor_after_pricing_cannot_send_the_old_allocation():
    conn = ProposalConn()
    conn.lua.execute("""
    UI.IsGameCoreBusy=function()return false end
    Players[0].GetFavor=function() local value=favor; favor=2; return value end
    """)
    game = GameState(conn)
    reply = run(game.queue_wc_votes(MIXED))
    assert not conn.operations and not conn.actions
    assert "WC_VOTE_PREFERENCES" in reply and not game.congress_pending


@pytest.mark.parametrize("change", [
    "Game.GetWinningTeam=function()return 1 end",
    "Players[0].IsAlive=function()return false end",
    "__civmcp_wc_request.votes[1].o=2",
    "costs[2]=24",
    "resolutions[1].PossibleTargets[1]='YIELD_PRODUCTION'",
    "proposals.Proposals.COMPETITION.ProposalsOfType[1].Disabled=true",
    "proposals.Proposals.COMPETITION.ProposalsOfType[1].Target=6",
])
def test_before_first_vote_revalidate_the_priced_plan(change):
    conn = ProposalConn()
    conn.lua.execute("Players[0].GetFavor=function() " + change + ";return favor end")
    state = GameState(conn)
    result = run(state.queue_wc_votes(MIXED))
    assert not conn.operations and not conn.actions
    assert "WC_VOTE_PREFERENCES" in result and not state.congress_pending


@pytest.mark.parametrize("change", [
    "PlayerOperations.PARAM_RESOLUTION_TYPE='option'",
    "PlayerOperations.PARAM_PLAYER_ONE='target'",
    "PlayerOperations.WORLD_CONGRESS_DISCUSSION_VOTE=nil",
    "PlayerOperations.WORLD_CONGRESS_SUBMIT_TURN='vote'",
    "ActionTypes.ACTION_ENDTURN=nil",
])
def test_validate_all_parameter_maps_and_operations_before_first_vote(change):
    conn = ProposalConn()
    conn.lua.execute(change)
    state = GameState(conn)
    result = run(state.queue_wc_votes(MIXED))
    assert not conn.operations and not conn.actions
    assert "WC_VOTE_PREFERENCES" in result and not state.congress_pending


@pytest.mark.parametrize("change", [
    "Game.GetWinningTeam=function()return 2 end", "__civmcp_wc_request.votes[2].o=2",
    "PlayerOperations.WORLD_CONGRESS_DISCUSSION_VOTE='wrong'",
])
def test_partial_plan_cannot_continue_after_scope_or_command_change(change):
    conn = ProposalConn()
    conn.lua.execute("""
    local send=UI.RequestPlayerOperation
    UI.RequestPlayerOperation=function(...)
        send(...)
        """ + change + """
    end""")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in run(state.queue_wc_votes(MIXED))
    assert [op for _, op, _ in conn.operations] == ["vote"]
    assert not conn.actions and state.congress_pending


@pytest.mark.parametrize("step", [1, 2, 3, 4])
def test_nonboolean_native_replies_cannot_finish_even_after_stage_change(step):
    conn = ProposalConn()
    conn.lua.execute("""
    local i=0
    local function wrap(f)
        return function(...)
            f(...);i=i+1
            if i==""" + str(step) + """ then return 0 end
        end
    end
    UI.RequestPlayerOperation=wrap(UI.RequestPlayerOperation)
    UI.RequestAction=wrap(UI.RequestAction)
    """)
    state = GameState(conn)
    run(state.queue_wc_votes(MIXED))
    conn.lua.execute('in_session=false;segment="TURNSEG_NORMAL"')
    assert "OUTCOME_UNKNOWN" in run(state.queue_wc_votes(MIXED))
    assert state.congress_pending and len(conn.operations) + len(conn.actions) == step


def test_failed_registration_does_not_leave_an_armed_future_ballot():
    conn, state, _ = setup()
    conn.lua.execute("""
    in_session=false;segment="TURNSEG_NORMAL"
    local add=Events.WorldCongressStage2.Add
    Events.WorldCongressStage2.Add=function(h) add(h);return false end
    """)
    result = run(state.queue_wc_votes(PLAN))
    conn.lua.execute('in_session=true;segment="TURNSEG_WORLDCONGRESS_1";Events.WorldCongressStage1.Fire()')
    assert not conn.operations and "WC_VOTE_PREFERENCES" in result and not state.congress_pending


def test_native_event_add_echoes_registered_handler():
    conn = ProposalConn()
    conn.lua.execute("""
    for _,event in pairs(Events) do
        local add=event.Add
        event.Add=function(h) add(h);return h end
    end
    """)
    state = GameState(conn)
    assert "WC_STAGE_CONTINUE_REQUESTED" in run(state.queue_wc_votes(MIXED))
    assert [op for _, op, _ in conn.operations] == ["vote", "discussion", "submit"]
    assert conn.actions == ["continue"]
