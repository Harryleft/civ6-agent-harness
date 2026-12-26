"""Keshig and Jong escort commands with native formation events simulated in Lua 5.1."""

import asyncio

import pytest

from civ_api import GameState
from test_move_target_lua import TargetMovementConn
from test_unit_formations import FormationConn


@pytest.mark.parametrize(("partner", "formation", "allowed"), [
    ("UNIT_SETTLER", "FORMATION_CLASS_CIVILIAN", True),
    ("UNIT_BATTERING_RAM", "FORMATION_CLASS_SUPPORT", True),
    ("UNIT_CROSSBOWMAN", "FORMATION_CLASS_LAND_COMBAT", False),
])
def test_keshig_rendezvous_requires_compatible_formation(partner, formation, allowed):
    conn = TargetMovementConn()
    conn.lua.globals().partner = partner
    conn.lua.globals().formation = formation
    conn.lua.execute("""
can_target=true
GameInfo.Units[1]={UnitType="UNIT_MONGOLIAN_KESHIG",Domain="DOMAIN_LAND",FormationClass="FORMATION_CLASS_LAND_COMBAT"}
GameInfo.Units[2]={UnitType=partner,Domain="DOMAIN_LAND",FormationClass=formation}
local other={GetOwner=function()return 0 end,GetType=function()return 2 end}
Map.GetUnitsAt=function() return {Units=function()
 local remaining=other
 return function() local u=remaining;remaining=nil;return u end
end} end
""")
    result = asyncio.run(GameState(conn).move_unit(851974, 20, 17))
    assert ("now_at:20,17" if allowed else "STACKING_CONFLICT") in result
    assert conn.lua.eval("submissions") == int(allowed)


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("escort_type,partner_type,civ", [
    ("UNIT_MONGOLIAN_KESHIG", "UNIT_SETTLER", "CIVILIZATION_MONGOLIA"),
    ("UNIT_INDONESIAN_JONG", "UNIT_WARRIOR", "CIVILIZATION_INDONESIA"),
])
def test_escort_recovers_link_and_preserves_both_units_next_turn(escort_type, partner_type, civ):
    conn = FormationConn()
    conn.lua.globals().escortType = escort_type
    conn.lua.globals().partnerType = partner_type
    conn.lua.globals().civilization = civ
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return civilization end
GameInfo.Units={[1]={UnitType=escortType},[2]={UnitType=partnerType}}
units[196609].kind=2
if partnerType=="UNIT_SETTLER" then units[196609].military=-1 end
deferred=true
""")
    game = GameState(conn)
    escort, protected = 196608, 196609
    options = asyncio.run(game.get_unit_formations(escort))
    candidate, = options["data"]["actions"]["link"]["targets"]
    assert (candidate["id"], candidate["unit_type_index"]) == (protected, 2)

    assert "OUTCOME_UNKNOWN" in asyncio.run(game.change_unit_formation(escort, "link", protected))
    conn.lua.execute("""
deferred=false
local order=submissions[1]
applyFormation(units[order.id],order.command,{target=order.target})
""")
    result = asyncio.run(game.change_unit_formation(escort, "link", protected))
    assert result == f"FORMATION_CONFIRMED|link|unit:{escort}"
    assert conn.lua.eval("#submissions") == 1

    conn.lua.execute("turn=turn+1")
    report = asyncio.run(game.get_unit_formations(protected))
    assert report["identity"]["turn"] == options["identity"]["turn"] + 1
    assert report["data"]["escort_unit_count"] == 2
    assert report["data"]["actions"]["unlink"]["allowed"] is True
    result = asyncio.run(game.change_unit_formation(escort, "unlink"))
    assert result == f"FORMATION_CONFIRMED|unlink|unit:{escort}"
    for uid, kind in [(escort, 1), (protected, 2)]:
        unit = asyncio.run(game.get_unit_formations(uid))["data"]
        assert (unit["id"], unit["unit_type_index"], unit["escort_unit_count"]) == (uid, kind, 1)
    assert conn.lua.eval("#submissions") == 2
