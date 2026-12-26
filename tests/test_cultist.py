"""Cultist commands through the public unit action with a Lua 5.1 engine double."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class CultistConn(EffectConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
u.kind=4; u.spreads=0; u.GetGreatPerson=function() end
u.GetActionCharges=function(self) return self.charges end
GameInfo.Units[4]={UnitType="UNIT_CULTIST"}
GameInfo.UnitCommands.UNITCOMMAND_SPREAD_DISSENT={CommandType="UNITCOMMAND_SPREAD_DISSENT",Hash=-42}
Events.UnitCommandStarted=event()
Events.GreatWorkCreated=event()
city.loyalty=73.5
city.GetCulturalIdentity=function(self) return {GetLoyalty=function() return self.loyalty end} end
visible=true
PlayersVisibility={[0]={IsVisible=function() return visible end}}
Map.GetAdjacentPlot=function(x,y,d)
 local offsets={{1,1},{1,0},{1,-1},{0,-1},{-1,0},{0,1}}
 local delta=offsets[d+1]
 return {GetX=function() return x+delta[1] end,GetY=function() return y+delta[2] end}
end
UnitManager.CanStartCommand=function(actor,cmd,loose,results)
 assert(actor==u and cmd==-42 and loose==false and results==true)
 if onCheck then onCheck() end
 return actor.allowed
end
function resolve()
 Events.UnitCommandStarted.Fire(0,196608,-42)
 u.charges=u.charges-1
 city.loyalty=57.5
 if u.charges==0 then removeUnit() end
end
UnitManager.RequestCommand=function(actor,cmd,...)
 assert(actor==u and cmd==-42 and select('#',...)==0)
 table.insert(submissions,cmd)
 if not deferred then resolve() end
 if fail_request then error('interrupted') end
end
""")


def recruit(state, *coords):
    return asyncio.run(server.unit_action(make_ctx(game=state), 196608, "recruit_followers", *coords))


def test_recruit_checks_expected_city_and_reads_actual_loyalty_change():
    conn = CultistConn()
    state = GameState(conn)
    assert "REFUSED" in recruit(state, 19, 17)
    result = recruit(state, 20, 17)
    assert result.startswith("FOLLOWERS_RECRUITED|unit:196608|city:1:65539|at:20,17|loyalty:73.5->57.5|charges_remaining:1"), result
    assert conn.lua.eval("#submissions") == 1
    assert state.pending_action_summary is None
    intent = parse_command("unit recruit-followers 196608 20 17 --dry-run")
    assert intent.tool == "unit_action" and intent.arguments == dict(
        unit_id=196608, action="recruit_followers", target_x=20, target_y=17)


@pytest.mark.parametrize("setup", [
    "u.kind=3", "u.id=262144", "u.moves=0", "u.charges=0", "u.charges=nil",
    "city.owner=0", "city.x=23", "visible=false", "city.loyalty=nil",
    "u.allowed=false", "u.allowed=nil", "GameInfo.UnitCommands={}",
    "function onCheck() city.id=131075 end", "function onCheck() u.charges=1 end",
    "function onCheck() u.id=262144 end", "function onCheck() city.loyalty=52 end",
])
def test_ineligible_or_changed_cultist_and_city_never_dispatch(setup):
    conn = CultistConn()
    conn.lua.execute(setup)
    state = GameState(conn)
    assert "REFUSED" in recruit(state)
    assert conn.lua.eval("#submissions") == 0 and state.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "city.loyalty=73.5", "city.loyalty=nil", "city.owner=2", "city.id=131075", "city=nil",
    "u.charges=2", "u.charges=0", "u.id=262144", "u.x=18", "turn=42", "removeUnit()",
])
def test_wrong_or_missing_effect_cannot_confirm_or_repeat(change):
    conn = CultistConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in recruit(state)
    conn.lua.execute("resolve();" + change)
    assert "OUTCOME_UNKNOWN" in recruit(state)
    assert conn.lua.eval("#submissions") == 1


def test_final_charge_requires_command_and_removal_events_then_absence():
    conn = CultistConn()
    state = GameState(conn)
    conn.lua.execute("u.charges=1; deferred=true")
    assert "OUTCOME_UNKNOWN" in recruit(state)
    conn.lua.execute("city.loyalty=0; units[196608]=nil; Events.UnitRemovedFromMap.Fire(0,196608)")
    assert "OUTCOME_UNKNOWN" in recruit(state)
    conn.lua.execute("Events.UnitCommandStarted.Fire(0,196608,-42)")
    result = recruit(state)
    assert "loyalty:73.5->0|charges_remaining:0|void_relic:unknown" in result, result
    assert conn.lua.eval("#submissions") == 1


