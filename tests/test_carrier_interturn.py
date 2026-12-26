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


def defending_carrier(event="sink()", after="roster={}", before=""):
    conn = CarrierTurn(event, after, before)
    conn.native.lua.execute("""
unit.id=131073
unit.GetX=function() return 20 end
unit.GetY=function() return 16 end
unit.GetDamage=function() return 0 end
unit.GetMaxDamage=function() return 100 end
GameInfo.Units[8]={UnitType="UNIT_AIRCRAFT_CARRIER",Domain="DOMAIN_SEA",FormationClass="FORMATION_CLASS_NAVAL"}
local function plane(id)
 return {GetOwner=function() return 0 end,GetID=function() return id end}
end
unit.GetAirUnits=function() return true,{plane(851974),plane(196615)} end
CombatVisType.ATTACKER=0
CombatVisType.DEFENDER=1
CombatResultParameters={ATTACKER="a",DEFENDER="b",ID="id",MAX_HIT_POINTS="max",FINAL_DAMAGE_TO="final"}
for _,name in ipairs({"Combat","CombatVisBegin","UnitMoved","UnitTeleported","UnitRemovedFromMap","UnitDamageChanged","NotificationAdded"}) do
 local ev={Fire=function() end}
 ev.Add=function(cb) ev.Fire=cb end
 ev.Remove=function(cb) if ev.Fire==cb then ev.Fire=function() end end end
 Events[name]=ev
end
result={a={id={player=2,id=5111813,type=7}},b={id={player=0,id=131073,type=7},final=109,max=100}}
vis={[0]={playerID=2,componentID=5111813,componentType=7},[1]={playerID=0,componentID=131073,componentType=7},x=20,y=16}
function removeDeck()
 Events.UnitRemovedFromMap.Fire(0,851974)
 Events.UnitRemovedFromMap.Fire(0,196615)
end
function sink()
 Events.Combat.Fire(result)
 Events.CombatVisBegin.Fire(vis)
 Events.UnitDamageChanged.Fire(0,131073,100,0,100)
 removeDeck()
 Events.UnitRemovedFromMap.Fire(0,131073)
 UnitManager.GetUnit=function() end
 killed(0,131073,2,5111813)
 combat({[0]=vis[0],[1]=vis[1],x=-9999,y=-9999})
end
""")
    return conn


def test_defending_carrier_links_only_deck_removals_in_its_own_fatal_battle(clock):
    conn = defending_carrier()
    state = GameState(conn)
    conn.send_error = ConnectionError("lost acknowledgement")
    assert "result unknown" in asyncio.run(state.end_turn())
    report = asyncio.run(state.end_turn())
    assert "0:851974 removed_with_carrier" in report, report
    assert "0:196615 removed_with_carrier" in report
    assert "cause unknown" not in report and "causal link unknown" not in report
    assert conn.native.lua.eval("requests") == 1


@pytest.mark.parametrize("event", [
    "result.a.id.id=5177349;sink()",
    "result.b.id.player=2;sink()",
    "vis[1].componentID=196609;sink()",
    "vis.x=21;sink()",
    "result.b.final=99;sink()",
    "local fire=killed;killed=function() fire(0,131073,2,5177349) end;sink()",
    "local run=removeDeck;removeDeck=function() run();Events.UnitRemovedFromMap.Fire(2,2) end;sink()",
    "local run=removeDeck;removeDeck=function() Events.Combat.Fire(result);run() end;sink()",
    "local run=removeDeck;removeDeck=function() end;sink();run()",
    "local run=combat;combat=function(data) data[0].playerID=3;run(data) end;sink()",
    "Events.LocalPlayerChanged.Fire();sink()",
    "Events.UnitMoved.Fire(0,131073);sink()",
])
def test_interturn_deck_removal_rejects_incomplete_or_conflicting_battle(clock, event):
    report = asyncio.run(GameState(defending_carrier(event)).end_turn())
    assert "removed_with_carrier" not in report and "was removed with carrier" not in report


@pytest.mark.parametrize("event,after", [
    ("Events.UnitOperationAdded.Fire(0,851974);sink()", "roster={}"),
    ("Events.UnitTeleported.Fire(0,851974);sink()", "roster={}"),
    ("sink();killed(0,851974,2,1234)", "roster={}"),
    ("sink()", "roster={plane(917510,0)}"),
    ("sink()", "roster={fighter};Units.GetUnitsInPlot=function() return {} end"),
])
def test_defending_carrier_checks_each_plane_independently(clock, event, after):
    report = asyncio.run(GameState(defending_carrier(event, after)).end_turn())
    assert "0:851974 removed_with_carrier" not in report
    assert "0:196615 removed_with_carrier" in report, report


