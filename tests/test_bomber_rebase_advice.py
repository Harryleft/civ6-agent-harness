"""Exercise bomber base discovery and execution through the same native Lua fixture."""
import asyncio

import pytest

from civ_api import narrate_units
from test_attack_mode_lua import state_for
from test_unit_attack_city import city_roster_conn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def bomber():
    conn = city_roster_conn()
    conn.lua.execute("""
unitInfo.Domain='DOMAIN_AIR';unitInfo.UnitType='UNIT_BOMBER';unitInfo.IgnoreMoves=true
unit.GetName=function() return 'Bomber' end
moves=0
UnitOperationTypes.REBASE=9
UnitOperationResults={PLOTS='plots'}
bases={16020,18018,19017}
UnitManager.GetOperationTargets=function(u,op)
 assert(u==unit and op==9)
 return {plots=bases}
end
local check=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(u,op,unused,p)
 if op~=9 then return check(u,op,unused,p) end
 assert(u==unit and unused==nil and p.modifiers==nil)
 if p.x==18 and p.y==18 then return true end
 if p.x==17 and p.y==19 then return otherAllowed end
 error('unexpected destination')
end
otherAllowed=false
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,p)
 if op~=9 then return request(u,op,p) end
 record_operation(op,p)
 x,y=p.x,p.y
end
""")
    return conn, state_for(conn)


def test_bomber_lists_only_native_rebase_destinations_separately_from_air_strikes():
    conn, state = bomber()
    aircraft, = asyncio.run(state.get_units())
    assert aircraft.unit_id == 1245192 and aircraft.unit_type == "UNIT_BOMBER"
    assert len(aircraft.targets) == 1 and aircraft.targets[0].startswith("DISTRICT_CITY_CENTER@19,16")
    for compact in (False, True):
        text = narrate_units([aircraft], compact=compact)
        assert "REBASE: (18,18)" in text and "(17,19)" not in text, text
    assert conn.operations == []
    result = asyncio.run(state.rebase_unit(aircraft.unit_id, *aircraft.rebase_targets[0]))
    assert result.startswith("REBASED|unit:1245192|at:18,18|from:20,16|moves:0->0"), result
    assert conn.operations == [(9, {"x": 18, "y": 18})]


@pytest.mark.parametrize(("setup", "expected"), [
    ("bases={}", "none"),
    ("bases={19017}", "none"),
    ("bases=nil", "unknown"),
    ("bases={[2]=18018}", "unknown"),
    ("bases={18018,18018}", "unknown"),
    ("otherAllowed=nil", "unknown"),
    ("Map.GetPlotByIndex=function() return nil end", "unknown"),
    ("UnitManager.GetOperationTargets=nil", "unknown"),
])
def test_bomber_distinguishes_no_base_from_unavailable_native_evidence(setup, expected):
    conn, state = bomber()
    conn.lua.execute(setup)
    aircraft, = asyncio.run(state.get_units())
    assert f"REBASE: {expected}" in narrate_units([aircraft])
    assert not aircraft.rebase_targets and aircraft.targets and not conn.operations


def test_bomber_rechecks_destinations_on_new_turn_and_rejects_stale_base():
    conn, state = bomber()
    aircraft, = asyncio.run(state.get_units())
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end;bases={19017};otherAllowed=true")
    assert asyncio.run(state.get_units())[0].rebase_targets == [[17, 19]]
    result = asyncio.run(state.rebase_unit(aircraft.unit_id, *aircraft.rebase_targets[0]))
    assert "TARGET_NOT_ELIGIBLE" in result and not conn.operations


def test_end_of_game_hides_rebase_options():
    conn, state = bomber()
    conn.lua.execute("Game.GetWinningTeam=function() return 0 end")
    aircraft, = asyncio.run(state.get_units())
    assert aircraft.game_over and not aircraft.rebase_targets
    assert "REBASE" not in narrate_units([aircraft])