def test_lost_reply_and_mismatched_retry_never_spend_a_second_charge():
    conn = CultistConn()
    state = GameState(conn)
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in recruit(state, 20, 17)
    assert "OUTCOME_UNKNOWN" in recruit(state)
    assert recruit(state, 20, 17).startswith("FOLLOWERS_RECRUITED|")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("slot,expected", [(82, "GREATWORK_RELIC_TEST"), (-1, "unknown")])
def test_void_relic_requires_matching_creation_and_owned_slot(slot, expected):
    conn = CultistConn()
    conn.lua.globals().slot = slot
    conn.lua.execute("""
u.charges=1
local target=CityManager.GetCityAt
local b={GetGreatWorkTypeFromIndex=function(_,index) if index==82 then return 11 end end,
         GetNumGreatWorkSlots=function() return 1 end,GetGreatWorkInSlot=function() return slot end}
local home={GetX=function() return 3 end,GetY=function() return 4 end,
            GetOwner=function() return 0 end,GetBuildings=function() return b end}
CityManager.GetCityAt=function(x,y) if x==3 and y==4 then return home end;return target(x,y) end
Game.GetGreatWorkDataFromIndex=function() return {TurnCreated=turn,GreatWorkType=11} end
GameInfo.GreatWorks={[11]={GreatWorkType='GREATWORK_RELIC_TEST',GreatWorkObjectType='GREATWORKOBJECT_RELIC'}}
GameInfo.GreatWorks_MODE=function()
 local rows={{GreatWorkType='GREATWORK_RELIC_TEST',RequiredGovernor='GOVERNOR_VOIDSINGERS'}}
 return function() return table.remove(rows) end
end
local apply=resolve
function resolve()
 apply()
 Events.GreatWorkCreated.Fire(0,196608,3,4,1,82)
end
""")
    result = recruit(GameState(conn))
    assert f"charges_remaining:0|void_relic:{expected}" in result, result
    assert conn.lua.eval("Events.GreatWorkCreated.Count()") == 0


def test_core_refusal_can_be_retried_next_turn_with_refreshed_eligibility():
    conn = CultistConn()
    state = GameState(conn)
    conn.lua.execute("u.moves=0;u.allowed=false")
    assert "REFUSED" in recruit(state)
    conn.lua.execute("turn=42; u.moves=2; u.allowed=true")
    assert recruit(state).startswith("FOLLOWERS_RECRUITED|")
    assert conn.lua.eval("#submissions") == 1


def test_single_adjacent_target_cannot_be_selected_by_coordinates_among_two():
    conn = CultistConn()
    conn.lua.execute("""
local target=CityManager.GetCityAt
local second=setmetatable({x=18,y=17,id=65538},{__index=city})
CityManager.GetCityAt=function(x,y) if x==18 and y==17 then return second end;return target(x,y) end
""")
    assert "AMBIGUOUS_FOREIGN_CITY" in recruit(GameState(conn), 20, 17)
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("event_owner", [1, 0])
def test_final_charge_can_only_use_observed_city_event_if_visibility_lost(event_owner):
    conn = CultistConn()
    conn.lua.globals().eventOwner = event_owner
    conn.lua.execute("""
u.charges=1
Events.CityLoyaltyChanged=event()
function resolve()
 Events.UnitCommandStarted.Fire(0,196608,-42)
 city.loyalty=60
 Events.CityLoyaltyChanged.Fire(eventOwner,65539)
 removeUnit()
 visible=false
end
""")
    result = recruit(GameState(conn))
    assert ("loyalty:73.5->60|charges_remaining:0" if event_owner else "OUTCOME_UNKNOWN") in result
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("scenario", [
    "fail_request=true",
    "u.charges=1;Events.UnitRemovedFromMap.Fire=function() end",
    "Events.UnitCommandStarted.Fire=function() end",
])
def test_interrupted_or_unwitnessed_request_stays_pending(scenario):
    conn = CultistConn()
    state = GameState(conn)
    conn.lua.execute(scenario)
    assert "OUTCOME_UNKNOWN" in recruit(state)
    assert "OUTCOME_UNKNOWN" in recruit(state)
    assert conn.lua.eval("#submissions") == 1
