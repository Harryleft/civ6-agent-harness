"""The unmodified XP2 robot can assault an adjacent defeated city."""
import asyncio

import pytest

from civ_api import GameState
from test_attack_mode_lua import state_for
from test_unit_attack_city import city_roster_conn
from test_unit_formations import FormationConn
from test_unit_promotion_candidates import PromotionReadConn


def robot_at_city():
    conn = city_roster_conn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_GIANT_DEATH_ROBOT';unitInfo.RangedCombat=120
unitInfo.Range=3;unitInfo.Combat=130;unitInfo.Bombard=0
wallHP=0;cityHP=0;allowed[2]=false
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);moves=0;attacks=0
 cityOwner=0;cityID=262144;x=19;y=16
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=2,playerID=2,componentID=7}})
end
""")
    return conn


def test_adjacent_defeated_city_is_both_a_gdr_target_and_a_confirmed_capture():
    conn = robot_at_city()
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert "UNIT_CITY_ATTACK_CONFIRMED" in result and "owner:2->0" in result, result
    assert conn.operations == [(1, {"x": 19, "y": 16, "modifiers": 7})]
    assert unit.targets == ["DISTRICT_CITY_CENTER@19,16(wall:0,garrison:0,owner:2,id:65536)"]


@pytest.mark.parametrize("change", [
    "allowed[1]=false", "arrivalTurn=2", "attacks=0", "cityHP=1", "wallHP=1",
    "unitInfo.UnitType='UNIT_CROSSBOWMAN'",
    "Map.GetPlotDistance=function() return 2 end",
])
def test_zero_defense_exception_still_requires_adjacent_eligible_gdr(change):
    conn = robot_at_city()
    conn.lua.execute(change)
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].targets == []
    assert asyncio.run(state.attack_unit(1245192, 19, 16)).startswith("Error:")
    assert conn.operations == []


def test_tech_promotions_refresh_across_turns_without_xp_choices():
    conn = PromotionReadConn("""
GameInfo.Units[7].UnitType='UNIT_GIANT_DEATH_ROBOT'
uiAllowed=false;currentAllowed=false;uiChoices={};currentChoices={}
local names={'AA_DEFENSE','ARMOR_UPGRADE','BONUS_MOVEMENT','SIEGE_LASER'}
for i,name in ipairs(names) do
 GameInfo.UnitPromotions[13+i].UnitPromotionType='PROMOTION_GDR_'..name
end
""")
    state = GameState(conn)
    assert asyncio.run(state.get_unit_promotions(1441796)).owned_promotions == []
    conn.lua.execute("turn=turn+1;for i=14,17 do has[i]=true end")
    report = asyncio.run(state.get_unit_promotions(1441796))
    assert set(report.owned_promotions) == {
        "PROMOTION_GDR_AA_DEFENSE", "PROMOTION_GDR_ARMOR_UPGRADE",
        "PROMOTION_GDR_BONUS_MOVEMENT", "PROMOTION_GDR_SIEGE_LASER",
    }
    assert report.can_promote_now is False and report.promotions == []
    assert conn.lua.eval("writes") == 0


@pytest.mark.parametrize("action", ["corps", "army"])
def test_xp2_military_refusal_does_not_disable_escort(action):
    conn = FormationConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_GIANT_DEATH_ROBOT'}}
local native=UnitManager.CanStartCommand
UnitManager.CanStartCommand=function(u,cmd,...)
 if cmd==12 or cmd==13 then return false end
 return native(u,cmd,...)
end
""")
    state = GameState(conn)
    actions = asyncio.run(state.get_unit_formations(196608))["data"]["actions"]
    assert actions[action] == {"allowed": False, "targets": []}
    assert actions["link"]["allowed"] is True
    assert "UNIT_FORMATION_REFUSED" in asyncio.run(state.change_unit_formation(196608, action, 196609))
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("removed", [False, True])
def test_gdr_siege_damage_or_exact_removal_does_not_claim_capture(removed):
    conn = city_roster_conn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_GIANT_DEATH_ROBOT';unitInfo.RangedCombat=120
unitInfo.Range=3;unitInfo.Combat=130;unitInfo.Bombard=0
""")
    if removed:
        conn.lua.execute("""
UnitManager.GetUnit=function() if not dead then return unit end end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);dead=true
 Events.UnitRemovedFromMap.Fire(0,unit:GetID())
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=2,playerID=2,componentID=7}})
end
""")
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.targets
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert "UNIT_CITY_ATTACK_CONFIRMED" in result and "owner:2->2" in result
    assert ("attacker_hp:100->0" if removed else "wall:100->70") in result
    assert conn.operations == [(2, {"x": 19, "y": 16})]
