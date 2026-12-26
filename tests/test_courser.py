"""Courser actions through GameState and the isolated Lua 5.1 fixtures."""
import asyncio
import json

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


def courser_in_zoc(patch=""):
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_COURSER';unitInfo.RangedCombat=0;unitInfo.Range=0;unitInfo.Combat=46
unit.GetName=function()return '追猎者' end
movedIntoZOC=true
GameInfo.UnitAbilities={[7]={UnitAbilityType="ABILITY_IGNORE_ZOC"}}
unit.GetAbility=function() return {GetAbilities=function() return {7} end} end
UnitManager.GetReachableTargets=function(actor)
 assert(actor==unit)
 return {16021,16019}
end
""" + patch)
    return conn, state_for(conn)


def test_courser_native_melee_target_after_zoc_is_visible_previewable_and_attackable():
    conn, game = courser_in_zoc()
    actor, = asyncio.run(game.get_units())
    assert actor.unit_type == "UNIT_COURSER" and actor.unit_id == 1245192
    assert actor.targets == ["UNIT_SWEDEN_CAROLEAN@19,16(6hp)"]
    preview = json.loads(asyncio.run(game.get_combat_preview(actor.unit_id, 19, 16)))
    assert preview["status"] == "estimated" and preview["mode"] == "MELEE"
    assert not conn.operations
    result = asyncio.run(game.attack_unit(actor.unit_id, 19, 16))
    assert "MELEE_ATTACK|" in result and "damage dealt:5" in result
    assert conn.operations == [("move", {"x": 19, "y": 16, "modifiers": 7})]
    assert game.pending_action_summary is None


@pytest.mark.parametrize("change,reason", [
    ("UnitManager.GetReachableTargets=function() return {} end", "ZOC"),
    ("UnitManager.GetReachableTargets=function() return {16021} end", "ZOC"),
    ("UnitManager.GetReachableTargets=function() return nil end", "ATTACK_PATH_UNKNOWN"),
    ("UnitManager.GetReachableTargets=function() return {'16019'} end", "ATTACK_PATH_UNKNOWN"),
    ("UnitManager.GetReachableTargets=function() return {[2]=16019} end", "ATTACK_PATH_UNKNOWN"),
    ("arrivalTurn=2", "ATTACK_DEFERRED"),
    ("allowed.move=false", "ATTACK_BLOCKED"),
])
def test_courser_zoc_does_not_override_target_or_terrain_checks(change, reason):
    conn, game = courser_in_zoc(change)
    assert not asyncio.run(game.get_units())[0].targets
    preview = json.loads(asyncio.run(game.get_combat_preview(1245192, 19, 16)))
    expected = "unknown" if reason == "ATTACK_PATH_UNKNOWN" else "current_turn_preflight_refused"
    assert preview["eligibility"] == expected and preview["estimate"] is None
    assert reason in asyncio.run(game.attack_unit(1245192, 19, 16))
    assert not conn.operations and game.pending_action_summary is None


@pytest.mark.usefixtures("fast_action_confirmation")
def test_promoted_courser_pillages_separate_layers_and_confirms_late_damage_once():
    from civ_api import GameState
    from test_pillage import PillageConn

    conn = PillageConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_COURSER'}}
improvement=-1;district_type=2;buildings[9]=false;pillage_layer=9
units[196608].moves=2
-- Model Depredation through native permission, without a production cost constant.
UnitManager.CanStartOperation=function(u,op,params,visible,results)
 return op==13 and visible==false and results==true and u.moves>=1 and not district_pillaged
end
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op)
 local before=u.moves
 request(u,op)
 u.moves=before-1
end
""")
    game = GameState(conn)
    first = asyncio.run(game.pillage_unit(196608))
    assert "damaged:building:9" in first and "yields not measured" in first
    conn.lua.execute("pillage_layer='district';deferred=true")
    pending = asyncio.run(game.pillage_unit(196608))
    assert pending.outcome["status"] == "unknown"
    assert conn.lua.eval("units[196608].moves") == 0
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.pillage_unit(196608))
    conn.lua.execute("district_pillaged=true")
    assert "damaged:district:2" in asyncio.run(game.confirm_pending_action())
    assert conn.lua.eval("#submissions") == 2 and game.pending_action_summary is None


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("source,target", [
    ("UNIT_HORSEMAN", "UNIT_COURSER"), ("UNIT_COURSER", "UNIT_CAVALRY"),
])
def test_courser_chain_waits_for_new_identity_and_payment(source, target):
    from civ_api import GameState
    from test_upgrade_replacement import ReplacementConn

    conn = ReplacementConn()
    conn.lua.globals().GameInfo.Units[28].UnitType = source
    conn.lua.globals().GameInfo.Units[47].UnitType = target
    conn.lua.execute("deferred=true")
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.upgrade_unit(655363))
    conn.lua.execute("applyReplacement()")
    result = asyncio.run(game.upgrade_unit(655363))
    assert "UPGRADED|unit:1245193|" in result and "old_unit:655363,replacement:confirmed" in result
    assert conn.lua.eval("units[655363]==nil and balance==54.01953125 and #submissions==1")


def test_courser_terrain_deferral_rechecks_path_next_turn():
    from civ_api import GameState
    from test_move_target_lua import TargetMovementConn

    conn = TargetMovementConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_COURSER';GameInfo.Units[1].Domain='DOMAIN_LAND'
can_target=true;arrival=2
UnitManager.GetMoveToPathEx=function(u,dest) return {plots={17019,dest},turns={1,arrival}} end
""")
    game = GameState(conn)
    assert "MOVE_DEFERRED" in asyncio.run(game.move_unit(851974, 20, 17))
    assert conn.lua.eval("submissions") == 0 and game.pending_action_summary is None
    conn.lua.execute("turn=turn+1;arrival=1")
    assert "now_at:20,17" in asyncio.run(game.move_unit(851974, 20, 17))
    assert conn.lua.eval("submissions") == 1
