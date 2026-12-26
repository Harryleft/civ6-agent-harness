"""Air defense in the roster, visible threats and between-turn reports."""
import asyncio

import pytest

from civ_api import GameState, lua, narrate, observation_changes
from test_decision_context import read, response
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_end_turn import GameStateConn, clock, unit_frame
from test_turn_reopened import ReopenedConn


def sam_pair():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_MOBILE_SAM';unitInfo.FormationClass='FORMATION_CLASS_SUPPORT'
unitInfo.Combat=0;unitInfo.RangedCombat=0;unitInfo.AntiAirCombat=91
GameInfo.Units[2]=unitInfo
enemy.GetCombat=function() return 0 end
enemy.GetRangedCombat=function() return 0 end
unit.GetAntiAirCombat=function() return 103 end
enemy.GetAntiAirCombat=function() return 97 end
Players[2].IsMajor=function()return true end
PlayerConfigurations[2]={GetCivilizationShortDescription=function()return 'Other' end}
""")
    return conn


def test_native_air_defense_is_distinct_from_base_and_offensive_strength():
    conn = sam_pair()
    state = state_for(conn)
    own, = asyncio.run(state.get_units())
    threat, = asyncio.run(state.get_threat_scan())
    assert own.targets == [] and threat.combat_strength == threat.ranged_strength == 0
    assert (own.anti_air_strength, own.base_anti_air_strength) == (103, 91)
    assert (threat.anti_air_strength, threat.base_anti_air_strength) == (97, 91)
    for compact in (True, False):
        report = narrate.narrate_units([own], [threat], compact=compact)
        assert "AA:103" in report and "AA:97" in report and report.count("base AA:91") == 2
    assert asyncio.run(state.attack_unit(1245192, 19, 16)).startswith("Error:")
    assert not conn.operations


@pytest.mark.parametrize("getter,expected", [("return 0", 0), ("error('unavailable')", None), ("return -1", None)])
def test_spent_movement_does_not_decide_defense_and_unknown_is_not_zero(getter, expected):
    conn = sam_pair()
    conn.lua.execute(f"moves=0;unit.GetAntiAirCombat=function() {getter} end;enemy.GetAntiAirCombat=unit.GetAntiAirCombat")
    state = GameState(conn)
    own, = asyncio.run(state.get_units())
    enemy, = asyncio.run(state.get_threat_scan())
    assert own.anti_air_strength == enemy.anti_air_strength == expected
    report = narrate.narrate_units([own], [enemy])
    assert report.count("AA:unknown" if expected is None else "AA:0") == 2
    assert report.count("base AA:91") == 2


def test_native_only_anti_air_threat_is_reported_only_while_visible():
    conn = sam_pair()
    conn.lua.execute("""
unitInfo.AntiAirCombat=nil;reads=0
enemy.GetAntiAirCombat=function() reads=reads+1;return 97 end
""")
    state = GameState(conn)
    assert [t.unit_id for t in asyncio.run(state.get_threat_scan())] == [5111813]
    conn.lua.execute("PlayersVisibility[0].IsUnitVisible=function()return false end")
    assert asyncio.run(state.get_threat_scan()) == []
    assert conn.lua.eval('reads') == 1


class AirDefenseTurn(ReopenedConn):
    def __init__(self, event, kind="UNIT_MOBILE_SAM"):
        super().__init__()
        self.kind = kind
        self.event = event
        self.native.lua.execute("""
