"""Governor advice uses the same native per-choice eligibility as actions."""
import asyncio

import pytest

from civ_api import GameState
from civ_api import narrate_governors
from test_governor_confirmation import GovernorConn


def test_default_board_does_not_advertise_native_refused_promotions_or_appointments():
    conn=GovernorConn();conn.lua.execute('addGovernor(101);eligible=false')
    status=asyncio.run(GameState(conn).get_governors())
    assert status.appointed[0].available_promotions==[]
    assert status.available_to_appoint==[]
    assert status.omitted_promotions==2 and status.omitted_appointments==1
    assert '--include-ineligible' in narrate_governors(status)


def test_expansion_keeps_unowned_tree_and_explicit_native_refusal():
    conn=GovernorConn();conn.lua.execute('addGovernor(101);eligible=false')
    status=asyncio.run(GameState(conn).get_governors(include_ineligible=True))
    assert all(p.can_earn is False for p in status.appointed[0].available_promotions)
    assert status.available_to_appoint[0].can_appoint is False
    assert 'native can earn no' in narrate_governors(status)
    assert conn.lua.eval('#submissions')==0


def test_final_title_can_pay_for_a_promotion_after_every_governor_is_appointed():
    conn = GovernorConn()
    conn.lua.execute("""
local list={GameInfo.Governors[1],GameInfo.Governors[2]}
for index=3,7 do
 list[index]={GovernorType='GOVERNOR_'..index,Index=index,Hash=100+index,
              Name='Governor '..index,Title='Title',TransitionStrength=1}
end
GameInfo.Governors=database(list,'GovernorType')
for _,row in ipairs(list) do addGovernor(row.Hash) end
points,spent=8,7
""")
    for expand in (False, True):
        status = asyncio.run(GameState(conn).get_governors(include_ineligible=expand))
        text = narrate_governors(status)
        assert len(status.appointed) == 7 and status.points_available == 1
        assert not status.can_appoint and "Can appoint a new governor" not in text
        assert "Can promote an appointed governor" in text
    conn.lua.execute("governors[102]=nil")
    status = asyncio.run(GameState(conn).get_governors())
    assert status.can_appoint and "Can appoint a new governor" in narrate_governors(status)


def test_establishment_counts_down_across_turns_instead_of_repeating_total_duration():
    conn = GovernorConn()
    conn.lua.execute("""
local g=addGovernor(101)
g.assigned=cities[65537]
g.GetTurnsOnSite=function()return turnsOnSite end
""")
    for elapsed, remaining in [(0, 5), (3, 2), (None, None)]:
        conn.lua.globals().turnsOnSite = elapsed
        status = asyncio.run(GameState(conn).get_governors())
        assert status.appointed[0].turns_to_establish == remaining
        display = str(remaining) if remaining is not None else "unknown"
        assert f"{display} turns to establish" in narrate_governors(status)


def test_neutralized_governor_is_reported_until_the_native_effect_expires():
    conn = GovernorConn()
    conn.lua.execute("""
local g=addGovernor(101)
g.GetNeutralizedTurns=function() return turnsNeutralized end
""")
    for remaining in [4, 0]:
        conn.lua.globals().turnsNeutralized = remaining
        text = narrate_governors(asyncio.run(GameState(conn).get_governors()))
        if remaining:
            assert "Neutralized (4 turns remaining)" in text
            assert "— Unassigned" not in text
        else:
            assert "— Unassigned" in text and "Neutralized" not in text


def test_assignment_keeps_owner_when_names_and_full_city_ids_collide():
    conn = GovernorConn()
    conn.lua.execute("addGovernor(101).assigned=cities[65537]")
    reports = []
    for owner in (0, 5):
        conn.lua.execute(f"cities[65537].owner={owner}")
        reports.append(narrate_governors(asyncio.run(GameState(conn).get_governors())))
    assert reports[0] != reports[1]
    for owner, report in zip((0, 5), reports):
        assert f"owner:{owner}, city:65537" in report


def test_expanded_tree_partitions_acquired_and_unacquired_promotions():
    conn = GovernorConn()
    conn.lua.execute("addGovernor(101).promotions[211]=true;points=1;spent=1")
    status = asyncio.run(GameState(conn).get_governors(include_ineligible=True))
    report = narrate_governors(status)
    assert report.count("(GOVERNOR_EDUCATOR_LIBRARIAN)") == 1
    assert report.count("(GOVERNOR_EDUCATOR_RESEARCHER)") == 1
    assert [p.promotion_type for p in status.appointed[0].available_promotions] == ["GOVERNOR_EDUCATOR_RESEARCHER"]
    assert "Can promote an appointed governor" not in report
    assert conn.lua.eval("#submissions") == 0


def test_missing_establishment_observation_does_not_start_a_countdown():
    conn = GovernorConn()
    conn.lua.execute("local g=addGovernor(101);g.assigned=cities[65537];g.IsEstablished=function() return nil end")
    status = asyncio.run(GameState(conn).get_governors())
    assert status.appointed[0].is_established is None
    assert status.appointed[0].turns_to_establish is None
    assert "establishment unknown" in narrate_governors(status)


def test_ambiguous_native_ownership_cannot_create_a_governor_or_promotion():
    for change in (
        'pg.HasGovernor=function() return nil end',
        'pg.HasGovernor=function() return 0 end',
        'g.HasPromotion=function() return nil end',
        'g.HasPromotion=function() return 0 end',
        'GameInfo.GovernorPromotions.GOVERNOR_EDUCATOR_LIBRARIAN=nil',
    ):
        conn = GovernorConn()
        conn.lua.execute('local pg=Players[0]:GetGovernors();local g=addGovernor(101);' + change)
        with pytest.raises(ValueError, match="roster"):
            asyncio.run(GameState(conn).get_governors(include_ineligible=True))


def test_advice_does_not_suggest_spending_the_last_title_twice():
    conn = GovernorConn()
    conn.lua.execute("addGovernor(101); points=2; spent=1")
    for spent in (1, 2):
        conn.lua.execute(f"spent={spent}")
        for expanded in (False, True):
            status = asyncio.run(GameState(conn).get_governors(include_ineligible=expanded))
            text = narrate_governors(status)
            assert ("appoint_governor" in text) is (spent == 1)
            assert ("promote_governor" in text) is (spent == 1)
            assert "assign_governor" in text


@pytest.mark.parametrize("change", [
    "turn=42", "seed=919", "Game.GetWinningTeam=function()return 2 end",
    "Game.GetLocalPlayer=function()return 1 end",
    "points=3", "spent=1",
    "governors[101]=nil", "addGovernor(102)",
    "g.assigned=cities[65538]", "g.assigned=nil", "g.promotions[211]=true",
])
def test_latest_candidate_cannot_invalidate_an_earlier_governor_observation(change):
    conn = GovernorConn()
    conn.lua.execute("""
local g=addGovernor(101)
g.assigned=cities[65537]
Players[0]:GetGovernors().CanEverAppointGovernor=function()
 """ + change + """
 return true
end
""")
    with pytest.raises(ValueError, match="roster"):
        asyncio.run(GameState(conn).get_governors(include_ineligible=True))


@pytest.mark.parametrize("expanded", [True, False])
def test_zero_titles_cannot_offer_promotion_even_if_native_permission_is_stale(expanded):
    conn = GovernorConn()
    conn.lua.execute("""
points,spent=1,1
addGovernor(101)
Players[0]:GetGovernors().CanEarnPromotion=function() return true end
""")
    with pytest.raises(ValueError, match="budget"):
        asyncio.run(GameState(conn).get_governors(include_ineligible=expanded))
