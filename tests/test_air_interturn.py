"""Local passive interception through Lua 5.1 and public turn reports."""
import asyncio

import pytest

from civ_api import GameState
from test_attack_mode_lua import CandidateAttackConn


def interception_world(turn):
    from test_turn_reopened import ReopenedConn

    game = ReopenedConn().native
    game.lua.globals().turn = turn
    game.lua.execute("""
seed=1;unit.id=1245192
ComponentType={UNIT=0}; CombatVisType={INTERCEPTOR=3,ANTI_AIR=4}
GameInfo.Units={[1]={UnitType="UNIT_BIPLANE",Domain="DOMAIN_AIR"}}
unit.GetType=function()return 1 end
Events.CombatVisEnd={Add=function(cb) combat=cb end,Remove=function() end}
""")
    return game


def test_interturn_interception_requires_local_unit_event_and_matching_turn():
    from civ_api import build_end_turn, build_interturn_receipts_query

    game = interception_world(78)
    world = ("CIVILIZATION_SUMERIA", 1, 0)
    game.lua.execute(build_end_turn(78, world, request_token="flight"))
    assert game.lua.eval("type(combat)") == "function"
    game.lua.execute("""
function observe(key,player,id,kind)
 combat({[key]={componentType=kind,playerID=player,componentID=id}})
end
Events.LocalPlayerTurnEnd.Fire()
observe(4,0,5,0); observe(3,1,6,0); observe(3,0,7,1)
seed=2;observe(3,0,8,0);seed=1
turn=80;observe(3,0,9,0);turn=79
observe(3,0,1245192,0);observe(3,0,1245192,0)
Events.LocalPlayerTurnBegin.Fire()
""")
    for token, expected in [("other", []), ("flight", ["INTERCEPTOR|flight|1245192|UNIT_BIPLANE"])]:
        game.rows.clear()
        game.lua.execute(build_interturn_receipts_query(token, world, 79))
        assert [r for r in game.rows if r.startswith("INTERCEPTOR|")] == expected


@pytest.mark.parametrize("interceptor,reported", [(1245192, True), (1310728, False)])
def test_turn_report_attributes_interception_only_to_original_aircraft(interceptor, reported):
    from civ_api import lua
    from test_end_turn import GameStateConn

    native = interception_world(50)
    plane = CandidateAttackConn()
    plane.lua.execute("unitInfo.UnitType='UNIT_BIPLANE';unitInfo.Domain='DOMAIN_AIR'")

    class TurnConn(GameStateConn):
        async def execute_write(self, code):
            if code == lua.build_units_query():
                return await plane.execute_write(code)
            if "ACTION_ENDTURN" in code:
                native.lua.execute(code)
                native.lua.globals().interceptor = interceptor
                native.lua.execute("Events.LocalPlayerTurnEnd.Fire();combat({[3]={componentType=0,playerID=0,componentID=interceptor}});turn=51;Events.LocalPlayerTurnBegin.Fire()")
            if "INTERCEPTOR|" in code:
                native.rows.clear()
                native.lua.execute(code)
                return [r for r in native.rows if r != "---END---"]
            return await super().execute_write(code)

    report = asyncio.run(GameState(TurnConn()).end_turn())
    assert "Turn 50 -> 51" in report
    assert ("UNIT_BIPLANE, id:1245192) participated in air interception" in report) == reported, report


def test_biplane_sortie_consumption_is_distinct_from_passive_patrol_and_moves(fast_action_confirmation):
    from civ_api import narrate
    from test_attack_mode_lua import state_for

    conn = CandidateAttackConn()
    conn.lua.execute('''
unitInfo.UnitType="UNIT_BIPLANE";unitInfo.Domain="DOMAIN_AIR";unitInfo.IgnoreMoves=true
unitInfo.CanTargetAir=true;allowed.air=true;moves=0
ActivityTypes={ACTIVITY_INTERCEPT=8}
UnitManager.GetActivityType=function() return 8 end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
end
''')
    state = state_for(conn)
    u, = asyncio.run(state.get_units())
    assert u.attacks_remaining == 1 and u.air_status["intercept_activity"] and u.targets
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(u.unit_id, 19, 16))
    conn.lua.execute("attacks=0")
    assert "AIR_ATTACK|" in asyncio.run(state.attack_unit(u.unit_id, 19, 16))
    u, = asyncio.run(state.get_units())
    assert u.attacks_remaining == 0 and u.targets == [] and u.priority_targets == []
    assert "attacks left:0" in narrate.narrate_units([u])
    conn.lua.execute("Game.GetCurrentGameTurn=function()return 114 end;attacks=1")
    u, = asyncio.run(state.get_units())
    assert u.attacks_remaining == 1 and u.targets
    conn.lua.execute("attacks=nil")
    u, = asyncio.run(state.get_units())
    assert u.attacks_remaining is None and "attacks left:unknown" in narrate.narrate_units([u])
    assert len(conn.operations) == 1


def test_air_patrol_report_keeps_death_and_disappearance_separate():
    from test_game_state import _snap

    conn = CandidateAttackConn()
    conn.lua.execute("unitInfo.UnitType='UNIT_BIPLANE';unitInfo.Domain='DOMAIN_AIR'")
    plane, = asyncio.run(GameState(conn).get_units())
    before = _snap(units={plane.unit_id: plane})
    after = _snap(turn=2)
    before.interceptors_after = [plane.unit_id]
    messages = [event.message for event in GameState._diff_snapshots(before, after)]
    assert any("cause unknown" in message for message in messages)
    assert any("participated in air interception" in message for message in messages)
    before.combat_deaths_after = [plane.unit_id]
    assert any("killed in combat" in event.message for event in GameState._diff_snapshots(before, after))


@pytest.mark.parametrize("change, fighter, battery", [
    ("", True, True),
    ("unit.id=1310728", False, True),
    ("GameInfo.Units[1].Domain='DOMAIN_LAND'", False, True),
    ("battery.id=327682", True, False),
    ("CombatVisType.INTERCEPTOR=4", False, False),
    ("Events.LocalPlayerChanged.Fire()", False, False),
    ("seed=2", False, False),
])
def test_one_playback_separates_battery_from_interceptor(change, fighter, battery):
    from civ_api import build_end_turn, build_interturn_receipts_query

    game = interception_world(78)
    world = ("CIVILIZATION_SUMERIA", 1, 0)
    game.lua.execute("""
GameInfo.Units[2]={UnitType="UNIT_MOBILE_SAM",Domain="DOMAIN_LAND"}
battery=setmetatable({id=262146,GetType=function() return 2 end},{__index=unit})
UnitManager.GetUnit=function(owner,index)
 if owner==0 then return index==2 and battery or index==8 and unit end
end
data={[3]={componentType=0,playerID=0,componentID=1245192},[4]={componentType=0,playerID=0,componentID=262146}}
""")
    game.lua.execute(build_end_turn(78, world, request_token="flight"))
    game.lua.execute("combat(data);Events.LocalPlayerTurnEnd.Fire()")
    game.lua.execute(change)
    game.lua.execute("combat(data);combat(data);seed=1;turn=79;Events.LocalPlayerTurnBegin.Fire();combat(data)")
    game.rows.clear()
    game.lua.execute(build_interturn_receipts_query("flight", world, 79))
    assert [r for r in game.rows if r.startswith("INTERCEPTOR|")] == ["INTERCEPTOR|flight|1245192|UNIT_BIPLANE"] * fighter
    assert [r for r in game.rows if r.startswith("AIR_DEFENSE|")] == ["AIR_DEFENSE|flight|262146|UNIT_MOBILE_SAM"] * battery
