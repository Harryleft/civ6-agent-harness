"""Execute the generated Lua 5.1, simulating only the game and transport."""
import asyncio
import json

import pytest

from civ_api import GameState, parse_command, patch_runtime, server
from test_server import app_of, make_ctx
from test_unit_readiness import ReadyConn


class StrikeConn(ReadyConn):
    lost = False

    def __init__(self):
        super().__init__()
        self.lua.execute("""
function event()
 local h={}
 return {Add=function(f) h[f]=true end, Remove=function(f) h[f]=nil end,
         fire=function(...) for f in pairs(h) do f(...) end end, empty=function() return next(h)==nil end}
end
Events={UnitOperationStarted=event(),CityCommandStarted=event(),WMDDetonated=event()}
GameConfiguration.IsPaused=function() return false end
Players[0].IsTurnActive=function() return true end
PlayersVisibility={[0]={IsVisible=function() return true end}}
stock={[0]=3,[5]=2}
GameInfo.WMDs={WMD_NUCLEAR_DEVICE={Index=0,WeaponType="WMD_NUCLEAR_DEVICE"},
               WMD_THERMONUCLEAR_DEVICE={Index=5,WeaponType="WMD_THERMONUCLEAR_DEVICE"}}
Players[0].GetWMDs=function() return {GetWeaponCount=function(_,i)return stock[i] end} end
ComponentType={UNIT=1,CITY=2}
u=units[196608]
u.GetComponentID=function()return {type=1,player=0,id=u.id}end
u.GetType=function()return 15 end
GameInfo.Units={[15]={UnitType="UNIT_NUCLEAR_SUBMARINE"}}
city={id=131075,GetOwner=function()return 0 end,GetID=u.GetID,GetX=function()return 4 end,GetY=function()return 3 end,
      GetComponentID=function()return {type=2,player=0,id=city.id}end}
Players[0].GetCities=function()return {Members=function() return ipairs({city}) end}end
GameInfo.Improvements={[3]={WeaponSlots=1,ImprovementType="IMPROVEMENT_MISSILE_SILO"}}
function tile(x,y,idx,imp)
 return {GetIndex=function()return idx end,GetX=function()return x end,GetY=function()return y end,
 GetOwner=function()return 0 end,GetImprovementType=function()return imp end,
 GetImprovementOwner=function()return 0 end,IsImprovementPillaged=function()return false end}
end
target=tile(9,8,50,-1);silo=tile(4,5,38,3)
Map={GetPlot=function(x,y)if x==4 and y==5 then return silo elseif x==9 and y==8 then return target end end,
 GetCityPlots=function()return {GetPurchasedPlots=function()return {38}end}end,
 GetPlotByIndex=function(i) if i==38 then return silo elseif i==50 then return target elseif i==54 then return tile(13,8,54,-1) end end}
Cities={GetPlotPurchaseCity=function(p)if p==silo then return city end end}
fallout=0
Game.GetFalloutManager=function()return {GetFalloutTurnsRemaining=function(_,i) assert(i==50);return fallout end}end
CombatManager={IsAttackChangeWarState=function(c,x,y,k) assert(c.player==0 and x==9 and y==8 and stock[k]);return {} end}
UnitOperationTypes={WMD_STRIKE=88,PARAM_WMD_TYPE="weapon",PARAM_X="x",PARAM_Y="y"}
CityCommandTypes={WMD_STRIKE=99,PARAM_WMD_TYPE="weapon",PARAM_X0="sx",PARAM_Y0="sy",PARAM_X1="x",PARAM_Y1="y"}
UnitOperationResults={PLOTS="plots"}; CityCommandResults={PLOTS="plots"}
plots={50,54}
UnitManager.CanStartOperation=function(a,op,n,p)
 assert(a==u and op==88 and n==nil)
 return p==true or (p.weapon~=nil and ((not p.x and not p.y) or (p.x==9 and p.y==8))),{}
end
UnitManager.GetOperationTargets=function(a,op,p)
 assert(a==u and op==88 and stock[p.weapon] and not p.x and not p.y);return {plots=plots}
end
CityManager={
 GetCity=function(owner,idx) if owner==0 and idx==3 then return city end end,
 GetCommandTargets=function(a,op,p)
  assert(a==city and op==99 and stock[p.weapon] and p.sx==4 and p.sy==5 and not p.x and not p.y)
  return {plots=plots}
 end,
 CanStartCommand=function(a,op,p)
  return a==city and op==99 and p.sx==4 and p.sy==5 and p.x==9 and p.y==8 and p.weapon~=nil
 end
}
function finish()
 local v=submissions[1];local k=v.weapon
 if v.op==88 then Events.UnitOperationStarted.fire(0,196608,88)
 else Events.CityCommandStarted.fire(0,131075,-1,-1,99,0)end
 stock[k]=stock[k]-1
 if Events.WMDDetonated then Events.WMDDetonated.fire(9,8,0,k)end
 fallout=8
end
function submit(a,op,p)
 table.insert(submissions,{id=a.id,op=op,weapon=p.weapon,x=p.x,y=p.y,sx=p.sx,sy=p.sy})
 if not deferred then finish() end
 if fail_request then error("native failure") end
end
CityManager.RequestCommand=submit;UnitManager.RequestOperation=submit
""")
        self.game = GameState(self)
        self.ctx = make_ctx()
        app_of(self.ctx).game = self.game

    async def execute_write(self, code):
        before = self.lua.eval("#submissions")
        rows = await super().execute_write(code)
        if self.lost and self.lua.eval("#submissions") > before:
            raise OSError("reply lost")
        return rows

    def strike(self, route="unit", action="nuclear_strike"):
        if route == "unit":
            return asyncio.run(server.unit_action(self.ctx, 196608, action, 9, 8))
        return asyncio.run(server.silo_strike(self.ctx, 131075, 4, 5, action, 9, 8))


