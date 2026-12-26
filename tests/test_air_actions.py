"""Native command signatures and events are fakes. The public route and Lua 5.1 are real."""
import asyncio
import json

import pytest

from civ_api import GameState, parse_command, server, validate_arguments
from test_action_lua_execution import MovementConn
from test_server import app_of, make_ctx

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")
ACTIONS = ("paradrop", "move_jump", "airlift", "deploy", "air_patrol", "return_to_base")


class AirConn(MovementConn):
    def __init__(self, action):
        super().__init__()
        self.lose_observation = self.lose_reply = False
        self.lua.globals().action = action
        self.lua.execute("""
function event()
 local callbacks={}
 return {Add=function(fn) callbacks[fn]=true end, Remove=function(fn) callbacks[fn]=nil end,
         Fire=function(...) for f in pairs(callbacks) do f(...) end end, Empty=function() return next(callbacks)==nil end}
end
Events.UnitCommandStarted=event()
Events.UnitOperationStarted=event()
UnitCommandTypes={PARADROP=10,MOVE_JUMP=11,AIRLIFT=12,PARAM_X=6,PARAM_Y=7}
UnitOperationTypes.DEPLOY=13;UnitOperationTypes.REBASE=14
UnitCommandResults={PLOTS="airlift"};CityCommandResults={PLOTS="landing"};UnitOperationResults={PLOTS="air"}
expected=({paradrop=10,move_jump=11,airlift=12,deploy=13,air_patrol=13,return_to_base=14,rebase=14})[action]
started=expected<13 and Events.UnitCommandStarted or Events.UnitOperationStarted
GameInfo.Units[1]={Domain=expected<13 and "DOMAIN_LAND" or "DOMAIN_AIR",
 UnitType=expected==11 and "UNIT_GIANT_DEATH_ROBOT" or "UNIT_OTHER", IgnoreMoves=expected>=13}
moves=expected<13 and 3 or 0
activity=action=="return_to_base" and 7 or 1
ActivityTypes={ACTIVITY_AWAKE=1,ACTIVITY_INTERCEPT=7}
UnitManager.GetActivityType=function(u) assert(u==unit);return activity end
unit.GetMovesRemaining=function() return moves end
unit.GetOwner=function() return 0 end
UnitManager.GetUnit=function(o,id) if o==0 and id==6 then return unit end end
targets={18018};allowed=true;eventOwner,eventId,eventHash=0,851974,expected
local oldPlot=Map.GetPlot
Map.GetPlot=function(px,py)
 local plot=oldPlot(px,py)
 plot.GetAirUnits=function() return based and {unit} or {} end
 plot.GetDistrictID=function() return -1 end
 return plot
end
UnitManager.GetCommandTargets=function(u,op)
 assert(u==unit and op==expected and op<13)
 return {[op==12 and "airlift" or "landing"]=targets}
end
UnitManager.GetOperationTargets=function(u,op)
 assert(u==unit and op==expected and op>=13)
 return {air=targets}
end
UnitManager.CanStartCommand=function(u,op,...)
 assert(u==unit and op==expected and op<13)
 local first,second=...
 if op==12 then assert(select("#",...)==2 and first==nil); checked=second
 else assert(select("#",...)==1); checked=first end
 assert(checked[6]==18 and checked[7]==18)
 if onCheck then onCheck() end
 return allowed
end
UnitManager.CanStartOperation=function(u,op,extra,params)
 assert(u==unit and op==expected and op>=13 and extra==nil)
 assert(params[2]==18 and params[3]==18)
 checked=params
 if onCheck then onCheck() end
 return allowed
end
function apply()
 if not noEvent then started.Fire(eventOwner,eventId,eventHash) end
 if not noEffect then
  x,y,moves=18,18,0
  if expected==13 then activity=7 end
  if expected==14 then activity=1;based=true end
 end
end
function submit(u,op,params,isCommand)
 submissions=submissions+1
 assert(u==unit and op==expected and params==checked and (op<13)==isCommand)
 if not deferred then apply() end
 if requestError then error("after entry") end
 return requestResult
end
UnitManager.RequestCommand=function(u,op,p) return submit(u,op,p,true) end
UnitManager.RequestOperation=function(u,op,p) return submit(u,op,p,false) end
""")

    async def execute_write(self, code):
        before = self.lua.eval("submissions")
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval("submissions") > before:
            self.lose_reply = False
            raise OSError("lost air action reply")
        return rows


def route(action, setup=""):
    ctx = make_ctx()
    conn = AirConn(action)
    conn.lua.execute(setup)
    app_of(ctx).game = state = GameState(conn)
    return ctx, state, conn


