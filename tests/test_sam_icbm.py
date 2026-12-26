import asyncio

import pytest

from civ_api import GameState
from test_end_turn import clock
from test_sam_interturn import sam_turn
from test_wmd_actions import conn


ICBM = """
CombatTypes={ICBM=83,AIR=28}
ComponentType.DISTRICT=3
CombatVisType={ATTACKER=0,DEFENDER=1,INTERCEPTOR=2,ANTI_AIR=3}
CombatResultParameters={COMBAT_TYPE=11,WMD_TYPE=12,ATTACKER=13,ANTI_AIR=14,ID=15,
 DAMAGE_FROM=16,LOCATION=17,ALT_SOURCE_LOCATION=18,WMD_STATUS=19}
WMDStatus={WMD_FAIL_ATTACKER_LOW_HEALTH=-9,WMD_OK=34,WMD_FAIL_NOT_CAPABLE=41}
GlobalParameters={COMBAT_MAX_HIT_POINTS=100}
function listen()
 local h={}
 return {Add=function(f) h[f]=true end,Remove=function(f) h[f]=nil end,
  fire=function(...) for f in pairs(h) do f(...) end end}
end
Events.Combat=listen()
Events.CombatVisBegin=listen()
Events.CombatVisEnd=listen()
function missile(attacker,battery,id,x,y)
 shot={[11]=83,[12]=0,[13]={[15]={player=attacker,id=65546,type=3}},
 [14]={[15]={player=battery,id=id,type=ComponentType.UNIT},[16]=100},
 [17]={x=x,y=y},[18]={x=4,y=5},[19]=WMDStatus.WMD_FAIL_ATTACKER_LOW_HEALTH}
 start={combatType=83,wmdType=0,x=x,y=y,
 [0]={playerID=attacker,componentID=65546,componentType=3},
 [3]={playerID=battery,componentID=id,componentType=ComponentType.UNIT}}
 stop={combatType=0,wmdType=-1,x=-9999,y=-9999,[0]=start[0],[3]=start[3]}
end
"""


def defend(event, setup=""):
    game = sam_turn(event)
    game.native.lua.execute(ICBM + """
GameInfo.WMDs={WMD_NUCLEAR_DEVICE={Index=0},WMD_THERMONUCLEAR_DEVICE={Index=7}}
Map={GetPlot=function(x,y) return {GetIndex=function() return 24 end,
 GetX=function()return x end,GetY=function()return y end} end}
fallout=0
Game.GetFalloutManager=function()return {GetFalloutTurnsRemaining=function()return fallout end}end
missile(2,0,262146,35,18)
function intercept()
 Events.Combat.fire(shot)
 Events.CombatVisBegin.fire(start)
 Events.CombatVisEnd.fire(stop)
end
""" + setup)
    return asyncio.run(GameState(game).end_turn())


def test_sam_interception_requires_no_status_message(clock):
    report = defend("intercept()")
    assert "UNIT_MOBILE_SAM" in report and "id:262146" in report
    assert "intercepted an ICBM at (35,18)" in report


@pytest.mark.parametrize("event", [
    "shot[14][15].id=-1;intercept()", "shot[13][15].type=ComponentType.UNIT;intercept()",
    "shot[12]=7;intercept()", "shot[12]=11;start.wmdType=11;intercept()",
    "shot[11]=28;intercept()", "shot[12]=-1;intercept()", "shot[14][16]=101;intercept()",
    "shot[14][16]=math.huge;intercept()", "shot[14][16]=0/0;intercept()", "shot[14][16]=-1;intercept()",
    "WMDStatus=nil;intercept()", "WMDStatus.WMD_FAIL_ATTACKER_LOW_HEALTH=nil;shot[19]=nil;intercept()",
    "shot[19]=WMDStatus.WMD_OK;intercept()", "shot[19]=WMDStatus.WMD_FAIL_NOT_CAPABLE;intercept()",
    "shot[14][15].player=-1;intercept()", "shot[14][15].id=327682;intercept()",
    "start.x=34;intercept()", "stop[3]={playerID=0,componentType=7,componentID=327682};intercept()",
    "intercept();unit.id=327682", "intercept();GameInfo.Units[8].UnitType='UNIT_ANTIAIR_GUN'",
    "intercept();fallout=10", "intercept();detonate(35,18,2,0)", "intercept();Events.LocalPlayerChanged.Fire()",
    "Events.Combat.fire(shot);Events.CombatVisEnd.fire(stop)",
])
def test_sam_rejects_partial_or_conflicting_evidence(event, clock):
    assert "intercepted an ICBM" not in defend(event)


