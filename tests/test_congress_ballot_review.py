"""Vote requests and their effect review run in the same isolated native Lua."""

import pytest

from civ_api import GameState
from civ_api import parse_ballot_review, parse_review_facts
from civ_api import narrate_world_congress
from test_congress_proposals_lua import FAIR_KEY, PROP_VOTE, RES_VOTE, ProposalConn, run


def after_review(state, connection):
    connection.lua.execute('in_session=false; segment="TURNSEG_NORMAL"')
    return run(state.get_world_congress())


def test_native_completed_review_reports_exact_local_ballots_without_replaying():
    conn = ProposalConn()
    conn.lua.execute("""
        review = {Resolutions={},Discussions={}}
        Game.GetWorldCongress().GetReview=function(_, player)
            assert(player==0)
            return review
        end
        UI.RequestPlayerOperation=function(owner, op, params)
            record_operation(owner,op,params)
            if op=="vote" then
                review.Resolutions = {{Type=params.hash,PlayerSelections={
                    {PlayerID=0,OptionChosen=params.option,Votes=params.votes},
                    {PlayerID=1,OptionChosen=2,Votes=2},
                }}}
            elseif op=="discussion" then
                review.Discussions = {COMPETITION={ProposalsOfType={
                    {TypeName="WC_EMERGENCY_WORLD_FAIR",Target=params.target,
                     PlayerVotes={{PlayerType=0,Votes=params.votes}}}
                }}}
            end
        end
    """)
    state = GameState(conn)
    result = run(state.queue_wc_votes([RES_VOTE, PROP_VOTE | {"option": 2}]))
    assert "WC_STAGE_CONTINUE_REQUESTED" in result
    assert not run(state.get_world_congress()).vote_review
    status = after_review(state, conn)
    resolution, proposal = status.vote_review
    assert (resolution.kind, resolution.key, resolution.status, resolution.observed) == (
        "resolution", "13", "RECORDED", (1, 3))
    assert (proposal.kind, proposal.key, proposal.status, proposal.observed) == (
        "proposal", FAIR_KEY, "RECORDED", (2, 2))
    assert "individual resolution target unverified" in narrate_world_congress(status)
    assert [operation[1] for operation in conn.operations] == ["vote", "discussion", "submit"]
    assert conn.actions == ["continue"]
    state.reset_session()
    assert not run(state.get_world_congress()).vote_review


def test_conflicting_or_foreign_ballot_rows_cannot_certify_a_vote():
    row = "WC_BALLOT|current|STAGE1|resolution|13|1|2|1|2"
    assert not parse_ballot_review([row], {"other"})
    assert not parse_ballot_review([row, row], {"current"})
    assert not parse_ballot_review([row, row.replace("|1|2|1|2", "|1|2|?|2")], {"current"})


def test_review_fact_parser_rejects_foreign_and_duplicate_rows():
    for row in ("WC_TARGET|old|STAGE1|13|P:1|P:1", "WC_DEBIT|old|STAGE1|4|9|5",
                "WC_RULE|old|STAGE1|13|1|K:YIELD_SCIENCE|8"):
        assert parse_review_facts([row], {"fresh"}) == []
        assert parse_review_facts([row, row], {"old"}) == []
    assert parse_review_facts(["WC_EFFECT|old|STAGE1|13|34"], {"old"}) == []


@pytest.mark.parametrize(("fault", "expected"), [("none", "OBSERVED"), ("stale", "UNKNOWN"),
                                                  ("wrong_player", "UNKNOWN"), ("inactive", "UNKNOWN"),
                                                  ("duplicate", "UNKNOWN"), ("api_missing", "UNKNOWN")])
