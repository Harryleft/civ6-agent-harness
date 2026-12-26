import asyncio

import pytest

from civ_api import GameState, lua as lq
from test_end_turn import GameStateConn, clock as clock, unit_frame
from test_end_turn_native import NativeTurn
from test_units_json_wire import unit_row


pytestmark = pytest.mark.usefixtures("clock")


class EngineerTurn(GameStateConn):
    def __init__(self, change):
        super().__init__()
        self.native = NativeTurn()
        self.native.lua.execute("""
turn=50
function event()
 local listeners={}
 return {Add=function(f)listeners[f]=true end,Remove=function(f)listeners[f]=nil end,
 Fire=function(...)for f in pairs(listeners)do f(...)end end}
end
Events={UnitCaptured=event(),UnitKilledInCombat=event(),LocalPlayerTurnEnd=event(),LocalPlayerTurnBegin=event(),LocalPlayerChanged=event(),
 LocalPlayerTurnUnready=event(),NotificationAdded=event(),UnitTeleported=event()}
GameInfo={Units={[4]={UnitType='UNIT_GREAT_ENGINEER',CanRetreatWhenCaptured=true}},
 GreatPersonClasses={[3]={GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'}},
 GreatPersonIndividuals={[0]={Name='Engineer',GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'},
 [1]={Name='Engineer',GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'}}}
city={GetOwner=function()return 0 end,GetID=function()return 196609 end,
 GetX=function()return 12 end,GetY=function()return 9 end}
CityManager={GetCityAt=function(x,y)if x==12 and y==9 then return city end end}
unit=makeUnit(131073,20,16,0)
units={unit}
individual,charges,owner=0,2,0
unit.GetType=function()return 4 end
unit.GetOwner=function()return owner end
unit.GetName=function()return 'Engineer' end
unit.GetGreatPerson=function()return {GetClass=function()return 3 end,GetIndividual=function()return individual end,
 GetActionCharges=function()return charges end}end
UnitManager.GetUnit=function(p,i)if p==0 and i==1 then return units[1] end end
local roster=Players[0]:GetUnits()
roster.FindID=function(_,id)for _,u in ipairs(units)do if u:GetID()==id then return u end end end
Players[0].GetUnits=function()return roster end
Locale={Lookup=function(k,name)if k=='LOC_NOTIFICATION_UNIT_RETREAT_FROM_OCCUPATION' then return 'Retreat '..name end;return k end}
PlayerComponentTypes={UNIT=9}
notice={GetTarget=function()return 0,131073,9 end,IsTargetValid=function()return true end,
 GetAddedTurn=function()return 50 end,GetMessage=function()return 'Retreat Engineer' end}
NotificationManager.Find=function(p,i)if p==0 and i==8 then return notice end end
""")
        self.change = change

    async def run_request(self, lua):
        self.native.rows.clear()
        self.native.lua.execute(lua)
        return [line for line in self.native.rows if line != "---END---"]

    async def execute_write(self, lua):
        if lua == lq.build_units_query():
            native = self.native.lua
            if not native.eval("units[1] and unit:GetOwner()==0"):
                return unit_frame([])
            row = unit_row(False)
            uid = native.eval("unit:GetID()")
            row[1:7] = [uid, uid % 65536, "Engineer", native.eval("GameInfo.Units[4].UnitType"),
                        native.eval("unit:GetX()"), native.eval("unit:GetY()")]
            charges = native.eval("charges")
            return unit_frame([row + [charges if charges is not None and charges >= 0 else None]])
        if "ACTION_ENDTURN" in lua or "CAPTURED|" in lua:
            self.calls.append(lua)
            rows = await self.run_request(lua)
            if "END_TURN|SUBMITTED" in rows:
                self.native.lua.execute("""
Events.LocalPlayerTurnEnd.Fire()
unit.GetX=function()return 12 end
unit.GetY=function()return 9 end
""" + self.change + """
turn=51
Events.LocalPlayerTurnBegin.Fire()
""")
                self.turn = 51
            return rows
        return await super().execute_write(lua)


def advance(change):
    conn = EngineerTurn(change)
    report = asyncio.run(GameState(conn).end_turn())
    assert "Turn 50 -> 51" in report, report
    assert conn.native.lua.eval("requests") == 1
    return report


def test_same_engineer_relocated_with_targeted_notice_and_teleport():
    report = advance("Events.NotificationAdded.Fire(0,8);Events.UnitTeleported.Fire(0,131073,12,9)")
    assert "Great Engineer id:131073 individual:0 (20,16)->(12,9)" in report
    assert "activation charges:2->2" in report and "own city:196609" in report
    assert "occupation retreat notice" in report and "teleport destination verified" in report


@pytest.mark.parametrize("change", [
    "", "notice.GetTarget=function()return 0,196609,9 end;Events.NotificationAdded.Fire(0,8)",
    "notice.GetAddedTurn=function()return 49 end;Events.NotificationAdded.Fire(0,8)",
    "notice.GetMessage=function()return 'Other' end;Events.NotificationAdded.Fire(0,8)",
    "Events.UnitTeleported.Fire(0,131073,14,8)", "Events.UnitTeleported.Fire(1,131073,12,9)",
])
def test_position_change_does_not_identify_retreat_or_teleport(change):
    report = advance(change)
    assert "individual:0 (20,16)->(12,9)" in report and "cause unknown" in report
    assert "occupation retreat notice" not in report and "teleport destination verified" not in report