ComponentType={UNIT=7};CombatVisType={ANTI_AIR=5,INTERCEPTOR=4}
Events.CombatVisEnd={Add=function(f) combatEnd=f end,Remove=function(f) if combatEnd==f then combatEnd=nil end end}
GameInfo.Units={[8]={AntiAirCombat=91}}
unit.GetType=function()return 8 end
Events.UnitKilledInCombat={Add=function(f) killed=f end,Remove=function() killed=nil end}
aa={playerID=0,componentType=7,componentID=262146}
function combat(data) if combatEnd then combatEnd(data) end end
""")

        self.native.lua.globals().GameInfo.Units[8].UnitType = kind

    async def execute_write(self, source):
        if source == lua.build_units_query():
            if self.turn == 58 and self.native.lua.eval("gone"):
                return unit_frame([])
            return unit_frame([["UNIT", 262146, 2, "Battery", self.kind, 35, 18, 0, 3,
                                100, 100, 0, 0, 0, [], False, False, "", 0, [], "", False, None, "", None, 91]])
        if "ACTION_ENDTURN" in source:
            rows = self.run_native(source)
            self.native.lua.execute("Events.LocalPlayerTurnEnd.Fire()")
            self.native.lua.execute(self.event)
            self.turn += 1
            self.native.lua.execute("turn=58;Events.LocalPlayerTurnBegin.Fire()")
            if self.send_error:
                raise self.send_error
            return rows
        if "COMBAT_DEATH|" in source:
            return self.run_native(source)
        return await GameStateConn.execute_write(self, source)


def test_interturn_anti_air_participation_is_observed_once_without_claiming_damage(clock):
    conn = AirDefenseTurn("combat({[5]=aa});combat({[5]=aa})")
    state = GameState(conn)
    conn.send_error = ConnectionError("lost reply")
    assert "result unknown" in asyncio.run(state.end_turn())
    report = asyncio.run(state.end_turn())
    assert report.count("UNIT_MOBILE_SAM, id:262146") == 1, report
    assert "anti-air defense" in report and "damage unknown" in report
    assert conn.native.lua.eval("requests==1 and combatEnd==nil")


@pytest.mark.parametrize("event", [
    "combat({[4]=aa})", "aa.playerID=1;combat({[5]=aa})", "aa.componentID=327682;combat({[5]=aa})",
    "aa.componentType=1;combat({[5]=aa})", "seed=9;combat({[5]=aa});seed=-1896272000",
    "CombatVisType.INTERCEPTOR=5;combat({[5]=aa})", "turn=59;combat({[5]=aa})", "combat(nil)", "combat({[5]=aa});__civmcpProduction.token='other'",
    "GameInfo.Units[8].UnitType='UNIT_ANTIAIR_GUN';combat({[5]=aa})",
    "unit.id=327682;combat({[5]=aa})", "combat({[5]=aa});Events.LocalPlayerChanged.Fire()",
])
def test_interturn_defense_ignores_unbound_or_fighter_only_events(event, clock):
    conn = AirDefenseTurn(event)
    report = asyncio.run(GameState(conn).end_turn())
    assert "Turn 57 -> 58" in report and "anti-air defense" not in report
    assert conn.native.lua.eval("requests==1")


@pytest.mark.parametrize("loss,expected", [("", "cause unknown"), ("killed(0,262146)", "killed in combat")])
def test_defense_participation_is_independent_of_the_missing_units_fate(loss, expected, clock):
    conn = AirDefenseTurn("combat({[5]=aa});gone=true;" + loss)
    report = asyncio.run(GameState(conn).end_turn())
    assert "participated in anti-air defense" in report and expected in report


def test_truncated_air_defense_receipt_does_not_discard_independent_combat_death(clock):
    class BrokenAirReceipt(AirDefenseTurn):
        async def execute_write(self, source):
            rows = await super().execute_write(source)
            return [row.rsplit("|", 1)[0] if row.startswith("AIR_DEFENSE|") else row for row in rows]

    conn = BrokenAirReceipt("combat({[5]=aa});gone=true;killed(0,262146)")
    report = asyncio.run(GameState(conn).end_turn())
    assert "killed in combat" in report and "participated in anti-air defense" not in report


def test_gun_cover_uses_current_ability_ids_even_with_unknown_strengths():
    conn = sam_pair()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_ANTIAIR_GUN';unitInfo.AntiAirCombat=nil;unit.GetAntiAirCombat=nil
GameInfo.UnitAbilities={[0]={UnitAbilityType='ABILITY_ANTI_AIR_COVER'},[7]={UnitAbilityType='ABILITY_OTHER'}}
unit.GetAbility=function() return {GetAbilities=function() return abilities end} end
""")
    state = GameState(conn)
    for values, listed in [("{0,7}", True), ("{7}", False), ("{99}", None), ("nil", None)]:
        conn.lua.execute("abilities=" + values)
        gun, = asyncio.run(state.get_units())
        assert gun.air_cover_listed is listed and gun.anti_air_strength is None
        assert not gun.targets
        if listed:
            assert "air cover listed:yes" in narrate.narrate_units([gun])


