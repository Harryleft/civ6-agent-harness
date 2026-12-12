"""GameState plus real Lua 5.1, with only the native engine simulated."""
import asyncio

from lupa.lua51 import LuaRuntime, LuaError as NativeLuaError

from civ_api import GameState
from civ_api import LuaError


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


def test_fortify_uses_native_sleep_when_fortify_is_explicitly_ineligible():
    conn = ReadyConn()
    conn.lua.execute('UnitManager.CanStartOperation=function(u,op) return op==12 end')
    state = GameState(conn)
    assert asyncio.run(state.fortify_unit(196608)).startswith('SLEEPING')
    assert conn.lua.eval('#submissions') == 1
    assert conn.lua.eval('submissions[1].op') == 12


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
