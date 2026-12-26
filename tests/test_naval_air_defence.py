import asyncio

import pytest

from civ_api import GameState, lua
from test_air_defence import AirDefenseTurn
from test_end_turn import clock, unit_frame


class CruiserTurn(AirDefenseTurn):
    def __init__(self, event):
        super().__init__(event)
        self.native.lua.execute("""
CombatVisType.ATTACKER=0;CombatVisType.DEFENDER=1
GameInfo.Units[8]={UnitType='UNIT_MISSILE_CRUISER',Domain='DOMAIN_SEA',FormationClass='FORMATION_CLASS_NAVAL'}
GameInfo.Units[9]={UnitType='UNIT_AIRCRAFT_CARRIER',Domain='DOMAIN_SEA',FormationClass='FORMATION_CLASS_NAVAL'}
ship={id=327683,GetID=unit.GetID,GetOwner=unit.GetOwner,GetType=function()return 9 end}
carrier={playerID=0,componentType=7,componentID=ship.id}
fighter={playerID=0,componentType=7,componentID=262148}
plane={playerID=1,componentType=7,componentID=131073}
local original=UnitManager.GetUnit
UnitManager.GetUnit=function(owner,id)
 if owner==0 and id==3 then return ship end
 return original(owner,id)
end
""")

    async def execute_write(self, source):
        if source == lua.build_units_query():
            return unit_frame([
                ["UNIT", 262146, 2, "Cruiser", "UNIT_MISSILE_CRUISER", 35, 18, 0, 5,
                 100, 100, 75, 90, 0, [], False, False, "", 0, [], "", False],
                ["UNIT", 327683, 3, "Carrier", "UNIT_AIRCRAFT_CARRIER", 36, 18, 0, 5,
                 100 if self.turn == 57 else 75, 100, 65, 0, 0, [], False, False, "", 0, [], "", False],
            ])
        return await super().execute_write(source)


def test_cruiser_and_ship_defender_are_paired_per_playback_even_after_lost_reply(clock):
    conn = CruiserTurn("""
combat({[0]=plane,[5]=aa,[1]=carrier,[4]=fighter})
combat({[0]=plane,[5]=aa,[1]=carrier,[4]=fighter})
killed(1,plane.componentID)
""")
    state = GameState(conn)
    conn.send_error = ConnectionError("lost reply")
    assert "result unknown" in asyncio.run(state.end_turn())
    report = asyncio.run(state.end_turn())
    assert report.count("UNIT_MISSILE_CRUISER, id:262146") == 1
    assert report.count("It covered UNIT_AIRCRAFT_CARRIER (id:327683)") == 1
    assert "took 25 damage" in report and "damage unknown" in report
    assert "shot down" not in report and "131073" not in report
    assert conn.native.lua.eval("requests==1 and combatEnd==nil")


def test_cruiser_can_fill_both_roles_in_the_same_event(clock):
    conn = CruiserTurn("combat({[0]=plane,[5]=aa,[1]=aa})")
    report = asyncio.run(GameState(conn).end_turn())
    assert "This ship was also the defender" in report and "damage unknown" in report
    assert "id:327683" not in report


@pytest.mark.parametrize("event", [
    "combat({[0]=plane,[5]=aa});combat({[0]=plane,[1]=carrier});killed(1,plane.componentID)",
    "carrier.playerID=1;combat({[5]=aa,[1]=carrier})",
    "carrier.componentType=2;combat({[5]=aa,[1]=carrier})",
    "ship.id=393219;combat({[5]=aa,[1]=carrier})",
    "GameInfo.Units[9].UnitType='UNIT_DESTROYER';combat({[5]=aa,[1]=carrier})",
    "GameInfo.Units[9].Domain='DOMAIN_LAND';combat({[5]=aa,[1]=carrier})",
    "CombatVisType.DEFENDER=4;combat({[5]=aa,[4]=carrier})",
])
def test_other_events_or_unbound_defenders_cannot_supply_naval_attribution(event, clock):
    report = asyncio.run(GameState(CruiserTurn(event)).end_turn())
    assert "participated in anti-air defense" in report and "damage unknown" in report
    assert "It covered" not in report and "also the defender" not in report and "shot down" not in report


@pytest.mark.parametrize("fault", ["truncated", "other_turn", "missing_participant"])
def test_ship_pair_requires_both_complete_receipts_from_this_attempt(fault, clock):
    class BrokenReceipt(CruiserTurn):
        async def execute_write(self, source):
            rows = await super().execute_write(source)
            if fault == "missing_participant":
                return [r for r in rows if not r.startswith("AIR_DEFENSE|")]
            return [
                (r.rsplit("|", 1)[0] if fault == "truncated" else r.replace("|", "|other", 1))
                if r.startswith("NAVAL_DEFENSE|") else r for r in rows
            ]

    report = asyncio.run(GameState(BrokenReceipt("combat({[5]=aa,[1]=carrier})")).end_turn())
    assert "It covered" not in report and "took 25 damage" in report
    assert ("participated in anti-air defense" in report) == (fault != "missing_participant")
