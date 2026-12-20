"""World Congress public GameState seam with real Lua and isolated native fixtures.

Proposal values are schema fixtures from official UI source, not a turn-167 dump.
"""

import asyncio

import pytest

from civ_api import GameState
from civ_api import narrate_world_congress
from test_congress_eligibility import CongressConn


FAIR_KEY = "WC_EMERGENCY_WORLD_FAIR_-1_NONE"
FAIR = {"TypeName": "WC_EMERGENCY_WORLD_FAIR", "Type": 61, "Target": -1,
        "Name": "World's Fair", "Description": "Competition description", "EmergencyType": 91}
RESOLUTION = {"Type": 13, "PossibleTargets": ["YIELD_SCIENCE"]}


class ProposalConn(CongressConn):
    def __init__(self, *, stage="STAGE1"):
        super().__init__({}, stage=stage, resolutions=[RESOLUTION])
        self.lua.globals().proposals = self.lua.table_from({"Proposals": {
            "COMPETITION": {"FavorCost": {"MaxVotes": 3, 0: 2, 1: 7, 2: 15},
                            "ProposalsOfType": [FAIR]},
        }}, recursive=True)
        self.lua.execute('''
favor=25
costs={MaxVotes=3, [0]=0, [1]=6, [2]=18}
local world=Game.GetWorldCongress()
world.GetVotesandFavorCost=function() return costs end
Game.GetWorldCongress=function() return world end
Players[0].GetFavor=function() return favor end
GameInfo.ProposalTypes.COMPETITION={Sort=1}
GameInfo.ProposalTypes.EMERGENCY={Sort=2}
PlayerOperations.WORLD_CONGRESS_DISCUSSION_VOTE="discussion"
PlayerOperations.PARAM_PLAYER_ONE="sender"
PlayerOperations.PARAM_PLAYER_TWO="target"
''')


def run(awaitable):
    return asyncio.run(awaitable)


RES_VOTE = {"hash": 13, "option": 1, "target": 0, "votes": 3}
PROP_VOTE = {"proposal_key": FAIR_KEY, "option": 1, "votes": 3}


@pytest.mark.parametrize("setup", [
    'proposals.Proposals.COMPETITION.ProposalsOfType[1].Disabled=true',
    'proposals.Proposals.COMPETITION.ProposalsOfType[1].VotingRestriction="BOTH"',
])
def test_all_proposals_forbidden_are_visible_but_need_no_implicit_vote(setup):
    conn = ProposalConn(stage="STAGE2")
    conn.lua.execute(setup)
    state = GameState(conn)
    status = run(state.get_world_congress())
    assert status.proposal_status == "EMPTY" and len(status.proposals) == 1
    assert not status.proposals[0].eligible
    assert "options: none" in narrate_world_congress(status)
    assert "WC_NO_CHOICES" in run(state.open_world_congress())
    assert "WC_STAGE_CONTINUE_REQUESTED" in run(state.queue_wc_votes([]))
    assert conn.operations == [(0, "submit", {})] and conn.actions == ["continue"]


@pytest.mark.parametrize("plan", [
    [], [RES_VOTE], [PROP_VOTE],
    [RES_VOTE, PROP_VOTE | {"proposal_key": "WC_OLD_-1_NONE"}],
    [RES_VOTE | {"target": 99}, PROP_VOTE],
])
def test_incomplete_stale_or_bad_target_plan_never_sends_any_operation(plan):
    conn = ProposalConn()
    assert "WC_VOTE_PREFERENCES" in run(GameState(conn).queue_wc_votes(plan))
    assert conn.operations == conn.actions == []


@pytest.mark.parametrize("setup", [
    'proposals.Proposals.COMPETITION.ProposalsOfType[1].TypeName=nil',
    'proposals.Proposals.COMPETITION.ProposalsOfType[1].Target=nil',
    'proposals.Proposals.COMPETITION.ProposalsOfType[1].Sender="3"',
    'proposals.Proposals.COMPETITION.ProposalsOfType[1].Disabled="false"',
    'proposals.Proposals.COMPETITION.ProposalsOfType[1].VotingRestriction="UNKNOWN"',
    'proposals.Proposals.COMPETITION.ProposalsOfType[1].ProposalBlockerType="UNKNOWN"',
    'proposals.Proposals.COMPETITION.FavorCost={MaxVotes=3, [0]=0, [2]=15}',
    'proposals.Proposals.COMPETITION.FavorCost={MaxVotes=3, [0]=-1, [1]=7, [2]=15}',
    'proposals.Proposals.COMPETITION.FavorCost={MaxVotes=3, [0]=2, [1]=1, [2]=15}',
    'proposals.Proposals.COMPETITION.FavorCost={MaxVotes=3, [0]=2, [1]=math.huge, [2]=15}',
    'proposals.Proposals.COMPETITION.FavorCost={MaxVotes=3, [0]=2, [1]=0/0, [2]=15}',
    'proposals.Proposals.COMPETITION.FavorCost=0',
    'proposals.Proposals.OTHER={ProposalsOfType={}}',
])
def test_unknown_proposal_identity_restriction_or_cost_is_shared_by_query_open_and_vote(setup):
    conn = ProposalConn()
    conn.lua.execute(setup)
    state = GameState(conn)
    status = run(state.get_world_congress())
    assert status.proposal_status == "UNKNOWN"
    assert "UNKNOWN" in narrate_world_congress(status)
    assert "WC_CHOICES_UNKNOWN" in run(state.open_world_congress())
    assert "WC_VOTE_PREFERENCES" in run(state.queue_wc_votes([RES_VOTE, PROP_VOTE]))
    assert conn.operations == conn.actions == conn.opens == []