@pytest.fixture
def conn(monkeypatch):
    patch_runtime(monkeypatch, "game_state.WMD_CONFIRM_TIMEOUT", .02)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    return StrikeConn()


def test_inventory_and_sources(conn):
    r = json.loads(asyncio.run(server.get_wmd_status(conn.ctx)))
    assert r["status"] == "observed"
    assert r["inventory"]["nuclear_strike"] == {"weapon_type": "WMD_NUCLEAR_DEVICE", "count": 3}
    assert r["inventory"]["thermonuclear_strike"]["count"] == 2
    assert r["units"][0]["unit_id"] == 196608
    assert r["units"][0]["can_start"]["nuclear_strike"] is True
    assert r["silos"][0] == {"city_id": 131075, "source_x": 4, "source_y": 5, "pillaged": False,
                             "has_targets": {"nuclear_strike": True, "thermonuclear_strike": True}}
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("route,op", [("unit", 88), ("silo", 99)])
@pytest.mark.parametrize("action,index", [("nuclear_strike", 0), ("thermonuclear_strike", 5)])
def test_native_requests_and_receipts(conn, route, op, action, index):
    result = conn.strike(route, action)
    assert result.startswith("WMD_CONFIRMED|"), result
    assert action in result and "9,8" in result and ("3->2" if index == 0 else "2->1") in result
    assert conn.game.pending_action_summary is None
    assert conn.lua.eval("#submissions") == 1
    assert dict(conn.lua.eval("submissions[1]")) == {
        "op": op, "weapon": index, "x": 9, "y": 8,
        **({"id": 196608} if route == "unit" else {"id": 131075, "sx": 4, "sy": 5})}
    assert conn.lua.eval("Events.WMDDetonated.empty() and Events.CityCommandStarted.empty() and Events.UnitOperationStarted.empty()")


@pytest.mark.parametrize("route,setup", [
    ("unit", "u.id=262144"), ("unit", "u.GetOwner=function()return 1 end"),
    ("unit", "UnitManager.CanStartOperation=function()return nil end"),
    ("unit", "UnitManager.CanStartOperation=function(a,op,n,p)return p==true or p.x==nil end"),
    ("unit", "Events.UnitOperationStarted=nil"), ("unit", "UnitOperationTypes.PARAM_X='y'"),
    ("unit", "Events.WMDDetonated.Add=function()return false end"),
    ("unit", "UnitManager.GetOperationTargets=function() u.id=262144;return {plots=plots}end"),
    ("unit", "CombatManager.IsAttackChangeWarState=function()return {2}end"),
    ("unit", "CombatManager.IsAttackChangeWarState=nil"),
    ("unit", "stock[0]=0"), ("unit", "stock[0]=nil"), ("unit", "stock[0]=-1"),
    ("unit", "Players[0].IsTurnActive=function()return false end"),
    ("unit", "Game.GetWinningTeam=function()return 0 end"),
    ("unit", "busy=true"), ("unit", "plots={1,2}"), ("unit", "plots={50,50}"),
    ("unit", "PlayersVisibility[0].IsVisible=function()return false end"),
    ("unit", "Map.GetPlot=function()return tile(0,0,50,-1) end"),
    ("unit", "UnitManager.CanStartOperation=function(a,op,n,p)if p~=true and p.x then turn=42 end;return true end"),
    ("silo", "CityManager.CanStartCommand=function()return false end"),
    ("silo", "silo.IsImprovementPillaged=function()return true end"),
    ("silo", "silo.GetImprovementOwner=function()return 1 end"),
    ("silo", "Cities.GetPlotPurchaseCity=function()return nil end"),
    ("silo", "GameInfo.Improvements[3].WeaponSlots=0"),
    ("silo", "city.id=196611"), ("silo", "Events.CityCommandStarted=nil"),
    ("silo", "CityManager.CanStartCommand=function()stock[0]=1;return true end"),
    ("silo", "Events.WMDDetonated=nil;Game.GetFalloutManager=nil"),
])
def test_unknown_or_failed_eligibility_never_sends(conn, route, setup):
    conn.lua.execute(setup)
    result = conn.strike(route)
    assert result.outcome["status"] == "not_submitted", result
    assert conn.lua.eval("#submissions") == 0
    assert conn.game.pending_action_summary is None
    assert conn.lua.eval("not Events.WMDDetonated or Events.WMDDetonated.empty()")


