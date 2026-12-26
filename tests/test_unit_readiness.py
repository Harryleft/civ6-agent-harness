"""GameState plus real Lua 5.1, with only the native engine simulated."""
import asyncio

import pytest
from lupa.lua51 import LuaRuntime, LuaError as NativeLuaError

from civ_api import GameState
from civ_api import LuaError
from civ_api import build_fortify_unit, build_unit_readiness_query


class ReadyConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
turn, seed, busy, deferred, fail_request = 41, 719665280, false, false, false
submissions, units = {}, {}
Game = {GetWinningTeam=function()return -1 end,GetLocalPlayer=function() return 0 end,GetCurrentGameTurn=function() return turn end}
GameConfiguration={GetValue=function() return seed end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}}
ActivityTypes={ACTIVITY_AWAKE=0,ACTIVITY_SLEEP=1,ACTIVITY_HOLD=2,ACTIVITY_OPERATION=3}
GameInfo={UnitOperations={UNITOPERATION_SKIP_TURN={Hash=10},UNITOPERATION_FORTIFY={Hash=11},UNITOPERATION_SLEEP={Hash=12}}}
UnitOperationTypes={FORTIFY=11}
function addUnit(id, ready, activity, fortify)
    local u={id=id,ready=ready,activity=activity,fortify=fortify or 0,moves=3,allowed=true}
    u.GetID=function(self) return self.id end
    u.GetX=function() return 19 end
    u.GetY=function() return 17 end
    u.GetOwner=function() return 0 end
    u.GetMovesRemaining=function(self) return self.moves end
    u.IsReadyToMove=function(self) return self.ready end
    u.GetFortifyTurns=function(self) return self.fortify end
    units[id]=u
    return u
end
UnitManager={
 GetUnit=function(owner,id) for _,u in pairs(units) do if u.id==id or u.id%65536==id then return u end end end,
 GetActivityType=function(u) return u.activity end,
 CanStartOperation=function(u,op) return u.allowed end,
 RequestOperation=function(u,op)
    table.insert(submissions,{id=u.id,op=op})
    if fail_request then error("native failure after entry") end
    if not deferred then u.ready=false; u.activity=(op==10 and 2 or 1) end
 end,
}
Players={[0]={IsAlive=function()return true end,GetUnits=function() return {Members=function() return pairs(units) end} end}}
UI={IsGameCoreBusy=function() return busy end}
addUnit(196608,true,0,0)
''')

    async def execute_write(self, code):
        self.rows.clear()
        try:
            self.lua.execute(code)
        except NativeLuaError as exc:
            raise LuaError(str(exc)) from exc
        return [r for r in self.rows if r != '---END---']

    async def execute_read(self, code):
        raise AssertionError('native unit readiness belongs to InGame')


@pytest.mark.parametrize("activity", ["ACTIVITY_OPERATION", "ACTIVITY_SENTRY"])
def test_fortify_confirms_operation_event_with_slot_only_lookup(activity):
    conn = ReadyConn()
    conn.lua.globals().observed_activity = activity
    conn.lua.execute("""
ActivityTypes.ACTIVITY_SENTRY=-793848223
UnitManager.GetUnit=function(owner,idx) if idx==0 then return units[196608] end end
Events={UnitOperationStarted={Add=function(f) started=f end,Remove=function(f) if started==f then started=nil end end}}
UnitManager.RequestOperation=function(u,op)
    table.insert(submissions,{id=u.id,op=op})
    u.ready=false; u.activity=ActivityTypes[observed_activity]
    started(0,u.id,op)
end
""")
    result = asyncio.run(GameState(conn).fortify_unit(196608))
    assert result.startswith("FORTIFIED|unit:196608|ready:false")
    assert conn.lua.eval("#submissions==1 and started==nil")


def test_fortify_operation_requires_matching_unit_and_operation():
    conn = ReadyConn()
    conn.lua.execute("""
deferred=true
GameInfo.UnitOperations.UNITOPERATION_FORTIFY.Index=9
Events={UnitOperationAdded={Add=function(f) added=f end,Remove=function() end}}
""")
    asyncio.run(conn.execute_write(build_fortify_unit(196608, "tok")))
    query = build_unit_readiness_query(196608, "fortify", "tok")
    conn.lua.execute("ActivityTypes.ACTIVITY_SENTRY=-793848223;units[196608].activity=ActivityTypes.ACTIVITY_SENTRY;units[196608].ready=false")
    for args in ("0,0,0,9", "1,196608,0,9", "0,196608,0,8"):
        conn.lua.execute(f"added({args})")
        assert not any(r.startswith("READINESS|") for r in asyncio.run(conn.execute_write(query)))
    conn.lua.execute("added(0,196608,0,9)")
    assert "READINESS|tok|0|196608|ready:false|busy:false|result:FORTIFIED" in asyncio.run(conn.execute_write(query))


def test_fortify_uses_native_sleep_when_fortify_is_explicitly_ineligible():
    conn = ReadyConn()
    conn.lua.execute('UnitManager.CanStartOperation=function(u,op) return op==12 end')
    state = GameState(conn)
    assert asyncio.run(state.fortify_unit(196608)).startswith('SLEEPING')
    assert conn.lua.eval('#submissions') == 1
    assert conn.lua.eval('submissions[1].op') == 12


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize('fortify,sleep,expected,operation', [
    (False, True, 'SLEEPING', 12),
    (False, False, 'Error: CANNOT_OPERATE', None),
    (False, None, 'Error: ELIGIBILITY_UNKNOWN', None),
    (None, True, 'Error: ELIGIBILITY_UNKNOWN', None),
])
def test_readiness_checks_execution_permission_instead_of_button_visibility(fortify, sleep, expected, operation):
    conn = ReadyConn()
    conn.lua.globals().fortifyAllowed = fortify
    conn.lua.globals().sleepAllowed = sleep
    conn.lua.execute('''
