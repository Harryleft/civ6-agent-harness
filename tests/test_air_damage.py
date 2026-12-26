import asyncio

import pytest

from civ_api import GameState
from test_air_defence import raid
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_end_turn import clock
from test_unit_attack_city import SiegeConn


PARAMETERS = """
CombatTypes=CombatTypes or {}
CombatTypes.AIR=13
CombatResultParameters=CombatResultParameters or {}
local t=CombatResultParameters
t.ATTACKER=11;t.DEFENDER=12;t.ANTI_AIR=13;t.INTERCEPTOR=14
t.ID=15;t.DAMAGE_FROM=16;t.DAMAGE_TO=17;t.FINAL_DAMAGE_TO=18;t.COMBAT_TYPE=19
Events.Combat={Add=function(f) actual=f end,Remove=function(f) if actual==f then actual=nil end end}
function role(side,n)
 return {[t.ID]={player=side.playerID,type=side.componentType,id=side.componentID},[t.DAMAGE_FROM]=n}
end
function resolve()
 if actual then actual(result) end
end
"""


def air_strike(change, city=False, setup=""):
    conn = SiegeConn() if city else CandidateAttackConn()
    if city == "district":
        conn.lua.execute("""
CityManager.GetCityAt=function() end
CityManager.GetDistrictAt=function(px,py) if px==19 and py==16 then return center end end
GameInfo.Districts[1]={DistrictType='DISTRICT_ENCAMPMENT'}
center.GetType=function() return 1 end
center.IsComplete=function() return true end
Cities={GetPlotPurchaseCity=function(plot) if plot:GetIndex()==16019 then return city end end}
city.GetDistricts=function() return {IsPillaged=function() return false end} end
""")
    conn.lua.globals().cityStrike = city
    conn.lua.execute(PARAMETERS + """
unitInfo.UnitType='UNIT_JET_BOMBER';unitInfo.Domain='DOMAIN_AIR'
unitInfo.IgnoreMoves=true;allowed.air=true
CombatVisType.INTERCEPTOR=2;CombatVisType.ANTI_AIR=3
local function vis(id) return {componentID=id,componentType=ComponentType.UNIT,playerID=2} end
battery=vis(65548);fighter=vis(65549)
src=vis(unit:GetID());src.playerID=0
dst=cityStrike and {componentType=2,playerID=2,componentID=7} or vis(enemy:GetID())
strike={[0]=src,[1]=dst,[2]=fighter,[3]=battery}
local function support(id,kind)
 local u=setmetatable({GetID=function()return id end,GetType=function()return kind end},{__index=enemy})
 return u
end
gun= support(65548,3);jet=support(65549,4)
GameInfo.Units[3]={UnitType='UNIT_ANTIAIR_GUN',Domain='DOMAIN_LAND'}
GameInfo.Units[4]={UnitType='UNIT_FIGHTER',Domain='DOMAIN_AIR'}
local orig=UnitManager.GetUnit
UnitManager.GetUnit=function(owner,id)
 if owner==2 then return ({[12]=gun,[13]=jet,[5]=enemy})[id%65536] end
 return orig(owner,id)
end
if cityStrike then CombatManager.SimulateAttackInto=function()
 return {[11]=role(src,0),[12]=role(dst,0)}
end end
result={[19]=13,[11]=role(src,0),[12]=role(dst,0),[13]=role(battery,17),[14]=role(fighter,6)}
result[11][17]=23;result[11][18]=23
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);attacks=0;unit.GetDamage=function() return 23 end
 if cityStrike then wallHP=wallHP-30 else enemyHP=enemyHP-5 end
 """ + change + """
 resolve()
 if cityStrike then Events.CombatVisEnd.Fire(strike) else onCombat(strike) end
end
""")
    conn.lua.execute(setup)
    state = state_for(conn)
    text = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(conn.operations) == 1 and state.pending_action_summary is None, text
    assert conn.lua.eval("actual==nil")
    assert "attacker_hp:100->77" in text
    return text


