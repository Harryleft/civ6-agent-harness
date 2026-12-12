"""T75 replacement upgrade through public GameState/MCP and native Lua 5.1."""
from civ_api import patch_runtime

import asyncio

import pytest
from civ_api import GameState
from test_unit_transforms import TransformConn


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)


class ReplacementConn(TransformConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
turn,seed,balance,cost,targetType=75,-1896272000,219.01953125,165,47
units[196608]=nil
u.id=655363;u.type=28;units[655363]=u
u.GetX=function() return 37 end;u.GetY=function() return 25 end
UnitCommandTypes.UPGRADE=-750032448
GameInfo.Units={[28]={UnitType='UNIT_ARCHER'},[47]={UnitType='UNIT_CROSSBOWMAN'}}
handlers={}
Events={}
for _,name in ipairs({'UnitCommandStarted','UnitRemovedFromMap','UnitAddedToMap','UnitUpgraded'}) do
 local listeners={};handlers[name]=listeners
 Events[name]={Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end,
  Fire=function(...)
   local copy={};for f in pairs(listeners) do table.insert(copy,f) end
   for _,f in ipairs(copy) do f(unpack(arg)) end
  end}
end
function makeReplacement(id)
 local new=addUnit(id,false,0,0)
 new.type=47
 new.GetType=function(self) return self.type end
 new.GetX=function() return 37 end;new.GetY=function() return 25 end
 return new
end
function applyReplacement()
 Events.UnitCommandStarted.Fire(0,655363,-750032448,0,0)
 units[655363]=nil
 Events.UnitRemovedFromMap.Fire(0,655363)
 replacement=makeReplacement(1245193)
 Events.UnitAddedToMap.Fire(0,1245193,37,25)
 balance=balance-cost
 Events.UnitUpgraded.Fire(0,1245193,47)
 -- The original engine trace duplicates this exact command after upgrading.
 Events.UnitCommandStarted.Fire(0,655363,-750032448,0,0)
end
UnitManager.RequestCommand=function(unit,command,params)
 table.insert(submissions,{id=unit.id,command=command})
 assert(unit.id==655363 and command==-750032448 and type(params)=='table')
 if not deferred then applyReplacement() end
 if fail_request then error('native failed after replacement') end
end
function upgradeListeners()
 local count=0
 for _,listeners in pairs(handlers) do for _ in pairs(listeners) do count=count+1 end end
 return count
end
''')


@pytest.mark.parametrize("change", [
    "Events.UnitCommandStarted.Fire=function() end",
    "Events.UnitRemovedFromMap.Fire=function() end",
    "Events.UnitAddedToMap.Fire=function() end",
    "Events.UnitUpgraded.Fire=function() end",
    "local f=Events.UnitCommandStarted.Fire;Events.UnitCommandStarted.Fire=function(o,id,h,a,b) f(1,id,h,a,b) end",
    "local f=Events.UnitCommandStarted.Fire;Events.UnitCommandStarted.Fire=function(o,id,h,a,b) f(o,720899,h,a,b) end",
    "local f=Events.UnitCommandStarted.Fire;Events.UnitCommandStarted.Fire=function(o,id,h,a,b) f(o,id,21,a,b) end",
    "local f=Events.UnitCommandStarted.Fire;Events.UnitCommandStarted.Fire=function(o,id,h,a,b) f(o,id,h,1,b) end",
    "local f=Events.UnitRemovedFromMap.Fire;Events.UnitRemovedFromMap.Fire=function(o,id) f(o,720899) end",
    "local f=Events.UnitAddedToMap.Fire;Events.UnitAddedToMap.Fire=function(o,id,x,y) f(1,id,x,y) end",
    "local f=Events.UnitAddedToMap.Fire;Events.UnitAddedToMap.Fire=function(o,id,x,y) f(o,1310729,x,y) end",
    "local f=Events.UnitAddedToMap.Fire;Events.UnitAddedToMap.Fire=function(o,id,x,y) f(o,id,38,y) end",
    "local f=Events.UnitAddedToMap.Fire;Events.UnitAddedToMap.Fire=function(o,id,x,y) f(o,id,nil,y) end",
    "local f=Events.UnitAddedToMap.Fire;Events.UnitAddedToMap.Fire=function(o,id,x,y) f(o,id,'37',y) end",
    "local f=Events.UnitUpgraded.Fire;Events.UnitUpgraded.Fire=function(o,id,t) f(o,1310729,t) end",
    "local f=Events.UnitUpgraded.Fire;Events.UnitUpgraded.Fire=function(o,id,t) f(o,id,28) end",
    "local f=Events.UnitUpgraded.Fire;Events.UnitUpgraded.Fire=function(o,id,t) f(o,id,'47') end",
    "local f=Events.UnitUpgraded.Fire;Events.UnitUpgraded.Fire=function(o,id,t) f(o,nil,t) end",
    "makeReplacement(1245193)",  # The alleged result already existed before entry.
    "local f=Events.UnitAddedToMap.Fire;Events.UnitAddedToMap.Fire=function(...) f(unpack(arg));"
    "makeReplacement(1310729);f(0,1310729,37,25) end",  # Multiple eligible new candidates.
])
def test_unproven_or_ambiguous_replacement_remains_owned_and_never_resubmits(change):
    conn = ReplacementConn()
    conn.lua.execute(change)
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(655363))
    assert state.pending_action_summary is not None
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(655363))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.skip_unit(1245193))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "units[655363]=u",  # Exact old identity still exists.
    "replacement.GetOwner=function() return 1 end",
    "replacement.id=1310729",  # Same low index, another generation.
    "replacement.type=28",
    "replacement.GetX=function() return 38 end",
    "replacement.GetY=function() return 26 end",
    "balance=219.01953125",  # No actual payment.
    "balance=53.01953125",  # A different payment is not the original cost.
    "__civmcpUpgrade.token='another-request'",
    "__civmcpUpgrade.requested=720899",
    "__civmcpUpgrade.target=28",
    "__civmcpUpgrade.id=720899",
    "__civmcpUpgrade.x=38",
])
def test_final_identity_position_original_intent_and_exact_costs_are_required(change):
    conn = ReplacementConn()
    conn.lua.execute('''
local apply=applyReplacement
applyReplacement=function()
 apply()
 CHANGE
end
'''.replace("CHANGE", change))
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(655363))
    assert state.pending_action_summary is not None
    assert conn.lua.eval("#submissions") == 1


def test_known_other_unit_event_cannot_invalidate_replacement_upgrade():
    conn = ReplacementConn()
    conn.lua.execute("""
makeReplacement(1310729)
local apply=applyReplacement
function applyReplacement()
 Events.UnitUpgraded.Fire(0,1310729,47)
 apply()
end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(655363))
    assert result.startswith("UPGRADED|unit:1245193")
    assert conn.lua.eval("#submissions") == 1


def test_confirmed_upgrade_retires_only_its_event_handlers():
    conn = ReplacementConn()
    conn.lua.execute("Events.UnitUpgraded.Add(function() end)")
    assert asyncio.run(GameState(conn).upgrade_unit(655363)).startswith("UPGRADED|")
    assert conn.lua.eval("upgradeListeners()") == 1
