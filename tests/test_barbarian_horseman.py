"""The unit type survives a change of allegiance. Only the current owner identifies a barbarian."""
import asyncio

import pytest

from civ_api import GameState, lua
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_map_json_wire import MapAreaConn


@pytest.mark.parametrize("view", ["threat", "area", "move"])
@pytest.mark.parametrize("owner,config,label", [
    (63, "nil", "Barbarian"),
    (1, "nil", "player 1"),
    (1, "{GetCivilizationShortDescription=function() return 'Rome' end}", "Rome"),
])
def test_horseman_sighting_names_the_actual_owner_even_without_a_civilization_name(view, owner, config, label):
    conn = MapAreaConn()
    conn.lua.globals().owner = owner
    conn.lua.execute("""
visiblePlot.owner=-1
function visiblePlot:IsCity()return false end
PlayersVisibility[0].IsRevealed=function()return true end
GameInfo.Units[6]={UnitType='UNIT_BARBARIAN_HORSEMAN',Combat=20,RangedCombat=0}
Players[0].GetDiplomacy=function()return {IsAtWarWith=function()return false end}end
Players[0].GetCities=function()return {Members=function()return ipairs({})end}end
Map.GetPlotDistance=function()return 0 end
if owner==63 then Players[63]=Players[1];Players[1]=nil end
for _,u in Players[owner]:GetUnits():Members() do
 u.GetOwner=function()return owner end
 u.GetMaxDamage=function()return 100 end
 u.GetDamage=function()return 0 end
end
Players[owner].IsMajor=function()return owner~=63 end
PlayerConfigurations[owner]=""" + config)
    if view == "threat":
        threat, = asyncio.run(GameState(conn).get_threat_scan())
        assert (threat.owner_id, threat.owner_name, threat.unit_id) == (owner, label, 14)
        assert not threat.is_city_state
    elif view == "area":
        tile, = asyncio.run(GameState(conn).get_map_area(4, 5, radius=0))
        assert tile.units == [f"{label} BARBARIAN_HORSEMAN"]
    else:
        rows = asyncio.run(conn.execute_read(lua.build_post_move_visibility_query(4, 5, radius=0)))
        (_, _, tile), = lua.parse_post_move_visibility(rows)
        assert tile["units"] == [f"{label} BARBARIAN_HORSEMAN"]


def horsemen():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_BARBARIAN_HORSEMAN'
unitInfo.RangedCombat=0;unitInfo.Range=0;unitInfo.Combat=20
unit.GetName=function()return 'Barbarian Horseman' end
enemyInfo=unitInfo;GameInfo.Units[2]=enemyInfo
atPeace=true
Players[63]=Players[2];Players[2]=nil
Players[63].IsMajor=function()return false end
enemy.GetOwner=function()return 63 end
enemy.GetComponentID=function()return {player=enemy:GetOwner(),id=enemy:GetID(),type=0}end
""")
    return conn, state_for(conn)


def test_barbarian_horseman_can_be_attacked_but_a_peaceful_new_owner_blocks_the_same_tile():
    conn, state = horsemen()
    assert asyncio.run(state.get_units())[0].targets == ['UNIT_BARBARIAN_HORSEMAN@19,16(6hp)']
    conn.lua.execute("""
Players[2]=Players[63];Players[63]=nil
Players[2].IsMajor=function()return true end
enemy.GetOwner=function()return 2 end
""")
    assert asyncio.run(state.get_units())[0].targets == []
    assert 'NOT_AT_WAR' in asyncio.run(state.attack_unit(8, 19, 16))
    assert conn.operations == [] and state.pending_action_summary is None


def test_horseman_transfer_replaces_the_threat_with_a_controllable_local_unit():
    conn, state = horsemen()
    conn.lua.execute("""
UnitManager.GetUnit=function(owner,idx)if owner==0 and idx==8 then return unit end end
""")
    threat, = asyncio.run(state.get_threat_scan())
    assert (threat.owner_id, threat.unit_id) == (63, 5111813)
    assert 'UNIT_NOT_FOUND' in asyncio.run(state.attack_unit(threat.unit_id, 19, 16))
    # Simulate a fresh local runtime identity on the former barbarian's tile.
    conn.lua.execute("""
Players[63]=nil
unit.GetID=function()return 1310725 end
unit.GetComponentID=function()return {player=0,id=unit:GetID(),type=0}end
UnitManager.GetUnit=function(owner,idx)if owner==0 and idx==5 then return unit end end
x=19
Map.GetUnitsAt=function()return nil end
""")
    local_unit, = asyncio.run(state.get_units())
    assert (local_unit.unit_type, local_unit.unit_id) == ("UNIT_BARBARIAN_HORSEMAN", 1310725)
    assert asyncio.run(state.get_threat_scan()) == []
    assert 'UNIT_ID_CHANGED' in asyncio.run(state.attack_unit(threat.unit_id, 19, 16))
    assert conn.operations == []
    conn.lua.execute("""
Players[2]={IsAlive=function()return true end, GetUnits=function()return {
 Members=function()return ipairs({enemy})end}end}
