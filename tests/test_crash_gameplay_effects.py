"""Original native Lua receipts survive a new Python Runtime owner."""

import asyncio

import pytest

from civ_api import end_turn, server
from civ_api import GameState
from civ_api import RuntimeJournal
from test_attack_mode_lua import AttackConn
from test_end_turn_native import NativeTurn
from test_move_target_lua import TargetMovementConn
from test_partial_move_witness import InterruptedMoveConn, StationaryMoveConn
from test_server import app_of, make_ctx


def runtime(directory, conn):
    ctx = make_ctx()
    app = app_of(ctx)
    app.game = GameState(conn)
    app.journal = RuntimeJournal(directory)
    app.game.record_native_action = app.journal.record_native_action

    async def nothing(*args):
        return None

    app.game.dismiss_popup = nothing
    app.game.check_game_over = nothing
    app.game.capture_turn_snapshot = nothing
    return ctx, app


def run_restarted(directory, connection, action, native_count, change=None, *, expected="confirmed", invalidated=False):
    execute = connection.execute_write

    async def lose_reply(code):
        prior_count = native_count()
        rows = await execute(code)
        if native_count() > prior_count:
            raise OSError("Runtime stopped before consuming the native acknowledgement")
        return rows

    async def scenario():
        ctx, old = runtime(directory, connection)
        connection.execute_write = lose_reply
        try:
            result = await action(ctx)
            assert "unknown" in result.lower(), result
            original, = old.journal.requests()
            assert old.journal.native_action(original["journal_id"]) is not None
        finally:
            old.journal.close()
            connection.execute_write = execute
        if change:
            connection.lua.execute(change)
        ctx, new = runtime(directory, connection)
        try:
            blocked = await action(ctx)
            assert blocked.outcome["data"]["submitted"] is False
            result = await server.probe_runtime_action(ctx, original["journal_id"])
            assert result.outcome["status"] == expected, result
            assert native_count() == 1
            if expected == "confirmed":
                assert result.outcome["data"]["probe_submitted"] is False
                assert new.journal.requests() == []
            else:
                assert new.journal.requests() == [original]
                if invalidated:
                    assert new.journal.native_action(original["journal_id"])["scope_invalid"] is True
            return result
        finally:
            new.journal.close()

    return asyncio.run(scenario())


@pytest.mark.parametrize("fault", [None, "missing_event", "reused_unit", "other_tile", "false"])
def test_detached_move_binds_original_segment_and_arrival(tmp_path, fault):
    conn = TargetMovementConn()
    conn.lua.execute("can_target=true;unit.GetOwner=function() return 0 end")
    if fault == "false":
        conn.lua.execute("""local request=UnitManager.RequestOperation
            UnitManager.RequestOperation=function(...) request(...);return false end""")
    change = {"missing_event": "__civmcpMoveSegment.done=false",
              "reused_unit": "unit.GetID=function() return __civmcpMoveSegment.id+65536 end",
              "other_tile": "x=19"}.get(fault)
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 6, "move", 20, 17),
                           lambda: conn.lua.eval("submissions"), change, expected="confirmed" if fault is None else "unknown")
    if fault is None:
        assert "now_at:20,17" in result


def attack_connection(fault=None):
    conn = AttackConn()
    conn.lua.globals().fault = fault
    conn.lua.execute(r'''
allowed.range=true
ComponentType={UNIT=0}; CombatVisType={ATTACKER=0,DEFENDER=1}
Events={CombatVisEnd={
 Add=function(h) combatListener=h end, Remove=function() combatListener=nil end}}
local submit=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 submit(...)
 combatListener({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=0,playerID=2,componentID=fault=="other_defender" and 123 or enemy:GetID()}})
 if fault=="conflicting_defender" then
  combatListener({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
   [1]={componentType=0,playerID=2,componentID=123}})
 end
 if fault=="false" then return false end
end
''')
    return conn


@pytest.mark.parametrize("fault", [None, "other_defender", "conflicting_defender", "restored_hp", "hidden", "false"])
def test_detached_unit_combat_requires_original_participants_and_damage(tmp_path, fault):
    conn = attack_connection(fault)
    change = {"restored_hp": "enemyHP=6",
              "hidden": "PlayersVisibility[0].IsUnitVisible=function() return false end"}.get(fault)
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 1245192, "attack", 19, 16),
                           lambda: len(conn.operations), change,
                           expected="confirmed" if fault is None else "unknown")
    if fault is None:
        assert result.outcome["data"]["damage"] == 5


@pytest.mark.parametrize("altered", [False, True])
def test_detached_interrupted_move_can_report_only_the_observed_displacement(tmp_path, altered):
    conn = InterruptedMoveConn()
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 786437, "move", 42, 29),
                           lambda: conn.lua.eval("submissions"), "queued=29042" if altered else None,
                           expected="unknown" if altered else "confirmed")
    if not altered:
        assert result.outcome["data"]["interrupted"] is True
        assert "now_at:42,27" in result


@pytest.mark.parametrize("change", [None, "moves=2", "queued=28026", "ready=false"])
def test_detached_move_cleared_without_displacement(tmp_path, change):
    conn = StationaryMoveConn()
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 131073, "move", 26, 28),
                           lambda: conn.lua.eval("submissions"), change, expected="unknown" if change else "confirmed")
    if not change:
        assert result.outcome["data"]["interrupted"] is True
        assert "now_at:27,30" in result


