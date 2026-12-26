"""Release a temporarily controlled Zombie, retaining evidence across transport retries."""

from civ_mcp.lua.mode_common import Request
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, native_integer
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


def build_submit(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit(f'''
local r={{token={j(token)},requested={unit_id},handlers={{}}}}
local function source()
 local u=wUnit(r.owner,r.id or r.requested,nil,r.id~=nil)
 assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_MODE_ZOMBIE","NOT_ZOMBIE")
 local original=u:GetOriginalOwner()
 assert(scopePlayer(original) and original~=r.owner,"NOT_LEVIED")
 local first=wInt(u:GetProperty("LEVY_TURN"),0,"LEVY_UNKNOWN")
 local duration=wInt(u:GetProperty("LEVY_DURATION"),1,"LEVY_UNKNOWN")
 assert(first<=r.turn and r.turn<first+duration,"LEVY_INACTIVE")
 local cmd=wInt(GameInfo.UnitCommands.UNITCOMMAND_RELEASE_LEVY.Hash)
 local x,y=wInt(u:GetX(),0),wInt(u:GetY(),0)
 assert(not r.id or (original==r.original and first==r.first and duration==r.duration
  and cmd==r.command and x==r.x and y==r.y),"LEVY_CHANGED")
 r.id,r.original,r.first,r.duration,r.command,r.x,r.y=wInt(u:GetID(),0),original,first,duration,cmd,x,y
 assert(UnitManager.CanStartCommand(u,cmd,false,true)==true,"CANNOT_RELEASE_LEVY")
 assert(not gameTerminal(r.owner) and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true
  and UI.IsGameCoreBusy()==false and sameScope(r),"RELEASE_CONTEXT_CHANGED")
 return u
end
local ok,unit=pcall(function()
 wScope(nil,r)
 assert(type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 wCheckEv({{"UnitCommandStarted","UnitRemovedFromMap","UnitAddedToMap"}})
 source()
 wRetire(__civmcpZombieLevy);__civmcpZombieLevy=r
 r.handlers.UnitCommandStarted=function(owner,id,cmd)
  if not wEvent(r,__civmcpZombieLevy,owner,id) then return end
  if cmd~=r.command or r.started then r.invalid=true else r.started=true end
 end
 r.handlers.UnitRemovedFromMap=function(owner,id)
  if wEvent(r,__civmcpZombieLevy,owner,id) then
   if r.started then r.removed=true else r.invalid=true end
  end
 end
 r.handlers.UnitAddedToMap=function(owner,id,x,y)
  if __civmcpZombieLevy~=r or not r.started or owner~=r.original or x~=r.x or y~=r.y then return end
  if not sameScope(r) or not scopeIndex(id) or r.newID then r.invalid=true else r.newID=id end
 end
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 return source()
end)
if not ok then
 wRetire(r);print("ERR:ZOMBIE_RELEASE_REFUSED|"..tostring(unit));print("{SENTINEL}");return
end
r.entered=true
local result=UnitManager.RequestCommand(unit,r.command)
r.returned=result==nil or result==true
if not r.returned then print("MAYBE:ZOMBIE_RELEASE_RESPONSE_UNKNOWN");print("{SENTINEL}");return end
print("OK:ZOMBIE_RELEASE_REQUESTED|"..r.id)''', W_CORE, LUA_GAME_TERMINAL)


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit(f'''
local r=__civmcpZombieLevy
local ok=pcall(function()
 assert(r.token=={j(token)} and r.requested=={unit_id} and sameScope(r) and UI.IsGameCoreBusy()==false)
 assert(r.returned and r.removed and r.newID)
 local old=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(old==nil or (old:GetOwner()==r.owner and wInt(old:GetID(),0)~=r.id))
 -- Loss of the local unit alone cannot distinguish release from death.
 local u=wUnit(r.original,r.newID,nil,true)
 assert(PlayersVisibility[r.owner]:IsUnitVisible(u)==true and u:GetX()==r.x and u:GetY()==r.y)
 assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_MODE_ZOMBIE" and sameScope(r))
end)
if ok then
 wRetire(r);print("ZOMBIE_RELEASE_CONFIRMED|{token}|{unit_id}|"..r.id.."|"..r.original.."|"..r.newID)
else print("ZOMBIE_RELEASE_OBSERVED|{token}|UNKNOWN") end''', W_CORE)


def confirm(rows: list[str], req: Request) -> str | None:
    unit_id, token = req.unit_id, req.token
    row = one_row(rows, "ZOMBIE_RELEASE_", 6)
    if not row or row[:3] != ["ZOMBIE_RELEASE_CONFIRMED", token, str(unit_id)]:
        return None
    try:
        source = native_integer(row[3], minimum=0)
        owner = native_integer(row[4], minimum=0, maximum=63)
        returned = native_integer(row[5], minimum=0)
    except ValueError:
        return None
    if (source % 65536 if unit_id < 65536 else source) != unit_id:
        return None
    return f"LEVY_RELEASED|unit:{source}|original_owner:{owner}|returned_unit:{returned}"
