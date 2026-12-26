"""Apocalypse operations. The actor and the offered unit have distinct lifetimes."""
import re

from civ_mcp.lua.mode_common import Request
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


_COMMON = W_CORE + LUA_DENSE_LEN + '''
local identity={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","kind",scopeIndex},
                {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function lookup(r,b)
 local native=UnitManager.GetUnit(r.owner,b.id%65536)
 local owned=Players[r.owner]:GetUnits():FindID(b.id)
 if native==nil and owned==nil then return nil end
 assert(native and owned and wEntity(r,native,b,identity) and wEntity(r,owned,b,identity),"UNIT_IDENTITY_CHANGED")
 return native
end
'''

_SCORE = '''
local function score(owner)
 local value
 for _,e in ipairs(Game.GetEmergencyManager():GetEmergencyInfoTable(owner)) do
  local entry=GameInfo.EmergencyAlliances[e.EmergencyType]
  if entry and entry.EmergencyType=="EMERGENCY_SOOTHSAYER" and e.HasBegun==true and e.TurnsLeft>=0 then
   for _,id in ipairs(e.MemberIDs) do
    if id==owner then
     assert(value==nil,"AMBIGUOUS_COMPETITION")
     value=wInt(e.ScoresTables[owner],0,"SCORE_UNKNOWN")
    end
   end
  end
 end
 return assert(value,"APPEASE_MEMBERSHIP_REQUIRED")
end
'''

_OFFER = _SCORE + '''
local function offering(r,unit,x,y)
 assert(Map.GetPlotDistance(r.x,r.y,x,y)==1,"ADJACENT_UNIT_REQUIRED")
 local results=UnitManager.GetOperationTargets(unit,r.name)
 local plots=results[UnitOperationResults.PLOTS]
 assert(_denseLen(plots),"TARGETS_UNKNOWN")
 local matches=0
 for _,index in ipairs(plots) do
  local plot=Map.GetPlotByIndex(wInt(index,0))
  if plot:GetX()==x and plot:GetY()==y then matches=matches+1 end
 end
 assert(matches==1,"NOT_A_SACRIFICE_TARGET")
 local victim
 for _,other in pairs(Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY)) do
  if other:GetOwner()==r.owner and wInt(other:GetCombat(),0)>0 then
   assert(not victim,"AMBIGUOUS_COMBAT_UNIT")
   victim={owner=r.owner,id=wInt(other:GetID(),0),kind=wInt(other:GetType(),0),x=x,y=y}
   assert(victim.id~=r.id and lookup(r,victim),"INVALID_SACRIFICE_TARGET")
  end
 end
 return assert(victim,"OWN_COMBAT_UNIT_REQUIRED")
end
'''

_DISASTER = '''
 r.charges=wInt(unit:GetDisasterCharges(),1,"NO_DISASTER_CHARGES")
 assert(UnitManager.CanStartOperation(unit,r.op,nil,false,OperationResultsTypes.NO_TARGETS)==true,"CANNOT_CAUSE_DISASTER")
 r.handlers.RandomEventOccurred=function(event,_,x,y)
  if not wOwnerEvent(r,__civmcpSoothsayer,r.owner) or not scopeIndex(x) or not scopeIndex(y) then return end
  local info=GameInfo.RandomEvents[event]
  -- Ambient disasters can occur in the same turn. Only associate a local unit-triggered event.
  if info and (info.UnitTriggered==true or info.UnitTriggered==1) then
   local distance=Map.GetPlotDistance(r.x,r.y,x,y)
   if scopeIndex(distance) and distance<=1 then
    if r.event then r.invalid=true end
    r.event,r.ex,r.ey=info.RandomEventType,x,y
   end
  end
 end
'''

_SACRIFICE = '''
 r.score=score(r.owner)
 r.victim=offering(r,unit,x,y)
 params={[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}
 assert(UnitManager.CanStartOperation(unit,r.name,nil,params)==true,"CANNOT_SACRIFICE")
'''