@pytest.mark.parametrize("plan", [
    [PROP_VOTE, PROP_VOTE],
    [RES_VOTE, RES_VOTE],
    [PROP_VOTE | {"hash": 13}],
    [RES_VOTE | {"proposal_key": FAIR_KEY}],
    [PROP_VOTE | {"target": -1}],
    [PROP_VOTE | {"option": True}],
    [PROP_VOTE | {"option": 0}],
    [PROP_VOTE | {"votes": 0}],
    [PROP_VOTE | {"proposal_key": ""}],
    [PROP_VOTE | {"proposal_key": "bad\nkey"}],
    [PROP_VOTE | {"extra": "unknown"}],
])
def test_mixed_identifiers_duplicates_and_invalid_proposal_input_never_reach_native_connection(plan):
    from test_congress_votes import FakeConn
    conn = FakeConn()
    with pytest.raises(ValueError):
        run(GameState(conn).queue_wc_votes(plan))
    assert conn.calls == []


@pytest.mark.parametrize("setup", [
    'proposals.Proposals.COMPETITION.ProposalsOfType[2]=proposals.Proposals.COMPETITION.ProposalsOfType[1]',
    '''proposals.Proposals.COMPETITION.ProposalsOfType[2]={TypeName="WC_OTHER",Target=-1,
            Name="Other competition",Description="Same native sender/target pair"}''',
    'proposals.Proposals.COMPETITION.ProposalsOfType[2]={TypeName="WC_UNKNOWN",Target=4,Name="Missing description"}',
])
def test_duplicate_or_ambiguous_native_proposals_and_unknown_siblings_fail_closed(setup):
    conn = ProposalConn()
    conn.lua.execute(setup)
    state = GameState(conn)
    assert run(state.get_world_congress()).proposal_status == "UNKNOWN"
    assert "WC_CHOICES_UNKNOWN" in run(state.open_world_congress())
    assert "WC_VOTE_PREFERENCES" in run(state.queue_wc_votes([RES_VOTE, PROP_VOTE]))
    assert conn.operations == conn.actions == conn.opens == []


def test_emergency_with_native_category_hash_and_real_players_is_readable_without_optional_type():
    conn = ProposalConn(stage="STAGE2")
    conn.lua.execute('''
GameInfo.ProposalTypes[777]={ProposalType="WC_PROPOSAL_TYPE_EMERGENCY",Name="Emergency proposals"}
PlayerConfigurations[2]={GetCivilizationShortDescription=function() return "Sweden" end}
PlayerConfigurations[3]={GetCivilizationShortDescription=function() return "Canada" end}
proposals={Proposals={[777]={ProposalsOfType={{TypeName="WC_EMERGENCY_RELIGIOUS",Target=2,Sender=3,
    Name="Religious emergency",Description="Emergency goal",EmergencyType=-228935954}}}}}
''')
    state = GameState(conn)
    status = run(state.get_world_congress())
    row = status.proposals[0]
    assert row.sender_name == "Canada" and row.target_name == "Sweden"
    assert row.proposal_type is None and row.category_name == "Emergency proposals"
    assert "Emergency proposals" in narrate_world_congress(status)
    assert "WC_STAGE_CONTINUE_REQUESTED" in run(state.queue_wc_votes([
        {"proposal_key": "WC_EMERGENCY_RELIGIOUS_2_3", "option": 1, "votes": 2},
    ]))
    assert conn.operations[0] == (0, "discussion", {"sender": 3, "target": 2, "votes": 2})


def test_missing_stage_one_resolutions_cannot_submit_an_empty_ballot():
    conn = CongressConn({}, stage="STAGE1")
    conn.lua.execute("resolutions=nil")
    result = run(GameState(conn).queue_wc_votes([]))
    assert conn.operations == [] and conn.actions == []
    assert "WC_VOTE_PREFERENCES" in result


