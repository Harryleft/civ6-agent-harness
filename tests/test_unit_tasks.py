"""Unit task selection through public MCP/GameState and real native Lua."""
from civ_api import patch_runtime
import asyncio
import pytest

from civ_api import server
from civ_api import GameState
from test_server import make_ctx, app_of
from test_unit_readiness import ReadyConn


class TaskConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply=False
        self.lua.execute('''
ActivityTypes.ACTIVITY_HEAL=4;ActivityTypes.ACTIVITY_SENTRY=5
GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE={Hash=20,Index=1}
GameInfo.UnitOperations.UNITOPERATION_HEAL={Hash=21,Index=2}
GameInfo.UnitOperations.UNITOPERATION_ALERT={Hash=22,Index=3}
function event()
 local listeners={}
 return {Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end,
 Fire=function(...) for f in pairs(listeners) do f(...) end end}
end
Events={UnitOperationStarted=event(),UnitOperationAdded=event()}
GameInfo.UnitOperations.UNITOPERATION_SLEEP.Index=4
u=units[196608];u.damage=25
u.GetDamage=function(self) return self.damage end
u.GetMaxDamage=function() return 100 end
UnitManager.CanStartOperation=function(unit,op,params,check)
 assert(params==nil and check==false)
 return unit.allowed
end
function applyTask(op)
 u.ready=false
 u.activity=({[12]=1,[20]=3,[21]=3,[22]=3})[op]
 if op==20 then Events.UnitOperationAdded.Fire(0,u.id,0,1)
 else Events.UnitOperationStarted.Fire(0,u.id,op) end
end
UnitManager.RequestOperation=function(unit,op,params)
 table.insert(submissions,{id=unit.id,op=op})
 if not deferred then applyTask(op) end
 if fail_request then error('native request threw after entry') end
end
''')

    async def execute_write(self,code):
        before=self.lua.eval('#submissions')
        rows=await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions')>before:
            self.lose_reply=False
            raise OSError('task applied but response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT',.01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL',.001)


def test_heal_uses_native_rest_repair_when_the_unit_cannot_start_heal():
    conn = TaskConn()
    conn.lua.execute('''
GameInfo.UnitOperations.UNITOPERATION_REST_REPAIR={Hash=25,Index=7}
UnitManager.CanStartOperation=function(unit,op,params,visibility)
 assert(unit==u and params==nil and visibility==false)
 return op==25
end
function applyTask(op)
 u.ready=false;u.activity=ActivityTypes.ACTIVITY_HEAL
 Events.UnitOperationAdded.Fire(0,u.id,0,7)
end
''')
    result = asyncio.run(GameState(conn).heal_unit(196608))
    assert result.startswith('HEALING|unit:196608|')
    assert conn.lua.eval('#submissions==1 and submissions[1].op==25')


@pytest.mark.parametrize('unconfirmed',[
    'u.ready=true', 'u.ready=nil', 'u.IsReadyToMove=function() error("ready unknown") end',
    'u.activity=2', 'UnitManager.GetActivityType=function() return nil end',
    'UnitManager.GetActivityType=function() error("activity unreadable") end',
    'ActivityTypes.ACTIVITY_OPERATION=nil', 'ActivityTypes.ACTIVITY_OPERATION="3"',
    'seed=9', 'turn=42', 'u.id=262144', '__civmcpUnitTask.token="other"',
])
def test_native_heal_start_retains_unknown_readback_and_ownership_without_replay(unconfirmed):
    conn=TaskConn();state=GameState(conn)
    conn.lua.execute('nativeTask=applyTask;function applyTask(op) nativeTask(op);'+unconfirmed+' end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(196608))
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is not None


@pytest.mark.parametrize('kind,setup,label',[
    ('heal','u.damage=0','ALREADY_HEALTHY'),
    ('heal','u.ready=false;u.activity=4','ALREADY_HEALING'),
    ('alert','u.ready=false;u.activity=5','ALREADY_ALERT'),
    ('sleep','u.ready=false;u.activity=1','ALREADY_SLEEPING'),
])
def test_already_satisfied_native_goal_is_noop(kind,setup,label):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute(setup+';u.allowed=false')
    result = asyncio.run(server.unit_action(ctx,196608,kind))
    assert result.startswith(label+'|')
    assert result.outcome["data"]["submitted"] is False
    assert conn.lua.eval('#submissions')==0
    assert conn.lua.eval('u.moves')==3
    assert state.pending_action_summary is None


TASKS=[('automate',20,'AUTOMATED'),('heal',21,'HEALING'),('alert',22,'ALERT'),('sleep',12,'SLEEPING')]


@pytest.mark.parametrize('kind,op,label',TASKS)
def test_delayed_task_needs_exact_native_start_and_fresh_nonready_state(kind,op,label):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    conn.lua.execute('u.ready=false;u.activity=2')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    conn.lua.execute(f'Events.UnitOperationStarted.Fire(0,262144,{op});Events.UnitOperationAdded.Fire(0,196608,999)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.upgrade_unit(196608))
    conn.lua.execute(f'applyTask({op})')
    assert asyncio.run(server.unit_action(ctx,196608,kind)).startswith(label+'|')
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('u.moves')==3


def wake_connection():
    conn = TaskConn()
    conn.lua.execute('''
u.ready=false;u.activity=ActivityTypes.ACTIVITY_SLEEP
UnitCommandTypes={WAKE=67};Events.UnitCommandStarted=event()
UnitManager.CanStartCommand=function(unit,cmd,visibility,results)
 assert(unit==u and cmd==67 and visibility==false and results==true)
 return u.allowed
end
function completeWake()
 u.activity=ActivityTypes.ACTIVITY_AWAKE;u.ready=u.moves>0
 Events.UnitCommandStarted.Fire(0,u.id,67)
end
UnitManager.RequestCommand=function(unit,cmd)
 assert(unit==u and cmd==67);table.insert(submissions,{id=u.id,cmd=cmd})
 if not deferred then completeWake() end
end
''')
    return conn


@pytest.mark.parametrize("wake", [True, False])
def test_task_refuses_reused_slot_at_registration_before_entry(wake):
    conn = wake_connection() if wake else TaskConn()
    event = "UnitCommandStarted" if wake else "UnitOperationStarted"
    conn.lua.execute(f"""
u.id=0
local add=Events.{event}.Add
Events.{event}.Add=function(f) add(f);u.id=65536 end
""")
    state = GameState(conn)
    result = asyncio.run(state.wake_unit(0) if wake else state.heal_unit(0))
    assert "UNIT_TASK_REFUSED" in result and result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0 and state.pending_action_summary is None


def test_wake_uses_native_command_and_confirms_selected_units_activity():
    conn=wake_connection();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    result=asyncio.run(server.unit_action(ctx,196608,'wake'))
    assert result.startswith('AWAKE|unit:196608|')
    assert conn.lua.eval('u.ready and u.moves==3 and #submissions==1')
    result=asyncio.run(server.unit_action(ctx,196608,'wake'))
    assert result.startswith('ALREADY_AWAKE|') and result.outcome['data']['submitted'] is False
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('wake', [False, True], ids=['explore', 'wake'])
@pytest.mark.parametrize('fault', ['native_false', 'generation_zero_recycled'])
def test_task_confirmation_preserves_native_refusal_and_exact_generation(wake, fault):
    conn = wake_connection() if wake else TaskConn()
    method = 'RequestCommand' if wake else 'RequestOperation'
    if fault == 'native_false':
        conn.lua.execute(f'local submit=UnitManager.{method};UnitManager.{method}=function(...) submit(...);return false end')
        unit_id = 196608
    else:
        conn.lua.execute('u.id=0;deferred=true')
        unit_id = 0
    state = GameState(conn)
    async def action():
        return await (state.wake_unit(unit_id) if wake else state.automate_explore(unit_id))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(action())
    if fault == 'generation_zero_recycled':
        conn.lua.execute(('completeWake()' if wake else 'applyTask(20)') + ';u.id=65536')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(action())
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_summary is not None


@pytest.mark.parametrize('wake', [False, True], ids=['explore', 'wake'])
@pytest.mark.parametrize('answer', ['nil', '0', '"false"', '{}'])
def test_task_unknown_eligibility_is_distinct_from_native_refusal(wake, answer):
    conn = wake_connection() if wake else TaskConn()
    method = 'CanStartCommand' if wake else 'CanStartOperation'
    conn.lua.execute(f'UnitManager.{method}=function() return {answer} end')
    state = GameState(conn)
    result = asyncio.run(state.wake_unit(196608) if wake else state.automate_explore(196608))
    assert 'ELIGIBILITY_UNKNOWN' in result, result
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0 and state.pending_action_summary is None


def test_wake_ignores_other_unit_events_and_does_not_grant_exhausted_unit_moves():
    conn=wake_connection();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('deferred=true;u.moves=0')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,'wake'))
    conn.lua.execute('u.activity=ActivityTypes.ACTIVITY_AWAKE;Events.UnitCommandStarted.Fire(0,262144,67)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,'wake'))
    conn.lua.execute('completeWake()')
    assert asyncio.run(server.unit_action(ctx,196608,'wake')).startswith('AWAKE|')
    assert conn.lua.eval('not u.ready and u.moves==0 and #submissions==1')


def test_wake_refuses_ineligible_native_command_without_dispatch():
    conn=wake_connection();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('u.allowed=false')
    assert 'CANNOT_WAKE' in asyncio.run(server.unit_action(ctx,196608,'wake'))
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize("tile", [False, True])
@pytest.mark.parametrize("fault", ["other_unit", "other_generation", "mixed"])
def test_task_receipt_requires_original_unit_and_no_contradiction(monkeypatch, tile, fault):
    from test_tile_actions import TileActionConn

    conn = TileActionConn() if tile else TaskConn()
    conn.lua.execute("plot.improvement=6" if tile else "u.damage=0")
    orig = conn.execute_write
    tag = "TILE_ACTION" if tile else "UNIT_TASK"

    async def damaged(code):
        lines = await orig(code)
        for i, line in enumerate(lines):
            if line.startswith(tag + "_CONFIRMED|"):
                fields = line.split("|")
                if fault == "mixed":
                    lines.append(f"{tag}_OBSERVED|{fields[1]}|UNKNOWN")
                else:
                    fields[4] = "196609" if fault == "other_unit" else "262144"
                    lines[i] = "|".join(fields)
        return lines

    monkeypatch.setattr(conn, "execute_write", damaged)
    state = GameState(conn)
    result = asyncio.run(state.repair_improvement(196608) if tile else state.heal_unit(196608))
    assert "OUTCOME_UNKNOWN" in result
    assert state.pending_action_summary is not None
    assert conn.lua.eval("#submissions") == 0


def test_scout_accepted_exploration_does_not_authorize_later_untargeted_cancel():
    conn = TaskConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType="UNIT_SCOUT",Spy=false,IgnoreMoves=false}}
u.GetType=function() return 1 end
UnitManager.GetQueuedDestination=function() return nil end
UnitCommandTypes={CANCEL=30}
GameInfo.UnitCommands={UNITCOMMAND_CANCEL={Hash=30}}
UnitManager.CanStartCommand=function() return true end
commands=0
UnitManager.RequestCommand=function() commands=commands+1 end
""")
    state = GameState(conn)
    assert asyncio.run(state.automate_explore(196608)).startswith("AUTOMATED|")
    conn.lua.execute("turn=42")
    result = asyncio.run(state.cancel_unit_move(196608))
    assert result.startswith("NO_QUEUED_MOVE|")
    assert result.outcome["status"] == "not_submitted" and result.outcome["data"]["noop"] is True
    assert conn.lua.eval("commands==0 and #submissions==1 and u.activity==ActivityTypes.ACTIVITY_OPERATION")