def test_border_control_effect_requires_a_new_active_modifier_owned_by_the_local_target(fault, expected):
    conn = ProposalConn()
    conn.lua.execute(f"""
        fault="{fault}"
        local wc=Game.GetWorldCongress()
        active=false
        PlayerConfigurations[0].GetCivilizationShortDescription=function() return "SUMERIA" end
        PlayerConfigurations[1]={{GetCivilizationShortDescription=function() return "ROME" end}}
        GameInfo.Resolutions[13].ResolutionType="WC_RES_BORDER_CONTROL"
        GameInfo.Resolutions[13].Effect1Description="LOC_EFFECT_A"
        GameInfo.Resolutions[13].Effect2Description="LOC_EFFECT_B"
        wc.GetReview=function()
            if not active then return {{Resolutions={{}},Discussions={{}}}} end
            return {{Discussions={{}},Resolutions={{{{Type=13,TargetType="PlayerType",ChosenThing="0",
                ChosenOption="LOC_EFFECT_B",PlayerSelections={{{{PlayerID=0,OptionChosen=2,Votes=3,ResolutionTarget="0"}}}}}}}}}}
        end
        wc.GetResolutions=function(self)
            local row={{Type=13,TargetType="PlayerType",PossibleTargets={{"1","0"}}}}
            if not self:IsInSession() then
                row.IsNew=true; row.ChosenThing="0"; row.ChosenOption="LOC_EFFECT_B"
            end
            return {{row}}
        end
        wc.GetMeetingStatus=function() return {{TurnsLeft=7}} end
        GameEffects={{
            GetModifiers=function()
                if fault=="api_missing" then return nil end
                if not active then return fault=="stale" and {{171}} or {{}} end
                return fault=="duplicate" and {{171,172}} or {{171}}
            end,
            GetModifierDefinition=function() return {{Id="NO_CULTURE_BORDER_EXPANSION"}} end,
            GetModifierActive=function() return fault~="inactive" end,
            GetModifierOwner=function() return 92 end,
            GetObjectsPlayerId=function() return fault=="wrong_player" and 1 or 0 end,
        }}
    """)
    state = GameState(conn)
    assert "WC_STAGE_CONTINUE_REQUESTED" in run(state.queue_wc_votes([RES_VOTE | {"target": 0, "option": 2}, PROP_VOTE]))
    conn.lua.execute("active=true")
    facts = {item.kind: item for item in after_review(state, conn).review_facts}
    assert facts["rule"].status == "ACTIVE"
    assert facts["target"].data == {"expected": "P:0", "observed": "P:0"}
    assert facts["effect"].status == expected
    if expected == "OBSERVED":
        assert facts["effect"].data["instance"] == 171


def test_finished_vote_keeps_the_native_next_meeting_and_active_results():
    conn = ProposalConn()
    state = GameState(conn)
    run(state.queue_wc_votes([RES_VOTE, PROP_VOTE]))
    conn.lua.execute("""
Game.GetWorldCongress().GetMeetingStatus=function() return {TurnsLeft=19} end
resolutions[1].ChosenLabel="B"
""")
    status = after_review(state, conn)
    assert status.local_request == "FINISHED"
    report = narrate_world_congress(status)
    assert "Next session in 19 turns" in report
    assert "Resolution — Outcome B" in report
    assert "Local plan allocation" in report


def test_review_uses_resolution_index_while_ballot_uses_hash():
    conn = ProposalConn()
    conn.lua.execute("""
        GameInfo.Resolutions[13].Index=0
        GameInfo.Resolutions[0]=GameInfo.Resolutions[13]
        review={Resolutions={},Discussions={}}
        Game.GetWorldCongress().GetReview=function() return review end
    """)
    state = GameState(conn)
    run(state.queue_wc_votes([RES_VOTE, PROP_VOTE]))
    conn.lua.execute("""
        review.Resolutions={[0]={Type=0,PlayerSelections={
            {PlayerID=0,OptionChosen=1,Votes=3,ResolutionTarget="YIELD_SCIENCE"}}}}
    """)
    assert after_review(state, conn).vote_review[0].status == 'RECORDED'
    conn.lua.execute('GameInfo.Resolutions[0].Index=8')
    assert after_review(state, conn).vote_review[0].status == 'UNKNOWN'


@pytest.mark.parametrize('extra,expected', [
    ('', 'RECORDED'), ('Target=3,', 'UNKNOWN'), ('Sender=3,', 'UNKNOWN'),
])
def test_generic_proposal_review_has_targetplayer_and_no_sender(extra, expected):
    conn = ProposalConn()
    conn.lua.execute("""
        proposals.Proposals.COMPETITION.ProposalsOfType[1].Sender=-1
        review={Resolutions={},Discussions={}}
        Game.GetWorldCongress().GetReview=function() return review end
    """)
    state = GameState(conn)
    vote = PROP_VOTE | {'proposal_key': 'WC_EMERGENCY_WORLD_FAIR_-1_-1', 'votes': 2}
    assert 'WC_STAGE_CONTINUE_REQUESTED' in run(state.queue_wc_votes([RES_VOTE, vote]))
    conn.lua.execute("""
        review.Discussions={[99]={ProposalsOfType={{TypeName="WC_EMERGENCY_WORLD_FAIR",
        TargetPlayer=-1,""" + extra + """PlayerVotes={{PlayerType=0,Votes=2}}}}}}
    """)
    assert after_review(state, conn).vote_review[1].status == expected