@pytest.mark.parametrize("target_type,targets,choice", [
    ("PlayerType", ["1", 1], 1),
    ("YieldType", ["YIELD_SCIENCE", "YIELD_SCIENCE"], "YIELD_SCIENCE"),
    ("YieldType", {2: "YIELD_SCIENCE"}, 0),
])
def test_bad_native_target_list_never_votes_for_an_arbitrary_slot(target_type, targets, choice):
    conn = CongressConn({}, stage="STAGE1", resolutions=[
        {"Type": 13, "TargetType": target_type, "PossibleTargets": targets},
    ])
    result = run(GameState(conn).queue_wc_votes([RES_VOTE | {"target": choice}]))
    assert conn.operations == [] and conn.actions == []
    assert "WC_VOTE_PREFERENCES" in result


@pytest.mark.parametrize("in_session", [True, False])
def test_local_congress_target_uses_own_name_when_self_contact_is_false(in_session):
    conn = ProposalConn()
    conn.lua.globals().in_session = in_session
    conn.lua.execute("""
resolutions={{Type=13, TargetType="PlayerType", PossibleTargets={0,1}, ChosenThing=0}}
Players[0].GetDiplomacy=function() return {HasMet=function() return false end} end
PlayerConfigurations[0].GetCivilizationShortDescription=function() return "Colombia" end
PlayerConfigurations[1]={GetCivilizationShortDescription=function() error("unmet") end}
""")
    resolution, = run(GameState(conn).get_world_congress()).resolutions
    assert resolution.possible_targets == ["0:Colombia", "1:Unmet Player"]
    if not in_session:
        assert resolution.chosen_thing == "Colombia"


def test_absent_meeting_schedule_does_not_announce_an_immediate_vote():
    conn = ProposalConn()
    conn.lua.execute("in_session=false; Game.GetWorldCongress().GetMeetingStatus=function() return nil end")
    status = run(GameState(conn).get_world_congress())
    assert status.turns_until_next == -1
    report = narrate_world_congress(status)
    assert "schedule unknown" in report
    assert "FIRES THIS TURN" not in report


def test_resolution_instructions_request_one_complete_plan_with_displayed_targets():
    status = run(GameState(ProposalConn()).get_world_congress())
    report = narrate_world_congress(status)
    assert "target from the listed choices" in report
    assert "1or2" not in report
    assert "Provide every eligible resolution/proposal once" in report


@pytest.mark.parametrize("native", [
    'resolutions={[2]={Type=13}}',
    'resolutions={{Type=13,TargetType="PlayerType",PossibleTargets={"bad"}}}',
    'resolutions={{Type=13,TargetType="PlayerType",PossibleTargets={64}}}',
    'resolutions={{Type=13,PossibleTargets={[2]="YIELD_GOLD"}}}',
    'resolutions={{Type=13,PossibleTargets={"YIELD_GOLD","YIELD_GOLD"}}}',
    'resolutions={{Type=13,PossibleTargets={false}}}',
])
@pytest.mark.parametrize("boundary", ["inspect", "open", "vote"])
def test_ambiguous_resolution_must_not_survive_any_stage_one_boundary(native, boundary):
    from civ_api import LuaError

    conn = CongressConn({}, stage="STAGE1")
    conn.lua.execute(native)
    state = GameState(conn)
    if boundary == "inspect":
        with pytest.raises((ValueError, LuaError)):
            run(state.get_world_congress())
    elif boundary == "open":
        assert "WC_CHOICES_UNKNOWN" in run(state.open_world_congress())
    else:
        target = 64 if "{64}" in native else 0
        result = run(state.queue_wc_votes([RES_VOTE | {"target": target, "votes": 1}]))
        assert "WC_VOTE_PREFERENCES" in result
    assert conn.opens == conn.operations == conn.actions == []


@pytest.mark.parametrize("contact", ["0", "nil", 'error("unknown")'])
def test_unverified_congress_contact_never_reveals_a_rival(contact):
    conn = ProposalConn()
    conn.lua.execute("""
resolutions={{Type=13, TargetType="PlayerType", PossibleTargets={1}}}
Players[0].GetDiplomacy=function() return {HasMet=function() return CONTACT end} end
PlayerConfigurations[1]={GetCivilizationShortDescription=function() return "PrivateName" end}
proposals.Proposals.COMPETITION.ProposalsOfType[1].Target=1
""".replace("CONTACT", contact))
    status = run(GameState(conn).get_world_congress())
    assert status.resolutions[0].possible_targets == ["1:Unmet Player"]
    assert status.proposals[0].target_name == "Unmet player"
    assert "PrivateName" not in narrate_world_congress(status)


def test_proposal_name_containing_allocation_separator_cannot_reach_submission():
    conn = ProposalConn()
    conn.lua.execute('proposals.Proposals.COMPETITION.ProposalsOfType[1].TypeName="WC_; duplicate"')
    state = GameState(conn)
    assert run(state.get_world_congress()).proposal_status == "UNKNOWN"
    with pytest.raises(ValueError):
        run(state.queue_wc_votes([RES_VOTE, PROP_VOTE | {"proposal_key":"WC_; duplicate_-1_NONE"}]))
    assert not conn.operations