@pytest.mark.parametrize("fault", [None, "missing_target", "no_event", "undetected_submarine"])
def test_detached_city_shot_does_not_infer_a_defender_kill(tmp_path, fault):
    conn = AttackConn()
    conn.lua.globals().fault = fault
    conn.lua.execute(r'''
local targetEvent=nil
Events={CityCommandStarted={Add=function(h) targetEvent=h end,Remove=function() targetEvent=nil end}}
CityCommandTypes={RANGE_ATTACK=44,PARAM_X=1,PARAM_Y=2}
CityCommandResults={PLOTS=1,MODIFIERS=2,MODIFIER_IS_TARGET=5}
DefenseTypes={DISTRICT_OUTER=1}
GameInfo.Districts={DISTRICT_CITY_CENTER={Index=0}}
local center={GetType=function() return 0 end,GetOwner=function() return 0 end,
 GetID=function() return 56 end,GetMaxDamage=function() return 100 end}
local city={GetID=function()return 65537 end,GetOwner=function()return 0 end,GetName=function()return "Uruk" end,
 GetX=function()return 20 end,GetY=function()return 16 end,
 GetDistricts=function()return {Members=function()return ipairs({center}) end} end}
Map.GetGridSize=function() return 60 end
CityManager.GetCity=function() return city end
CityManager.GetCommandTargets=function()return {{979},{5}} end
CityManager.CanStartCommand=function()return true end
CityManager.RequestCommand=function(_,op,params)
 record_operation(op,params);enemyHP=enemyHP-5
 if fault~="no_event" then targetEvent(0,65537,0,56,44,0) end
end
''')
    change = {"missing_target": "Players[2].GetUnits=function()return {FindID=function()return nil end} end",
              "undetected_submarine": "PlayersVisibility[0].IsUnitVisible=function() return false end"}.get(fault)
    if fault == "undetected_submarine":
        conn.lua.execute("enemyInfo.UnitType='UNIT_SUBMARINE';enemyInfo.Domain='DOMAIN_SEA'")
    result = run_restarted(tmp_path, conn, lambda ctx: server.city_action(ctx, 65537, "attack", 19, 16),
                           lambda: len(conn.operations), change, expected="confirmed" if fault is None else "unknown")
    if fault is None:
        assert result.outcome["data"]["damage"] == 5


def turn_connection(fault=None):
    engine = NativeTurn()
    engine.lua.globals().fault = fault
    engine.lua.execute(r'''
local function event()
 local handlers={}
 return {Add=function(h) handlers[h]=true end,Remove=function(h) handlers[h]=nil end,
  Fire=function() local copy={};for h in pairs(handlers) do table.insert(copy,h) end;for _,h in ipairs(copy) do h() end end}
end
Events={}
for _,name in ipairs({"LocalPlayerTurnEnd","LocalPlayerTurnBegin","LocalPlayerChanged","LocalPlayerTurnUnready"}) do
 Events[name]=event()
end
ContextPtr={LookUpControl=function() return {IsHidden=function() return fault~="blocked_popup" end} end}
UI.RequestAction=function()
 requests=requests+1
 if fault=="bad_order" then Events.LocalPlayerTurnBegin.Fire() end
 if fault~="counter_only" then Events.LocalPlayerTurnEnd.Fire() end
 turn=79
 if fault=="wrong_world" then seed=2 end
 if fault~="counter_only" then Events.LocalPlayerTurnBegin.Fire() end
 if fault=="false" then return false end
end
''')

    class Connection:
        lua = engine.lua

        async def execute_write(self, code):
            engine.rows.clear()
            engine.lua.execute(code)
            return [row for row in engine.rows if row != "---END---"]

        execute_read = execute_write

    return Connection()


@pytest.mark.parametrize("fault", [None, "counter_only", "blocked_popup", "bad_order", "wrong_world", "false"])
def test_detached_turn_requires_native_end_and_next_begin_and_available_ui(tmp_path, monkeypatch, fault):
    conn = turn_connection(fault)

    async def no_blockers(*args):
        return None

    monkeypatch.setattr(end_turn, "_check_blockers", no_blockers)

    async def action(ctx):
        game = app_of(ctx).game
        return await server._logged(ctx, "end_turn", {}, lambda: game._turn_progress.execute(game))

    result = run_restarted(tmp_path, conn, action, lambda: conn.lua.eval("requests"),
                           expected="confirmed" if fault is None else "unknown")
    if fault is None:
        assert result.outcome["data"]["to_turn"] == 79


@pytest.mark.parametrize("late,conflict", [
    ("Events.LocalPlayerTurnUnready.Fire()", False),
    ("seed=2", True), ("turn=80", True), ("turn=78", True),
    ("seed=2; civ=nil", True), ("seed=2; error('read failed')", True),
    ("__civmcpAdvance=nil", False),
    ("local r={}; for k,v in pairs(__civmcpAdvance) do r[k]=v end; __civmcpAdvance=r", False),
    ("__civmcpAdvance.token='other'", False),
    ("__civmcpAdvance.returned=false", False),
])
def test_detached_turn_checks_evidence_after_last_callback(tmp_path, monkeypatch, late, conflict):
    conn = turn_connection()

    async def no_blockers(*args):
        return None

    monkeypatch.setattr(end_turn, "_check_blockers", no_blockers)

    async def action(ctx):
        game = app_of(ctx).game
        return await server._logged(ctx, "end_turn", {}, lambda: game._turn_progress.execute(game))

    # The final receipt read follows the popup probe. Both earlier reads
    # succeeded before this callback changed the evidence.
    change = """
local lookup=ContextPtr.LookUpControl
ContextPtr.LookUpControl=function(...)
    UI.HasSentTurnComplete=function()
        """ + late + """
        return false
    end
    return lookup(...)
end
"""
    run_restarted(tmp_path, conn, action, lambda: conn.lua.eval("requests"), change,
                  expected="unknown", invalidated=conflict)
