"""Arthur's Accolade and city transfer via public actions and Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_action_lua_execution import MovementConn
from test_server import app_of, make_ctx


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class ArthurConn(MovementConn):
    def __init__(self):
        super().__init__()
        self.lose_observation = False
        self.lua.execute("""
moves,charges,life,allowed=3,2,9,true
unit.GetOwner=function() return 0 end
unit.GetMovesRemaining=function() return moves end
unit.GetActionCharges=function() return charges end
UnitPropertyKeys={LifespanRemaining=88}
unit.GetProperty=function(_,k) assert(k==88);return life end
GameInfo.Units[1].UnitType="UNIT_HERO_ARTHUR"
GameInfo.Units[2]={UnitType="UNIT_SCOUT",Domain="DOMAIN_LAND",FormationClass="FORMATION_CLASS_LAND_COMBAT"}
GameInfo.Units[3]={UnitType="UNIT_QUESTING_KNIGHT",Domain="DOMAIN_LAND",FormationClass="FORMATION_CLASS_LAND_COMBAT"}
target={id=65547,owner=0,kind=2,GetID=function(s)return s.id end,GetOwner=function(s)return s.owner end,
 GetType=function(s)return s.kind end,GetX=function()return 20 end,GetY=function()return 17 end,
 GetProperty=function(s,k)assert(k==88);return s.life end}
UnitManager.GetUnit=function(o,slot)
 if o==0 and slot==6 then return unit end
 if target and o==target.owner and slot==target.id%65536 then return target end
end
Map.GetPlotDistance=function(ax,ay,bx,by) return math.abs(ax-bx)+math.abs(ay-by) end
Players[0].GetUnits=function()
 return {Members=function() return pairs({unit,target,other}) end}
end
GameConfiguration.IsPaused=function() return false end
Players[0].IsTurnActive=function() return true end
UnitCommandTypes={TRANSFORM_UNIT=42,PARAM_X=11,PARAM_Y=12}
CityCommandResults={PLOTS=7}
plots={17020}
UnitManager.GetCommandTargets=function(u,c)assert(u==unit and c==42);return {[7]=plots} end
UnitManager.CanStartCommand=function(u,c,p)
 assert(u==unit and c==42 and p[11]==20 and p[12]==17)
 if change then change() end
 return allowed
end
function transform()
 charges,moves=charges-1,moves-1
 target.kind,target.id,target.life=3,131084,7
end
Events=Events or {}
Events.UnitCommandStarted={Add=function(f) onStart=f end,Remove=function(f) if f==onStart then onStart=nil end end}
UnitManager.RequestCommand=function(u,c,p)
 if not skipStart then onStart(u:GetOwner(),u:GetID(),c) end
 assert(u==unit and c==42 and p[11]==20 and p[12]==17)
 submissions=submissions+1
 if not deferred then transform() end
end
""")


def accolade(state, x=20, y=17):
    ctx = make_ctx()
    app_of(ctx).game = state
    return asyncio.run(server.unit_action(ctx, 851974, "transform_unit", x, y))


def test_arthur_transforms_adjacent_unit_and_reads_remaining_life():
    conn = ArthurConn()
    command = parse_command("unit transform-unit 851974 20 17 --dry-run")
    assert command.dry_run and command.tool == "unit_action"
    ctx = make_ctx()
    app_of(ctx).game = GameState(conn)
    result = asyncio.run(server.unit_action(ctx, **command.arguments))
    assert result.startswith("TRANSFORMED|"), result
    assert "target:65547" in result and "knight:131084" in result and "lifespan:7" in result
    assert "charges:2->1" in result and "moves:3->2" in result
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("change", [
    "GameInfo.Units[1].UnitType='UNIT_HERO_BEOWULF'",
    "unit.GetID=function()return 917510 end",
    "charges=0", "life=0", "moves=0", "x=18",
    "target.owner=1", "target.kind=3",
    "GameInfo.Units[2].FormationClass='FORMATION_CLASS_CIVILIAN'",
    "GameInfo.Units[2].Domain='DOMAIN_SEA'",
    "plots={17021}", "allowed=nil", "allowed=false",
    "change=function() target.id=131083 end",
    "change=function() charges=1 end",
    "change=function() turn=55 end",
])
def test_ineligible_or_changed_accolade_is_not_sent(change):
    conn = ArthurConn()
    conn.lua.execute(change)
    state = GameState(conn)
    assert "TRANSFORM_REFUSED" in accolade(state)
    assert conn.lua.eval("submissions") == 0 and state.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "charges=2", "moves=3", "moves=0", "target.life=nil", "target.kind=2", "target.owner=1",
    "target=nil", "unit=nil", "turn=55", "unit.GetID=function()return 917510 end",
])
def test_incomplete_effect_or_expired_scope_cannot_confirm(change):
    conn = ArthurConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in accolade(state)
    conn.lua.execute("transform();" + change)
    assert "OUTCOME_UNKNOWN" in accolade(state)
    assert conn.lua.eval("submissions") == 1


def test_preexisting_knight_cannot_stand_in_for_transformation():
    conn = ArthurConn()
    conn.lua.execute("""
deferred=true
other=setmetatable({id=131084,kind=3,life=7,GetX=function()return 21 end},{__index=target})
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in accolade(state)
    conn.lua.execute("transform();other=nil")
    assert "OUTCOME_UNKNOWN" in accolade(state)
    assert conn.lua.eval("submissions") == 1


def test_delayed_last_charge_confirms_once_and_does_not_consume_arthur():
    conn = ArthurConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true;charges=1;moves=1")
    assert "OUTCOME_UNKNOWN" in accolade(state)
    conn.lua.execute("transform();target.id=65547")
    result = accolade(state)
    assert "knight:65547" in result and "charges:1->0" in result
    conn.lua.execute("turn=55;life=8;moves=5;target.kind=2")
    assert "TRANSFORM_REFUSED" in accolade(state)
    assert conn.lua.eval("submissions") == 1


def test_recheck_after_movement_refresh_and_lost_reply(monkeypatch):
    conn = ArthurConn()
    state = GameState(conn)
    conn.lua.execute("moves=0")
    assert "TRANSFORM_REFUSED" in accolade(state)
    conn.lua.execute("turn=55;life=8;moves=4")
    execute = conn.execute_write

    async def lose_reply(code):
        rows = await execute(code)
        if any(row.startswith("OK:TRANSFORM_REQUESTED") for row in rows):
            raise OSError("lost reply")
        return rows

    monkeypatch.setattr(conn, "execute_write", lose_reply)
    assert "OUTCOME_UNKNOWN" in accolade(state)
    assert "arthur_lifespan:8" in accolade(state)
    assert conn.lua.eval("submissions") == 1
