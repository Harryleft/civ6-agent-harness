from civ_mcp.lua import unit_status
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


_CONTEXT = W_CORE + '''
local function scout(r)
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_BUSY")
 local u=wUnit(r.owner,r.id,nil,true)
 assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_SCOUT","NOT_SCOUT")
 assert(UnitManager.GetQueuedDestination(u)==nil,"QUEUED_DESTINATION")
 return u
end
local function unchanged(r,u)
 assert(u:GetX()==r.x and u:GetY()==r.y and u:GetMovesRemaining()==r.moves,"SCOUT_CHANGED")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_BUSY")
end
'''


def prepare(unit_id: int, token: str) -> str:
    return emit(f'''
local r=wScope(nil,{{token={j(token)},id={unit_id},handlers={{}}}})
local ok,why=pcall(function()
 local u=scout(r)
 r.x,r.y,r.moves=wInt(u:GetX(),0),wInt(u:GetY(),0),wNonneg(u:GetMovesRemaining())
 r.op=wInt(GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Hash)
 r.cmd=wInt(GameInfo.UnitCommands.UNITCOMMAND_CANCEL.Hash)
 assert(r.cmd==UnitCommandTypes.CANCEL and u:HasPendingOperations()==true,"NO_PENDING_OPERATION")
 local function watch(name)
  return function(owner,id,hash)
   if __civmcpScoutCancel~=r or owner~=r.owner or id~=r.id then return end
   if not r.entered or not sameScope(r) then r.invalid=true
   elseif name=="UnitOperationDeactivated" and hash==r.op then r.stopped=true
   elseif name=="UnitCommandStarted" and hash==r.cmd then r.cancelled=true
   elseif name~="UnitOperationsCleared" then r.invalid=true end
   if r.invalid or (r.stopped and r.cancelled) then wRetire(r) end
  end
 end
 local names={{"UnitOperationAdded","UnitOperationStarted","UnitOperationDeactivated","UnitOperationsCleared","UnitCommandStarted"}}
 wCheckEv(names)
 for _,name in ipairs(names) do r.handlers[name]=watch(name) end
 wRetire(__civmcpScoutCancel)
 __civmcpScoutCancel=r
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 unchanged(r,u)
end)
if not ok then wRetire(r);print("ERR:CANCEL_EXPLORE_REFUSED|"..tostring(why));print("{SENTINEL}");return end
print("SCOUT_CANCEL_PREPARED|"..r.token.."|"..r.id.."|"..r.x.."|"..r.y)
''', _CONTEXT)


def prepared(rows, scope, unit_id: int, token: str) -> dict | None:
    row = one_row(rows, "SCOUT_CANCEL_PREPARED|", 5)
    if not row or row[1:3] != [token, str(unit_id)] or not all(v.isascii() and v.isdecimal() for v in row[3:]):
        return None
    return dict(owner=scope.owner, civ=scope.civilization, turn=scope.turn, seed=scope.seed,
                unit_id=unit_id, unit_type="UNIT_SCOUT", x=int(row[3]), y=int(row[4]))


def release(token: str) -> str:
    return emit(f'''
local r=__civmcpScoutCancel
if r and r.token=={j(token)} and not r.entered then wRetire(r);__civmcpScoutCancel=nil end
''', W_CORE)


def submit(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpScoutCancel
local ok,actor=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and not r.entered,"SCOUT_CHANGED")
 local u=scout(r)
 assert(r.cmd==UnitCommandTypes.CANCEL and r.cmd==GameInfo.UnitCommands.UNITCOMMAND_CANCEL.Hash,"CANCEL_UNAVAILABLE")
 assert(type(UnitManager.RequestCommand)=="function" and UnitManager.CanStartCommand(u,r.cmd,false,true)==true,"CANNOT_CANCEL")
 u=scout(r)
 assert(u:HasPendingOperations()==true and UnitManager.GetActivityType(u)==wInt(ActivityTypes.ACTIVITY_OPERATION),"ACTIVITY_CHANGED")
 unchanged(r,u)
 return u
end)
if not ok then
 if r and r.token=={j(token)} then wRetire(r) end
 print("ERR:CANCEL_EXPLORE_REFUSED|"..tostring(actor));print("{SENTINEL}");return
end
r.entered=true
r.returned=UnitManager.RequestCommand(actor,r.cmd)~=false
if r.returned then print("OK:CANCEL_EXPLORE_REQUESTED|"..r.id)
else print("MAYBE:CANCEL_EXPLORE|Request returned false") end
''', _CONTEXT)


def query(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpScoutCancel
local ok=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.entered and r.returned and r.cancelled and r.stopped)
 local u=scout(r)
 assert(u:HasPendingOperations()==false)
 unchanged(r,u)
end)
if ok then print("SCOUT_CANCEL_OBSERVED|"..r.token.."|"..r.id.."|"..r.x.."|"..r.y) end
''', _CONTEXT)


def confirm(rows: list[str], data: dict, token: str) -> str | None:
    row = one_row(rows, "SCOUT_CANCEL_OBSERVED|", 5)
    if not row or row[1:] != [token, str(data["unit_id"]), str(data["x"]), str(data["y"])]:
        return None
    try:
        core = unit_status.parse_scout_operation([line for line in rows if line.startswith("SCOUT_OPERATION|")], data)
    except ValueError:
        return None
    if not core["auto_exploring"] and not core["has_pending_operations"]:
        return f'EXPLORATION_CANCELLED|unit:{data["unit_id"]}|at:{data["x"]},{data["y"]}|no pending operation'
