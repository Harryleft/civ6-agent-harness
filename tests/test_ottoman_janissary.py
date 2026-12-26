"""Poland scenario, barbarian Janissaries seen by the local player."""
import asyncio

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


@pytest.fixture
def raid():
    conn = CandidateAttackConn()
    conn.lua.execute("""
Players[63],Players[2]=Players[2],nil
Players[63].IsMajor=function() return false end
enemyInfo.UnitType='UNIT_OTTOMAN_JANISSARY'
enemy.GetOwner=function() return 63 end
enemy.GetComponentID=function() return {type=0,player=63,id=enemy:GetID()} end
enemy.GetCombat=function() return enemyInfo.Combat end
enemy.GetRangedCombat=function() return 0 end
atPeace=true
unitInfo.RangedCombat=0
unitInfo.Range=0
unitInfo.UnitType='UNIT_WARRIOR'
enemyHP=41
""")
    return conn, state_for(conn)


def test_janissary_requires_detection_but_no_declaration_of_war(raid):
    conn, state = raid
    conn.lua.execute("PlayersVisibility[0].IsUnitVisible=function() return detected==true end")
    assert asyncio.run(state.get_threat_scan()) == []
    assert asyncio.run(state.get_units())[0].targets == []
    assert "NO_ENEMY" in asyncio.run(state.attack_unit(8, 19, 16))

    conn.lua.execute("detected=true")
    threat, = asyncio.run(state.get_threat_scan())
    assert (threat.unit_type, threat.owner_id, threat.unit_id) == ("UNIT_OTTOMAN_JANISSARY", 63, 5111813)
    assert threat.unit_type in asyncio.run(state.get_units())[0].targets[0]
    assert "UNIT_ID_CHANGED" in asyncio.run(state.attack_unit(threat.unit_id, 19, 16))
    assert not conn.operations

    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    conn.stop_ambiguous_read = False
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert "MELEE_ATTACK|" in result and "target_owner:63|target_id:5111813" in result
    assert "damage dealt:5" in result and len(conn.operations) == 1


@pytest.mark.usefixtures("fast_action_confirmation")
def test_surviving_janissary_hp_gain_cannot_prove_kill_or_attack(raid):
    conn, state = raid
    conn.lua.execute("""
UnitManager.RequestOperation=function(_,op,params)
    record_operation(op,params)
    Players[0].GetUnits=function()
        return {FindID=function() return nil end,Members=function() return function() end end}
    end
    enemyHP=53
end
""")
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert "OUTCOME_UNKNOWN" in result and "damage dealt:" not in result
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end")
    survivor, = asyncio.run(state.get_threat_scan())
    assert (survivor.unit_id, survivor.hp) == (5111813, 53)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    assert len(conn.operations) == 1
