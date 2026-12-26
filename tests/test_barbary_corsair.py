"""Corsair raid rules are observations, independent of attack and raid eligibility."""
import asyncio

import pytest

from civ_api import narrate
from test_attack_mode_lua import CandidateAttackConn, state_for


@pytest.fixture
def corsair():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_OTTOMAN_BARBARY_CORSAIR'
unitInfo.Domain='DOMAIN_SEA'
enemyInfo.UnitType='UNIT_PRIVATEER'
unit.GetName=function() return 'Corsair' end
unit.IsReadyToMove=function() return moves>0 end
GameInfo.UnitAbilities={[8]={UnitAbilityType='ABILITY_CORSAIR'},[17]={UnitAbilityType='ABILITY_COASTAL_RAID'}}
abilities={17,8}
unit.GetAbility=function() return {GetAbilities=function() return abilities end} end
GlobalParameters={COASTAL_RAID_ADVANCED_MOVEMENT_COST=0}
""")
    return conn, state_for(conn)


def test_raid_rule_preserves_zero_without_claiming_eligibility_or_spending_moves(corsair):
    conn, game = corsair
    unit, = asyncio.run(game.get_units())
    assert unit.advanced_coastal_raid_cost == 0
    assert unit.targets == [] and unit.moves_remaining == 2
    for compact in (True, False):
        assert "coastal raid base move cost:0" in narrate.narrate_units([unit], compact=compact)
    conn.lua.execute("GlobalParameters.COASTAL_RAID_ADVANCED_MOVEMENT_COST=1;moves=0")
    unit, = asyncio.run(game.get_units())
    assert unit.advanced_coastal_raid_cost == 1 and unit.ready_to_move is False
    assert conn.operations == [] and game.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "abilities={17}", "abilities={8}", "unit.GetAbility=nil",
    "GlobalParameters=nil", "GlobalParameters.COASTAL_RAID_ADVANCED_MOVEMENT_COST=-1",
])
def test_raid_cost_needs_both_abilities_and_observable_rule(corsair, change):
    conn, game = corsair
    conn.lua.execute(change)
    unit, = asyncio.run(game.get_units())
    assert unit.advanced_coastal_raid_cost is None
    assert "coastal raid base move cost:unknown" in narrate.narrate_units([unit])


def test_raid_passive_does_not_reveal_targets_or_waive_ranged_attack_cost(corsair):
    conn, game = corsair
    conn.lua.execute("allowed.range=true;PlayersVisibility[0].IsUnitVisible=function() return detected end")
    assert asyncio.run(game.get_units())[0].targets == []
    conn.lua.execute("detected=true")
    unit, = asyncio.run(game.get_units())
    assert unit.targets == ["UNIT_PRIVATEER@19,16(6hp)"]
    result = asyncio.run(game.attack_unit(unit.unit_id, 19, 16))
    assert "damage dealt:5" in result and conn.operations == [("range", {"x": 19, "y": 16})]
    assert asyncio.run(game.get_units())[0].moves_remaining == 1
    conn.lua.execute("unitInfo.UnitType='UNIT_SUBMARINE'")
    upgraded, = asyncio.run(game.get_units())
    assert upgraded.advanced_coastal_raid_cost is None
    assert "coastal raid base move cost" not in narrate.narrate_units([upgraded])