@pytest.mark.parametrize('count,expected', [(0, 'RECORDED'), (1, 'UNKNOWN')])
def test_only_an_empty_pre_vote_slot_can_lack_an_option(count, expected):
    conn = ProposalConn()
    conn.lua.globals().count = count
    conn.lua.execute("""
        review={Resolutions={{Type=13,PlayerSelections={{PlayerID=0,Votes=count,OptionChosen=0}}}},Discussions={}}
        Game.GetWorldCongress().GetReview=function() return review end
    """)
    state = GameState(conn)
    run(state.queue_wc_votes([RES_VOTE, PROP_VOTE]))
    conn.lua.execute("""
        review.Resolutions[1].PlayerSelections={{PlayerID=0,OptionChosen=1,Votes=3,ResolutionTarget="YIELD_SCIENCE"}}
    """)
    result = after_review(state, conn)
    assert result.vote_review[0].status == expected
    if count == 0:
        assert next(f for f in result.review_facts if f.kind == 'target').status != 'UNKNOWN'
    conn.lua.execute('review.Resolutions[1].PlayerSelections[1]={PlayerID=0,Votes=0,OptionChosen=0}')
    assert after_review(state, conn).vote_review[0].status == 'UNKNOWN'


def test_finished_vote_does_not_reopen_while_meeting_counter_settles():
    conn = ProposalConn()
    state = GameState(conn)
    run(state.queue_wc_votes([RES_VOTE, PROP_VOTE]))
    conn.lua.execute('resolutions[1].ChosenLabel="B"')
    status = after_review(state, conn)
    assert status.local_request == "FINISHED" and status.turns_until_next == 0
    report = narrate_world_congress(status)
    assert "scheduled this turn" not in report
    assert "when voting opens" not in report and "when the meeting opens" not in report
    assert "Resolution vote costs" not in report and "next meeting schedule unknown" in report
    assert "Resolution — Outcome B" in report and "Local plan allocation" in report


def test_proposal_choice_example_round_trips_the_native_key():
    import json
    conn = ProposalConn()
    conn.lua.globals().custom = 'WC_"local"\\test'
    conn.lua.execute("proposals.Proposals.COMPETITION.ProposalsOfType[1].TypeName=custom")
    state = GameState(conn)
    report = narrate_world_congress(run(state.get_world_congress()))
    choice = json.loads(report.split("(choose option/votes): ")[1].splitlines()[0])
    assert choice["proposal_key"] == conn.lua.globals().custom + "_-1_NONE"
    assert "WC_STAGE_CONTINUE_REQUESTED" in run(state.queue_wc_votes([RES_VOTE, choice]))


@pytest.mark.parametrize("change,expected", [
    ("", "RECORDED"),
    ("entry.Sender=2", "UNKNOWN"),
    ("entry.EmergencyType=777", "UNKNOWN"),
    ("entry.TargetPlayer=2", "UNKNOWN"),
    ("entry.Target=1", "UNKNOWN"),
    ("entry.PlayerVotes[1].Votes=-2", "MISMATCH"),
    ("list[2]={TypeName=p.TypeName,Target=3,Sender=2,Name='other',Description='other',Disabled=true}", "UNKNOWN"),
    ("review.Discussions=results", "UNKNOWN"),
])
def test_aid_review_needs_one_matching_request_in_the_original_agenda(change, expected):
    conn = ProposalConn(stage="STAGE2")
    conn.lua.execute("""
        list=proposals.Proposals.COMPETITION.ProposalsOfType
        p=list[1]; p.TypeName="WC_EMERGENCY_REQUEST_AID"; p.Target=3; p.Sender=3
        p.Type=nil; p.EmergencyType=-435131240
        review={Resolutions={},Discussions={}}
        Game.GetWorldCongress().GetReview=function() return review end
        entry={TypeName=p.TypeName,Type=5,TargetPlayer=3,EmergencyType=p.EmergencyType,
               PlayerVotes={{PlayerType=0,Votes=2}}}
        results={COMPETITION={ProposalsOfType={entry}}}
    """ + change)
    state = GameState(conn)
    vote = dict(proposal_key="WC_EMERGENCY_REQUEST_AID_3_3", option=1, votes=2)
    assert "WC_STAGE_CONTINUE_REQUESTED" in run(state.queue_wc_votes([vote]))
    conn.lua.execute("review.Discussions=results")
    ballot, = after_review(state, conn).vote_review
    assert ballot.key == vote["proposal_key"] and ballot.status == expected


def voting_lines():
    import json
    from test_domain_transitions import VOTING

    point = json.loads(VOTING.read_text(encoding="utf-8"))[-1]
    assert point["source"] == "EZ280"
    lines = point["frames"]["congress"]
    token, = {l.split("|")[1] for l in lines if l.startswith("WC_BALLOT|")}
    return lines, token