def test_missile_cruiser_current_defense_visible_and_tracked_after_firing():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_MISSILE_CRUISER';unitInfo.Domain='DOMAIN_SEA'
unitInfo.AntiAirCombat=110;attacks=0
unit.GetAntiAirCombat=function() return aa end
""")
    state = GameState(conn)

    def decision(value):
        conn.lua.globals().aa = value
        ship, = asyncio.run(state.get_units())
        assert ship.anti_air_strength == value and not ship.targets
        for compact in (True, False):
            text = narrate.narrate_units([ship], compact=compact)
            assert f"current AA:{value}" in text and "base AA:110" in text
        rows = [r for r in conn.rows if r.startswith("UNITS_JSON|")]
        return read(response({"units": rows}), view="structured")[0]

    before, after = decision(112), decision(115)
    after["identity"]["turn"] += 1
    for section in ("overview", "victory"):
        after["sections"][section]["data"]["turn"] += 1
    assert observation_changes(before, after)["units"]["changed"]["1245192"] == {"anti_air_strength": [112, 115]}


def raid(event, kind="UNIT_ANTIAIR_GUN"):
    conn = AirDefenseTurn(event, kind)
    conn.native.lua.execute("""
CombatVisType.ATTACKER=1;CombatVisType.DEFENDER=2
Events.CombatVisBegin={Add=function(f) onBegin=f end,Remove=function() onBegin=nil end}
Events.UnitDamageChanged={Add=function(f) onDamage=f end,Remove=function() onDamage=nil end}
function begin(data) if onBegin then onBegin(data) end end
function damage(...) if onDamage then onDamage(...) end end
GameInfo.Units[9]={UnitType="UNIT_BOMBER",Domain="DOMAIN_AIR"}
plane={GetType=function()return 9 end,GetOwner=function() return 2 end,
 GetID=function() return 589832 end,GetMaxDamage=function()return 100 end,
 GetX=function()return 34 end,GetY=function()return 18 end}
local lookup=UnitManager.GetUnit
UnitManager.GetUnit=function(owner,id)
 if owner==2 and id==8 then return plane end
 return lookup(owner,id)
