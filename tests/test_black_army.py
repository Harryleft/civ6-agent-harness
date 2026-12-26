"""Black Army observations use the local roster and native combat estimate."""
import asyncio

from civ_api import GameState, narrate
from test_combat_preview import PreviewConn, preview
from test_unit_upgrade_hint import UpgradeHintConn


def test_black_army_tracks_current_adjacent_levies_without_adjusting_strength():
    conn = UpgradeHintConn("""
GameInfo.Units[21].UnitType='UNIT_HUNGARY_BLACK_ARMY'
GameInfo.Units[94].UnitType='UNIT_HUNGARY_HUSZAR'
GameInfo.Units[22]={UnitType='UNIT_SWORDSMAN'}
turn=50
Game.GetCurrentGameTurn=function() return turn end
Map.GetPlotDistance=function(x,y,tx,ty) return math.abs(tx-x) end
unit.GetOwner=function() return 0 end
unit.GetCombat=function() return 70 end
function ally(id,x,original,properties)
 local a=setmetatable({x=x},{__index=unit})
 a.GetType=function() return 22 end
 a.GetID=function() return id end
 a.GetX=function(self) return self.x end
 a.GetOriginalOwner=function() return original end
 a.GetProperty=function(_,name) return properties[name] end
 return a
end
loan=ally(131074,19,6,{LEVY_TURN=45,LEVY_DURATION=5})
legacy=ally(131075,21,7,{})
regular=ally(131076,21,0,{})
civilian=ally(131077,19,7,{})
civilian.GetCombat=function() return 0 end
local roster={unit,loan,legacy,regular,civilian}
Players[0].GetUnits=function() return {Members=function() return ipairs(roster) end} end
suzerain=0
Players[7]={GetInfluence=function() return {
 GetSuzerain=function() return suzerain end, GetLevyTurnCounter=function() return 2 end,
 GetLevyTurnLimit=function() return 10 end} end}
""")
    state = GameState(conn)

    def check(count):
        army, *others = asyncio.run(state.get_units())
        assert army.adjacent_levied_units == count and army.combat_strength == 70
        assert army.upgrade_target == "UNIT_HUNGARY_HUSZAR"
        for compact in (True, False):
            label = str(count) if count is not None else "unknown"
            assert f"adjacent levied units:{label}" in narrate.narrate_units([army], compact=compact)
            assert "adjacent levied units" not in narrate.narrate_units(others, compact=compact)

    check(2)
    conn.lua.execute("turn=51")
    check(1)
    conn.lua.execute("legacy.x=22")
    check(0)
    conn.lua.execute("legacy.x=21; suzerain=4")
    check(0)
    conn.lua.execute("suzerain=0; Game.GetCurrentGameTurn=function() turn=turn+1; return turn end")
    check(None)
    conn.lua.execute("Game.GetCurrentGameTurn=function() return turn end")
    conn.lua.execute("legacy.GetOriginalOwner=function() error('unavailable') end")
    check(None)
    assert conn.lua.eval("requests") == 0


def test_black_army_preview_uses_only_the_native_total():
    conn = PreviewConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_HUNGARY_BLACK_ARMY'
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
 local result=simulate(...)
 result.attacker.modifier=modifier
 return result
end
""")
    for modifier, total in [(7, 57), (-2, 48), (None, None)]:
        conn.lua.globals().modifier = modifier
        result, _ = preview(conn)
        if total is None:
            assert result["status"] == "unknown" and result["estimate"] is None
        else:
            assert result["mode"] == "MELEE" and result["attacker"]["strength"] == total
    assert not conn.operations