@pytest.mark.parametrize("change", [
    "Events.UnitKilledInCombat.Fire(0,131073)", "core_busy=true",
    "unit.GetX=function()return 20 end;unit.GetY=function()return 16 end",
    "individual=1", "owner=1", "units={}", "unit.GetID=function()return 196609 end",
    "Events.LocalPlayerChanged.Fire()", "GameInfo.Units[4].UnitType='UNIT_GREAT_MERCHANT'",
    "UnitManager.GetUnit=function()return nil end", "Players[0]:GetUnits().FindID=function()return nil end",
])
def test_unbound_or_replaced_engineer_is_never_reidentified(change):
    report = advance("Events.NotificationAdded.Fire(0,8);Events.UnitTeleported.Fire(0,131073,12,9);" + change)
    assert "individual:0" not in report and "occupation retreat notice" not in report


@pytest.mark.parametrize("change,expected", [("charges=0","2->0"), ("charges=nil","2->unknown"),
                                              ("charges=-1","2->unknown"), ("charges=1","2->1")])
def test_charges_are_read_again_instead_of_assuming_conservation(change, expected):
    report = advance(change)
    assert f"activation charges:{expected}" in report and "GP_ACTIVATED" not in report


@pytest.mark.parametrize("change", [
    "city=nil", "city.GetOwner=function()return 1 end", "city.GetX=function()return 11 end",
])
def test_city_requires_actual_owned_center_at_current_coordinates(change):
    report = advance(change)
    assert "individual:0 (20,16)->(12,9)" in report and "own city:" not in report


def test_capture_does_not_replace_current_owner_or_prove_retreat():
    report = advance("Events.UnitCaptured.Fire(0,131073,0,1)")
    assert "individual:0 (20,16)->(12,9)" in report and "capture event" in report
    assert "cause unknown" in report and "occupation retreat notice" not in report


def test_teleport_even_to_owned_city_does_not_prove_a_retreat():
    report = advance("Events.UnitTeleported.Fire(0,131073,12,9)")
    assert "teleport destination verified" in report and "own city:196609" in report
    assert "cause unknown" in report and "occupation retreat notice" not in report


def test_changed_scope_during_events_is_not_attribution():
    report = advance("seed=2;Events.UnitTeleported.Fire(0,131073,12,9);Events.NotificationAdded.Fire(0,8);seed=1")
    assert "cause unknown" in report and "teleport destination verified" not in report


@pytest.mark.parametrize("change,visible", [
    ("", True), ("mapSeen=false", False), ("unitSeen=false", False), ("war=false", False),
    ("enemy.GetX=function()return 21 end", False), ("enemy.IsDelayedDeath=function()return true end", False),
])
def test_enemy_at_origin_is_observed_independently_of_cause(change, visible):
    report = advance("""
mapSeen,unitSeen,war=true,true,true
enemy=makeUnit(5308428,20,16,0)
enemy.GetOwner=function()return 1 end
enemy.IsDelayedDeath=function()return false end
PlayersVisibility={[0]={IsVisible=function(_,x,y)return mapSeen and x==20 and y==16 end,
 IsUnitVisible=function(_,u)return unitSeen and u==enemy end}}
Map.GetPlot=makePlot
Units={GetUnitsInPlot=function()return {enemy}end}
Players[0].GetDiplomacy=function()return {IsAtWarWith=function(_,player)return war and player==1 end}end
""" + change)
    assert ("visible enemy at origin:1/5308428" in report) is visible
    assert "cause unknown" in report and "own city:196609" in report


def test_reusing_index_without_matching_full_id_is_not_relocation():
    report = advance("""
local replacement=makeUnit(196609,12,9,0)
setmetatable(replacement,{__index=unit})
UnitManager.GetUnit=function()return replacement end
""")
    assert "Great Engineer id:" not in report


def test_conflicting_teleport_destinations_do_not_attest_landing():
    report = advance("Events.UnitTeleported.Fire(0,131073,16,7);Events.UnitTeleported.Fire(0,131073,12,9)")
    assert "individual:0 (20,16)->(12,9)" in report and "teleport destination verified" not in report


def test_lost_reply_only_reads_the_original_interturn_observation():
    conn = EngineerTurn("Events.UnitTeleported.Fire(0,131073,12,9)")
    send = conn.execute_write

    async def lose_receipt(code):
        rows = await send(code)
        if "END_TURN|SUBMITTED" in rows:
            raise ConnectionError("lost end turn receipt")
        return rows

    conn.execute_write = lose_receipt
    state = GameState(conn)
    assert "unknown" in asyncio.run(state.end_turn()).lower()
    report = asyncio.run(state.end_turn())
    assert "individual:0 (20,16)->(12,9)" in report and "activation charges:2->2" in report
    assert conn.native.lua.eval("requests") == 1


def test_relocation_is_emitted_in_the_readback_request():
    from civ_api import GameConnection
    from fake_tuner import FakeWriter, frame, make_reader

    async def scenario():
        conn = EngineerTurn("Events.UnitTeleported.Fire(0,131073,12,9)")
        reader = make_reader()

        class Wire(FakeWriter):
            def write(self, data):
                super().write(data)
                tag, request = self.messages()[-1]
                conn.native.rows.clear()
                conn.native.lua.execute(request.split(":", 2)[2])
                for line in conn.native.rows:
                    reader.feed_data(frame(tag, "O\x00Game: " + line))

        wire = GameConnection()
        wire._reader, wire._writer = reader, Wire()
        conn.run_request = lambda lua: wire._locked_execute(1, lua, 1)
        report = await GameState(conn).end_turn()
        assert wire.send_attempts == 2 and conn.native.lua.eval("requests") == 1
        assert report.count("Great Engineer id:131073 individual:0 (20,16)->(12,9)") == 1, report
        assert "activation charges:2->2" in report and "teleport destination verified" in report

    asyncio.run(scenario())