@pytest.mark.parametrize("route", ["unit", "silo"])
def test_lost_reply_reconciles_without_resending(conn, route):
    conn.lost = True
    assert "OUTCOME_UNKNOWN" in conn.strike(route)
    pending = conn.game.pending_recovery_facts["action"]
    command = parse_command(pending["next_command"])
    assert command.tool == ("unit_action" if route == "unit" else "silo_strike")
    assert command.arguments["action"] == "nuclear_strike"
    assert "OUTCOME_UNKNOWN" in conn.strike(route, "thermonuclear_strike")
    assert "OUTCOME_UNKNOWN" in asyncio.run(server.unit_action(conn.ctx, 196608, "nuclear_strike", 8, 8))
    assert "WMD_CONFIRMED" in conn.strike(route)
    assert conn.lua.eval("#submissions") == 1
    assert conn.game.pending_action_summary is None


@pytest.mark.parametrize("setup", [
    "stock[0]=2",
    "stock[0]=2;Events.WMDDetonated.fire(9,8,0,0)",
    "Events.UnitOperationStarted.fire(0,196608,88);Events.WMDDetonated.fire(9,8,0,0)",
    "stock[0]=2;Events.UnitOperationStarted.fire(0,196608,88);Events.WMDDetonated.fire(9,8,1,0)",
    "stock[0]=2;Events.UnitOperationStarted.fire(0,196608,88);Events.WMDDetonated.fire(9,8,0,5)",
    "stock[0]=2;Events.UnitOperationStarted.fire(0,196608,88);Events.WMDDetonated.fire(8,8,0,0)",
    "stock[0]=2;Events.UnitOperationStarted.fire(0,0,88);Events.WMDDetonated.fire(9,8,0,0)",
    "finish();stock[0]=1", "finish();turn=42", "finish();seed=1", "finish();u.id=262144",
    "finish();u.GetType=function()return 99 end", "finish();busy=true",
])
def test_ambiguous_or_interrupted_request_never_replays(conn, setup):
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in conn.strike()
    conn.lua.execute(setup)
    assert "OUTCOME_UNKNOWN" in conn.strike()
    assert conn.game.pending_action_summary
    assert conn.lua.eval("#submissions") == 1


def test_no_event_fallback_requires_increase_on_same_visible_plot(conn):
    conn.lua.execute("Events.WMDDetonated=nil;fallout=4;deferred=true")
    assert "OUTCOME_UNKNOWN" in conn.strike()
    conn.lua.execute("finish();fallout=4")
    assert "OUTCOME_UNKNOWN" in conn.strike()
    conn.lua.execute("fallout=9")
    assert "fallout_increased" in conn.strike()
    assert conn.lua.eval("#submissions") == 1


def test_unknown_inventory_is_not_zero_and_does_not_hide_other_type(conn):
    conn.lua.execute("stock[0]=nil;stock[5]=0;Players[0].GetCities=nil")
    r = json.loads(asyncio.run(server.get_wmd_status(conn.ctx)))
    assert r["status"] == "partial"
    assert r["inventory"]["nuclear_strike"]["count"] is None
    assert r["inventory"]["thermonuclear_strike"]["count"] == 0
    assert "silos" in r["unknown_fields"]


def test_explicit_cli_and_invalid_actions(conn):
    assert parse_command("unit wmd-status").tool == "get_wmd_status"
    assert parse_command("unit thermonuclear-strike 196608 9 8 --dry-run").arguments == {
        "unit_id": 196608, "action": "thermonuclear_strike", "target_x": 9, "target_y": 8}
    assert parse_command("city silo-strike 131075 4 5 nuclear_strike 9 8 --dry-run").arguments == {
        "city_id": 131075, "source_x": 4, "source_y": 5, "action": "nuclear_strike", "target_x": 9, "target_y": 8}
    for action, x, y in (("wmd_strike", 9, 8), ("attack", None, 8), ("nuclear_strike", None, 8), ("thermonuclear_strike", -1, 8)):
        assert "Error" in asyncio.run(server.unit_action(conn.ctx, 196608, action, x, y))
    assert "INVALID_WMD_INTENT" in asyncio.run(conn.game.wmd_strike(196608, "attack", 9, 8))
    assert conn.lua.eval("#submissions") == 0