def build_submit(req: Request) -> str:
    unit_id, target, token = req.unit_id, req.target, req.token
    if target is None:
        tag, prepare, request = "CAUSE_DISASTER", _DISASTER, "UnitManager.RequestOperation(actor,r.op)"
    else:
        tag = "SOOTHSAYER_SACRIFICE"
        prepare = f"local x,y={target[0]},{target[1]}\n" + _SACRIFICE
        request = "UnitManager.RequestOperation(actor,r.name,params)"
    return emit(f'''
local r,params
local ready,actor=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local unit=wUnit(owner,{unit_id},"ORIGINAL_UNIT_REQUIRED",true)
 r=wScope(owner,{{id={unit_id},token={j(token)},name="UNITOPERATION_{tag}",kind=wInt(unit:GetType(),0),
                  x=wInt(unit:GetX(),0),y=wInt(unit:GetY(),0),handlers={{}}}})
 assert(GameInfo.Units[r.kind].UnitType=="UNIT_SOOTHSAYER","SOOTHSAYER_REQUIRED")
 local op=GameInfo.UnitOperations[r.name]
 assert(op and op.OperationType==r.name and type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 r.op=wInt(op.Hash)
 {prepare}
 r.handlers.UnitOperationStarted=function(player,id,operation)
  if wEvent(r,__civmcpSoothsayer,player,id) then
   if operation==r.op and not r.started then r.started=true else r.invalid=true end
  end
 end
 r.handlers.UnitRemovedFromMap=function(player,id)
  if wOwnerEvent(r,__civmcpSoothsayer,player) then
   if id==r.id then r.removed=true elseif r.victim and id==r.victim.id then r.offered=true end
  end
 end
 for name in pairs(r.handlers) do wCheckEv({{name}}) end
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 if r.victim then
  local v=r.victim
  assert(offering(r,unit,v.x,v.y).id==v.id and lookup(r,v) and score(owner)==r.score,"OFFER_CHANGED")
 else
  assert(unit:GetDisasterCharges()==r.charges,"CHARGES_CHANGED")
 end
 local current=lookup(r,r)
 if r.victim then
  assert(params[UnitOperationTypes.PARAM_X]==r.victim.x and params[UnitOperationTypes.PARAM_Y]==r.victim.y,"TARGET_CHANGED")
 end
 assert(current and wInt(current:GetMovesRemaining(),0)>0 and sameScope(r) and UI.IsGameCoreBusy()==false,"ACTOR_NOT_READY")
 return current
end)
if not ready then
 wRetire(r);print("ERR:{tag}_REFUSED|"..tostring(actor));print("{SENTINEL}");return
end
wRetire(__civmcpSoothsayer);__civmcpSoothsayer=r
r.entered=true
local response={request}
r.returned=response==nil or response==true
if not r.returned then print("MAYBE:{tag}_RESPONSE_UNKNOWN");print("{SENTINEL}");return end
print("OK:{tag}_REQUESTED|unit:{unit_id}")''', _COMMON, _OFFER if target else "")


_DISASTER_RESULT = '''
 assert(r.event and r.event:match("^RANDOM_EVENT_[A-Z0-9_]+$"),"DISASTER_UNCONFIRMED")
 local left=0
 if actor then
  left=actor:GetDisasterCharges()
  assert(not r.removed and left==r.charges-1,"CHARGE_USE_UNCONFIRMED")
 else
  assert(r.charges==1 and r.removed,"FINAL_USE_UNCONFIRMED")
 end
 return r.event.."|"..r.ex..","..r.ey.."|charges_remaining:"..left
'''

_OFFER_RESULT = '''
 assert(actor and not r.removed and r.offered and not lookup(r,r.victim),"OFFER_LOSS_UNCONFIRMED")
 local after=score(r.owner)
 assert(after>r.score,"COMPETITION_GAIN_UNCONFIRMED")
 return "sacrificed:"..r.victim.id.."|"..r.victim.x..","..r.victim.y.."|score:"..r.score.."->"..after
'''


def build_query(req: Request) -> str:
    unit_id, kind, token = req.unit_id, req.action, req.token
    tag = kind.upper()
    offer = kind == "soothsayer_sacrifice"
    return emit(f'''
local r=__civmcpSoothsayer
local ok,detail=pcall(function()
 assert(r and r.id=={unit_id} and r.token=={j(token)} and r.name=="UNITOPERATION_{tag}","RECEIPT_MISMATCH")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false and r.entered and r.returned and r.started,"OPERATION_UNCONFIRMED")
 local actor=lookup(r,r)
 {_OFFER_RESULT if offer else _DISASTER_RESULT}
end)
if ok and sameScope(r) then
 wRetire(r);print("{tag}_CONFIRMED|"..r.token.."|"..r.id.."|"..detail)
else print("{tag}_OBSERVED|"..tostring(detail)) end''', _COMMON, _SCORE if offer else "")


def confirm(rows: list[str], req: Request) -> str | None:
    unit_id, kind, token = req.unit_id, req.action, req.token
    tag = kind.upper()
    row = one_row(rows, f"{tag}_CONFIRMED|", 6, forbidden=(f"{tag}_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)] or not re.fullmatch(r"[0-9]+,[0-9]+", row[4]):
        return None
    if req.target:
        score = re.fullmatch(r"score:([0-9]+)->([0-9]+)", row[5])
        if not score or int(score[1]) >= int(score[2]) or row[4] != f"{req.target[0]},{req.target[1]}":
            return None
        if not re.fullmatch(r"sacrificed:[0-9]+", row[3]) or row[3] == f"sacrificed:{unit_id}":
            return None
    elif not re.fullmatch(r"RANDOM_EVENT_[A-Z0-9_]+", row[3]) or not re.fullmatch(r"charges_remaining:[0-9]+", row[5]):
        return None
    return f"{tag}_CONFIRMED|unit:{unit_id}|" + "|".join(row[3:])
