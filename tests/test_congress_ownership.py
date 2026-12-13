"""Probe interleavings at Congress UI entry, completion and local seat transfer."""

import pytest

from civ_api import GameState
from test_congress_confirmation import PLAN, setup
from test_congress_hotseat import hotseat_connection
from test_congress_proposals_lua import run


CONTROLS = """
local intro=ContextPtr:LookUpControl("/InGame/WorldCongressIntro")
local popup=ContextPtr:LookUpControl("/InGame/WorldCongressPopup")
"""


@pytest.mark.parametrize("change", [
    "intro.visible=0",
    "popup.visible=nil",
    "GameConfiguration.IsPaused=function() return true end",
    "intro.IsVisible=function() Game.GetWinningTeam=function()return 3 end;return true end",
    "intro.IsVisible=function() in_session=false;return true end",
    "intro.IsVisible=function() popup.visible=true;return true end",
])
def test_only_enter_a_live_unpaused_verified_intro(change):
    conn, state, _ = setup()
    conn.lua.execute(CONTROLS + change)
    reply = run(state.open_world_congress())
    assert not conn.opens and "WC_OPEN_REFUSED" in reply
    assert not state.congress_pending


@pytest.mark.parametrize("change", [
    "return false", "segment='TURNSEG_WORLDCONGRESS_2'", "seed=111",
    "Game.GetWinningTeam=function()return 2 end", "in_session=false",
    "GameConfiguration.IsPaused=function()return true end",
    "popup.visible=true", "__civmcp_wc_open=nil",
])
def test_dequeue_can_invalidate_the_next_ui_event(change):
    conn, state, _ = setup()
    conn.lua.execute(CONTROLS + """
    UIManager.DequeuePopup=function() intro.visible=false;""" + change + """ end""")
    reply = run(state.open_world_congress())
    assert not conn.opens
    if change == "popup.visible=true":
        assert "ALREADY_OPEN" in reply
    else:
        assert "OUTCOME_UNKNOWN" in reply and state.congress_pending


@pytest.mark.parametrize("change", [
    "popup.visible=0", "intro.visible=nil", "in_session=false",
    "Game.GetWinningTeam=function()return 1 end",
])
def test_visibility_and_scope_required_on_readback_after_transport_loss(change):
    conn, state, _ = setup()
    conn.drop = True
    assert "OUTCOME_UNKNOWN" in run(state.open_world_congress())
    conn.lua.execute(CONTROLS + change)
    assert "OUTCOME_UNKNOWN" in run(state.open_world_congress())
    assert state.congress_pending and conn.opens == ["open"]


@pytest.mark.parametrize("change", [
    "q.continued=0", "q.state='FINISHED';q.continued=false",
    "segment='TURNSEG_WORLDCONGRESS_2'",
])
def test_receipt_requires_acknowledged_continuation_and_coherent_session(change):
    conn, state, _ = setup()
    assert "OUTCOME_UNKNOWN" in run(state.queue_wc_votes(PLAN))
    conn.lua.execute("""local q=__civmcp_wc_request
        in_session=false;segment='TURNSEG_NORMAL';""" + change)
    assert "OUTCOME_UNKNOWN" in run(state.queue_wc_votes(PLAN))
    assert state.congress_pending and len(conn.actions) == 1


@pytest.mark.parametrize("change", [
    "GameConfiguration.IsHotseat=function()return 0 end",
    "human0=0", "human1=0", "paused=0",
    "Players[1].IsTurnActive=function()return 0 end",
    "q.votes={{kind='resolution'}}",
    "q.summary='favor=1/0'",
    "q.stage='STAGE2'",
    "segment='TURNSEG_NORMAL';in_session=nil",
])
def test_handoff_requires_original_ballot_and_verified_seats(change):
    conn = hotseat_connection()
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in run(state.queue_wc_votes([]))
    conn.lua.execute('local q=__civmcp_wc_request;' + change)
    assert 'OUTCOME_UNKNOWN' in run(state.confirm_hotseat_congress_handoff())
    assert state.congress_pending and conn.actions == ["continue"]


def test_mismatched_receipt_still_terminates_the_wire_response():
    conn, state, _ = setup()
    run(state.queue_wc_votes(PLAN))
    conn.lua.execute('__civmcp_wc_request.votes[1].o=2')
    assert "OUTCOME_UNKNOWN" in run(state.queue_wc_votes(PLAN))
    assert conn.rows[-1] == "---END---"
    assert state.congress_pending and len(conn.actions) == 1