def test_native_exception_is_unconfirmed_even_with_side_effects(conn):
    conn.lua.execute("fail_request=true")
    assert "OUTCOME_UNKNOWN" in conn.strike()
    assert "OUTCOME_UNKNOWN" in conn.strike()
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("setup,restore", [
    ("u.id=262144", "u.id=196608"), ("turn=42", "turn=41"),
    ("u.GetType=function()return 12 end", "u.GetType=function()return 15 end"),
])
def test_known_identity_conflict_cannot_revive(conn, setup, restore):
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in conn.strike()
    conn.lua.execute(setup)
    assert "OUTCOME_UNKNOWN" in conn.strike()
    conn.lua.execute(restore + ";finish()")
    assert "OUTCOME_UNKNOWN" in conn.strike()
    assert conn.lua.eval("#submissions") == 1


def test_query_does_not_confirm_pending_or_resend(conn):
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in conn.strike()
    conn.lua.execute("finish()")
    r = json.loads(asyncio.run(server.get_wmd_status(conn.ctx)))
    assert r["inventory"]["nuclear_strike"]["count"] == 2
    assert conn.game.pending_action_summary
    assert "WMD_CONFIRMED" in conn.strike()
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("kind", ["UNIT_NUCLEAR_SUBMARINE", "UNIT_BOMBER", "UNIT_JET_BOMBER"])
def test_wmd_status_lists_only_visible_permitted_unit_targets_without_new_war(conn, kind):
    conn.lua.globals().GameInfo.Units[15].UnitType = kind
    conn.lua.execute("""
local rawAssert=assert
assert=function(condition,message)
 if message~=nil and type(message)~="string" then error("bad argument #2 to assert: string expected") end
 return rawAssert(condition,message)
end
local lookup=Map.GetPlotByIndex
Map.GetPlotByIndex=function(i) return lookup(i) or tile(i,8,i,-1) end
UnitManager.GetOperationTargets=function(a,op,p)
 return {plots=p.weapon==0 and {54,50,51,52} or {51,52}}
end
PlayersVisibility[0].IsVisible=function(_,x,y)return x~=51 end
UnitManager.CanStartOperation=function(a,op,n,p)
 if p==true then return true,{} end
 assert(p.x~=51)
 return p.x~=13,{}
end
CombatManager.IsAttackChangeWarState=function(c,x,y,k)
 assert(x~=51)
 return x==52 and {3} or {}
end
""")
    report = json.loads(asyncio.run(server.get_wmd_status(conn.ctx)))
    actor, = report["units"]
    assert report["status"] == "observed" and actor["unit_type"] == kind
    assert actor["can_start"] == {"nuclear_strike": True, "thermonuclear_strike": True}
    assert actor["visible_targets"] == {"nuclear_strike": [[9, 8]], "thermonuclear_strike": []}
    assert conn.lua.eval("#submissions") == 0


def test_disabled_jet_bomber_keeps_identity_but_cannot_select_a_device_or_target(conn):
    conn.lua.execute("""
GameInfo.Units[15].UnitType='UNIT_JET_BOMBER'
UnitManager.CanStartOperation=function(a,op,n,p) return p==true,{} end
UnitManager.GetOperationTargets=function() error("disabled") end
""")
    report = json.loads(asyncio.run(server.get_wmd_status(conn.ctx)))
    actor, = report["units"]
    assert report["status"] == "observed" and actor["unit_type"] == "UNIT_JET_BOMBER"
    assert actor["can_start"] == {"nuclear_strike": False, "thermonuclear_strike": False}
    assert actor["visible_targets"] == {"nuclear_strike": [], "thermonuclear_strike": []}
    assert "TYPE_INELIGIBLE" in conn.strike()
    assert conn.lua.eval("#submissions") == 0


def test_unreadable_target_list_preserves_the_other_device_and_eligibility(conn):
    conn.lua.execute("""
UnitManager.GetOperationTargets=function(a,op,p)
 if p.weapon==0 then error("list unavailable") end
 return {plots=plots}
end
""")
    report = json.loads(asyncio.run(server.get_wmd_status(conn.ctx)))
    actor, = report["units"]
    assert report["status"] == "partial" and actor["can_start"]["nuclear_strike"] is True
    assert actor["visible_targets"] == {"nuclear_strike": None, "thermonuclear_strike": [[9, 8]]}
    assert "unit:196608.visible_targets.nuclear_strike" in report["unknown_fields"]
