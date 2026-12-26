"""Scythian training can leave two Saka archers in the same roster."""
import asyncio

from test_attack_mode_lua import CandidateAttackConn, state_for


def test_saka_pair_keeps_distinct_shots_and_rechecks_only_the_original_archer():
    conn = CandidateAttackConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_SCYTHIA' end
unitInfo.UnitType='UNIT_SCYTHIAN_HORSE_ARCHER'
unitInfo.Range=1
allowed.range=true
local second=setmetatable({
    GetID=function() return 1245193 end, GetX=function() return 21 end,
    GetAttacksRemaining=function() return 0 end, GetDamage=function() return 0 end,
}, {__index=unit})
local roster={unit,second}
Players[0].GetUnits=function() return {
    Members=function() return ipairs(roster) end,
    FindID=function(_,id) for _,u in ipairs(roster) do if u:GetID()==id then return u end end end
} end
local damage=47
unit.GetDamage=function() return damage end
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(actor,op,params)
    assert(actor==unit)
    send(actor,op,params)
    damage=32
    Players[2].GetUnits=function() return {Members=function() return pairs({}) end} end
end
""")
    state = state_for(conn)
    archers = asyncio.run(state.get_units())
    assert {u.unit_id for u in archers if u.unit_type == "UNIT_SCYTHIAN_HORSE_ARCHER"} == {1245192, 1245193}
    assert [u.unit_id for u in archers if u.targets] == [1245192]
    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.stop_ambiguous_read = False
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert "attacker_hp:53->68" in result and "elimination unconfirmed" in result
    assert conn.operations == [("range", {"x": 19, "y": 16})]
    assert state.pending_action_summary is None