@pytest.mark.parametrize("kind,after,expected", [
    ("FORCED_REBASE", "roster={fighter};cx=26;Units.GetUnitsInPlot=function() return {} end",
     "0:851974 present at (26,16), base unknown, forced rebase reported"),
    ("BASE_OVERRUN", "roster={}", "0:851974 absent, base overrun notice reports destruction"),
])
def test_original_turn_notification_requires_delivery_and_matching_target(clock, kind, after, expected):
    conn = defending_carrier("sink();Events.NotificationAdded.Fire(0,17)", after)
    conn.native.lua.execute(f"""
PlayerComponentTypes={{UNIT=1}}
NotificationManager.Find=function(_,id)
 assert(id==17)
 return {{GetTypeName=function() return "NOTIFICATION_AIRCRAFT_{kind}" end,
  GetAddedTurn=function() return 57 end, IsTargetValid=function() return true end,
  GetTarget=function() return 0,851974,1 end}}
end
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert expected in report, report
    assert "0:851974 removed_with_carrier" not in report
    assert "0:196615 removed_with_carrier" in report


def test_interturn_other_battles_do_not_claim_or_erase_the_deck(clock):
    conn = defending_carrier("""
local other={a={id={player=1,id=17,type=7}},b={id={player=3,id=131073,type=7},final=110,max=100}}
local otherVis={[0]={playerID=1,componentID=17,componentType=7},[1]={playerID=3,componentID=131073,componentType=7}}
Events.Combat.Fire(other)
Events.Combat.Fire(other)
local finish=combat
combat=function(data)
 Events.Combat.Fire(other)
 Events.CombatVisBegin.Fire(otherVis)
 finish(otherVis)
 finish(data)
end
sink()
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert "0:851974 removed_with_carrier" in report, report
    assert "0:196615 removed_with_carrier" in report


def test_defending_ship_needs_preflight_and_snapshot_agreement(clock):
    conn = defending_carrier()
    conn.native.lua.execute("unit.GetAirUnits=function() return false,{} end")
    report = asyncio.run(GameState(conn).end_turn())
    assert "removed_with_carrier" not in report and "causal link unknown" in report


def test_interturn_nonfatal_hit_before_fatal_battle_tracks_current_damage(clock):
    conn = defending_carrier("""
result.b.final=18
Events.Combat.Fire(result)
Events.CombatVisBegin.Fire(vis)
Events.UnitDamageChanged.Fire(0,131073,18,0,100)
combat(vis)
result.b.final=109
local fire=Events.UnitDamageChanged.Fire
Events.UnitDamageChanged.Fire=function() fire(0,131073,100,18,100) end
sink()
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert "0:851974 removed_with_carrier" in report


@pytest.mark.parametrize("change", [
    "noticeTurn=56", "noticeTurn=58", "valid=false", "targetOwner=1", "target=917510", "kind=2",
])
def test_interturn_aircraft_notices_reject_stale_or_wrong_target(clock, change):
    conn = defending_carrier("sink();Events.NotificationAdded.Fire(0,17)")
    conn.native.lua.execute("""
PlayerComponentTypes={UNIT=1}
noticeTurn,valid,targetOwner,target,kind=57,true,0,851974,1
NotificationManager.Find=function() return {
 GetTypeName=function() return "NOTIFICATION_AIRCRAFT_BASE_OVERRUN" end,
 GetAddedTurn=function() return noticeTurn end, IsTargetValid=function() return valid end,
 GetTarget=function() return targetOwner,target,kind end} end
""" + change)
    report = asyncio.run(GameState(conn).end_turn())
    assert "base overrun" not in report.lower() and "0:851974 removed_with_carrier" in report


def test_duplicate_manifest_during_turn_submission_cannot_link_aircraft(clock):
    conn = defending_carrier()
    conn.native.lua.execute("""
units[2]=setmetatable({GetID=function() return 131074 end},{__index=unit})
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert "removed_with_carrier" not in report


def test_one_plane_removed_during_enemy_ranged_attack_before_delayed_visual_end(clock):
    conn = defending_carrier("""
Events.Combat.Fire(result)
Events.CombatVisBegin.Fire(vis)
Events.UnitDamageChanged.Fire(0,131073,100,86,100)
Events.UnitRemovedFromMap.Fire(0,851974)
Events.UnitRemovedFromMap.Fire(0,131073)
killed(0,131073,2,5111813)
Events.UnitMoved.Fire(2,341,24,18)
combat({[0]=vis[0],[1]=vis[1],x=-9999,y=-9999})
""", "roster={other}", "damage=86;unit.GetAirUnits=function() return true,{fighter} end")
    conn.native.lua.execute("""
unit.GetDamage=function() return 86 end
local get=unit.GetAirUnits
unit.GetAirUnits=function() local ok,deck=get();return ok,{deck[1]} end
result.b.final=154
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert "0:851974 removed_with_carrier" in report and "0:196615" not in report
    assert "was removed with carrier 131073" in report and "cause unknown" not in report


def test_interturn_deck_receipts_are_emitted_in_the_readback_request(clock):
    from civ_api import GameConnection
    from fake_tuner import FakeWriter, frame, make_reader

    async def scenario():
        conn = defending_carrier()
        reader = make_reader()

        class Wire(FakeWriter):
            def write(self, data):
                super().write(data)
                tag, request = self.messages()[-1]
                for line in conn.run_native(request.split(":", 2)[2]):
                    reader.feed_data(frame(tag, "O\x00Game: " + line))

        wire = GameConnection()
        wire._reader, wire._writer = reader, Wire()
        original = conn.execute_write

        async def execute(source):
            if "ACTION_ENDTURN" in source:
                rows = await wire._locked_execute(1, source, 1)
                conn.native.lua.execute("Events.LocalPlayerTurnEnd.Fire();sink();turn=58;Events.LocalPlayerTurnBegin.Fire()")
                conn.turn = 58
                return rows
            if "COMBAT_DEATH|" in source:
                return await wire._locked_execute(1, source, 1)
            return await original(source)

        conn.execute_write = execute
        report = await GameState(conn).end_turn()
        assert wire.send_attempts == 2 and conn.native.lua.eval("requests") == 1
        assert "was killed in combat" in report and "0:851974 removed_with_carrier" in report, report

    asyncio.run(scenario())
