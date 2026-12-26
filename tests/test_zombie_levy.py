"""Exercise the public unit action against a simulated Zombie Defense levy."""

import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_server import app_of, make_ctx
from test_unit_transforms import DeleteConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.fixture
def levy():
    conn = DeleteConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType="UNIT_MODE_ZOMBIE"
GameInfo.UnitCommands={UNITCOMMAND_RELEASE_LEVY={Hash=-1701}}
Events.UnitCommandStarted=event()
Events.UnitAddedToMap=event()
properties={LEVY_TURN=turn-2,LEVY_DURATION=6}
u.GetProperty=function(_,key) return properties[key] end
u.GetOriginalOwner=function() return 63 end
local owned=UnitManager.GetUnit
UnitManager.GetUnit=function(owner,slot)
 if owner==0 then return owned(owner,slot) end
 if owner==63 and slot==9 then return returned end
end
PlayersVisibility={[0]={IsUnitVisible=function(_,unit) return unit==returned and not hidden end}}
function release()
 Events.UnitCommandStarted.Fire(0,u.id,observedCommand or -1701)
 applyDelete()
 if missing then return end
 returned={GetOwner=function() return 63 end,GetID=function() return 65545 end,
  GetType=function() return newType or 1 end,GetX=function() return 19 end,GetY=function() return 17 end}
 Events.UnitAddedToMap.Fire(63,65545,19,17)
end
UnitManager.RequestCommand=function(unit,cmd)
 table.insert(submissions,{id=unit.id,command=cmd})
 if not deferred then release() end
 return response
end
""")
    ctx = make_ctx()
    app_of(ctx).game = GameState(conn)
    return conn, ctx


def test_release_levy_via_cli_and_public_tool(levy):
    conn, ctx = levy
    intent = parse_command("unit release-levy 196608")
    reply = asyncio.run(server.unit_action(ctx, **intent.arguments))
    assert reply == "LEVY_RELEASED|unit:196608|original_owner:63|returned_unit:65545"
    assert conn.lua.eval("#submissions==1 and submissions[1].command==-1701")


@pytest.mark.parametrize("setup", [
    "u.type=2", "u.allowed=false", "u.GetOriginalOwner=function() return 0 end",
    "properties.LEVY_DURATION=nil", "turn=turn+4", "GameInfo.UnitCommands={}",
    "Events.UnitAddedToMap=nil", "units[196608]=nil;addUnit(262144,true,0,0)",
])
def test_ineligible_zombie_never_submits(levy, setup):
    conn, ctx = levy
    conn.lua.execute(setup)
    result = asyncio.run(server.unit_action(ctx, 196608, "release_levy"))
    assert result.startswith("Error:"), result
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("setup", ["missing=true", "observedCommand=22", "newType=2", "response=false"])
def test_loss_of_control_alone_cannot_prove_release(levy, setup):
    conn, ctx = levy
    conn.lua.execute(setup)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(server.unit_action(ctx, 196608, "release_levy"))
    assert conn.lua.eval("#submissions") == 1


def test_release_reconciles_lost_reply_without_touching_reused_slot(levy):
    conn, ctx = levy
    conn.lose_reply = True
    conn.lua.execute("hidden=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(server.unit_action(ctx, 0, "release_levy"))
    conn.lua.execute("addUnit(262144,true,0,0)")
    assert "OUTCOME_UNKNOWN" in asyncio.run(server.unit_action(ctx, 0, "release_levy"))
    conn.lua.execute("hidden=false")
    assert asyncio.run(server.unit_action(ctx, 0, "release_levy")).startswith("LEVY_RELEASED|unit:196608|")
    assert conn.lua.eval("#submissions==1 and units[262144]~=nil")


def test_expiry_after_submission_cannot_confirm_pending_release(levy):
    conn, ctx = levy
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(server.unit_action(ctx, 196608, "release_levy"))
    conn.lua.execute("turn=turn+4;release()")
    assert "OUTCOME_UNKNOWN" in asyncio.run(server.unit_action(ctx, 196608, "release_levy"))
    assert conn.lua.eval("#submissions") == 1


def test_levy_changed_during_observer_setup_is_not_released(levy):
    conn, ctx = levy
    conn.lua.execute("""
local add=Events.UnitRemovedFromMap.Add
Events.UnitRemovedFromMap.Add=function(f)
 add(f)
 properties.LEVY_TURN=turn
end
""")
    result = asyncio.run(server.unit_action(ctx, 196608, "release_levy"))
    assert "LEVY_CHANGED" in result
    assert conn.lua.eval("#submissions") == 0
