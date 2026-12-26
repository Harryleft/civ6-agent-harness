import asyncio

import pytest

from civ_api import GameState, lua
from test_air_defence import AirDefenseTurn
from test_aircraft_carrier import carrier_roster
from test_end_turn import clock


class CarrierTurn(AirDefenseTurn):
    def __init__(self, event, after, before=""):
        super().__init__(event)
        self.roster = carrier_roster()
        self.roster.lua.execute("unit.GetAirUnits=function() return true,{fighter,other} end;" + before)
        self.after = after

    async def execute_write(self, source):
        if source == lua.build_units_query():
            if self.turn == 58:
                self.roster.lua.execute(self.after)
            return await self.roster.execute_write(source)
        return await super().execute_write(source)


def test_lost_carrier_preserves_independent_aircraft_outcomes_after_reply_loss(clock):
    conn = CarrierTurn("killed(0,131073);killed(0,196615)", """
cx=26
rescue=setmetatable({GetID=function() return 262145 end,
 GetAirUnits=function() return true,{fighter} end},{__index=unit})
roster={rescue,fighter}
""")
    state = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(state.end_turn())
    report = asyncio.run(state.end_turn())
    assert "UNIT_AIRCRAFT_CARRIER, id:131073) was killed in combat" in report
    assert "Deck at turn 57" in report, report
    assert "0:851974 present at (26,16), base carrier:262145" in report
    assert "0:196615 killed in combat" in report
    assert "causal link unknown" in report
    assert conn.native.lua.eval("requests") == 1


@pytest.mark.parametrize("event", [
    "killed(0,131073);killed(1,851974)",
    "killed(0,131073);killed(0,917510)",
    "killed(0,131073);seed=3;killed(0,851974);seed=-1896272000",
])
def test_reused_slot_or_unbound_death_does_not_prove_carrier_casualty(clock, event):
    conn = CarrierTurn(event, "roster={plane(917510,0)}")
    report = asyncio.run(GameState(conn).end_turn())
    assert "0:851974 absent, cause unknown" in report
    assert "0:196615 absent, cause unknown" in report
    assert "0:851974 killed" not in report


@pytest.mark.parametrize("event", [
    "Events.LocalPlayerChanged.Fire();killed(0,131073);killed(0,851974)",
    "killed(0,131073);killed(0,851974);Events.LocalPlayerChanged.Fire()",
])
def test_invalidated_turn_cannot_identify_carrier_or_deck_casualties(clock, event):
    report = asyncio.run(GameState(CarrierTurn(event, "roster={}")).end_turn())
    assert "killed in combat" not in report
    assert "0:851974 absent, cause unknown" in report


def test_surviving_plane_needs_base_evidence_and_local_owner(clock):
    conn = CarrierTurn("killed(1,131073)", "roster={fighter,other};Units.GetUnitsInPlot=function() return {} end",
                       "unit.GetAirUnits=function() return true,{fighter,plane(196615,1)} end")
    report = asyncio.run(GameState(conn).end_turn())
    assert "UNIT_AIRCRAFT_CARRIER, id:131073) no longer appears" in report
    assert "0:851974 present at (20,16), base unknown" in report
    assert "1:196615 outcome unknown" in report
    assert "0:196615 present" not in report


@pytest.mark.parametrize("manifest", ["return false,nil", "error('no roster')"])
def test_nearby_aircraft_without_manifest_have_no_carrier_history(clock, manifest):
    conn = CarrierTurn("killed(0,131073)", "roster={fighter,other}",
                       "unit.GetAirUnits=function() " + manifest + " end")
    report = asyncio.run(GameState(conn).end_turn())
    assert "UNIT_AIRCRAFT_CARRIER, id:131073) was killed in combat" in report
    assert "Deck at turn" not in report


@pytest.mark.parametrize("kind,after,expected", [
    ("FORCED_REBASE", "roster={fighter};cx=23;Units.GetUnitsInPlot=function() return {} end",
     "0:851974 present at (23,16), base unknown, forced rebase reported"),
    ("BASE_OVERRUN", "roster={}", "0:851974 absent, base overrun notice reports destruction"),
])
def test_aircraft_notices_require_original_deck_identity_and_matching_outcome(clock, kind, after, expected):
    report = asyncio.run(GameState(air_notice(kind, after)).end_turn())
    assert expected in report, report


def air_notice(kind, after, target="0,851974,1", turn=58, valid="true", player=0):
    from test_notification_details import NotificationConn

    notice = NotificationConn()
    notice.lua.execute(f"""
PlayerComponentTypes={{UNIT=1}}
Game.GetLocalPlayer=function() return {player} end
entry.GetTypeName=function() return 'NOTIFICATION_AIRCRAFT_{kind}' end
entry.GetAddedTurn=function() return {turn} end
entry.IsTargetValid=function() return {valid} end
entry.GetTarget=function() return {target} end
entry.GetMessage=function() return 'Aircraft' end
entry.GetSummary=function() return 'Fighter' end
""")

    class NotifiedTurn(CarrierTurn):
        async def execute_write(self, source):
            if source == lua.build_notifications_query():
                return await notice.execute_write(source)
            return await super().execute_write(source)

    return NotifiedTurn("killed(0,131073)", after)


@pytest.mark.parametrize("options", [
    {"target": "1,851974,1", "player": 1},
    {"target": "1,851974,1"}, {"target": "0,917510,1"}, {"target": "0,851974,2"},
    {"valid": "false"}, {"turn": 57}, {"target": "error('missing')"},
])
def test_unbound_aircraft_notice_never_identifies_a_casualty(clock, options):
    report = asyncio.run(GameState(air_notice("BASE_OVERRUN", "roster={}", **options)).end_turn())
    assert "0:851974 absent, cause unknown" in report
    assert "base overrun notice reports destruction" not in report


@pytest.mark.parametrize("event,before,after", [
    ("killed(0,131073);killed(0,851974)", "", "roster={fighter}"),
    ("killed(0,131073)", "twin=setmetatable({GetID=function()return 262148 end},{__index=unit});roster[4]=twin", "roster={fighter}"),
])
def test_conflicting_death_or_duplicate_decks_do_not_establish_survival(clock, event, before, after):
    report = asyncio.run(GameState(CarrierTurn(event, after, before)).end_turn())
    assert "0:851974 outcome unknown" in report
    assert "0:851974 present" not in report


def test_multiple_new_decks_do_not_prove_a_specific_destination(clock):
    conn = CarrierTurn("killed(0,131073)", """
function host(id)
 return setmetatable({GetID=function() return id end,GetAirUnits=function() return true,{fighter} end},{__index=unit})
end
roster={host(262145),host(262148),fighter}
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert "0:851974 present at (20,16), base unknown" in report


@pytest.mark.parametrize("kind,after", [
    ("BASE_OVERRUN", "roster={fighter}"),
    ("FORCED_REBASE", "roster={}"),
])
def test_notices_inconsistent_with_next_roster_do_not_supply_aircraft_fate(clock, kind, after):
    report = asyncio.run(GameState(air_notice(kind, after)).end_turn())
    assert "Deck at turn 57" in report
    assert "forced rebase reported" not in report
    assert "base overrun notice reports destruction" not in report.lower()
