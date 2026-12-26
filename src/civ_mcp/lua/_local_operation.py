"""Unit operations without parameters, tied to the current tile and full native ID."""
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j

LOCAL_OPERATION = W_CORE + '''
local actorFields={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","unitType",scopeIndex},
                   {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function actors(r)
 local unit=UnitManager.GetUnit(r.owner,r.id%65536)
 local owned=Players[r.owner]:GetUnits():FindID(r.id)
 for _,actor in pairs({unit=unit,owned=owned}) do
  assert(actor and wEntity(r,actor,r,actorFields),"ACTOR_CHANGED")
 end
 assert(sameScope(r),"SCOPE_CHANGED")
 return unit,owned
end
local function actorReceipt(id,kind)
 local owner=Game.GetLocalPlayer()
 local unit=wUnit(owner,id,"ORIGINAL_UNIT_REQUIRED",true)
 local r=wScope(owner,{id=id,x=wInt(unit:GetX(),0),y=wInt(unit:GetY(),0),unitType=wInt(unit:GetType(),0),handlers={}})
 assert(GameInfo.Units[r.unitType].UnitType==kind,"WRONG_UNIT_TYPE")
 local current,owned=actors(r)
 assert(current and owned,"UNIT_UNCONFIRMED")
 return r,current
end
local function operation(name)
 local row=GameInfo.UnitOperations[name]
 assert(row and row.OperationType==name and scopeInteger(row.Hash) and not row.InterfaceMode,"OPERATION_UNAVAILABLE")
 return row.Hash
end
local function permitted(unit,op)
 local resultType=OperationResultsTypes.NO_TARGETS
 assert(resultType~=nil,"RESULT_TYPE_UNKNOWN")
 local allowed=UnitManager.CanStartOperation(unit,op,nil,false,resultType)
 return wBool(allowed,"PERMISSION_UNKNOWN")
end
'''


def submit_local(unit_id: int, token: str, *, tag: str, kind: str, operation: str,
                 context: str, observer: str = "") -> str:
    """The action supplies a baseline, a recheck and optional extra event handler."""
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r,unit=actorReceipt({unit_id},{j(kind)})
 r.token={j(token)}
 r.operation=operation({j(operation)})
 assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 r.moves=wNonneg(unit:GetMovesRemaining())
 assert(r.moves>0,"NO_MOVES")
 baseline(r,unit)
 return r
end)
if not ok then print("ERR:{tag}_REFUSED|"..tostring(r));print("{SENTINEL}");return end
local function matches(owner,id) return wEvent(r,__civmcpLocalOp,owner,id) end
r.handlers.UnitOperationStarted=function(owner,id,op)
 if matches(owner,id) then
  if op~=r.operation or r.started then r.invalid=true else r.started=true end
 end
end
r.handlers.UnitRemovedFromMap=function(owner,id) if matches(owner,id) then r.removed=true end end
{observer}
local ready,actor=pcall(function()
 for name in pairs(r.handlers) do wCheckEv({{name}}) end
 assert(__civmcpLocalOp==nil or type(__civmcpLocalOp)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 wRetire(__civmcpLocalOp)
 __civmcpLocalOp=r
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 local unit,owned=actors(r)
 assert(unit and owned and permitted(unit,r.operation),"NATIVE_PERMISSION_REQUIRED")
 unit,owned=actors(r)
 assert(unit and owned and unit:GetMovesRemaining()==r.moves and owned:GetMovesRemaining()==r.moves,"MOVES_CHANGED")
 recheck(r,unit,owned)
 assert(UI.IsGameCoreBusy()==false and operation({j(operation)})==r.operation,"OPERATION_CHANGED")
 unit,owned=actors(r)
 assert(unit and owned and __civmcpLocalOp==r,"ACTOR_CHANGED")
 return unit
end)
if not ready then wRetire(r);print("ERR:{tag}_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
r.entered=true
UnitManager.RequestOperation(actor,r.operation)
r.returned=true
print("OK:{tag}_REQUESTED|unit:{unit_id}")''', LOCAL_OPERATION, context)


def observe_local(unit_id: int, token: str, *, tag: str, context: str) -> str:
    return emit(f'''
local r=__civmcpLocalOp
local ok,result=pcall(function()
 assert(type(r)=="table" and r.id=={unit_id} and r.token=={j(token)},"RECEIPT_UNAVAILABLE")
 local unit,owned=actors(r)
 assert(r.entered and r.returned and r.started,"REQUEST_OR_START_UNCONFIRMED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local detail=effect(r,unit,owned)
 local native,current=actors(r)
 assert((native==nil)==(unit==nil) and (current==nil)==(owned==nil),"UNIT_STATE_CHANGED")
 return detail
end)
if ok then
 wRetire(r)
 print("{tag}_CONFIRMED|"..r.token.."|"..r.id.."|"..result)
else print("{tag}_OBSERVED|{token}|"..tostring(result)) end''', LOCAL_OPERATION, context)