UnitManager.CanStartOperation=function(_,op,_,testVisible)
 if testVisible==true then return true end
 if op==11 then return fortifyAllowed end
 if op==12 then return sleepAllowed end
 return false
end
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op)
 if UnitManager.CanStartOperation(u,op,nil,false)==true then return request(u,op) end
 table.insert(submissions,{id=u.id,op=op})
end
''')
    state = GameState(conn)
    result = asyncio.run(state.fortify_unit(196608))
    assert result.startswith(expected), result
    assert conn.lua.eval('#submissions') == (operation is not None)
    if operation is not None:
        assert conn.lua.eval('submissions[1].op') == operation
    assert state.pending_action_summary is None


def test_batch_skip_checks_strict_eligibility_before_first_submission():
    conn = ReadyConn()
    conn.lua.execute('''
addUnit(196609,true,0)
UnitManager.CanStartOperation=function(u,op,_,testVisible) return testVisible==true or u.id==196608 end
''')
    result = asyncio.run(GameState(conn).skip_remaining_units())
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0


def test_visible_skip_refusal_does_not_consume_earlier_units():
    conn = ReadyConn()
    conn.lua.execute("""
addUnit(1245185,true,0,0)
addUnit(1441798,true,0,0)
stacked=true
UnitManager.CanStartOperation=function(u,op) return not stacked or u.id==196608 end
""")
    state = GameState(conn)
    result = asyncio.run(state.skip_remaining_units())
    assert "CANNOT_OPERATE" in result
    assert conn.lua.eval("#submissions") == 0
    assert result.outcome["status"] == "not_submitted"
    assert "1245185" in result and "1441798" in result
    conn.lua.execute("stacked=false")
    assert asyncio.run(state.skip_remaining_units()).startswith("SKIPPED|3 candidates")
    assert conn.lua.eval("#submissions") == 3


def test_skip_rejects_truncated_or_contradictory_roster_before_moving_any_unit():
    class Changed(ReadyConn):
        async def execute_write(self, source):
            rows = await super().execute_write(source)
            if any(r.startswith("READY_UNIT|") for r in rows):
                return self.change(rows)
            return rows

    for change in (lambda rs: [r for r in rs if r != 'READY_UNIT|1245185'],
                   lambda rs: rs + ['ERR:READINESS_UNKNOWN'],
                   lambda rs: [r.replace('READY_UNIT|1245185','READY_UNIT|1') for r in rs],
                   lambda rs: rs + ['OK:READY_UNITS']):
        conn = Changed()
        conn.lua.execute("addUnit(1245185,true,0,0)")
        conn.change = change
        result = asyncio.run(GameState(conn).skip_remaining_units())
        assert conn.lua.eval("#submissions") == 0, result
        assert result.outcome['status'] == 'not_submitted'


def test_batch_pins_full_native_id_even_if_generation_is_zero():
    class Recycled(ReadyConn):
        async def execute_write(self, source):
            rows = await super().execute_write(source)
            if "READY_UNIT|0" in rows:
                self.lua.execute("units[0].id=262144")
            return rows
    conn = Recycled()
    conn.lua.execute("units={};addUnit(0,true,0);addUnit(196609,true,0)")
    state = GameState(conn)
    result = asyncio.run(state.skip_remaining_units())
    assert conn.lua.eval("#submissions") == 0
    assert result.outcome["data"]["stopped_unit"] == 0
    assert result.outcome["data"]["completed_units"] == []
    assert asyncio.run(state.skip_unit(0)).startswith("SKIPPED|unit:262144|")
    assert conn.lua.eval("#submissions") == 1


def test_batch_validates_all_owners_and_identifiers_before_first_send():
    for addition in ("addUnit(4294967297,true,0)", "addUnit(262144,true,0)",
                     "addUnit(196609,true,0).GetOwner=function() return 4 end"):
        conn = ReadyConn()
        conn.lua.execute(addition)
        result = asyncio.run(GameState(conn).skip_remaining_units())
        assert conn.lua.eval("#submissions") == 0, addition
        assert result.outcome["status"] == "not_submitted"


def test_batch_rejects_noncanonical_or_out_of_range_roster_before_any_submission():
    class Invalid(ReadyConn):
        async def execute_write(self, source):
            rows = await super().execute_write(source)
            if "READY_UNIT|196608" in rows:
                return self.change(rows)
            return rows
    for change in (
        lambda rows: ["READY_UNIT|0196608", rows[-1]],
        lambda rows: ["READY_UNIT|196608", "READY_UNIT|4294967297", "OK:READY_UNITS|196608,4294967297"],
        lambda rows: ["READY_UNIT|196608", "READY_UNIT|262144", "OK:READY_UNITS|196608,262144"],
    ):
        conn = Invalid()
        conn.change = change
        result = asyncio.run(GameState(conn).skip_remaining_units())
        assert conn.lua.eval("#submissions") == 0, result
        assert result.outcome["status"] == "not_submitted"


def test_batch_stops_before_second_order_on_unstructured_success(monkeypatch):
    conn = ReadyConn()
    conn.lua.execute("addUnit(196609,true,0)")
    seen = []
    async def opaque(self, unit_id, kind, *, scope):
        seen.append(unit_id)
        return "SKIPPED|unverified"
    monkeypatch.setattr(GameState, "_set_unit_readiness", opaque)
    result = asyncio.run(GameState(conn).skip_remaining_units())
    assert seen == [196608]
    assert result.outcome["status"] == "stopped"
    assert result.outcome["data"]["completed_units"] == []