@pytest.mark.parametrize("city", [True, False, "district"])
def test_actual_anti_air_and_interceptor_are_separate(city, fast_action_confirmation):
    report = air_strike("", city)
    assert "|anti_air_damage:17|interceptor_damage:6" in report
    assert "|interceptor:observed" in report
    assert "|anti_air_source:2:65548:UNIT_ANTIAIR_GUN" in report
    assert "|interceptor_source:2:65549:UNIT_FIGHTER" in report
    assert ("|defender_source:unknown" if city else "|defender_source:2:5111813:UNIT_SWEDEN_CAROLEAN") in report


def test_cruiser_as_defender_not_anti_air_role(fast_action_confirmation):
    report = air_strike("""
strike[2]=nil;strike[3]=nil
result[12][16]=23
result[13][15].player=-1;result[13][15].id=-1;result[13][16]=1024
result[14][15].player=-1;result[14][15].id=-1;result[14][16]=9999
""", setup="enemyInfo.UnitType='UNIT_MISSILE_CRUISER'")
    assert "|defender_damage:23|anti_air_damage:unknown|interceptor_damage:unknown" in report
    assert "|defender_source:2:5111813:UNIT_MISSILE_CRUISER" in report
    assert "|anti_air_source:unknown|interceptor_source:unknown" in report


@pytest.mark.parametrize("change", [
    "result[13][15].id=131084",
    "result[11][17]=26;result[11][18]=26",
    "result[11][18]=29",
    "result[14]=role(battery,6);strike[2]=battery",
    "result[13][15].type=4",
    "result[13][15].player=-1",
    "result[13][16]=-1",
    "result[13][16]=45678",
    "result[13][16]='17'",
    "strike[3]=nil",
    "PlayersVisibility[0].IsUnitVisible=function(_,u) return u~=gun end",
    "gun.GetID=function() return 131084 end",
    "result[11][15].id=3",
    "result[12][15].player=3",
    "result[19]=99",
    "resolve();result[13][16]=13",
])
def test_untrusted_damage_does_not_replace_unknown(change, fast_action_confirmation):
    report = air_strike(change)
    assert "|anti_air_damage:unknown" in report, report
    assert "|anti_air_source:unknown" in report and "UNIT_ANTIAIR_GUN" not in report


def test_unavailable_combat_event_leaves_confirmed_attack_intact(fast_action_confirmation):
    report = air_strike("result=nil")
    assert "|defender_damage:unknown|anti_air_damage:unknown|interceptor_damage:unknown" in report


def turn_raid(change="", kind="UNIT_ANTIAIR_GUN", during=""):
    conn = raid(f"{change} resolve();begin(strike);{during} hit();combat(strike)", kind)
    conn.native.lua.execute(PARAMETERS + """
local target={playerID=0,componentType=7,componentID=300}
strike[2]=target
result={[19]=13,[11]=role(attacker,0),[12]=role(target,0),[13]=role(aa,36),
 [14]={[15]={player=-1,id=-1,type=0},[16]=4312}}
result[11][17]=36;result[11][18]=57
""")
    return asyncio.run(GameState(conn).end_turn())


@pytest.mark.parametrize("kind", ["UNIT_ANTIAIR_GUN", "UNIT_MOBILE_SAM", "UNIT_MISSILE_CRUISER"])
def test_interturn_actual_role_damage(kind, clock):
    report = turn_raid("result[13][16]=36", kind)
    assert "took 36 damage" in report and "anti_air_damage:36" in report
    assert "interceptor_damage:unknown" in report and "shot down" not in report


@pytest.mark.parametrize("change", [
    "result[11][18]=61", "result[11][17]=33", "result[13][15].id=327682",
    "result[13][15].player=2", "result[13][16]=nil", "result[13][16]=1000",
    "result[12][15].id=301", "result[19]=nil", "result[11][15].player=1",
])
def test_interturn_wrong_combat_preserves_unattributed_delta(change, clock):
    report = turn_raid(change)
    assert "took 36 damage" in report and "source unknown" in report
    assert "anti_air_damage:36" not in report


