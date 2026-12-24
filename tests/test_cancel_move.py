"""Explicit native cancellation preserves the position and one owned intent."""
import asyncio
import pytest
from test_unit_readiness import ReadyConn
from civ_api import GameState


class CancelConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
commands={};cancel_deferred=false;cancel_allowed=true;cancel_fail=false;route_active=false
GameInfo.Units={[1]={Spy=false,IgnoreMoves=false}}
GameInfo.UnitCommands={UNITCOMMAND_CANCEL={Hash=20}}
UnitCommandTypes={CANCEL=20}
local u=units[196608];u.x=19;u.y=17;u.queued=2;u.ready=false;u.activity=3
u.GetX=function(self) return self.x end;u.GetY=function(self) return self.y end;u.GetType=function() return 1 end
local function plot(x,y) return {GetX=function() return x end,GetY=function() return y end} end
Map={GetPlotByIndex=function(id) if id==1 then return plot(19,17) elseif id==2 then return plot(20,17) end end}
UnitManager.GetQueuedDestination=function(unit) return unit.queued end
UnitManager.GetMoveToPathEx=function() return {plots={1,2},turns={1,1}} end
UnitManager.CanStartCommand=function(unit,hash,visible,results)
 if visible~=false or results~=true then error('not a strict native check') end
 return cancel_allowed
end
UnitManager.RequestCommand=function(unit,hash)
 table.insert(commands,{id=unit:GetID(),hash=hash})
 if cancel_fail then error('failure after native entry') end
 if not cancel_deferred then unit.queued=nil;unit.ready=true;unit.activity=0 end