end
PlayersVisibility={[0]={IsUnitVisible=function(_,u)return u==plane and not hidden end,IsVisible=function() return true end}}
attacker={playerID=2,componentType=7,componentID=589832}
fighter={playerID=0,componentType=7,componentID=327689}
strike={[1]=attacker,[5]=aa}
function hit() damage(2,589832,57,21) end
function down() killed(2,589832,0,262146);plane=nil end
""")
    return conn


@pytest.mark.parametrize("kind", ["UNIT_ANTIAIR_GUN", "UNIT_MOBILE_SAM", "UNIT_MISSILE_CRUISER"])
def test_anti_air_results_require_separate_damage_and_kill_evidence(kind, clock):
    conn = raid("begin(strike);hit();hit();down();combat(strike);combat(strike)", kind)
    conn.send_error = ConnectionError("lost reply")
    state = GameState(conn)
    assert "result unknown" in asyncio.run(state.end_turn())
    report = asyncio.run(state.end_turn())
    assert kind in report and report.count("Incoming aircraft") == 1, report
    assert "took 36 damage" in report and "source unknown" in report
    assert "shot down by this unit" in report
    assert conn.native.lua.eval("requests==1 and onBegin==nil and onDamage==nil and combatEnd==nil")


@pytest.mark.parametrize("event", [
    "strike[4]=fighter;begin(strike);hit();killed(2,589832,0,327689);plane=nil;combat(strike)",
    "begin(strike);hit();killed(2,589832,0,327682);plane=nil;combat(strike)",
    "begin(strike);hit();killed(2,589832,1,262146);plane=nil;combat(strike)",
    "begin(strike);hit();killed(2,589832,0,262146);combat(strike)",
    "begin(strike);hit();killed(2,589832,0,327689);down();combat(strike)",
    "begin(strike);hit();combat(strike);down()",
])
def test_aircraft_damage_is_not_credit_for_a_kill(event, clock):
    report = asyncio.run(GameState(raid(event)).end_turn())
    assert "took 36 damage" in report and "source unknown" in report, report
    assert "shot down" not in report


def test_anti_air_kill_can_be_witnessed_without_a_damage_value(clock):
    report = asyncio.run(GameState(raid("begin(strike);down();combat(strike)")).end_turn())
    assert "shot down by this unit" in report and "damage unknown" in report


@pytest.mark.parametrize("event", [
    "begin(strike);damage(2,655368,57,21);killed(2,655368,0,262146);combat(strike)",
    "begin(strike);hit();attacker.componentID=655368;down();combat(strike)",
    "hidden=true;begin(strike);hit();down();combat(strike)",
    "begin(strike);hidden=true;hit();combat(strike)",
    "GameInfo.Units[9].Domain='DOMAIN_LAND';begin(strike);hit();down();combat(strike)",
    "begin(strike);hit();damage(2,589832,60,57);combat(strike)",
    "begin(strike);damage(2,589832,21,57);combat(strike)",
    "begin(strike);damage(2,589832,125,32);combat(strike)",
    "begin(strike);begin(strike);hit();down();combat(strike);combat(strike)",
    "begin(strike);seed=99;hit();down();seed=-1896272000;combat(strike)",
    "hit();combat(strike);down()",
])
def test_unbound_air_events_prove_only_participation(event, clock):
    report = asyncio.run(GameState(raid(event)).end_turn())
    assert "participated in anti-air defense" in report and "damage unknown" in report
    assert "Incoming aircraft" not in report and "shot down" not in report


@pytest.mark.parametrize("event", [
    "begin(strike);hit();down();combat(strike);killed(2,589832,0,327689)",
    "killed(2,589832,0,327689);begin(strike);hit();down();combat(strike)",
])
def test_conflicting_kill_receipt_withholds_credit_but_preserves_damage(clock, event):
    conn = raid(event)
    report = asyncio.run(GameState(conn).end_turn())
    assert "took 36 damage" in report and "shot down" not in report


def test_distinct_damage_steps_survive_repeated_playback_without_counting_replays(clock):
    conn = raid("""
begin(strike);hit();combat(strike)
begin(strike);hit();combat(strike)
begin(strike);damage(2,589832,93,57);combat(strike)
""")
    report = asyncio.run(GameState(conn).end_turn())
    assert report.count("took 36 damage") == 2, report
    assert "shot down" not in report


def test_result_without_matching_participation_cannot_claim_a_kill(clock):
    conn = raid("begin(strike);hit();down();combat(strike)")
    conn.kind = "UNIT_MOBILE_SAM"
    report = asyncio.run(GameState(conn).end_turn())
    assert "anti-air defense" not in report and "shot down" not in report


@pytest.mark.parametrize("victim,killer,credited", [(2, 0, True), (3, 0, False), (2, 1, False)])
def test_cruiser_self_defense_and_enemy_aircraft_with_same_full_id(victim, killer, credited, clock):
    conn = raid(f"""
GameInfo.Units[8].Domain='DOMAIN_SEA'
GameInfo.Units[8].FormationClass='FORMATION_CLASS_NAVAL'
attacker.componentID=aa.componentID
plane.GetID=function() return aa.componentID end
local lookup=UnitManager.GetUnit
UnitManager.GetUnit=function(owner,index)
 if owner==2 and index==2 then return plane end
 return lookup(owner,index)
end
strike[2]=aa
begin(strike)
damage(0,262146,18,1)
damage(2,262146,39,12)
killed({victim},262146,{killer},262146)
plane=nil
combat(strike)
""", "UNIT_MISSILE_CRUISER")
    report = asyncio.run(GameState(conn).end_turn())
    assert "This ship was also the defender" in report
    assert "Incoming aircraft (player 2, id:262146) took 27 damage" in report
    assert ("shot down by this unit" in report) is credited
