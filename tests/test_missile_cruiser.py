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
