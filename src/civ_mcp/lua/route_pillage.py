"""Road pillage is a separate native operation, even on an improved tile."""

import re

from civ_mcp.lua._witness import SENTINEL, W_CORE, W_NUM_RE, emit, finite_num, j, one_row
from civ_mcp.lua.units import _matches_unit_id


_CONTEXT = W_CORE + '''
local function roadAt(r,damaged)
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot and plot:GetX()==r.x and plot:GetY()==r.y and plot:GetIndex()==r.plot,"PLOT_CHANGED")
 assert(plot:GetOwner()==r.enemy and plot:GetRouteType()==r.route,"ROUTE_CHANGED")
 assert(plot:IsRoutePillaged()==damaged,"ROAD_DAMAGE_UNCONFIRMED")
 local actor=wUnit(r.owner,r.id,"UNIT_ID_CHANGED",true)
 assert(actor:GetType()==r.unitType and actor:GetX()==r.x and actor:GetY()==r.y,"ACTOR_CHANGED")
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"CONTEXT_CHANGED")
 return actor
end
'''


def build_submit(unit_id: int, token: str) -> str:
    return emit(f'''
local r
local ok,actor=pcall(function()
 local owner=Game.GetLocalPlayer()
 r=wScope(owner,{{token={j(token)},requested={unit_id},handlers={{}}}})
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local u=wUnit(owner,r.requested)
 r.id,r.unitType=wInt(u:GetID(),0),wInt(u:GetType(),0)
 assert(r.id<=4294967295 and r.id%65536==r.requested%65536,"UNIT_ID_CHANGED")
 r.x,r.y=wInt(u:GetX(),0),wInt(u:GetY(),0)
 local plot=Map.GetPlot(r.x,r.y)
 r.plot,r.enemy=wInt(plot:GetIndex(),0),plot:GetOwner()
 assert(scopePlayer(r.enemy) and r.enemy~=owner,"NOT_ENEMY_TERRITORY")
 local diplomacy=Players[owner]:GetDiplomacy()
 assert(diplomacy:IsAtWarWith(r.enemy)==true,"NOT_AT_WAR")
 r.route=wInt(plot:GetRouteType(),0,"NO_ROAD_OR_UNKNOWN")
 assert(plot:IsRoutePillaged()==false,"ROAD_DAMAGED_OR_UNKNOWN")
 local op=GameInfo.UnitOperations["UNITOPERATION_PILLAGE_ROUTE"]
 assert(op and op.OperationType=="UNITOPERATION_PILLAGE_ROUTE" and
        type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 r.hash=wInt(op.Hash)
 wCheckEv({{"UnitOperationStarted"}})
 r.handlers.UnitOperationStarted=function(player,id,hash)
  if wEvent(r,__civmcpRoutePillage,player,id) then
   if hash==r.hash then r.started=true else r.invalid=true end
  end
 end
 assert(wArm(r),"ROAD_OBSERVER_UNAVAILABLE")
 local allowed=UnitManager.CanStartOperation(u,r.hash,nil,false,true)
 assert(type(allowed)=="boolean","ELIGIBILITY_UNKNOWN")
 assert(allowed,"CANNOT_PILLAGE_ROUTE")
 assert(Players[owner]:GetDiplomacy():IsAtWarWith(r.enemy)==true,"NOT_AT_WAR")
 assert(GameConfiguration.IsPaused()==false and Players[owner]:IsTurnActive()==true,"INACTIVE_TURN")
 assert(GameInfo.UnitOperations["UNITOPERATION_PILLAGE_ROUTE"].Hash==r.hash,"OPERATION_CHANGED")
 return roadAt(r,false)
end)
if not ok then wRetire(r);print("ERR:PILLAGE_ROUTE_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
wRetire(__civmcpRoutePillage)
__civmcpRoutePillage=r
r.entered=true
r.refused=UnitManager.RequestOperation(actor,r.hash)==false
if r.refused then print("MAYBE:PILLAGE_ROUTE|Native request returned false")
else print("OK:PILLAGE_ROUTE_REQUESTED|"..r.id) end
''', _CONTEXT)


def build_query(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpRoutePillage
local ok,moves=pcall(function()
 assert(r and r.token=={j(token)} and r.requested=={unit_id} and r.entered and r.started and not r.refused)
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 local actor=wUnit(r.owner,r.id,"UNIT_ID_CHANGED",true)
 local known,value=pcall(function() return wNonneg(actor:GetMovesRemaining()) end)
 roadAt(r,true)
 return known and value or "unknown"
end)
if ok then wRetire(r);print(table.concat({{"ROAD_DAMAGE",r.token,r.owner,r.id,r.x,r.y,r.route,moves}},"|")) end
''', _CONTEXT)


def confirm(rows: list[str], unit_id: int, owner: int, token: str) -> str | None:
    row = one_row(rows, "ROAD_DAMAGE|", 8)
    if not row or row[1:3] != [token, str(owner)] or not _matches_unit_id(row[3], unit_id):
        return None
    if not all(re.fullmatch(r"[0-9]+", v) for v in row[4:7]):
        return None
    moves = row[7]
    if moves != "unknown" and (not re.fullmatch(W_NUM_RE, moves) or finite_num(moves, minimum=0) is None):
        return None
    return f"ROUTE_PILLAGED|unit:{row[3]}|at:{row[4]},{row[5]}|route:{row[6]}|moves_remaining:{moves}"
