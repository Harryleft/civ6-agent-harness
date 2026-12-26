"""A displaced defender is still the original target if its full identity is visible."""
import asyncio

import pytest

from civ_api import server
from test_attack_mode_lua import state_for
from test_crash_gameplay_effects import attack_connection, run_restarted


def hussar(change=""):
    conn = attack_connection()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_POLISH_HUSSAR';unitInfo.RangedCombat=0;unitInfo.Range=0
enemyHP=70
local submit=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 submit(...)
 enemy.GetX=function() return 18 end
 """ + change + """
end
""")
    return conn


def test_hussar_reports_visible_defender_after_retreat():
    conn = hussar()
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "MELEE_ATTACK" in result and "damage dealt:5" in result
    assert "UNIT_SWEDEN_CAROLEAN 65/100 now at (18,16)" in result
    assert conn.operations == [("move", {"x": 19, "y": 16, "modifiers": 7})]


@pytest.mark.parametrize("change", [
    "PlayersVisibility[0].IsVisible=function(_,x,y) return x~=18 end",
    "PlayersVisibility[0].IsUnitVisible=function() return false end",
    "enemy.GetID=function() return 5111813+65536 end",
    "enemy.GetOwner=function() return 3 end",
    "Map.GetPlotDistance=function() return 2 end",
])
def test_hussar_rejects_unverified_retreat(change):
    conn = hussar(change)
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert "Target state unknown" in result
    assert "damage dealt:" not in result and "18,16" not in result


def test_stationary_defender_reports_observed_damage_without_inventing_a_bonus():
    conn = hussar("enemy.GetX=function() return 19 end;enemyHP=41")
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "damage dealt:29" in result and "UNIT_SWEDEN_CAROLEAN 41/100" in result
    assert "now at" not in result


@pytest.mark.parametrize("change", ["", "PlayersVisibility[0].IsVisible=function(_,x,y) return x~=18 end"])
def test_hussar_lost_reply_recovers_damage_only_for_visible_retreat(tmp_path, change):
    conn = hussar(change)
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 1245192, "attack", 19, 16),
                           lambda: len(conn.operations), expected="unknown" if change else "confirmed")
    if not change:
        assert result.outcome["data"]["damage"] == 5
