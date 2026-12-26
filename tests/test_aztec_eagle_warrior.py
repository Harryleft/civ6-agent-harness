"""A Builder on the target tile is observable. Its origin is not."""
import asyncio

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


def eagle_combat():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_AZTEC_EAGLE_WARRIOR'
unitInfo.RangedCombat=0;unitInfo.Range=0
GameInfo.Units[3]={UnitType='UNIT_BUILDER',Combat=0}
local builder=setmetatable({
 GetID=function() return 196617 end, GetType=function() return 3 end,
 GetCombat=function() return 0 end, GetBuildCharges=function() return 2 end
},{__index=unit})
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,params)
 send(u,op,params)
 x=params.x; y=params.y; moves=0
 local ours,theirs={unit},{}
 if foreign then
  builder.GetOwner=function() return 2 end
  table.insert(theirs,builder)
 elseif not absent then table.insert(ours,builder) end
 Players[0].GetUnits=function() return {Members=function() return ipairs(ours) end,
     FindID=function() return unit end} end
 Players[2].GetUnits=function() return {Members=function() return ipairs(theirs) end} end
end
""")
    return conn


@pytest.mark.parametrize("actor", [8, 1245192])
def test_eagle_reports_observed_builder_without_claiming_a_conversion(actor):
    conn = eagle_combat()
    state = state_for(conn)
    eagle, = asyncio.run(state.get_units())
    assert eagle.unit_type == "UNIT_AZTEC_EAGLE_WARRIOR" and eagle.targets
    result = asyncio.run(state.attack_unit(actor, 19, 16))
    assert "Your UNIT_BUILDER #196617 at target" in result
    assert "conversion unconfirmed" in result and "elimination unconfirmed" in result
    assert conn.operations == [("move", {"x": 19, "y": 16, "modifiers": 7})]
    survivor, builder = asyncio.run(state.get_units())
    assert (survivor.unit_id, survivor.targets) == (eagle.unit_id, [])
    assert (builder.unit_type, builder.unit_id, builder.build_charges) == ("UNIT_BUILDER", 196617, 2)


@pytest.mark.parametrize("change", ["absent=true", "foreign=true", "unitInfo.UnitType='UNIT_WARRIOR'"])
def test_missing_foreign_or_unrelated_builder_is_not_an_eagle_reward(change):
    conn = eagle_combat()
    conn.lua.execute(change)
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "elimination unconfirmed" in result
    assert "Your UNIT_BUILDER" not in result


@pytest.mark.usefixtures("fast_action_confirmation")
def test_visible_builder_alone_does_not_confirm_combat_or_allow_resubmission():
    conn = eagle_combat()
    conn.lua.execute("onlyMove=true")
    state = state_for(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    assert len(conn.operations) == 1