def send(ctx, action, uid=851974, x=18, y=18):
    return asyncio.run(server.unit_action(ctx, uid, action, x, y))


def read(ctx, action):
    return json.loads(asyncio.run(server.get_air_targets(ctx, 851974, action)))


@pytest.mark.parametrize("action", ACTIONS)
def test_native_routes_and_confirmation(action):
    ctx, state, conn = route(action)
    result = send(ctx, action)
    assert result.startswith(f"AIR_ACTION_CONFIRMED|{action}|unit:851974|at:18,18"), result
    assert state.pending_action_summary is None
    assert conn.lua.eval("submissions==1 and started.Empty()")


@pytest.mark.parametrize("action", ACTIONS)
def test_named_cli_args(action):
    intent = parse_command(f"unit {action.replace('_', '-')} 851974 18 18 --dry-run")
    assert intent.tool == "unit_action" and intent.dry_run
    assert intent.arguments == {"unit_id": 851974, "action": action, "target_x": 18, "target_y": 18}
    assert validate_arguments("unit_action", {"unit_id": 851974, "action": action})[0]["path"] == ["target_x"]
    assert parse_command(f"unit air-targets 851974 {action}").tool == "get_air_targets"


@pytest.mark.parametrize("action", (*ACTIONS, "rebase"))
def test_read_only_target_query(action):
    ctx, _, conn = route(action)
    result = read(ctx, action)
    assert result["status"] == "ready", result
    assert result["data"]["targets"] == [{"x": 18, "y": 18, "allowed": True}]
    assert result["data"]["intercepting"] == (action == "return_to_base")
    assert conn.lua.eval("submissions==0 and started.Empty()")


@pytest.mark.parametrize("action,setup", [
    ("airlift", "allowed=nil"), ("airlift", "allowed=1"), ("deploy", "allowed=false"),
    ("paradrop", "targets={[2]=18018}"), ("paradrop", "targets={18018,18018}"),
    ("move_jump", "targets={18017}"), ("move_jump", "GameInfo.Units[1].UnitType='UNIT_SCOUT'"),
    ("paradrop", "Events.UnitCommandStarted=nil"), ("air_patrol", "Events.UnitOperationStarted.Add=function() return false end"),
    ("return_to_base", "activity=1"), ("air_patrol", "GameInfo.Units[1].Domain='DOMAIN_LAND'"),
    ("deploy", "ActivityTypes.ACTIVITY_INTERCEPT=nil"), ("paradrop", "moves=0"),
    ("airlift", "onCheck=function() unit.GetID=function() return 917510 end end"),
    ("deploy", "onCheck=function() x=5 end"), ("airlift", "onCheck=function() turn=55 end"),
    ("paradrop", "onCheck=function() checked[6]=17 end"),
    ("deploy", "UnitOperationTypes.PARAM_X=3"),
])
def test_unknown_or_stale_request_is_never_sent(action, setup):
    ctx, state, conn = route(action, setup)
    result = send(ctx, action)
    assert "AIR_ACTION_REFUSED" in result, result
    assert state.pending_action_summary is None
    assert conn.lua.eval("submissions==0 and started.Empty()")


@pytest.mark.parametrize("action,setup", [
    ("deploy", "noEvent=true"), ("paradrop", "eventOwner=1"), ("airlift", "eventId=6"),
    ("move_jump", "eventHash=10"), ("move_jump", "noEffect=true"), ("air_patrol", "requestResult=false"),
    ("return_to_base", "requestError=true"),
])
def test_wrong_or_missing_event_result_or_effect_stays_pending(action, setup):
    ctx, state, conn = route(action, setup)
    assert "OUTCOME_UNKNOWN" in send(ctx, action)
    assert "OUTCOME_UNKNOWN" in send(ctx, action)
    assert state.pending_action_summary
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("action,change", [
    ("return_to_base", "based=false"), ("return_to_base", "activity=7"),
    ("air_patrol", "activity=1"), ("deploy", "x=19"), ("paradrop", "moves=3"),
    ("move_jump", "turn=55"), ("airlift", "seed=123"),
    ("deploy", "unit.GetID=function() return 917510 end"), ("airlift", "unit.GetType=function() return 2 end"),
])
def test_incomplete_final_state_remains_unconfirmed(action, change):
    ctx, _, conn = route(action, "deferred=true")
    assert "OUTCOME_UNKNOWN" in send(ctx, action)
    conn.lua.execute("apply();" + change)
    assert "OUTCOME_UNKNOWN" in send(ctx, action)
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("action", ACTIONS)
def test_lost_reply_different_intent_and_read_never_resubmit(action):
    ctx, state, conn = route(action)
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in send(ctx, action)
    assert "OUTCOME_UNKNOWN" in send(ctx, action, x=17)
    assert "OUTCOME_UNKNOWN" in send(ctx, action, uid=6)
    read(ctx, action)
    assert state.pending_action_summary
    assert send(ctx, action).startswith("AIR_ACTION_CONFIRMED|")
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("setup,status,allowed", [
    ("allowed=nil", "partial", None), ("allowed=0", "partial", None), ("allowed=false", "ready", False),
])
def test_unavailable_permission_is_distinct_from_denied(setup, status, allowed):
    ctx, _, conn = route("paradrop", setup)
    report = read(ctx, "paradrop")
    assert report["status"] == status
    assert report["data"]["targets"][0]["allowed"] is allowed
    assert conn.lua.eval("submissions") == 0


