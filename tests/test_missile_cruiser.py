import asyncio
import json

import pytest

from civ_api import GameState, lua
from test_end_turn import clock, unit_frame
from test_naval_air_defence import CruiserTurn


class MissileCruiserTurn(CruiserTurn):
    def __init__(self, event, escort_target="UNIT_AIRCRAFT_CARRIER"):
        super().__init__(event)
        self.escort_target = escort_target
        self.native.lua.globals().GameInfo.Units[9].UnitType = escort_target
        self.native.lua.execute("""
ComponentType.UNIT=1
CombatVisType.INTERCEPTOR=2
CombatVisType.ANTI_AIR=3
aa.componentType=1
carrier.componentType=1
plane.componentType=1
empty={playerID=-1,componentType=0,componentID=-1}
function playback(defender,defense)
 combat({[0]=plane,[1]=defender,[2]=empty,[3]=defense,combatType=0,x=-9999,y=-9999})
end
""")

    async def execute_write(self, source):
        rows = await super().execute_write(source)
        if source == lua.build_units_query():
            roster = json.loads(rows[0].split("|", 1)[1])["rows"]
            roster[1][4] = self.escort_target
            return unit_frame(roster if self.native.lua.eval("ship~=nil") else roster[:1])
        return rows


@pytest.mark.parametrize("target,formation", [
    ("UNIT_GREAT_ADMIRAL", "FORMATION_CLASS_CIVILIAN"),
    ("UNIT_AIRCRAFT_CARRIER", None),
])
def test_cruiser_does_not_report_unverified_ships_as_covered(target, formation, clock):
    conn = MissileCruiserTurn("playback(carrier,aa)", target)
    conn.native.lua.globals().GameInfo.Units[9].FormationClass = formation
    report = asyncio.run(GameState(conn).end_turn())
    assert "participated in anti-air defense" in report
    assert "It covered" not in report and "also the defender" not in report


def test_cruiser_needs_a_naval_formation_to_claim_ship_roles(clock):
    conn = MissileCruiserTurn("playback(carrier,aa);playback(aa,aa)")
    conn.native.lua.globals().GameInfo.Units[8].FormationClass = None
    report = asyncio.run(GameState(conn).end_turn())
    assert "participated in anti-air defense" in report
    assert "It covered" not in report and "also the defender" not in report


def test_cruiser_cannot_borrow_a_defender_from_an_empty_anti_air_slot(clock):
    conn = MissileCruiserTurn("playback(aa,aa);playback(carrier,empty)")
    report = asyncio.run(GameState(conn).end_turn())
    assert "This ship was also the defender" in report
    assert "It covered" not in report


def direct_raid(event):
    conn = MissileCruiserTurn(event)
    conn.native.lua.execute("""
CombatResultParameters={ATTACKER=11,DEFENDER=12,ANTI_AIR=13,INTERCEPTOR=14,
 ID=15,DAMAGE_FROM=16,DAMAGE_TO=17,COMBAT_TYPE=18,MAX_HIT_POINTS=19}
CombatTypes={AIR=21}
listeners={}
Events.Combat={Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end}
attacker={[15]={player=1,type=1,id=plane.componentID},[17]=32,[19]=100}
defender={[15]={player=0,type=1,id=unit.id},[16]=32,[17]=48}
unused={[15]={player=-1,type=0,id=-1},[16]=413}
result={[11]=attacker,[12]=defender,[13]=unused,[14]=unused,[18]=CombatTypes.AIR}
function strike() for f in pairs(listeners) do f(result) end end
""")
    return conn


def test_cruiser_returns_fire_as_defender_with_an_empty_anti_air_slot(clock):
    conn = direct_raid("strike();strike();playback(aa,empty)")
    conn.send_error = ConnectionError("lost reply")
    state = GameState(conn)
    assert "result unknown" in asyncio.run(state.end_turn())
    report = asyncio.run(state.end_turn())
    assert report.count("UNIT_MISSILE_CRUISER, id:262146") == 1
    assert report.count("dealt 32 damage in air self-defense") == 1
    assert "It covered" not in report and "shot down" not in report
    assert "413" not in report and "131073" not in report
    assert conn.native.lua.eval("requests==1 and next(listeners)==nil")