def test_invalid_interceptor_slot_cannot_hide_valid_ground_defense(fast_action_confirmation):
    report = air_strike("""
strike[2]={playerID=-1,componentID=-1,componentType=0}
result[14]=role(strike[2],8943)
result[13][16]=23
""", setup="GameInfo.Units[3].UnitType='UNIT_MOBILE_SAM';GameInfo.Units[4].UnitType='UNIT_JET_FIGHTER'")
    assert "|anti_air_damage:23|interceptor_damage:unknown" in report
    assert "|anti_air_source:2:65548:UNIT_MOBILE_SAM|interceptor_source:unknown" in report
    assert "UNIT_JET_FIGHTER" not in report


def test_interturn_interleaved_combat_does_not_claim_the_wrong_source(clock):
    report = turn_raid(during="result[13][16]=7;resolve()")
    assert "took 36 damage" in report and "source unknown" in report


def test_interturn_shared_defense_preserves_both_role_values(clock):
    report = turn_raid("""
strike[4]=fighter
result[13][16]=21;result[14]=role(fighter,15)
GameInfo.Units[10]={UnitType='UNIT_FIGHTER',Domain='DOMAIN_AIR'}
local jet=setmetatable({id=fighter.componentID,GetType=function() return 10 end},{__index=unit})
local lookup=UnitManager.GetUnit
UnitManager.GetUnit=function(owner,index)
 if owner==0 and index==9 then return jet end
 return lookup(owner,index)
end
""")
    assert "anti_air_damage:21, interceptor_damage:15" in report


@pytest.mark.parametrize("change", [
    "gun.GetOwner=function() return 3 end",
    "gun.GetID=function() return 131084 end",
    "GameInfo.Units[3].UnitType='UNIT_MOBILE_SAM'",
    "GameInfo.Units[3].UnitType='invalid|name'",
    "PlayersVisibility[0].IsUnitVisible=function(_,u) return u~=gun end",
    "gun.GetX=function() return 18 end;PlayersVisibility[0].IsVisible=function(_,x) return x~=18 end",
    "strike[3].componentID=131084",
])
def test_source_change_during_playback_preserves_independent_interceptor(change, fast_action_confirmation):
    setup = "local fire=resolve;resolve=function() fire(); " + change + " end"
    report = air_strike("", setup=setup)
    assert "|anti_air_source:unknown|interceptor_source:2:65549:UNIT_FIGHTER" in report
    assert "UNIT_ANTIAIR_GUN" not in report and "UNIT_MOBILE_SAM" not in report


def test_newly_visible_fighter_cannot_supply_an_earlier_source(fast_action_confirmation):
    report = air_strike("", setup='''
PlayersVisibility[0].IsUnitVisible=function(_,u) return u~=jet or revealed==true end
local fire=resolve
resolve=function() fire(); revealed=true end
''')
    assert "|anti_air_source:2:65548:UNIT_ANTIAIR_GUN|interceptor_source:unknown" in report
    assert "UNIT_FIGHTER" not in report


def test_visibility_lost_while_reading_type_hides_identity(fast_action_confirmation):
    report = air_strike("", setup="""
PlayersVisibility[0].IsUnitVisible=function(_,u) return u~=gun or not hidden end
gun.GetType=function() if attacks==0 and actual==nil then hidden=true end;return 3 end
""")
    assert "|anti_air_source:unknown" in report and "UNIT_ANTIAIR_GUN" not in report


def test_broken_fighter_lookup_cannot_erase_visible_battery(fast_action_confirmation):
    report = air_strike("jet.GetType=function() error('unreadable') end")
    assert "|anti_air_damage:17|interceptor_damage:unknown" in report
    assert "|anti_air_source:2:65548:UNIT_ANTIAIR_GUN|interceptor_source:unknown" in report


def test_legacy_air_receipt_retains_damage_without_adding_identities(fast_action_confirmation):
    report = air_strike("", setup="""
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 send(...)
 local r=__civmcpUnitAttack
 r.airDamage="AIR_DAMAGE|"..r.token.."|23|0|17|6"
end
""")
    assert "|defender_damage:0|anti_air_damage:17|interceptor_damage:6" in report
    assert "|defender_source:unknown|anti_air_source:unknown|interceptor_source:unknown" in report