def test_four_live_votes_and_targets_are_distinct_from_the_passing_rules():
    from civ_api import lua

    lines, token = voting_lines()
    report = lua.parse_world_congress_response(lines, vote_tokens={token})
    assert [v.observed for v in report.vote_review] == [(2, 1), (2, 2), (1, 6), (1, 2)]
    assert all(v.status == "RECORDED" for v in report.vote_review)
    assert [f.status for f in report.review_facts if f.kind == "target"] == ["MATCH"] * 3
    assert [f.data["option"] for f in report.review_facts if f.kind == "rule"] == [1, 1, 2]
    debit, = [f for f in report.review_facts if f.kind == "debit"]
    assert debit.status == "UNKNOWN" and debit.data["planned"] == 68


@pytest.mark.parametrize("extra", ["cut", "extended", "duplicate"])
def test_corrupt_duplicate_cannot_leave_a_recorded_vote_or_personal_target(extra):
    from civ_api import lua

    lines, token = voting_lines()
    ballot = next(l for l in lines if l.startswith("WC_BALLOT|"))
    key = ballot.split("|")[4]
    damaged = {"cut": ballot.rsplit("|", 1)[0], "extended": ballot + "|?", "duplicate": ballot}[extra]
    for rows in ([damaged, *lines], [*lines, damaged]):
        report = lua.parse_world_congress_response(rows, vote_tokens={token})
        assert len(report.vote_review) == 3 and all(v.key != key for v in report.vote_review)
        assert not any(f.kind == "target" and f.key == key for f in report.review_facts)


@pytest.mark.parametrize("extra", ["second_token", "two_stages", "still_voting"])
def test_review_never_merges_two_requests_or_in_progress_results(extra):
    from civ_api import lua

    lines, token = voting_lines()
    if extra == "still_voting":
        lines = [l.replace("WC_PHASE|false|NONE|238|FINISHED", "WC_PHASE|false|RESOLUTION|238|REGISTERED")
                 for l in lines if not l.startswith("WC_ALLOCATION|")]
    else:
        ballot = next(l for l in lines if l.startswith("WC_BALLOT|"))
        lines.append(ballot.replace(token, "other") if extra == "second_token" else ballot.replace("STAGE1", "STAGE2"))
    result = lua.parse_world_congress_response(lines, vote_tokens={token, "other"})
    assert not result.vote_review and not result.review_facts


@pytest.mark.parametrize("extra", ["effect", "wrong_metric", "wrong_rule", "missing_rule", "wrong_option"])
def test_review_effects_must_belong_to_the_active_resolution_and_option(extra):
    from civ_api import lua

    lines, token = voting_lines()
    fields = f"{token}|STAGE1|194445045"
    if extra == "effect":
        lines.append(f"WC_EFFECT|{fields}|171")
    else:
        if extra != "wrong_metric":
            lines = [l.replace("WC_RES_GLOBAL_ENERGY_TREATY", "WC_RES_TRADE_TREATY") for l in lines]
        if extra == "wrong_rule":
            fields = f"{token}|STAGE1|111"
        elif extra == "missing_rule":
            lines = [l for l in lines if not l.startswith(f"WC_RULE|{fields}|")]
        elif extra == "wrong_option":
            lines = [l.replace(f"WC_RULE|{fields}|1|", f"WC_RULE|{fields}|2|") for l in lines]
        lines.append(f"WC_NUMERIC|{fields}|outgoing_trade_capacity|player|4|5|1")
    result = lua.parse_world_congress_response(lines, vote_tokens={token})
    assert not any(f.kind in {"numeric", "effect"} for f in result.review_facts)


@pytest.mark.parametrize("damage", ["cut", "extended"])
def test_numeric_duplicate_with_broken_width_cannot_certify_diplomatic_points(damage):
    from civ_api import lua
    from test_domain_batch import SAMPLE, CITIES, readers, unpack

    _, frames = unpack(SAMPLE.with_name("CT94.txt").read_text(encoding="utf-8"), readers(CITIES))
    lines = frames["congress"]
    row, = [l for l in lines if l.startswith("WC_NUMERIC|")]
    lines.append(row.rsplit("|", 1)[0] if damage == "cut" else row + "|1")
    report = lua.parse_world_congress_response(lines, vote_tokens={row.split("|")[1]})
    assert not any(f.kind == "numeric" for f in report.review_facts)