@pytest.mark.parametrize("change", [
    "result[18]=22", "result[18]=nil;CombatTypes.AIR=nil", "defender[15].player=1",
    "defender[15].id=327682", "defender[15].type=2", "defender[16]=nil",
    "defender[16]=0", "defender[16]=33", "attacker[15].player=0", "attacker[15].id=-1",
    "GameInfo.Units[8].UnitType='UNIT_BATTLESHIP'", "unit.id=327682", "seed=99",
    "defender[15]=unused[15]", "attacker[19]=31", "attacker[15].type=2",
    "GameInfo.Units[8].FormationClass=nil", "attacker[17]=nil",
    "Events.LocalPlayerChanged.Fire()", "__civmcpProduction.token='other'",
    "killed(0,unit.id,1,plane.componentID);UnitManager.GetUnit=function()return nil end",
])
def test_unmatched_or_invalid_combat_does_not_credit_the_cruiser(change, clock):
    report = asyncio.run(GameState(direct_raid(change + ";strike();seed=-1896272000;playback(aa,empty)")).end_turn())
    assert "air self-defense" not in report and "also the defender" not in report


@pytest.mark.parametrize("loss,covered", [
    ("ship=nil;killed(0,carrier.componentID,1,plane.componentID)", True),
    ("ship=nil", False),
    ("ship=nil;killed(0,393219,1,plane.componentID)", False),
    ("killed(0,carrier.componentID,1,plane.componentID);ship.id=393219", False),
])
def test_cover_survives_removal_only_with_the_original_ship_and_death_event(loss, covered, clock):
    conn = MissileCruiserTurn(loss + ";playback(carrier,aa)", "UNIT_IRONCLAD")
    conn.native.lua.execute("units={unit,setmetatable(ship,{__index=unit})}")
    report = asyncio.run(GameState(conn).end_turn())
    assert ("It covered UNIT_IRONCLAD (id:327683)" in report) is covered
    assert "also the defender" not in report and "air self-defense" not in report