end
Players[0].GetCities=function() return {Members=function() return ipairs({{GetTrade=function() return {GetOutgoingRoutes=function() if missing_routes then return nil end; return route_active and {[route_key or 1]={TraderUnitID=route_id or 196608}} or {} end} end}}) end} end
''')


@pytest.mark.parametrize('path',[
    'return {plots={},turns={}}',
    'return nil',
    'return {plots={1,2}}',
    'error("path unavailable")',
])
def test_explicit_cancel_removes_an_unpathable_queue_without_spending_moves(path):
    conn=CancelConn();state=GameState(conn)
    conn.lua.execute('UnitManager.GetMoveToPathEx=function() '+path+' end')
    assert asyncio.run(state.cancel_unit_move(196608)).startswith('MOVE_CANCELLED')
    assert conn.lua.eval('#commands')==1 and conn.lua.eval('#submissions')==0
    assert conn.lua.eval('units[196608].queued') is None
    assert conn.lua.eval('units[196608].x')==19 and conn.lua.eval('units[196608].y')==17
    assert conn.lua.eval('units[196608].moves')==3
    assert state.pending_action_summary is None


@pytest.mark.parametrize('setup,reason', [
    ('GameInfo.Units[1].Spy=true','NOT_MOVE_QUEUE'),
    ('GameInfo.Units[1].IgnoreMoves=true','NOT_MOVE_QUEUE'),
    ('GameInfo.Units[1].Spy=nil','READINESS_UNKNOWN'),
    ('missing_routes=true','READINESS_UNKNOWN'),
    ('route_active=true;route_id=196608.5','READINESS_UNKNOWN'),
    ('route_active=true','ACTIVE_TRADE_ROUTE'),
    ('route_active=true;route_key=3','ACTIVE_TRADE_ROUTE'),
    ('units[196608].queued=nil','NO_QUEUED_MOVE'),
    ('cancel_allowed=false','CANNOT_CANCEL_MOVE'),
    ('cancel_allowed=nil','ELIGIBILITY_UNKNOWN'),
    ('UnitManager.CanStartCommand=nil','COMMAND_UNAVAILABLE'),
    ('GameInfo.UnitCommands.UNITCOMMAND_CANCEL.Hash=21','COMMAND_UNAVAILABLE'),
    ('UnitManager.GetQueuedDestination=function() error("target unavailable") end','READINESS_UNKNOWN'),
    ('units[196608].queued=false','READINESS_UNKNOWN'),
    ('units[196608].queued=99','READINESS_UNKNOWN'),
    ('Map.GetPlotByIndex=function() return {GetX=function() return nil end,GetY=function() return 17 end} end','READINESS_UNKNOWN'),
    ('units[196608].x=nil','READINESS_UNKNOWN'),
    ('Players[0].GetCities=nil','READINESS_UNKNOWN'),
    ('busy=true','READINESS_UNKNOWN'),
    ('busy=nil','READINESS_UNKNOWN'),
    ('UI.IsGameCoreBusy=function() error("core unavailable") end','READINESS_UNKNOWN'),
])
def test_cancel_refuses_other_activities_routes_and_unknown_without_any_unit_command(setup,reason):
    conn=CancelConn();conn.lua.execute(setup);state=GameState(conn)
    original_x=conn.lua.eval('units[196608].x')
    result=asyncio.run(state.cancel_unit_move(196608))
    assert reason in result
    assert conn.lua.eval('#commands')==0 and conn.lua.eval('#submissions')==0
    assert conn.lua.eval('units[196608].activity')==3
    assert conn.lua.eval('units[196608].x')==original_x
    assert state.pending_action_summary is None


@pytest.mark.parametrize('tamper',[
    'seed=99', 'turn=42', 'units[196608].x=20',
    'units[196608].id=262144', '__civmcpCancelMoveRequest.token="another"',
    'UnitManager.GetQueuedDestination=function() return false end',
])
def test_unconfirmed_cancel_keeps_scope_position_and_unit_gates(tamper,monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module,'ACTION_CONFIRM_TIMEOUT',.005)
    conn=CancelConn();conn.lua.execute('cancel_deferred=true');state=GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.cancel_unit_move(196608))
    conn.lua.execute('units[196608].queued=nil;'+tamper)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.cancel_unit_move(196608))
    assert state.pending_action_summary
    assert conn.lua.eval('#commands')==1 and conn.lua.eval('#submissions')==0
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.fortify_unit(196608))


def test_confirmation_does_not_alias_a_recycled_slot_or_accept_an_invalid_witness():
    from civ_api import lua
    cancel = "CANCEL_MOVE|tok|0|196608|from:30,9|now:30,9|queue:none|busy:false|entered:true"
    ready = "READINESS|tok|0|196608|ready:false|busy:false|result:SKIPPED"
    for row, confirm in ((cancel, lua.confirm_cancel_move),
                         (ready, lambda rows, *args: lua.confirm_unit_readiness(rows, "skip", *args))):
        assert confirm([row], 0, 0, "tok")
        assert confirm([row], 196608, 0, "tok")
        for wrong in ("262144", "²", "0196608"):
            assert confirm([row.replace("196608", wrong)], 196608, 0, "tok") is None
    assert lua.confirm_unit_readiness([ready.replace("result:", "")], "skip", 196608, 0, "tok") is None
    assert lua.confirm_cancel_move([cancel.replace("30,9", "-1,9")], 196608, 0, "tok") is None


@pytest.mark.parametrize("action,setup,counter", [
    ("cancel_unit_move", "UnitManager.RequestCommand=function(u) commands[1]=1;u.queued=nil;return false end", "commands"),
    ("skip_unit", "UnitManager.RequestOperation=function(u) submissions[1]=1;u.ready=false;return false end", "submissions"),
])
def test_explicit_native_refusal_cannot_be_confirmed_by_coinciding_state(monkeypatch, action, setup, counter):
    from civ_api import game_state
    monkeypatch.setattr(game_state, "ACTION_CONFIRM_TIMEOUT", .005)
    conn = CancelConn() if action == "cancel_unit_move" else ReadyConn()
    conn.lua.execute(setup)
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(getattr(state, action)(196608))
    assert state.pending_action_summary and conn.lua.eval("#" + counter) == 1


@pytest.mark.parametrize("action", ["skip_unit", "fortify_unit", "cancel_unit_move"])
@pytest.mark.parametrize("value", ['"false"', 'setmetatable({},{__tostring=function() return "false" end})'])
def test_idle_confirmation_requires_a_native_boolean(action, value, monkeypatch):
    from civ_api import game_state
    monkeypatch.setattr(game_state, "ACTION_CONFIRM_TIMEOUT", .005)
    cancel = action == "cancel_unit_move"
    conn = CancelConn() if cancel else ReadyConn()
    counter = "commands" if cancel else "submissions"
    # Preflight sees an idle core. Only the subsequent observation is malformed.
    method = "RequestCommand" if cancel else "RequestOperation"
    conn.lua.execute(f"""
        local original=UnitManager.{method}
        UnitManager.{method}=function(...) busy={value}; return original(...) end
    """)
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(getattr(state, action)(196608))
    assert state.pending_action_summary and conn.lua.eval("#" + counter) == 1
    conn.lua.execute("busy=false")
    assert "OUTCOME_UNKNOWN" not in asyncio.run(getattr(state, action)(196608))
    assert not state.pending_action_summary and conn.lua.eval("#" + counter) == 1


@pytest.mark.parametrize("value", ['"false"', 'setmetatable({},{__tostring=function() return "false" end})', 'nil'])
def test_movement_and_combat_do_not_print_idle_for_untyped_status(value):
    from civ_api import lua
    conn = ReadyConn()
    conn.lua.execute(f"""
        busy={value}
        local u=units[196608]
        u.GetMaxDamage=function() return 100 end
        u.GetDamage=function() return 0 end
        u.GetAttacksRemaining=function() return 1 end
        Players[0].GetUnits=function() return {{FindID=function() return u end}} end
    """)
    pos = asyncio.run(conn.execute_write(lua.build_unit_position_query(196608)))
    atk = asyncio.run(conn.execute_write(lua.build_attack_followup_query(20,17,196608)))
    assert any(r.startswith("POS|") and "|busy:unknown|" in r for r in pos)
    assert any(r.startswith("ATTACKER|") and "|busy:unknown|" in r for r in atk)
    assert "CORE_BUSY|unknown" in atk


@pytest.mark.parametrize("action,activity", [("skip_unit", 2), ("fortify_unit", 1)])
@pytest.mark.parametrize("wrong", ["0", "nil", '"1"', "3"])
def test_unready_alone_does_not_prove_the_requested_activity(action, activity, wrong, monkeypatch):
    from civ_api import game_state
    monkeypatch.setattr(game_state, "ACTION_CONFIRM_TIMEOUT", .005)
    conn = ReadyConn()
    conn.lua.execute(f"""
        local send=UnitManager.RequestOperation
        UnitManager.RequestOperation=function(u,op)
            send(u,op)
            u.activity={wrong}
        end
    """)
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(getattr(state, action)(196608))
    assert state.pending_action_summary and conn.lua.eval("#submissions") == 1
    conn.lua.execute(f"units[196608].activity={activity}")
    result = asyncio.run(getattr(state, action)(196608))
    assert result.startswith("SKIPPED" if action == "skip_unit" else "FORTIFIED")
    assert conn.lua.eval("#submissions") == 1 and not state.pending_action_summary
