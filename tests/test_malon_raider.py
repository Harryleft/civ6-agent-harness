"""Malón Raider actions use current native permissions and combat modifiers."""
import asyncio

from civ_api import GameState
from test_combat_preview import PreviewConn, preview
from test_pillage import PillageConn


def test_malon_raider_can_pillage_two_layers_with_last_two_moves():
    conn = PillageConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return "CIVILIZATION_MAPUCHE" end
GameInfo.Units={[1]={UnitType="UNIT_MAPUCHE_MALON_RAIDER"}}
units[196608].moves=2
improvement=-1; district_type=2; buildings[9]=false
UnitManager.CanStartOperation=function(u,op,_,visible,results)
    return op==UnitOperationTypes.PILLAGE and visible==false and results==true
        and u:GetMovesRemaining()>0 and not district_pillaged
end
local submit=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op)
    local left=u:GetMovesRemaining()-1
    pillage_layer=buildings[9] and "district" or 9
    submit(u,op)
    u.moves=left
end
""")
    game = GameState(conn)
    for layer in ("building:9", "district:2"):
        result = asyncio.run(game.pillage_unit(196608))
        assert result.outcome["status"] == "confirmed"
        assert f"damaged:{layer}" in result
    assert asyncio.run(game.pillage_unit(196608)).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 2


def test_malon_raider_preview_uses_current_modifier_once():
    conn = PreviewConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return "CIVILIZATION_MAPUCHE" end
unitInfo.UnitType="UNIT_MAPUCHE_MALON_RAIDER"; unitInfo.Range=0
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
    local result=simulate(...)
    result.attacker.modifier=currentModifier
    return result
end
""")
    for modifier, strength in ((5, 55), (0, 50)):
        conn.lua.globals().currentModifier = modifier
        result, _ = preview(conn)
        assert result["mode"] == "MELEE"
        assert result["attacker"]["strength"] == strength
    assert conn.operations == []
