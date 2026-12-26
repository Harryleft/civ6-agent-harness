"""Cuirassier decisions through public GameState with only native APIs simulated."""
import asyncio
import json

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_attack_city import city_roster_conn
from test_unit_upgrade_hint import UpgradeHintConn
from test_upgrade_replacement import ReplacementConn


def cavalry(city=False):
    conn = city_roster_conn() if city else CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_CUIRASSIER'
unitInfo.RangedCombat=0;unitInfo.Bombard=0;unitInfo.Range=0
unit.GetName=function()return 'Cuirassier' end
x=21
Map.GetPlotDistance=function(sx,sy,tx,ty) return math.max(math.abs(sx-tx),math.abs(sy-ty)) end
UnitManager.GetReachableTargets=function()return {16019,16019} end
UnitManager.GetMoveToPathEx=function(_,dest)
 return {plots={16021,16020,dest},turns={1,1,arrivalTurn or 1}}
end
""")
    return conn


def test_cuirassier_advice_matches_same_turn_melee_preview_and_attack():
    conn = cavalry()
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    preview = json.loads(asyncio.run(state.get_combat_preview(unit.unit_id, 19, 16)))
    assert preview["status"] == "estimated" and conn.previews == ["Melee"] and not conn.operations
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert "damage dealt:5" in result and [op for op, _ in conn.operations] == ["move"]
    assert unit.targets == ["UNIT_SWEDEN_CAROLEAN@19,16(6hp)"]


def test_cuirassier_advice_includes_reachable_city_once():
    conn = cavalry(city=True)
    unit, = asyncio.run(state_for(conn).get_units())
    assert unit.targets == ["DISTRICT_CITY_CENTER@19,16(wall:100,garrison:200,owner:2,id:65536)"]
    assert not conn.operations


@pytest.mark.parametrize("setup", [
    "arrivalTurn=2", "allowed.move=false", "attacks=0", "atPeace=true",
    "PlayersVisibility[0].IsVisible=function()return false end",
    "PlayersVisibility[0].IsUnitVisible=function()return false end",
    "UnitManager.GetReachableTargets=function()return {} end",
    "UnitManager.GetReachableTargets=function()error('unavailable') end",
])
def test_cuirassier_distant_advice_needs_visible_hostile_and_current_path(setup):
    conn = cavalry()
    conn.lua.execute(setup)
    unit, = asyncio.run(state_for(conn).get_units())
    assert unit.targets == [] and not conn.operations


def test_cuirassier_upgrade_material_follows_native_target_after_slot_reuse():
    conn = UpgradeHintConn("""
GameInfo.Units_XP2={}
GameInfo.Units[21].UnitType='UNIT_KNIGHT'
GameInfo.Units[94].UnitType='UNIT_CUIRASSIER'
GameInfo.Units[95]={UnitType='UNIT_TANK'}
GameInfo.Resources={[7]={Index=7,ResourceType='RESOURCE_IRON'},[8]={Index=8,ResourceType='RESOURCE_OIL'}}
stock={[7]=17,[8]=4}
Players[0].GetResources=function()return {GetResourceAmount=function(_,i)return stock[i] end}end
unit.GetUpgradeResourceCost=function()if target==94 then return 7,12 else return 8,2 end end
unit.GetType=function()return kind end
kind=21
""")
    state = state_for(conn)
    knight, = asyncio.run(state.get_units())
    assert knight.upgrade_target == "UNIT_CUIRASSIER"
    assert knight.upgrade_resource == dict(resource="RESOURCE_IRON", amount=12, available=17)
    conn.lua.execute("kind=94;target=95;unit.GetID=function()return 196609 end")
    cavalry_unit, = asyncio.run(state.get_units())
    assert cavalry_unit.unit_id != knight.unit_id and cavalry_unit.unit_index == knight.unit_index
    assert cavalry_unit.unit_type == "UNIT_CUIRASSIER" and cavalry_unit.upgrade_target == "UNIT_TANK"
    assert cavalry_unit.upgrade_resource == dict(resource="RESOURCE_OIL", amount=2, available=4)
    assert conn.lua.eval("requests") == 0


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("next_turn", [False, True])
def test_cuirassier_upgrade_rechecks_stock_and_binds_the_replacement_to_its_turn(next_turn):
    conn = ReplacementConn()
    conn.lua.execute("""
GameInfo.Units[28].UnitType='UNIT_CUIRASSIER'
GameInfo.Units[47].UnitType='UNIT_TANK'
GameInfo.Units_XP2={}
u.GetUpgradeResourceCost=function()return 8,2 end
oil=1
Players[0].GetResources=function()return {GetResourceAmount=function(_,i)assert(i==8);return oil end}end
deferred=true
""")
    state = state_for(conn)
    assert "INSUFFICIENT_RESOURCE" in asyncio.run(state.upgrade_unit(655363))
    assert conn.lua.eval("#submissions") == 0
    conn.lua.execute("oil=4")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(655363))
    if next_turn:
        conn.lua.execute("turn=turn+1")
    conn.lua.execute("applyReplacement();oil=2")
    result = asyncio.run(state.upgrade_unit(655363))
    if next_turn:
        assert "OUTCOME_UNKNOWN" in result and state.pending_action_summary is not None
    else:
        assert result.startswith("UPGRADED|unit:1245193|") and "old_unit:655363" in result
        assert "resource_quote:2,resource_net_change:-2" in result
    assert conn.lua.eval("#submissions") == 1