@pytest.mark.parametrize("setup", ["targets={18018,18018}", "CityCommandResults=nil", "onCheck=function() turn=55 end"])
def test_invalid_target_collection_is_unknown(setup):
    ctx, _, conn = route("paradrop", setup)
    assert read(ctx, "paradrop")["status"] == "unknown"
    assert conn.lua.eval("submissions") == 0


@pytest.mark.parametrize("host", ["district", "carrier"])
def test_return_to_base_needs_the_aircraft_in_the_hosts_roster(host):
    ctx, _, conn = route("return_to_base", """
local original=Map.GetPlot
Map.GetPlot=function(px,py)
 local p=original(px,py)
 p.GetAirUnits=function() return nil end
 p.GetDistrictID=function() return 42 end
 p.GetOwner=function() return 0 end
 return p
end
local base={GetAirUnits=function() return true,{rosterUnit} end,GetAirSlots=function() return 2 end}
rosterUnit={GetOwner=unit.GetOwner,GetID=function() return 917510 end}
""" + ("""
Players[0].GetDistricts=function() return {FindID=function(_,id) assert(id==42);return base end} end
Units={GetUnitsInPlot=function() return {} end}
""" if host == "district" else """
Players[0].GetDistricts=function() return {FindID=function() return nil end} end
Units={GetUnitsInPlot=function() return {base} end}
"""))
    assert "OUTCOME_UNKNOWN" in send(ctx, "return_to_base")
    conn.lua.execute("rosterUnit=unit")
    assert send(ctx, "return_to_base").startswith("AIR_ACTION_CONFIRMED|")
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("issue", ["missing_plot", "duplicate_scope", "conflicting_permission"])
def test_corrupt_target_report_is_never_a_complete_list(issue):
    class Broken(AirConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if issue == "missing_plot":
                return [s for s in rows if not s.startswith("AIR_ACTION_PLOT|")]
            if issue == "duplicate_scope":
                return rows + [s for s in rows if s.startswith("AIR_ACTION_SCOPE|")]
            return rows + ["AIR_ACTION_PLOT|18|18|false"]
    ctx = make_ctx()
    app_of(ctx).game = GameState(Broken("air_patrol"))
    assert read(ctx, "air_patrol")["status"] == "unknown"


def test_changed_identity_cannot_be_restored_to_confirm():
    ctx, _, conn = route("deploy", "deferred=true")
    assert "OUTCOME_UNKNOWN" in send(ctx, "deploy")
    conn.lua.execute("apply();old=unit.GetID;unit.GetID=function() return 917510 end")
    assert "OUTCOME_UNKNOWN" in send(ctx, "deploy")
    conn.lua.execute("unit.GetID=old")
    assert "OUTCOME_UNKNOWN" in send(ctx, "deploy")
    assert conn.lua.eval("submissions") == 1


def test_lost_observation_can_be_read_again():
    ctx, _, conn = route("move_jump")
    conn.lose_observation = True
    assert "OUTCOME_UNKNOWN" in send(ctx, "move_jump")
    assert send(ctx, "move_jump").startswith("AIR_ACTION_CONFIRMED|")
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("action", ("deploy", "air_patrol", "return_to_base"))
def test_in_place_air_operation_requires_an_activity_transition(action):
    ctx, _, conn = route(action, "x,y=18,18")
    assert send(ctx, action).startswith("AIR_ACTION_CONFIRMED|")
    assert conn.lua.eval("submissions") == 1


def test_air_patrol_already_on_station_is_not_a_new_submission():
    ctx, _, conn = route("air_patrol", "x,y,activity=18,18,7")
    assert "AIR_ACTION_REFUSED" in send(ctx, "air_patrol")
    assert conn.lua.eval("submissions") == 0


@pytest.mark.parametrize("damage", ["token", "unit", "action", "target", "effect", "duplicate", "unknown"])
def test_damaged_confirmation_needs_a_clean_reread(damage):
    class Damaged(AirConn):
        corrupt = True

        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if self.corrupt:
                for i, row in enumerate(rows):
                    if row.startswith("AIR_ACTION_CONFIRMED|"):
                        fields = row.split("|")
                        if damage == "duplicate":
                            return rows + [row]
                        if damage == "unknown":
                            return rows + ["AIR_ACTION_OBSERVED|UNKNOWN"]
                        pos, value = {"token": (1, "stale"), "unit": (2, "6"), "action": (3, "air_patrol"),
                                      "target": (6, "17"), "effect": (12, "STATIONED")}[damage]
                        fields[pos] = value
                        rows[i] = "|".join(fields)
            return rows
    ctx, conn = make_ctx(), Damaged("deploy")
    app_of(ctx).game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in send(ctx, "deploy")
    conn.corrupt = False
    assert send(ctx, "deploy").startswith("AIR_ACTION_CONFIRMED|")
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("arg", [-1, True, 1.0, "3", 2147483648])
def test_invalid_coordinates_stop_before_native_execution(arg):
    args = {"unit_id": 851974, "action": "paradrop", "target_x": arg, "target_y": 4}
    assert validate_arguments("unit_action", args)[0]["path"] == ["target_x"]
    assert "INVALID_AIR_ACTION" in asyncio.run(GameState(object()).air_action(851974, "paradrop", arg, 4))


def test_stationed_jet_healing_can_list_and_submit_patrol():
    ctx, state, conn = route("air_patrol", """
GameInfo.Units[1].UnitType="UNIT_JET_FIGHTER"
ActivityTypes.ACTIVITY_HEAL=-1298237662
ActivityTypes.NO_ACTIVITY=-1
activity=ActivityTypes.ACTIVITY_HEAL
targets={}
for i=1,185 do targets[i]=18000+i end
local check=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(u,op,extra,params)
 if params[2]~=18 then return false end
 return check(u,op,extra,params)
end
""")
    report = read(ctx, "air_patrol")
    assert report["status"] == "ready", report
    assert report["data"]["intercepting"] is False
    assert len(report["data"]["targets"]) == 185
    assert report["data"]["targets"][17] == {"x": 18, "y": 18, "allowed": True}
    assert conn.lua.eval("submissions") == 0
    assert "effect:INTERCEPT" in send(ctx, "air_patrol")
    assert state.pending_action_summary is None and conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("action", ["deploy", "air_patrol", "return_to_base"])
def test_signed_activity_hashes_confirm_only_after_readback(action):
    ctx, state, conn = route(action, """
ActivityTypes.ACTIVITY_INTERCEPT=-7001
ActivityTypes.ACTIVITY_HEAL=-1298237662
activity=action=="return_to_base" and ActivityTypes.ACTIVITY_INTERCEPT or ActivityTypes.ACTIVITY_HEAL
deferred=true
""")
    assert "OUTCOME_UNKNOWN" in send(ctx, action)
    conn.lua.execute("""
apply()
activity=action=="return_to_base" and ActivityTypes.ACTIVITY_HEAL or ActivityTypes.ACTIVITY_INTERCEPT
""")
    expected = "STATIONED" if action == "return_to_base" else "INTERCEPT"
    assert f"effect:{expected}" in send(ctx, action)
    assert state.pending_action_summary is None and conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("bad", ["-1", "-98765", "9922", "nil", "false", "'1'", "1.5", "0/0"])
def test_unrecognized_air_activity_cannot_authorize_patrol_or_prove_return(bad):
    ctx, state, conn = route("air_patrol", "ActivityTypes.NO_ACTIVITY=-1;activity=" + bad)
    assert read(ctx, "air_patrol")["status"] == "unknown"
    assert "AIR_ACTION_REFUSED" in send(ctx, "air_patrol")
    assert state.pending_action_summary is None and conn.lua.eval("submissions") == 0

    ctx, state, conn = route("return_to_base", "ActivityTypes.NO_ACTIVITY=-1;deferred=true")
    assert "OUTCOME_UNKNOWN" in send(ctx, "return_to_base")
    conn.lua.execute("apply();activity=" + bad)
    assert "OUTCOME_UNKNOWN" in send(ctx, "return_to_base")
    conn.lua.execute("ActivityTypes.ACTIVITY_HEAL=-1298237662;activity=ActivityTypes.ACTIVITY_HEAL")
    assert "effect:STATIONED" in send(ctx, "return_to_base")
    assert state.pending_action_summary is None and conn.lua.eval("submissions") == 1
