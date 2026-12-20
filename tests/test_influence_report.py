"""City-state intelligence in the presence of partial visibility and stale UI data."""
import asyncio

import pytest

from civ_api import GameState, narrate_city_states, parse_city_states_response
from test_envoy_confirmation import review_state
from test_envoy_readback import ChangedDuringRead


def rivals(conn):
    conn.lua.execute("""
    counts={[1]=19,[2]=0}
    for i=1,2 do Players[i]={IsAlive=function() return true end,IsMajor=function() return true end} end
    Players[0].GetDiplomacy=function() return {HasMet=function(_,id) return id~=hidden end} end
    for _,id in ipairs({3,4}) do
        local cs=Players[id]:GetInfluence()
        local own=cs.GetTokensReceived
        cs.GetTokensReceived=function(self,pid)
            if pid==hidden then leaked=true;error("not visible") end
            if pid==0 then return own(self,pid) end
            return counts[pid]
        end
        Players[id].GetInfluence=function()return cs end
    end
    """)


@pytest.mark.parametrize("change,expected", [
    ("", {"1":19,"2":0}), ("counts[1]=16", None), ("hidden=1", None), ("counts[1]=false", None)
])
def test_rival_counts_are_scoped_and_stable_even_at_zero_balance(change, expected):
    conn = ChangedDuringRead(change)
    rivals(conn)
    conn.lua.execute("tokens=0")
    status = asyncio.run(GameState(conn).get_city_states())
    assert not conn.lua.eval("leaked")
    assert status.city_states[0].known_rival_envoys == expected
    assert ("player 1=19" in narrate_city_states(status)) == bool(expected)


def test_hidden_rival_not_queried_and_zeros_are_observed():
    conn, game = review_state("hidden=1")
    rivals(conn)
    status = asyncio.run(game.get_city_states())
    assert not conn.lua.eval("leaked")
    assert status.city_states[0].known_rival_envoys == {"2":0}


@pytest.mark.parametrize("setup,eligible", [
    ("", True), ("blocker=0", False), ("considered=true", False), ("blocker=nil", None),
    ("tokens=0", False), ("busy=true", None), ("considered=0", None),
    ("local n=0; NotificationManager.GetFirstEndTurnBlocking=function() n=n+1;return n==1 and 7 or 0 end", None),
])
def test_review_command_only_when_currently_verified(setup, eligible):
    conn, game = review_state(setup)
    status = asyncio.run(game.get_city_states())
    assert status.can_keep_envoys is eligible
    assert ("city-state keep 3" in narrate_city_states(status)) is (eligible is True)
    assert conn.lua.eval("reviews+#submissions")==0


@pytest.mark.parametrize("field", ["1:4,1:3", "3:1", "63:0", "2:-1", "1:", "", "1:1.5"])
def test_invalid_rival_records_rejected(field):
    with pytest.raises(ValueError):
        parse_city_states_response(["TOKENS|3|OPEN|0", "CS|3|Kabul|Unknown|1|-1|None|1||"+field+"|0", "CS_COUNT|1"])


def test_out_of_range_capital_cannot_be_used_as_city_identity():
    with pytest.raises(ValueError):
        parse_city_states_response(["TOKENS|3", "CS|3|Kabul|Unknown|1|-1|None|1|4294967296", "CS_COUNT|1"])


@pytest.mark.parametrize("foreign,change,expected", [
    ("true", "", True), ("false", "", None), ("0", "", None),
    ("true", "atwar=false", None), ("atwar", "atwar=false", None),
])
def test_war_is_independent_of_envoy_permission(foreign, change, expected):
    conn = ChangedDuringRead(change)
    conn.lua.execute(f"""
    atwar=true
    Players[0].GetDiplomacy=function()return {{
        HasMet=function()return true end, IsAtWarWith=function(_,id)return id==3 and atwar end}} end
    Players[3].GetDiplomacy=function() return {{IsAtWarWith=function()return {foreign} end}} end
    Players[4].GetDiplomacy=function() return {{IsAtWarWith=function()return false end}} end
    """)
    status = asyncio.run(GameState(conn).get_city_states())
    first, second = status.city_states
    assert first.is_at_war is expected and first.can_send_envoy is True
    assert second.is_at_war is False and second.can_send_envoy is True
