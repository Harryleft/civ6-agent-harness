"""Native command, removal witness and city transfer with Lua 5.1 engine fakes."""

import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_action_lua_execution import MovementConn
from test_server import app_of, make_ctx

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class ChallengeConn(MovementConn):
    def __init__(self):
        super().__init__()
        self.lose_observation = False
        self.lose_reply = False
        self.lua.execute('''
charges,moves,life,allowed,visible,war=3,2,12,true,true,true
GameInfo.Units[1].UnitType="UNIT_HERO_BEOWULF"
unit.GetOwner=function() return 0 end
unit.GetActionCharges=function() return charges end
unit.GetMovesRemaining=function() return moves end
UnitPropertyKeys={LifespanRemaining=9}
unit.GetProperty=function(_,k) assert(k==9);return life end
enemy={id=65544,GetOwner=function()return 1 end,GetID=function(self)return self.id end,
 GetType=function()return 2 end,GetX=function()return 20 end,GetY=function()return 17 end}
UnitManager.GetUnit=function(owner,slot)
 if owner==0 and slot==6 then return unit end
 if owner==1 and slot==8 then return enemy end
end
Players[1]={IsBarbarian=function()return barbarian==true end,GetUnits=function()return {FindID=function(_,id)assert(id==65544);return enemy end} end}
Players[0].GetDiplomacy=function()return {IsAtWarWith=function(_,id)return id==1 and war end}end
PlayersVisibility[0].IsUnitVisible=function()return visible end
Map.GetPlotDistance=function(ax,ay,bx,by)return math.abs(ax-bx)+math.abs(ay-by) end
MapLayers={ANY=4}
Units={GetUnitsInPlotLayerID=function(tx,ty,layer)
 assert(tx==20 and ty==17 and layer==4);local stack={};if enemy then table.insert(stack,enemy) end
 if escort then table.insert(stack,escort) end
 if #stack==0 and nilEmpty then return nil end;return stack
end}
Events.UnitRemovedFromMap={
 Add=function(cb) listener=cb end,Remove=function(cb) if listener==cb then listener=nil end end}
UnitCommandTypes={KILL_WEAKER_UNIT=7,PARAM_X="x",PARAM_Y="y"}
CityCommandResults={PLOTS="plots"}
plots={17020}
UnitManager.GetCommandTargets=function(u,cmd)
 assert(u==unit and cmd==7);return {plots=plots}
end
UnitManager.CanStartCommand=function(u,cmd,p)
 assert(u==unit and cmd==7 and p.x==20 and p.y==17);checked=p
 if mutate then mutate() end
 return allowed
end
function finish()
 charges,moves=charges-1,moves-1
 if not noEvent then listener(1,65544) end
 enemy=nil
end
Events=Events or {}
Events.UnitCommandStarted={Add=function(f) onStart=f end,Remove=function(f) if f==onStart then onStart=nil end end}
UnitManager.RequestCommand=function(u,cmd,p)
 if not skipStart then onStart(u:GetOwner(),u:GetID(),cmd) end
 submissions=submissions+1
 assert(u==unit and cmd==7 and p==checked and listener)
 if not deferred then finish() end
 if interrupted then error("interrupted") end
end
''')

    async def execute_write(self, code):
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval("submissions") > 0:
            self.lose_reply = False
            raise OSError("lost acknowledgement")
        return rows


def challenge(state, x=20):
    ctx = make_ctx()
    app_of(ctx).game = state
    return asyncio.run(server.unit_action(ctx, 851974, "beowulf_challenge", x, 17))


def test_challenge_binds_victim_and_confirms_last_charge_without_consuming_hero():
    cmd = parse_command("unit beowulf-challenge 851974 20 17 --dry-run")
    assert cmd.tool == "unit_action" and cmd.arguments == dict(unit_id=851974, action="beowulf_challenge", target_x=20, target_y=17)
    conn = ChallengeConn()
    conn.lua.execute("charges=1;escort=setmetatable({id=65545},{__index=enemy})")
    state = GameState(conn)
    result = challenge(state)
    assert result == "BEOWULF_CHALLENGED|unit:851974|at:20,17|destroyed:1:65544|charges:1->0|moves:2->1|lifespan:12"
    assert conn.lua.eval("listener==nil and unit~=nil and escort~=nil")
    assert challenge(state).outcome["status"] == "not_submitted"
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("change", [
    'GameInfo.Units[1].UnitType="UNIT_WARRIOR"', 'unit.GetID=function() return 917510 end',
    "life=0", "life=nil", "charges=0", "moves=0", "war=false", "visible=false", "plots={}",
    "plots={[2]=17020}", "allowed=false", "allowed=nil", "allowed=1", "x=18",
    "mutate=function() enemy.id=131080 end", "mutate=function() charges=2 end",
    "mutate=function() turn=55 end", "Events.UnitRemovedFromMap=nil",
])
def test_challenge_refuses_unverified_eligibility_or_changed_target(change):
    conn = ChallengeConn()
    conn.lua.execute(change)
    state = GameState(conn)
    assert challenge(state).outcome["status"] == "not_submitted"
    assert state.pending_action_summary is None and conn.lua.eval("submissions==0 and listener==nil")


@pytest.mark.parametrize("change", [
    "noEvent=true;finish();listener(1,8)", "noEvent=true;finish();listener(2,65544)",
    "local old=enemy;finish();enemy=old", "finish();moves=2", "finish();charges=3",
    "finish();unit.GetID=function()return 917510 end", "finish();turn=55", "finish();seed=123",
    "local old=enemy;finish();escort=old", "finish();unit=nil", "finish();life=0",
])
def test_challenge_partial_effect_or_changed_scope_stays_unknown(change):
    conn = ChallengeConn()
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in challenge(state)
    conn.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in challenge(state)
    assert conn.lua.eval("submissions") == 1


def test_missing_acknowledgement_and_late_removal_only_confirm_original_challenge():
    conn = ChallengeConn()
    conn.lose_reply = True
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in challenge(state)
    assert "OUTCOME_UNKNOWN" in challenge(state, 18)
    conn.lua.execute("finish()")
    assert challenge(state).startswith("BEOWULF_CHALLENGED|")
    assert conn.lua.eval("submissions==1 and listener==nil")


def test_barbarian_challenge_rechecks_moves_next_turn_after_refusal():
    conn = ChallengeConn()
    state = GameState(conn)
    conn.lua.execute("moves=0;war=false;barbarian=true;nilEmpty=true")
    assert challenge(state).outcome["status"] == "not_submitted"
    conn.lua.execute("turn=turn+1;life=life-1;moves=2")
    assert "lifespan:11" in challenge(state)
    assert conn.lua.eval("submissions") == 1


def test_interrupted_native_command_is_never_resubmitted():
    conn = ChallengeConn()
    state = GameState(conn)
    conn.lua.execute("interrupted=true")
    assert "OUTCOME_UNKNOWN" in challenge(state)
    assert "OUTCOME_UNKNOWN" in challenge(state)
    assert conn.lua.eval("submissions") == 1
