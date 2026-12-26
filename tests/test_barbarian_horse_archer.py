"""Exercise owner changes and adjacent ranged attacks through GameState and Lua 5.1."""
import asyncio

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


ACTOR = 1245192
HORSE_ARCHER = "UNIT_BARBARIAN_HORSE_ARCHER"


def encounter():
    conn = CandidateAttackConn()
    conn.lua.execute("""
allowed.range=true
Players[63]=Players[2];Players[2]=nil
Players[63].IsMajor=function() return false end
enemyInfo.UnitType='UNIT_BARBARIAN_HORSE_ARCHER'
enemyInfo.Domain='DOMAIN_LAND';enemyInfo.Combat=10;enemyInfo.RangedCombat=15
enemyInfo.Range=1;enemyInfo.Bombard=0
enemy.GetCombat=function() return enemyInfo.Combat end
enemy.GetRangedCombat=function() return enemyInfo.RangedCombat end
currentOwner=63
enemy.GetOwner=function() return currentOwner end
enemy.GetComponentID=function() return {player=currentOwner,id=enemy:GetID(),type=0} end
""")
    return conn, state_for(conn)


def test_converted_archer_is_no_longer_a_barbarian_threat_even_in_old_roster():
    conn, state = encounter()
    threat, = asyncio.run(state.get_threat_scan())
    assert (threat.unit_type, threat.owner_id, threat.unit_id) == (HORSE_ARCHER, 63, 5111813)
    assert threat.ranged_strength == 15
    conn.lua.execute("currentOwner=0")
    assert asyncio.run(state.get_threat_scan()) == []
    assert asyncio.run(state.get_units())[0].targets == []
    assert asyncio.run(state.attack_unit(ACTOR, 19, 16)).outcome["status"] == "not_submitted"
    assert not conn.operations


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("consumed", [False, True])
def test_new_owner_hp_cannot_confirm_old_target_damage(consumed):
    conn, state = encounter()
    conn.lua.globals().consumed = consumed
    conn.lua.execute("""
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 currentOwner=0;enemyHP=1
 if consumed then attacks=0 end
end
""")
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert "damage dealt:" not in result
    if consumed:
        assert result.outcome["status"] == "confirmed" and "elimination unconfirmed" in result
    else:
        assert result.outcome["status"] == "unknown" and result.outcome["data"]["acknowledged"]
        assert asyncio.run(state.attack_unit(ACTOR, 19, 16)).outcome["status"] == "unknown"
    assert len(conn.operations) == 1


@pytest.mark.parametrize("hidden", ["IsVisible", "IsUnitVisible"])
def test_hidden_horse_archer_is_not_a_candidate_or_confirmed_target(hidden):
    conn, state = encounter()
    conn.lua.execute(f"PlayersVisibility[0].{hidden}=function() return false end")
    assert asyncio.run(state.get_threat_scan()) == []
    assert not asyncio.run(state.get_units())[0].targets
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert result.outcome["status"] == "not_submitted"
    assert not conn.operations and not conn.previews


def test_owned_archer_uses_current_range_and_attack_budget_after_transfer():
    conn, state = encounter()
    assert asyncio.run(state.get_threat_scan())[0].owner_id == 63
    # Two complete roster snapshots. No inference about how the engine remaps IDs.
    conn.lua.execute("""
unitInfo,enemyInfo=enemyInfo,unitInfo
GameInfo.Units[1],GameInfo.Units[2]=unitInfo,enemyInfo
unit.GetName=function() return 'Horse Archer' end
enemy.GetOwner=function() return 2 end
currentOwner=2
Players[2]=Players[63];Players[63]=nil
Players[2].IsMajor=function() return true end
PlayerConfigurations[2]={GetCivilizationShortDescription=function() return 'Rival' end}
movedIntoZOC=true
""")
    archer, = asyncio.run(state.get_units())
    assert (archer.unit_id, archer.unit_type, archer.ranged_strength) == (ACTOR, HORSE_ARCHER, 15)
    assert archer.targets == ["UNIT_CROSSBOWMAN@19,16(6hp)"]
    conn.stop_ambiguous_read = True
    first = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert first.outcome["status"] == "unknown" and first.outcome["data"]["acknowledged"]
    conn.stop_ambiguous_read = False
    confirmed = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert "RANGE_ATTACK|" in confirmed and "damage dealt:5" in confirmed
    assert conn.operations == [("range", {"x": 19, "y": 16})]
    assert conn.previews == ["Ranged"]
    assert not asyncio.run(state.get_units())[0].targets
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(ACTOR, 19, 16))
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end;attacks=1;moves=3")
    assert asyncio.run(state.get_units())[0].targets
    assert len(conn.operations) == 1
