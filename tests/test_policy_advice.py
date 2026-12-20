"""Policy candidates must agree with the existing native plan preflight."""
import asyncio
from civ_api import GameState
from test_policy_lua_execution import PolicyConn


def read(conn, policy=None):
    game=GameState(conn)
    return asyncio.run(game.get_policies() if policy is None else game.get_policies(policy))


def test_obsolete_cards_are_excluded_from_default_and_explicit_inspection_explains_why():
    conn=PolicyConn();conn.lua.execute('obsolete[2]=true;culture.CanSlotPolicy=function()return true end')
    result=read(conn)
    assert 'POLICY_CIVIL_PRESTIGE' not in [p.policy_type for p in result.available_policies]
    candidate=read(conn,'POLICY_CIVIL_PRESTIGE').available_policies[0]
    assert candidate.obsolete is True and candidate.can_use_now is False
    assert candidate.reason=='POLICY_OBSOLETE'


def test_policy_hints_only_offer_changes_in_an_open_window():
    from civ_api import narrate_policies
    conn = PolicyConn()
    assert "POLICY_AGOGE" not in narrate_policies(read(conn))
    conn.lua.execute("unlockCost=0;policyMade=true")
    report = narrate_policies(read(conn))
    assert "set_policies" not in report and "cost: free" not in report
    conn.lua.execute("policyMade=false;slots[1]=-1")
    assert "effects unverified" in narrate_policies(read(conn))


def test_policy_lookup_failure_returns_to_the_roster():
    from civ_api import server
    from test_server import make_ctx
    conn = PolicyConn()
    response = asyncio.run(server.get_policies(make_ctx(game=GameState(conn)), "POLICY_ABSENT"))
    assert response.outcome["code"] == "POLICY_NOT_FOUND"
    assert response.outcome["data"]["next_command"] == "policy show"


def test_inspect_only_the_requested_card():
    import pytest
    conn = PolicyConn()
    lookup = conn.execute_write

    async def redirected(code):
        return await lookup(code.replace('local wanted="POLICY_CIVIL_PRESTIGE"', 'local wanted="POLICY_DISCIPLINE"'))

    conn.execute_write = redirected
    with pytest.raises(ValueError):
        read(conn, "POLICY_CIVIL_PRESTIGE")


def test_unreadable_occupied_slots_are_not_invented_as_empty_or_valid():
    import pytest
    for setup in ("slots[2]=999", "slots[2]=-2", "slotTypes[2]=999", "slots[2]=4",
                  "culture.GetCurrentGovernment=function()return 99 end"):
        conn = PolicyConn()
        conn.lua.execute(setup)
        with pytest.raises(ValueError):
            read(conn)


def test_policy_snapshot_must_stay_on_the_same_layout_and_turn():
    import pytest
    for damage in ("turn=42", "slots[2]=-1", "slotTypes[0]=20", "unlockCost=240"):
        conn = PolicyConn()
        conn.lua.execute("local old=culture.CanSlotPolicy;culture.CanSlotPolicy=function(...) "+damage+";return old(...) end")
        with pytest.raises(ValueError):
            read(conn)