def test_cruiser_in_the_anti_air_slot_does_not_take_credit_for_defender_damage(clock):
    conn = direct_raid("""
result[13]=defender
result[12]={[15]={player=0,type=1,id=ship.id},[16]=0,[17]=100}
strike()
playback(carrier,aa)
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert "It covered UNIT_AIRCRAFT_CARRIER (id:327683)" in report
    assert "air self-defense" not in report and "shot down" not in report


def test_cruiser_reports_only_its_defender_contribution(clock):
    report = asyncio.run(GameState(direct_raid("defender[16]=12;strike()")).end_turn())
    assert "dealt 12 damage in air self-defense" in report
    assert "dealt 32 damage" not in report


@pytest.mark.parametrize("damage", ["?", "-2", "0", "12.1", "18|extra"])
def test_bad_cruiser_receipts_cannot_displace_an_independent_cover_report(damage, clock):
    conn = direct_raid("strike();playback(carrier,aa)")
    original = conn.execute_write

    async def corrupt(source):
        rows = await original(source)
        return [
            row.rsplit("|", 1)[0] + "|" + damage if row.startswith("CRUISER_DEFENSE|") else row
            for row in rows
        ]

    conn.execute_write = corrupt
    report = asyncio.run(GameState(conn).end_turn())
    assert "air self-defense" not in report
    assert "It covered UNIT_AIRCRAFT_CARRIER (id:327683)" in report


def visible_raid(event):
    conn = direct_raid(event)
    conn.native.lua.execute("""
CombatResultParameters.FINAL_DAMAGE_TO=20
attacker[20]=49
GameInfo.Units[10]={Domain='DOMAIN_AIR',UnitType='UNIT_BOMBER'}
hpLoss=17
aircraft={GetID=function() return 131073 end,GetOwner=function() return 1 end,
 GetType=function() return 10 end,GetDamage=function() return hpLoss end,
 GetMaxDamage=function() return 100 end,GetX=unit.GetX,GetY=unit.GetY}
local lookup=UnitManager.GetUnit
UnitManager.GetUnit=function(owner,index)
 if owner==1 and index==1 then return aircraft end
 return lookup(owner,index)
end
PlayersVisibility={[0]={IsUnitVisible=function(_,u)return u==aircraft and not hidden end,
 IsVisible=function()return true end}}
Events.CombatVisBegin={Add=function(f) begin=f end,Remove=function() begin=nil end}
Events.UnitDamageChanged={Add=function(f) damage=f end,Remove=function() damage=nil end}
function start(target,battery)
 begin({[0]=plane,[1]=target,[2]=empty,[3]=battery,combatType=CombatTypes.AIR})
end
function intercept(amount)
 fighter.componentType=1
 result[14]={[15]={player=0,id=fighter.componentID,type=1},[16]=amount}
 local jet=setmetatable({id=fighter.componentID,GetType=function() return 10 end},{__index=unit})
 local previous=UnitManager.GetUnit
 UnitManager.GetUnit=function(owner,slot)
  if owner==0 and slot==4 then return jet end
  return previous(owner,slot)
 end
end
function cover()
 result[13]=defender
 result[12]={[15]={player=0,type=1,id=ship.id},[16]=0,[17]=48}
end
""")
    return conn


@pytest.mark.parametrize("source", [
    "defender[16]=nil;strike()",
    "defender[16]=54;strike()",
    "",
])
def test_air_attack_keeps_visible_total_without_assigning_it_to_the_defender(source, clock):
    conn = visible_raid(source + """
start(aa,empty)
damage(0,unit.id,48,0)
damage(1,plane.componentID,49,17)
playback(aa,empty)
""")
    conn.send_error = ConnectionError("lost reply")
    state = GameState(conn)
    assert "result unknown" in asyncio.run(state.end_turn())
    report = asyncio.run(state.end_turn())
    assert report.count("UNIT_MISSILE_CRUISER, id:262146") == 1
    assert "defended against an air attack" in report
    assert "took 32 damage in total" in report
    assert "引擎未提供独立证据" in report and "DEFENDER.DAMAGE_FROM" in report
    assert "dealt" not in report and "shot down" not in report


def test_cruiser_self_defense_distinguishes_zero_from_an_absent_role_value(clock):
    report = asyncio.run(GameState(visible_raid("defender[16]=0;strike()")).end_turn())
    assert "defender_damage:0" in report and "took 32 damage in total" in report
    assert "引擎未提供独立证据" not in report and "dealt 32" not in report


def test_cruiser_keeps_its_role_with_an_invisible_attacker(clock):
    report = asyncio.run(GameState(visible_raid("hidden=true;defender[16]=nil;strike()")).end_turn())
    assert "defended against an air attack" in report and "引擎未提供独立证据" in report
    assert "131073" not in report and "32 damage" not in report


@pytest.mark.parametrize("event", ["", "attacker[17]=nil;strike();"])
def test_cruiser_cover_rechecks_visibility_even_without_a_complete_combat_result(event, clock):
    conn = visible_raid(f"cover();{event}start(carrier,aa);hpLoss=49;playback(carrier,aa);hidden=true")
    report = asyncio.run(GameState(conn).end_turn())
    assert "It covered UNIT_AIRCRAFT_CARRIER" in report
    assert "131073" not in report and "32 damage" not in report


@pytest.mark.parametrize("event,credit", [
    ("strike()", "dealt 32 damage in air self-defense"),
    ("defender[16]=0;strike()", "defender_damage:0"),
    ("", "引擎未提供独立证据"),
])
@pytest.mark.parametrize("lost", ["hidden=true", "aircraft=nil", "aircraft.GetID=function() return 196609 end"])
def test_self_defense_hides_unobservable_total_but_keeps_own_evidence(event, credit, lost, clock):
    conn = visible_raid(f"{event} start(aa,empty);hpLoss=49;playback(aa,empty);{lost}")
    report = asyncio.run(GameState(conn).end_turn())
    assert credit in report
    assert "Incoming aircraft" not in report and "131073" not in report


@pytest.mark.parametrize("lost", ["hidden=true", "aircraft=nil", "aircraft.GetID=function() return 196609 end"])
def test_dual_role_damage_does_not_expose_a_plane_lost_after_playback(lost, clock):
    conn = visible_raid(f"start(aa,aa);damage(1,plane.componentID,49,17);playback(aa,aa);{lost}")
    report = asyncio.run(GameState(conn).end_turn())
    assert "This ship was also the defender" in report
    assert "131073" not in report and "32 damage" not in report and "shot down" not in report


def test_cruiser_damage_without_its_own_receipt_is_never_inferred_from_the_remainder(clock):
    report = asyncio.run(GameState(visible_raid("""
cover();result[13][16]=nil;result[12][16]=8
strike();start(carrier,aa);damage(1,plane.componentID,49,17);playback(carrier,aa)
""")).end_turn())
    assert "It covered UNIT_AIRCRAFT_CARRIER" in report and "took 32 damage" in report
    assert "引擎未提供独立证据" in report and "ANTI_AIR.DAMAGE_FROM" in report
    assert "anti_air_damage:24" not in report and "dealt" not in report


def test_visible_readback_can_confirm_role_even_without_a_damage_callback(clock):
    report = asyncio.run(GameState(visible_raid("""
cover();result[13][16]=19
strike();start(carrier,aa);hpLoss=49;playback(carrier,aa)
""")).end_turn())
    assert "took 32 damage" in report and "anti_air_damage:19" in report
    assert "引擎未提供独立证据" not in report


def test_visible_interceptor_amount_cannot_be_used_to_solve_for_cruiser_damage(clock):
    report = asyncio.run(GameState(visible_raid("""
cover();result[13][16]=nil
intercept(14)
strike()
local pass={[0]=plane,[1]=carrier,[2]=fighter,[3]=aa,combatType=CombatTypes.AIR}
begin(pass);damage(1,plane.componentID,49,17);combat(pass)
""")).end_turn())
    assert "anti_air_damage:unknown, interceptor_damage:14" in report
    assert "引擎未提供独立证据" in report and "anti_air_damage:18" not in report


@pytest.mark.parametrize("fault", [
    "hidden=true", "aircraft=nil", "aircraft.GetID=function() return 196609 end",
    "GameInfo.Units[10].Domain='DOMAIN_LAND'", "hpLoss=101", "hpLoss=12",
    "damage(1,plane.componentID,70,20);damage(1,plane.componentID,49,17)",
    "strike()",
])
def test_uncertain_fallback_readback_cannot_confirm_cruiser_share(fault, clock):
    conn = visible_raid("cover();strike();start(carrier,aa);hpLoss=49;" + fault + ";playback(carrier,aa)")
    report = asyncio.run(GameState(conn).end_turn())
    assert "It covered UNIT_AIRCRAFT_CARRIER" in report and "引擎未提供独立证据" in report
    assert "anti_air_damage:32" not in report and "took 32 damage" not in report


def test_unseen_air_attack_keeps_only_the_identified_cruiser_defender(clock):
    report = asyncio.run(GameState(visible_raid("""
hidden=true;start(aa,empty);hidden=false
damage(1,plane.componentID,49,17);playback(aa,empty)
""")).end_turn())
    assert "defended against an air attack" in report and "引擎未提供独立证据" in report
    assert "32 damage" not in report and "131073" not in report


@pytest.mark.parametrize("fault", [
    "aa.componentID=327682", "unit.id=327682", "aa.playerID=1", "plane.componentID=196609",
    "plane.playerID=2", "aa.componentType=2", "seed=99", "GameInfo.Units[8].UnitType='UNIT_BATTLESHIP'",
])
def test_partial_air_playback_requires_matching_ship_and_aircraft_at_both_ends(fault, clock):
    conn = visible_raid("start(aa,empty);hpLoss=49;" + fault + ";playback(aa,empty);seed=-1896272000")
    report = asyncio.run(GameState(conn).end_turn())
    assert "defended against an air attack" not in report and "took 32 damage" not in report


def test_cruiser_with_two_different_raids_keeps_role_evidence_separate(clock):
    report = asyncio.run(GameState(visible_raid("""
defender[16]=11;strike();start(aa,empty);hpLoss=49;playback(aa,empty)
start(aa,empty);hpLoss=72;playback(aa,empty)
""")).end_turn())
    assert report.count("dealt 11 damage in air self-defense") == 1
    assert "took 32 damage in total" in report and "took 23 damage in total" in report
    assert report.count("引擎未提供独立证据") == 1 and "dealt 23 damage" not in report


@pytest.mark.parametrize("role,credit", [("19", "anti_air_damage:19"), ("nil", "引擎未提供独立证据")])
def test_playback_already_at_native_final_damage_uses_confirmed_total_and_separate_role(role, credit, clock):
    conn = visible_raid(f"cover();result[13][16]={role};hpLoss=49;strike();start(carrier,aa);playback(carrier,aa)")
    report = asyncio.run(GameState(conn).end_turn())
    assert "took 32 damage" in report and credit in report
    assert "anti_air_damage:32" not in report


@pytest.mark.parametrize("change", [
    "attacker[20]=48", "result[12][15].id=393219", "result[13][15].id=327682",
    "result[13][15].player=1", "attacker[17]=51", "result[18]=22",
])
def test_final_damage_alone_is_not_a_matching_combat_result(change, clock):
    conn = visible_raid(f"cover();{change};hpLoss=49;strike();start(carrier,aa);playback(carrier,aa)")
    report = asyncio.run(GameState(conn).end_turn())
    assert "anti_air_damage:32" not in report and "Incoming aircraft" not in report
    assert "It covered" in report and "引擎未提供独立证据" in report


@pytest.mark.parametrize("change,confirmed", [
    ("attacker[17]=nil", True),
    ("attacker[19]=nil", True),
    ("attacker[20]=55", False),
    ("attacker[17]=nil;attacker[20]=nil", False),
    ("attacker[17]=31", False),
])
def test_visible_damage_can_corroborate_an_independent_defender_value(change, confirmed, clock):
    conn = visible_raid(f"""
defender[16]=13;{change}
strike();start(aa,empty);damage(1,plane.componentID,49,17);playback(aa,empty)
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert "took 32 damage in total" in report
    assert ("dealt 13 damage in air self-defense" in report) is confirmed
    assert ("引擎未提供独立证据" in report) is not confirmed
    assert "dealt 32 damage" not in report


@pytest.mark.parametrize("finish", [
    "playback(aa,aa)",
    "carrier.playerID=2;playback(carrier,aa)",
    "carrier.componentType=2;playback(carrier,aa)",
    "carrier.componentID=393219;playback(carrier,aa)",
    "playback(nil,aa)",
    "plane.componentID=196609;playback(carrier,aa)",
    "combat({[0]=plane,[1]=carrier,[2]=aa,[3]=aa})",
])
def test_cruiser_cannot_pair_a_changed_or_conflicting_playback(finish, clock):
    conn = visible_raid("cover();strike();start(carrier,aa);hpLoss=49;" + finish)
    report = asyncio.run(GameState(conn).end_turn())
    assert "It covered" not in report and "also the defender" not in report, report
    assert "Incoming aircraft" not in report and "anti_air_damage:32" not in report, report


@pytest.mark.parametrize("before", [
    "hidden=true;start(carrier,aa);hidden=false;carrier=aa",
    "start(carrier,aa);damage(1,plane.componentID,49,17);carrier=aa",
    "begin({[0]=plane,[1]=carrier,[2]=aa,[3]=aa})",
    "start(carrier,empty);carrier=aa",
    "start(carrier,aa);start(aa,aa)",
])
def test_conflicting_begin_cannot_be_replaced_by_end_only_cover(before, clock):
    report = asyncio.run(GameState(visible_raid(before + ";playback(carrier,aa)")).end_turn())
    assert "It covered" not in report and "also the defender" not in report
    assert "Incoming aircraft" not in report and "took 32 damage" not in report


@pytest.mark.parametrize("defense,other,change,confirmed", [
    (21, 12, "", False),
    (21, 12, "attacker[17]=nil", False),
    (21, 11, "", True),
    (0, 32, "", True),
    (21, 12, "result[13][15].id=393219", True),
    (21, 12, "result[13][15].player=-1", True),
])
def test_defender_and_other_role_values_must_fit_the_observed_total(defense, other, change, confirmed, clock):
    conn = visible_raid(f"""
defender[16]={defense}
result[13]={{[15]={{player=0,id=ship.id,type=1}},[16]={other}}}
{change}
strike();start(aa,carrier);damage(1,plane.componentID,49,17);playback(aa,carrier)
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert "took 32 damage in total" in report
    credit = f"dealt {defense} damage in air self-defense" if defense else "defender_damage:0"
    assert (credit in report) is confirmed, report
    assert ("引擎未提供独立证据" in report) is not confirmed


@pytest.mark.parametrize("support,confirmed", [(9, True), (10, False)])
def test_cruiser_checks_all_three_independent_roles_together(support, confirmed, clock):
    report = asyncio.run(GameState(visible_raid(f'''
defender[16]=12
result[13]={{[15]={{player=0,id=ship.id,type=1}},[16]={support}}}
intercept(11)
strike()
''')).end_turn())
    assert "took 32 damage in total" in report
    assert ("dealt 12 damage in air self-defense" in report) is confirmed
    assert ("引擎未提供独立证据" in report) is not confirmed


def test_end_only_playback_with_the_same_cruiser_in_conflicting_roles_cannot_credit_cover(clock):
    conn = visible_raid("combat({[0]=plane,[1]=carrier,[2]=aa,[3]=aa})")
    report = asyncio.run(GameState(conn).end_turn())
    assert "It covered" not in report and "also the defender" not in report


@pytest.mark.parametrize("identity,distinct", [
    ("player=1,type=1,id=196613", True),
    ("player=2,type=1,id=131073", True),
    ("player=1,type=1,id=131073", False),
    ("player=1,type=2,id=196613", False),
    ("player=1,type=1", False),
    ("player=-1,type=1,id=196613", False),
    ("player=1,type=1,id=4294967296", False),
])
def test_incomplete_overlapping_result_must_identify_a_distinct_attacker(identity, distinct, clock):
    conn = visible_raid(f"""
cover();strike();start(carrier,aa);hpLoss=49;damage(1,plane.componentID,49,17)
result[11]={{[15]={{{identity}}},[17]=49,[19]=100}}
strike();playback(carrier,aa)
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert report.count("Incoming aircraft") == 1 and "id:131073) took 32 damage" in report
    assert ("anti_air_damage:32" in report) is distinct, report
    assert "196613" not in report and "49 damage" not in report


def deck_raids(tail, setup=""):
    conn = visible_raid("""
cover()
result[12][16]=33
result[13][16]=21
attacker[17]=54;attacker[20]=54
hpLoss=0
strike();start(carrier,aa)
damage(0,ship.id,34,0);damage(1,plane.componentID,54,0);hpLoss=54
nextPlane={componentID=196613,playerID=1,componentType=1}
result[11]={[15]={player=1,type=1,id=nextPlane.componentID},[17]=49,[20]=49,[19]=100}
result[12][16]=26;result[13][16]=23
strike()
playback(carrier,aa)
plane=nextPlane
start(carrier,aa)
damage(0,ship.id,68,34);damage(1,plane.componentID,49,0)
""" + tail)
    conn.escort_target = "UNIT_JET_FIGHTER"
    conn.native.lua.execute("""
GameInfo.Units[9]={UnitType="UNIT_JET_FIGHTER",Domain="DOMAIN_AIR",FormationClass="FORMATION_CLASS_AIR"}
local nextUnit=setmetatable({GetID=function() return 196613 end},{__index=aircraft})
local lookup=UnitManager.GetUnit
UnitManager.GetUnit=function(owner,id)
 if owner==1 and id==5 then return nextUnit end
 return lookup(owner,id)
end
PlayersVisibility[0].IsUnitVisible=function(_,u) return u==aircraft or u==nextUnit and nextVisible end
""" + setup)
    return conn


def test_next_combat_before_first_end_keeps_visible_raid_and_hides_unseen_aircraft(clock):
    report = asyncio.run(GameState(deck_raids("")).end_turn())
    assert "id:131073) took 54 damage" in report and "anti_air_damage:21" in report, report
    assert "defender_damage:33" in report and "UNIT_JET_FIGHTER (id:327683)" in report
    assert "It covered UNIT_AIRCRAFT_CARRIER" not in report and "引擎未提供独立证据" not in report
    assert "196613" not in report and "anti_air_damage:23" not in report


def test_two_visible_overlapping_air_results_bind_to_their_own_playback(clock):
    report = asyncio.run(GameState(deck_raids("playback(carrier,aa)", "nextVisible=true")).end_turn())
    assert report.count("Incoming aircraft") == 2, report
    first, second = report.split("Incoming aircraft")[1:]
    assert "id:131073" in first and "anti_air_damage:21" in first and "defender_damage:33" in first
    assert "id:196613" in second and "anti_air_damage:23" in second and "defender_damage:26" in second


def test_deck_raid_no_longer_visible_at_turn_readback_cannot_expose_enemy(clock):
    conn = deck_raids("playback(carrier,aa);nextVisible=false", "nextVisible=true")
    report = asyncio.run(GameState(conn).end_turn())
    assert "anti_air_damage:21" in report and "defender_damage:33" in report
    assert "196613" not in report and "anti_air_damage:23" not in report


def test_deck_defender_requires_same_type_as_own_roster(clock):
    conn = deck_raids("")
    conn.escort_target = "UNIT_AIRCRAFT_CARRIER"
    report = asyncio.run(GameState(conn).end_turn())
    assert "anti_air_damage:21" in report
    assert "defender_damage:33" not in report and "It covered" not in report