@pytest.mark.parametrize("old,new", [
    ("FINISHED", "FAILED"), ("FINISHED", "REGISTERED"),
    ("favor=68/73", "favor=68/67"), ("cost=60", "cost=59"),
    ("votes=2 cost=4; favor=", "votes=-2 cost=4; favor="),
    ("resolution:194445045 ", "resolution:1181986504 "),
    ("option=1 votes=6", "option=3 votes=6"),
])
def test_invalid_local_allocation_cannot_accompany_completed_vote_review(old, new):
    from civ_api import lua

    lines, token = voting_lines()
    damaged = [s.replace(old, new) if s.startswith(("WC_ALLOCATION|", "WC_PHASE|")) else s for s in lines]
    assert damaged != lines
    with pytest.raises(ValueError, match="allocation"):
        lua.parse_world_congress_response(damaged, vote_tokens={token})


def test_review_preserves_original_budget_request_when_the_last_issue_is_clipped():
    conn = ProposalConn()
    state = GameState(conn)
    run(state.queue_wc_votes([RES_VOTE, PROP_VOTE | {"option": 2}]))
    status = after_review(state, conn)
    assert [(v.requested_votes, v.expected) for v in status.vote_review] == [(3, (1, 3)), (3, (2, 2))]
    assert "requested votes=3" in narrate_world_congress(status)
    assert len(conn.operations) == 3 and conn.actions == ["continue"]


@pytest.mark.parametrize("change", [
    'q.ballots[1].count=2',
    'q.ballots[1].option=2',
    'q.ballots[1].key="19"',
    'q.favorCost=24',
    'q.favorBefore=26',
    'q.summary=q.summary:gsub("votes=3","votes=2")',
    'q.summary=nil',
    '__civmcp_wc_ballots.STAGE2=q; __civmcp_wc_ballots.STAGE1=nil',
])
def test_live_review_must_match_local_request_even_with_the_same_token(change):
    conn = ProposalConn()
    state = GameState(conn)
    run(state.queue_wc_votes([RES_VOTE, PROP_VOTE]))
    conn.lua.execute("local q=__civmcp_wc_request; " + change)
    with pytest.raises(ValueError):
        after_review(state, conn)
    assert len(conn.operations) == 3 and conn.actions == ["continue"]


@pytest.mark.parametrize("change", [
    "Game.GetCurrentGameTurn=function()return 68 end",
    "GameConfiguration.GetValue=function()return 17 end",
    "Game.GetLocalPlayer=function()return 1 end",
    "PlayerConfigurations[0].GetCivilizationTypeName=function()return 'CIVILIZATION_EGYPT' end",
    "in_session=true", 'segment="TURNSEG_WORLDCONGRESS_2"',
    "favor=1", "Game.GetWinningTeam=function()return 1 end",
    "__civmcp_wc_request=nil", '__civmcp_wc_request.state="FAILED"',
])
def test_review_cannot_publish_a_snapshot_invalidated_while_getting_results(change):
    conn = ProposalConn()
    conn.lua.execute("""
local wc=Game.GetWorldCongress()
wc.GetReview=function()
 if in_session then return {Resolutions={}, Discussions={}} end
 """ + change + """
 return {Resolutions={{Type=13,PlayerSelections={{PlayerID=0,OptionChosen=1,Votes=3}}}},Discussions={}}
end
""")
    state = GameState(conn)
    run(state.queue_wc_votes([RES_VOTE, PROP_VOTE]))
    with pytest.raises(ValueError, match="Congress"):
        after_review(state, conn)
    assert len(conn.operations) == 3 and conn.actions == ["continue"]


@pytest.mark.parametrize("damage", ["option", "kind", "turns", "unbound_key", "error"])
def test_active_rule_requires_consistent_native_outcome_and_meeting(damage):
    from civ_api import lua
    lines, token = voting_lines()
    rule = next(s for s in lines if s.startswith("WC_RULE|") and "|194445045|" in s)
    parts = rule.split("|")
    if damage == "option":
        parts[4] = "2"
    elif damage == "kind":
        parts[5] = "P:0"
    elif damage == "turns":
        parts[6] = "88"
    elif damage == "unbound_key":
        parts[3] = "99"
    else:
        lines.append("ERR:WC_STATE_CHANGED|Congress changed during review")
    lines[lines.index(rule)] = "|".join(parts)
    if damage == "error":
        with pytest.raises(ValueError):
            lua.parse_world_congress_response(lines, vote_tokens={token})
    else:
        status = lua.parse_world_congress_response(lines, vote_tokens={token})
        assert not any(f.kind == "rule" and f.key == parts[3] and f.status == "ACTIVE" for f in status.review_facts)
        assert len(status.vote_review) == 4
