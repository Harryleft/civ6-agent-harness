"""Run the actual public upgrade path. Inject state changes in engine callbacks only."""
import asyncio

import pytest
from civ_api import GameState, patch_runtime
from test_upgrade_replacement import ReplacementConn
from test_unit_transforms import TransformConn


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)


IRON = """
GameInfo.Units_XP2={}
stock,amount,material=20,3,7
u.GetUpgradeResourceCost=function()return material,amount end
Players[0].GetResources=function() return {GetResourceAmount=function()return stock end} end
"""


def refuse(conn):
    state = GameState(conn)
    result = asyncio.run(state.upgrade_unit(655363))
    assert conn.lua.eval("#submissions") == 0, result
    assert "UNIT_UPGRADE_REFUSED" in result and state.pending_action_summary is None
    assert conn.lua.eval("upgradeListeners()") == 0


@pytest.mark.parametrize("change", [
    "turn=turn+1", "seed=seed-1", "busy=true", "u.allowed=false", "u.GetX=function()return 38 end",
    "GameInfo.Units[48]={UnitType='UNIT_MUSKETMAN'};targetType=48",
    "cost=cost+5", "balance=balance+5", "amount=amount+1", "stock=stock+1", "material=1",
    "makeReplacement(1245193)",
    "Game.GetWinningTeam=function()return 0 end",
    "Players[0].IsAlive=function()return false end",
    "GameConfiguration.IsPaused=function()return true end",
    "GameConfiguration.IsPaused=function()return nil end",
    "GameConfiguration.IsPaused=function()error('pause unknown') end",
    "Players[0].IsTurnActive=function()return false end",
    "Players[0].IsTurnActive=function()return nil end",
    "Players[0].IsTurnActive=function()error('turn unknown') end",
])
def test_final_upgrade_gate_after_observers_are_installed(change):
    conn = ReplacementConn()
    conn.lua.execute(IRON + """
local add=Events.UnitUpgraded.Add
Events.UnitUpgraded.Add=function(handler)
 add(handler)
 """ + change + """
end
""")
    refuse(conn)


@pytest.mark.parametrize("bad", [
    "cost=1.5", "GameInfo.Units[47].Index=28", "GameInfo.Units[47].UnitType='BUILDING_MONUMENT'",
    "material=-2", "material=3.5", "amount=0.25", "stock=4.25",
])
def test_invalid_quote_must_not_reach_native_command(bad):
    conn = ReplacementConn()
    conn.lua.execute(IRON + bad)
    refuse(conn)


def test_world_change_while_pricing_must_not_rebind_the_request():
    conn = ReplacementConn()
    conn.lua.execute("u.GetUpgradeCost=function()turn=76;return cost end")
    refuse(conn)


def test_false_registration_cannot_be_used_as_an_event_witness():
    conn = ReplacementConn()
    conn.lua.execute("Events.UnitUpgraded.Add=function()return false end")
    refuse(conn)


def test_in_place_upgrade_cannot_be_confirmed_at_another_tile():
    conn = TransformConn()
    conn.lua.execute("""
local apply=applyUpgrade
applyUpgrade=function()apply();u.GetX=function()return 20 end end
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(196608))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(196608))
    assert conn.lua.eval("#submissions") == 1


def test_successful_replacement_can_have_zero_net_stock_change():
    conn = ReplacementConn()
    conn.lua.execute(IRON)
    result = asyncio.run(GameState(conn).upgrade_unit(655363))
    assert result.startswith("UPGRADED|unit:1245193")
    assert "resource_quote:3,resource_net_change:0" in result
    assert conn.lua.eval("#submissions") == 1 and conn.lua.eval("upgradeListeners()") == 0


@pytest.mark.parametrize("bad", ["resource_quote:1.25", "resource_net_change:-0.1"])
def test_damaged_material_receipt_requires_readback_without_repeating_upgrade(bad):
    class Damaged(ReplacementConn):
        corrupt = True

        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if self.corrupt and any("resource_quote:" in line for line in rows):
                key = bad.split(":")[0]
                return [line.replace(key + (":3" if key == "resource_quote" else ":0"), bad) for line in rows]
            return rows

    conn = Damaged()
    conn.lua.execute(IRON)
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(655363))
    conn.corrupt = False
    assert asyncio.run(state.upgrade_unit(655363)).startswith("UPGRADED|unit:1245193")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("interruption", [
    '', 'return true', 'return false', 'return 1', "return 'true'", 'return {}',
    "local get=Players[0].GetResources;Players[0].GetResources=function()local r=get();r.GetResourceAmount=function()busy=true;return stock end;return r end",
])
@pytest.mark.parametrize("factory,unit_id", [(ReplacementConn, 655363), (TransformConn, 196608)])
def test_upgrade_requires_nonrejected_return_and_stable_final_readback(interruption, factory, unit_id):
    conn = factory()
    conn.lua.execute(IRON)
    if factory is TransformConn:
        conn.lua.execute("local apply=applyUpgrade;applyUpgrade=function()apply();stock=stock-amount end")
    conn.lua.execute("local submit=UnitManager.RequestCommand;UnitManager.RequestCommand=function(...)submit(...);" + interruption + " end")
    state = GameState(conn)
    result = asyncio.run(state.upgrade_unit(unit_id))
    if interruption not in {"", "return true"}:
        assert "OUTCOME_UNKNOWN" in result, result
        assert state.pending_action_summary is not None
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(unit_id))
    else:
        assert result.startswith("UPGRADED|"), result
        assert state.pending_action_summary is None
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("permission,reason", [
    ("false", "CANNOT_UPGRADE"),
    ("nil", "UPGRADE_ELIGIBILITY_UNKNOWN"),
    ('"true"', "UPGRADE_ELIGIBILITY_UNKNOWN"),
    ("1", "UPGRADE_ELIGIBILITY_UNKNOWN"),
    ("{}", "UPGRADE_ELIGIBILITY_UNKNOWN"),
])
def test_unknown_upgrade_eligibility_is_distinct_from_native_refusal(permission, reason):
    conn = ReplacementConn()
    conn.lua.execute("UnitManager.CanStartCommand=function()return " + permission + ",{} end")
    state = GameState(conn)
    result = asyncio.run(state.upgrade_unit(655363))
    assert reason in result, result
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0
    assert state.pending_action_summary is None
