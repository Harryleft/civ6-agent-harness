"""Single-unit observations against an isolated native UI."""
import asyncio

import pytest

from civ_api import GameState
from test_unit_promotion_candidates import PromotionReadConn


def observe(patch="", requested=1441796):
    conn = PromotionReadConn("""
unit.GetAbility=function() return {GetAbilities=function() return {6,2} end} end
GameInfo.UnitAbilities={[6]={UnitAbilityType="ABILITY_ZOC"},[2]={UnitAbilityType="ABILITY_CITY_CAPTURE"}}
unit.GetReligiousHealCharges=function()return 0 end
unit.GetSpreadCharges=function()error("not supported") end
unit.GetMovementMovesRemaining=function()return .5 end
unit.GetAttacksRemaining=function()return 0 end
unit.IsReadyToMove=function()return false end
UnitPropertyKeys={LifespanRemaining=123}
unit.GetProperty=function(u,k) assert(k==123) return 3 end
UnitManager.GetActivityType=function()return -1 end
""" + patch)
    report = asyncio.run(GameState(conn).get_unit_status(requested))
    assert conn.lua.eval("writes")==0
    return report


def test_unit_specific_abilities_and_independent_zero_false_and_unknown():
    result = observe()
    assert result["status"] == "partial"
    data = result["data"]
    assert data["unit_type"] == "UNIT_APOSTLE" and data["unit_id"] == 1441796
    assert data["abilities"] == ["ABILITY_CITY_CAPTURE", "ABILITY_ZOC"]
    assert data["lifespan"] == 3 and data["movement_moves"] == .5
    assert data["attacks"] == data["heal_charges"] == 0
    assert data["ready"] is False and data["activity"] == -1
    assert data["spread_charges"] is None and "spread_charges" in result["unknown_fields"]
    assert "ready" not in result["unknown_fields"]


@pytest.mark.parametrize("patch", [
    "fullid=4", "owner=1", "unit.GetMovesRemaining=function() turn=73 return 2 end",
    "unit.GetAttackRange=function()end;unit.GetProperty=function()x=41 end",
    "unit.GetAbility=function()seed=0 end", "unit.IsReadyToMove=function()unitType=8 end",
])
def test_recycled_unit_or_changed_scope_never_yields_a_snapshot(patch):
    result = observe(patch)
    assert result["status"] == "unknown" and result["data"] is None


@pytest.mark.parametrize("values,expected", [
    ("{}", []), ("{[2]=6}", None), ("{2,2}", None), ("{2,8}", None), ("false", None),
])
def test_ability_list_is_complete_or_unknown(values, expected):
    result = observe("unit.GetAbility=function()return {GetAbilities=function()return "+values+" end}end")
    assert result["data"]["abilities"] == expected


@pytest.mark.parametrize("requested", [True, -1, 0.5, "4", 2**64])
def test_bad_id_does_not_send_a_query(requested):
    assert observe(requested=requested)["status"] == "error"
