"""Naval ranged attacks on defensive districts, with the engine supplying modifiers."""

import asyncio
import json

import pytest

from test_unit_attack_city import city_roster_conn, state_for


def frigate(*, encampment=True):
    conn = city_roster_conn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_DE_ZEVEN_PROVINCIEN';unitInfo.Domain='DOMAIN_SEA'
unitInfo.Bombard=0;unitInfo.RangedCombat=60
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_NETHERLANDS' end
unit.GetName=function() return unitInfo.UnitType end
CombatManager.SimulateAttackInto=function(actor,mode,px,py)
 assert(mode==CombatTypes.RANGED and px==19 and py==16)
 return {attacker={id=actor,strength=unitInfo.RangedCombat,modifier=11,damage=0},
         defender={id=center:GetComponentID(),strength=50,modifier=0,damage=27}}
end
""")
    if encampment:
        conn.lua.execute("""
CityManager.GetCityAt=function() return nil end
CityManager.GetDistrictAt=function(tx,ty) if tx==19 and ty==16 then return center end end
GameInfo.Districts[4]={DistrictType='DISTRICT_ENCAMPMENT'}
center.GetType=function() return 4 end
center.IsComplete=function() return true end
Cities={GetPlotPurchaseCity=function() return city end}
city.GetDistricts=function() return {IsPillaged=function() return false end} end
""")
    return conn


@pytest.mark.parametrize("encampment", [False, True])
def test_frigate_binds_the_defense_and_uses_native_strength_and_observed_damage(encampment):
    conn = frigate(encampment=encampment)
    state = state_for(conn)
    kind, target_id = ("DISTRICT_ENCAMPMENT", 7) if encampment else ("DISTRICT_CITY_CENTER", 65536)
    roster = asyncio.run(state.get_units())
    assert roster[0].targets == [f"{kind}@19,16(wall:100,garrison:200,owner:2,id:{target_id})"]
    report = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert report["status"] == "estimated", report
    assert report["target"]["type"] == kind and report["target"]["id"] == target_id
    assert report["target"]["kind"] == ("district" if encampment else "city")
    assert report["attacker"]["strength"] == 71 and report["damage_to_target"] == 27
    assert not conn.operations
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert "wall:100->70" in result and "owner:2->2" in result, result
    if encampment:
        assert "district:DISTRICT_ENCAMPMENT" in result
    assert conn.operations == [(2, {"x": 19, "y": 16})]
    assert not asyncio.run(state.get_units())[0].targets


@pytest.mark.parametrize("change", [
    "atPeace=true", "allowed[2]=false", "attacks=0", "moves=0",
    "center.IsComplete=function() return false end",
    "center.GetDefenseStrength=function() return 0 end",
    "PlayersVisibility[0].IsVisible=function() return false end",
    "wallHP=0;cityHP=0", "center.GetDamage=function() return nil end",
])
def test_ineligible_or_unreadable_district_is_not_offered_or_attacked(change):
    conn = frigate()
    conn.lua.execute(change)
    state = state_for(conn)
    assert not asyncio.run(state.get_units())[0].targets
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "not_submitted"
    assert not conn.operations and state.pending_action_summary is None


def test_unit_on_district_cannot_replace_district_in_simulation():
    conn = frigate()
    conn.lua.execute("""
CombatManager.SimulateAttackInto=function(actor)
 return {attacker={id=actor,strength=52,modifier=0,damage=0},
         defender={id=enemy:GetComponentID(),strength=30,modifier=0,damage=27}}
end
""")
    state = state_for(conn)
    assert json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))["status"] == "unknown"
    assert "PREVIEW_TARGET_CHANGED" in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert not conn.operations


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("replaced", [False, True])
def test_district_confirmation_requires_original_identity_and_never_refires(replaced):
    conn = frigate()
    conn.lua.globals().replaced = replaced
    conn.lua.execute("""
local send=UnitManager.RequestOperation
local original=CityManager.GetDistrictAt
UnitManager.RequestOperation=function(...)
 send(...)
 if replaced then center.GetID=function() return 8 end
 else CityManager.GetDistrictAt=function() return nil end end
end
function restore()
 center.GetID=function() return 7 end
 CityManager.GetDistrictAt=original
end
""")
    state = state_for(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    conn.lua.execute("restore()")
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert ("OUTCOME_UNKNOWN" if replaced else "wall:100->70") in result
    assert len(conn.operations) == 1


def test_last_outer_defenses_can_be_observed_after_district_stops_defending():
    conn = frigate()
    conn.lua.execute("""
cityHP=0;wallHP=30
center.GetDefenseStrength=function() if wallHP>0 then return 40 else return 0 end end
""")
    state = state_for(conn)
    report = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert report["target"]["hp"] == 0
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert "wall:30->0" in result and "garrison:0->0" in result
    assert len(conn.operations) == 1
