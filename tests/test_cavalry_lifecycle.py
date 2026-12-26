"""Public cavalry actions in Lua 5.1 with simulated native state."""
import asyncio

import pytest

from civ_api import GameState
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_pillage import PillageConn
from test_unit_formations import FormationConn
from test_unit_transforms import PromotionConn, TransformConn


def cavalry():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_CAVALRY';unitInfo.Combat=62;unitInfo.RangedCombat=0;unitInfo.Range=0
unitInfo.FormationClass='FORMATION_CLASS_LAND_COMBAT'
unit.GetName=function() return 'Cavalry' end
unit.GetMaxMoves=function() return 5 end
unit.GetMovementMovesRemaining=function() return effective end
turn,moves=113,3.5
Game.GetCurrentGameTurn=function() return turn end
""")
    return conn


@pytest.mark.parametrize('effective,expected', [
    ('0', '0'), ('1.5', '1.5'), ('nil', 'unknown'), ("'2'", 'unknown'),
])
def test_charge_distinguishes_movement_from_unused_points_and_attacks(effective, expected):
    conn = cavalry()
    conn.lua.execute('effective=' + effective)
    state = state_for(conn)
    actor, = asyncio.run(state.get_units())
    assert (actor.unit_type, actor.unit_id, actor.unit_index) == ('UNIT_CAVALRY', 1245192, 8)
    assert actor.targets
    result = asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert result.outcome['status'] == 'confirmed' and 'damage dealt:5' in result
    assert '|moves_remaining:2.5|' in result
    assert f'|movement_moves_remaining:{expected}|' in result
    assert '|attacks_remaining:0' in result
    assert not asyncio.run(state.get_units())[0].targets
    assert 'NO_ATTACKS_REMAINING' in asyncio.run(state.attack_unit(8, 19, 16))
    assert len(conn.operations) == 1
    conn.lua.execute('turn=114;moves=5;attacks=1')
    assert asyncio.run(state.get_units())[0].targets


def test_corps_survivor_can_move_only_with_native_permission_after_charge():
    formation = FormationConn()
    formation.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_CAVALRY'}}
keepTarget=true
""")
    result = asyncio.run(GameState(formation).change_unit_formation(196608, 'corps', 196609))
    assert result == 'FORMATION_CONFIRMED|corps|unit:196609'
    assert formation.lua.eval('units[196608]') is None
    conn = cavalry()
    conn.lua.globals().survivor = int(result.split(':')[-1])
    conn.lua.execute("""
unit.GetID=function() return survivor end
unit.GetComponentID=function() return {player=0,id=survivor,type=0} end
UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION=16384
Events.UnitOperationSegmentComplete={Add=function() end,Remove=function() end}
effective=1.5
local attack=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,params)
 if params.modifiers==7 then return attack(u,op,params) end
 record_operation(op,params);x,y=params.x,params.y;moves=moves-1;effective=effective-1
end
""")
    state = state_for(conn)
    actor = conn.lua.globals().survivor
    charge = asyncio.run(state.attack_unit(actor, 19, 16))
    assert 'MELEE_ATTACK|' in charge and '|movement_moves_remaining:1.5|' in charge
    assert 'CANNOT_MOVE' in asyncio.run(state.move_unit(actor, 21, 16))
    assert len(conn.operations) == 1
    conn.lua.execute('genericAllowed=true')
    move = asyncio.run(state.move_unit(actor, 21, 16))
    assert 'now_at:21,16' in move and 'movement_moves_remaining:0.5' in move
    assert len(conn.operations) == 2


def test_recycled_slot_does_not_supply_the_new_units_remaining_movement():
    conn = cavalry()
    conn.lua.execute("""
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 send(...);unit.GetID=function()return 1310728 end;effective=3
end
""")
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert 'damage dealt:5' in result and 'attacker_hp:unknown' in result
    assert '|moves_remaining:unknown|movement_moves_remaining:unknown|attacks_remaining:unknown' in result


@pytest.mark.usefixtures('fast_action_confirmation')
def test_charge_movement_alone_is_not_combat_and_retry_only_observes():
    conn = cavalry()
    conn.lua.execute('onlyMove=true;effective=1')
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(8, 19, 16))
    conn.lua.execute('attacks=0;effective=0;unit.GetDamage=function() return 20 end')
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert 'damage dealt:0' in result and 'attacker_hp:100->80' in result
    assert '|movement_moves_remaining:0|attacks_remaining:0' in result
    assert len(conn.operations) == 1


@pytest.mark.usefixtures('fast_action_confirmation')
def test_pursuit_requires_ownership_after_submission_and_does_not_restore_moves_by_assumption():
    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_CAVALRY'
local p=GameInfo.UnitPromotions[14]
p.UnitPromotionType='PROMOTION_PURSUIT'
GameInfo.UnitPromotions.PROMOTION_PURSUIT=p
options={14};deferred=true
""")
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.promote_unit(196608, 'PROMOTION_PURSUIT'))
    conn.lua.execute('applyPromotion()')
    result = asyncio.run(state.promote_unit(196608, 'PROMOTION_PURSUIT'))
    assert 'PROMOTED|unit:196608|PROMOTION_PURSUIT,damage:10,moves:0' in result
    assert conn.lua.eval('#submissions') == 1


def test_depredation_uses_native_one_point_pillage_permission():
    conn = PillageConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_CAVALRY'}}
units[196608].moves=1
UnitManager.CanStartOperation=function(u,op,params,visible,results)
 return op==13 and visible==false and results==true and u.moves>=1
end
""")
    result = asyncio.run(GameState(conn).pillage_unit(196608))
    assert 'damaged:improvement:4' in result and 'yields not measured' in result


def test_cavalry_upgrades_from_courser_and_into_helicopter_on_native_quotes():
    conn = TransformConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_COURSER'},[2]={UnitType='UNIT_CAVALRY'},
                [3]={UnitType='UNIT_HELICOPTER'}}
""")
    state = GameState(conn)
    assert 'UPGRADED|unit:196608|type:1->2' in asyncio.run(state.upgrade_unit(196608))
    conn.lua.execute('turn=42;targetType=3')
    assert 'UPGRADED|unit:196608|type:2->3' in asyncio.run(state.upgrade_unit(196608))
    assert conn.lua.eval('#submissions') == 2


def test_charge_rechecks_identity_after_reading_effective_movement():
    conn = cavalry()
    conn.lua.execute("""
unit.GetMovementMovesRemaining=function()
 unit.GetID=function() return 1310728 end
 return 5
end
""")
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert 'damage dealt:5' in result
    assert '|moves_remaining:unknown|movement_moves_remaining:unknown|attacks_remaining:unknown' in result
    assert len(conn.operations) == 1