enemy.GetOwner=function()return 2 end
enemy.GetX=function()return 18 end
enemy.GetID=function()return 262147 end
Map.GetUnitsAt=function()return {Units=function()
 local seen=false;return function()if not seen then seen=true;return enemy end end
end}end
atPeace=false
""")
    result = asyncio.run(state.attack_unit(local_unit.unit_id, 18, 16))
    assert 'MELEE_ATTACK|' in result and 'target_owner:2' in result and len(conn.operations) == 1


@pytest.mark.usefixtures("fast_action_confirmation")
def test_horseman_melee_waits_for_current_turn_path_and_recovers_after_interrupted_read():
    conn, state = horsemen()
    conn.lua.execute("arrivalTurn=2")
    assert asyncio.run(state.get_units())[0].targets == []
    assert 'ATTACK_DEFERRED' in asyncio.run(state.attack_unit(8, 19, 16))
    assert conn.operations == []
    conn.lua.execute("Game.GetCurrentGameTurn=function()return 114 end;arrivalTurn=1")
    conn.stop_ambiguous_read = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(8, 19, 16))
    conn.stop_ambiguous_read = False
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert 'MELEE_ATTACK|' in result and 'target_owner:63' in result and 'damage dealt:5' in result
    assert conn.operations == [('move', {'x': 19, 'y': 16, 'modifiers': 7})]


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("consumed", [False, True])
def test_missing_horseman_is_not_a_kill_receipt(consumed):
    conn, state = horsemen()
    conn.lua.globals().consumed = consumed
    conn.lua.execute("""
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 Players[63]=nil
 if consumed then attacks=0 end
end
""")
    result = asyncio.run(state.attack_unit(8, 19, 16))
    if consumed:
        assert result.outcome['status'] == 'confirmed' and 'elimination unconfirmed' in result
    else:
        assert result.outcome['status'] == 'unknown' and state.pending_action_summary is not None
    assert 'damage dealt:' not in result and len(conn.operations) == 1


@pytest.mark.parametrize("change,expected", [
    ("", True),
    ("arrivalTurn=2", False),
    ("attacks=0", False),
    ("allowed.move=false", False),
    ("PlayersVisibility[0].IsVisible=function()return false end", False),
    ("PlayersVisibility[0].IsUnitVisible=function()return false end", False),
    ("enemy.GetOwner=function()return 0 end", False),
    ("enemy.GetOwner=function()return 2 end", False),
])
def test_horseman_melee_advice_follows_native_reachable_targets_beyond_one_hex(change, expected):
    conn, state = horsemen()
    conn.lua.execute("""
x=21
Map.GetPlotDistance=function(sx,sy,tx,ty)return math.abs(sx-tx)+math.abs(sy-ty) end
UnitManager.GetReachableTargets=function()return {16019,16019} end
UnitManager.GetMoveToPathEx=function()return {plots={16021,16020,16019},turns={1,1,arrivalTurn or 1}} end
""" + change)
    horseman, = asyncio.run(state.get_units())
    assert conn.operations == []
    if expected:
        result = asyncio.run(state.attack_unit(horseman.unit_id, 19, 16))
        assert 'MELEE_ATTACK|' in result and 'damage dealt:5' in result
        assert len(conn.operations) == 1
        assert horseman.targets == ['UNIT_BARBARIAN_HORSEMAN@19,16(6hp)']
    else:
        assert horseman.targets == []


@pytest.mark.usefixtures("fast_action_confirmation")
def test_pending_horseman_attack_cannot_use_another_turn_or_replacement_counter():
    conn, state = horsemen()
    conn.lua.execute("UnitManager.RequestOperation=function(_,op,params)record_operation(op,params)end")
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(8, 19, 16))
    conn.lua.execute("unit.GetID=function()return 1310728 end;attacks=0")
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.confirm_pending_action(wait=False))
    conn.lua.execute("unit.GetID=function()return 1245192 end;Game.GetCurrentGameTurn=function()return 114 end")
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(8, 19, 16))
    assert state.pending_action_summary is not None and len(conn.operations) == 1


def test_horseman_promotion_and_pillage_use_native_choices_and_cost_permission():
    from test_pillage import PillageConn
    from test_unit_transforms import PromotionConn

    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1]={UnitType='UNIT_BARBARIAN_HORSEMAN',PromotionClass='PROMOTION_CLASS_LIGHT_CAVALRY'}
local p={Index=14,UnitPromotionType='PROMOTION_DEPREDATION',Name='Depredation'}
GameInfo.UnitPromotions={[14]=p,PROMOTION_DEPREDATION=p}
options={14}
""")
    result = asyncio.run(GameState(conn).promote_unit(196608, 'PROMOTION_DEPREDATION'))
    assert result.outcome["status"] == "confirmed" and conn.lua.eval('promotions[14] and #submissions==1')

    # Separate snapshot. Native permission accounts for advanced pillaging.
    conn = PillageConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_BARBARIAN_HORSEMAN'}}
units[196608].moves=1
UnitManager.CanStartOperation=function(u,op,_,visible,results)
 return op==13 and visible==false and results==true and u.moves>0
end
""")
    result = asyncio.run(GameState(conn).pillage_unit(196608))
    assert result.outcome["status"] == "confirmed" and 'damaged:improvement:' in result
    assert 'yields not measured' in result and conn.lua.eval('#submissions==1')
