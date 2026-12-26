"""Maui's current-plot command and city transfer, with the native engine simulated."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_attack_mode_lua import AttackConn, state_for
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn
from test_unit_upgrade_hint import UpgradeHintConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class MauiConn(EffectConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
GameInfo.Units[1]={UnitType='UNIT_HERO_MAUI'}
u.GetGreatPerson=nil
u.GetActionCharges=function(self) return self.charges end
UnitPropertyKeys={LifespanRemaining='remaining'}
life=11
u.GetProperty=function(_,key) assert(key=='remaining');return life end
Players[0].IsTurnActive=function() return true end
GameConfiguration.IsPaused=function() return false end
visible,known=true,true
PlayersVisibility={[0]={IsVisible=function(_,x,y) return visible end}}
Players[0].GetResources=function() return {IsResourceVisible=function(_,i) return known end} end
GameInfo.Resources={
 [0]={ResourceClassType='RESOURCECLASS_BONUS',ResourceType='RESOURCE_RICE'},
 [7]={ResourceClassType='RESOURCECLASS_LUXURY',ResourceType='RESOURCE_JADE'},
 [8]={ResourceClassType='RESOURCECLASS_STRATEGIC',ResourceType='RESOURCE_IRON'}}
plot={owner=-1,res=-1,imp=-1,district=-1}
function plot:GetOwner() return self.owner end
function plot:GetX() return 19 end
function plot:GetY() return 17 end
function plot:GetResourceType() return self.res end
function plot:GetImprovementType() return self.imp end
function plot:GetDistrictType() return self.district end
Map.GetPlot=function(x,y) if x==19 and y==17 then return plot end end
cmd={CommandType='UNITCOMMAND_CREATE_RANDOM_RESOURCE',Hash=-221}
GameInfo.UnitCommands.UNITCOMMAND_CREATE_RANDOM_RESOURCE=cmd
Events.UnitCommandStarted=event()
function applyMaui()
 Events.UnitCommandStarted.Fire(0,u.id,commandEvent or -221,0)
 plot.res=resource or 7;u.charges=u.charges-1;u.moves=0
end
UnitManager.CanStartCommand=function(actor,op,visibleOnly,results)
 assert(actor==u and op==-221 and visibleOnly==false and results==true)
 if duringCheck then duringCheck() end
 return u.allowed
end
UnitManager.RequestCommand=function(actor,op,params)
 table.insert(submissions,{id=actor.id,op=op,params=params})
 assert(actor==u and op==-221 and params==nil)
 if not deferred then applyMaui() end
 if fail_request then error('entered') end
end
""")


def invoke(state, *args):
    return asyncio.run(server.unit_action(make_ctx(game=state), 196608, "create_random_resource", *args))


def test_maui_rolls_on_current_plot_then_can_use_final_charge_next_turn():
    conn = MauiConn()
    state = GameState(conn)
    result = invoke(state)
    assert result.startswith("RESOURCE_CREATED|unit:196608|at:19,17|RESOURCE_JADE|RESOURCECLASS_LUXURY"), result
    assert "charges_remaining:1" in result and "lifespan_remaining:11" in result
    assert conn.lua.eval("submissions[1].op==-221 and u.moves==0 and Events.UnitCommandStarted.Count()==0")
    assert "REFUSED" in invoke(state)
    conn.lua.execute("turn=turn+1;life=10;u.moves=2;plot.res=-1;resource=0")
    result = invoke(state)
    assert "RESOURCE_RICE|RESOURCECLASS_BONUS" in result and "charges_remaining:0" in result
    assert conn.lua.eval("units[196608]==u and #submissions==2")
    assert state.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "u.id=262144", "u.owner=1", "u.kind=3", "u.charges=0", "life=0", "life=nil",
    "u.moves=0", "plot.owner=0", "plot.res=7", "plot.imp=0", "plot.district=0",
    "visible=false", "plot.res=8;known=false", "u.allowed=false", "u.allowed=nil", "cmd.Hash=nil",
    "duringCheck=function() plot.owner=1 end", "duringCheck=function() u.x=20 end",
    "Events.UnitCommandStarted=nil", "UnitManager.RequestCommand=nil",
])
def test_unavailable_or_changed_plot_and_actor_refuse_before_entry(change):
    conn = MauiConn()
    conn.lua.execute(change)
    state = GameState(conn)
    assert invoke(state).startswith("Error: MAUI_REFUSED|")
    assert conn.lua.eval("#submissions") == 0 and state.pending_action_summary is None


def test_cli_previews_same_current_plot_action():
    intent = parse_command("unit create-random-resource 196608 --dry-run")
    assert intent.dry_run and intent.tool == "unit_action"
    assert intent.arguments == {"unit_id": 196608, "action": "create_random_resource"}


def test_invention_cannot_target_another_tile():
    conn = MauiConn()
    assert invoke(GameState(conn), 20, 17).startswith("Error:")
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "resource=-1", "resource=8", "commandEvent=123", "fail_request=true", "known=false",
    "applyOriginal=applyMaui;function applyMaui() applyOriginal();u.charges=2 end",
    "applyOriginal=applyMaui;function applyMaui() applyOriginal();u.moves=1 end",
    "applyOriginal=applyMaui;function applyMaui() applyOriginal();removeUnit() end",
    "applyOriginal=applyMaui;function applyMaui() applyOriginal();turn=turn+1 end",
])
def test_partial_or_unrelated_effects_never_confirm_or_repeat(change):
    conn = MauiConn()
    conn.lua.execute(change)
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in invoke(state)
    assert conn.lua.eval("#submissions") == 1


def test_lost_reply_and_delayed_effect_reconcile_without_spending_twice():
    conn = MauiConn()
    conn.lose_reply = True
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in invoke(state)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.end_turn())
    conn.lua.execute("applyMaui()")
    assert "RESOURCE_JADE" in invoke(state)
    assert conn.lua.eval("#submissions") == 1 and state.pending_action_summary is None


def test_maui_roster_reports_native_charges_until_departure():
    conn = UpgradeHintConn("""
GameInfo.Units[21]={UnitType='UNIT_HERO_MAUI'}
remaining=3;unit.GetActionCharges=function() return remaining end
""")
    state = GameState(conn)
    for current in (3, 0, None):
        conn.lua.globals().remaining = current
        unit = asyncio.run(state.get_units())[0]
        assert unit.unit_type == "UNIT_HERO_MAUI" and unit.action_charges == current
    conn.lua.execute("Players[0].GetUnits=function()return {Members=function()return pairs({})end}end")
    assert asyncio.run(state.get_units()) == []


def test_spent_maui_can_still_attack_in_melee_when_eligible():
    conn = AttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_HERO_MAUI';unitInfo.RangedCombat=0;unitInfo.Range=0
unit.GetActionCharges=function() return 0 end
""")
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert "MELEE_ATTACK|" in result and "damage dealt:5" in result
    assert len(conn.operations) == 1
