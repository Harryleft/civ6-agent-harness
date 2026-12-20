"""Delegation and embassy need directional native witnesses after submission."""

import asyncio

import pytest

from civ_api import GameState
from test_friendship_confirmation_lua import FriendshipConn, short_confirmation, checked_rows


class AccessConn(FriendshipConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
seed=123; civilization="CIVILIZATION_SUMERIA"
GameConfiguration={GetValue=function() return seed end, IsPaused=function() return false end}
PlayerConfigurations[0]={GetCivilizationTypeName=function() return civilization end}
submitted=false; access_reads=0; already=false; inbound=false
access_steps={false};gold=100;access_cost=25;charge_access=true
Players[0].GetTreasury=function() return {GetGoldBalance=function() return gold end} end
local original=Players[0]:GetDiplomacy()
local outgoing={IsDiplomaticActionValid=original.IsDiplomaticActionValid,
                HasMet=original.HasMet, IsAtWarWith=original.IsAtWarWith}
local function access(_, target)
    assert(target==1, "outgoing witness must use requested target")
    if not submitted then return already end
    access_reads=access_reads+1
    return access_steps[math.min(access_reads,#access_steps)]
end
outgoing.GetDiplomaticActionCost=function() return access_cost end
outgoing.HasDelegationAt=access; outgoing.HasEmbassyAt=access
Players[0].GetDiplomacy=function() return outgoing end
Players[1].GetDiplomacy=function() return {
    HasDelegationAt=function() return inbound end,
    HasEmbassyAt=function() return inbound end,
} end
local request=DiplomacyManager.RequestSession
DiplomacyManager.RequestSession=function(...)
    request(...); submitted=true;if charge_access then gold=gold-access_cost end
end
''')


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.mark.parametrize("action", ["DIPLOMATIC_DELEGATION", "RESIDENT_EMBASSY"])
@pytest.mark.parametrize("receipt", [
    None, [None], ["OK:ACCEPTED|Sweden"], ["OK:PROPOSED|Sweden"],
    ["OK:PROPOSED|Sweden", "ACTION_SCOPE|0|2|123|CIVILIZATION_SUMERIA"],
    ["OK:PROPOSED|Sweden", "ACTION_SCOPE|0|1|bad|CIVILIZATION_SUMERIA"],
    ["OK:PROPOSED|Sweden", "ACTION_SCOPE|0|1|123|unknown"],
    ["OK:PROPOSED|Sweden", "ACTION_SCOPE|0|1|123|CIVILIZATION_SUMERIA", "ACTION_SCOPE|0|1|123|CIVILIZATION_SUMERIA"],
])
def test_missing_or_wrong_scope_cannot_invent_acceptance(action, receipt):
    conn = AccessConn()
    conn.lua.execute('access_steps={true}')
    original = conn.execute_write

    async def execute(source):
        if not conn.calls:
            return await original(source)
        await original(source)
        return checked_rows([row.replace('ACTION', action) for row in receipt] if receipt and all(isinstance(row,str) for row in receipt) else receipt)

    conn.execute_write = execute
    assert run(GameState(conn).send_diplomatic_action(1, action)).startswith('ERR:OUTCOME_UNKNOWN')
    assert len(conn.lua.globals().friendship_requests) == 1