def test_interturn_distinguishes_two_device_types_with_same_sam_and_target(clock):
    report = defend("intercept();shot[12]=7;start.wmdType=7;shot[14][16]=91;intercept()")
    assert report.count("intercepted an ICBM at (35,18)") == 2
    assert "WMD_NUCLEAR_DEVICE" in report and "WMD_THERMONUCLEAR_DEVICE" in report


def launch(conn, change="", action="nuclear_strike", unit=False):
    conn.lua.globals().unitLaunch = unit
    conn.lua.execute(ICBM + """
local lookup=UnitManager.GetUnit
local vehicle={GetID=function()return 262146 end,GetOwner=function()return 2 end,
 GetType=function()return 19 end,GetX=function()return 9 end,GetY=function()return 7 end}
GameInfo.Units[19]={UnitType="UNIT_MOBILE_SAM"}
UnitManager.GetUnit=function(o,i)if o==2 and i==2 then return vehicle end return lookup(o,i) end
PlayersVisibility[0].IsUnitVisible=function(_,u)return u==vehicle end
missile(0,2,262146,9,8)
district=65546
if unitLaunch then
 Events.UnitOperationAdded=listen()
 Events.UnitRemovedFromMap=listen()
 Events.UnitKilledInCombat=listen()
 Events.UnitOperationDeactivated=listen()
 GameInfo.UnitOperations.UNITOPERATION_WMD_STRIKE={Index=15,Hash=88}
 shot[13]={[15]=u:GetComponentID(),[17]={x=u:GetX(),y=u:GetY()}}
 shot[18]={x=-9999,y=-9999}
 shot[14][16]=67
 start[0]={playerID=0,componentID=u.id,componentType=ComponentType.UNIT}
 stop[0]=start[0]
end
function finish()
 if unitLaunch and not noAdd then Events.UnitOperationAdded.fire(0,u.id,0,addedIndex or 15) end
 Events.Combat.fire(shot)
 Events.CombatVisBegin.fire(start)
 local k=submissions[1].weapon
 if shotDown then
  units[196608]=nil
  if not noRemoval then Events.UnitRemovedFromMap.fire(0,196608) end
  if not noKill then Events.UnitKilledInCombat.fire(0,196608,2,killer or 262146) end
  if replaced then addUnit(262144,true,0) end
 end
 if not unspent then stock[k]=stock[k]-1 end
 if exploded then Events.WMDDetonated.fire(9,8,0,k);fallout=10 end
 if not unitLaunch then Events.CityCommandStarted.fire(0,131075,0,district,99,0)
 elseif not noEnd then Events.UnitOperationDeactivated.fire(0,endID or u.id,endHash or 88,1) end
 if not delayed then Events.CombatVisEnd.fire(stop) end
end
""" + change)
    return conn.strike("unit" if unit else "silo", action)


@pytest.mark.parametrize("action,k,balance", [("nuclear_strike", 0, "3->2"), ("thermonuclear_strike", 5, "2->1")])
def test_silo_interception_binds_district_not_city_and_reconciles_once(conn, action, k, balance):
    damage = 91 if k else 100
    assert "OUTCOME_UNKNOWN" in launch(conn, f"delayed=true;shot[12]={k};start.wmdType={k};shot[14][16]={damage}", action)
    conn.lua.execute("Events.CombatVisEnd.fire(stop)")
    result = conn.strike("silo", action)
    assert f"WMD_INTERCEPTED|{action}|" in result and f"stock:{balance}" in result
    assert "UNIT_MOBILE_SAM" in result and "262146" in result and "WMD_CONFIRMED" not in result
    assert conn.game.pending_action_summary is None and conn.lua.eval("#submissions")==1


@pytest.mark.parametrize("change", [
    "delayed=true", "unspent=true", "district=131075", "shot[18].x=6", "shot[17].y=7", "shot[12]=5;start.wmdType=5",
    "shot[19]=WMDStatus.WMD_OK", "shot[19]=nil", "shot[11]=CombatTypes.AIR",
    "shot[14][16]=0", "shot[14][15].id=327682", "fallout=12",
    "PlayersVisibility[0].IsUnitVisible=function()return false end", "GameInfo.Units[19].UnitType='UNIT_ANTIAIR_GUN'",
])
def test_consumption_alone_does_not_confirm_interception(conn, change):
    assert "OUTCOME_UNKNOWN" in launch(conn, change)


def test_two_tiles_away_unassigned_anti_air_does_not_override_detonation(conn):
    result = launch(conn, """
shot[19]=WMDStatus.WMD_OK
shot[14][15]={player=-1,id=-1,type=0}
shot[14][16]=0
start[3]={playerID=-1,componentID=-1,componentType=0}
stop[3]=start[3]
exploded=true
""")
    assert result.startswith("WMD_CONFIRMED|") and "effect:WMDDetonated" in result
    assert "UNIT_MOBILE_SAM" not in result and conn.game.pending_action_summary is None


def test_missing_detonation_observer_preserves_only_participation(clock):
    report = defend("intercept()", "Events.WMDDetonated.Add=function()return false end")
    assert "participated in anti-air defense" in report and "intercepted an ICBM" not in report


@pytest.mark.parametrize("action,k", [("nuclear_strike", 0), ("thermonuclear_strike", 5)])
def test_unit_launched_icbm_without_started_event_reconciles_after_lost_reply(conn, action, k):
    conn.lost = True
    assert "OUTCOME_UNKNOWN" in launch(conn, f"shot[12]={k};start.wmdType={k}", action, unit=True)
    report = conn.strike("unit", action)
    assert f"WMD_INTERCEPTED|{action}|unit:196608|at:9,8" in report
    assert "interceptor:UNIT_MOBILE_SAM|player:2|id:262146" in report
    assert conn.game.pending_action_summary is None and conn.lua.eval("#submissions==1")


def test_matched_queue_receipt_works_when_started_listener_is_unavailable(conn):
    report = launch(conn, "Events.UnitOperationStarted=nil", unit=True)
    assert "WMD_INTERCEPTED|nuclear_strike|unit:196608" in report
    assert "delivery:UNIT_ICBM|anti_air_damage:67" in report
    assert conn.lua.eval("#submissions") == 1


def test_jet_bomber_damaged_by_sam_can_still_detonate_without_started(conn):
    report = launch(conn, """
GameInfo.Units[15].UnitType='UNIT_JET_BOMBER'
shot[11]=CombatTypes.AIR;start.combatType=CombatTypes.AIR
shot[19]=WMDStatus.WMD_OK;shot[14][16]=42;exploded=true
""", unit=True)
    assert report.startswith("WMD_CONFIRMED|nuclear_strike|unit:196608") and "effect:WMDDetonated" in report
    assert "INTERCEPTED" not in report


@pytest.mark.parametrize("change", [
    "noAdd=true", "noEnd=true", "addedIndex=16", "endHash=89", "endID=262144",
    "shot[13][15].id=262144", "shot[13][15].type=ComponentType.DISTRICT",
    "shot[13][17].x=1", "shot[11]=CombatTypes.AIR;start.combatType=CombatTypes.AIR",
    "GameInfo.Units[15].UnitType='UNIT_JET_BOMBER'", "delayed=true", "unspent=true",
])
def test_unbound_unit_nuclear_events_do_not_prove_interception(conn, change):
    assert "OUTCOME_UNKNOWN" in launch(conn, change, unit=True)


def test_unit_issued_icbm_can_be_defended_without_disclosing_hidden_source(clock):
    report = defend("""
shot[13][15].type=ComponentType.UNIT
start[0].componentType=ComponentType.UNIT
shot[14][16]=67
intercept()
""")
    assert "intercepted an ICBM at (35,18)" in report
    assert "65546" not in report


BOMBER = """
GameInfo.Units[15].UnitType="UNIT_BOMBER"
shot[11]=CombatTypes.AIR;start.combatType=CombatTypes.AIR
shot[14][16]=61;shotDown=true
"""


def test_fatal_bomber_strike_confirmed_by_both_ids_removal_and_empty_slot(conn):
    report = launch(conn, BOMBER, unit=True)
    assert report.startswith("WMD_INTERCEPTED|nuclear_strike|unit:196608")
    assert "aircraft:destroyed" in report and "anti_air_damage:61" in report
    assert conn.game.pending_action_summary is None


@pytest.mark.parametrize("change", ["noKill=true", "noRemoval=true", "killer=327682", "replaced=true"])
def test_missing_bomber_cannot_be_inferred_killed_by_position_or_stock(conn, change):
    assert "OUTCOME_UNKNOWN" in launch(conn, BOMBER + change, unit=True)


def test_surviving_jet_bomber_can_fail_a_thermonuclear_strike(conn):
    report = launch(conn, BOMBER + """
GameInfo.Units[15].UnitType="UNIT_JET_BOMBER"
shotDown=false;shot[14][16]=41;shot[12]=5;start.wmdType=5
""", "thermonuclear_strike", unit=True)
    assert report.startswith("WMD_INTERCEPTED|thermonuclear_strike|unit:196608")
    assert "aircraft:survived" in report and "anti_air_damage:41" in report


def test_air_delivery_is_distinct_from_missile_and_does_not_assume_a_kill(clock):
    report = defend("""
shot[13][15].type=ComponentType.UNIT;start[0].componentType=ComponentType.UNIT
shot[11]=CombatTypes.AIR;start.combatType=CombatTypes.AIR
shot[14][16]=41;intercept()
""")
    assert "stopped an air-delivered WMD" in report
    assert "ICBM" not in report and "shot down" not in report
