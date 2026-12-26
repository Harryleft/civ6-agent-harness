from civ_mcp.lua._helpers import native_integer
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua.carrier import LUA_LANDING, LUA_REBASE_CARRIER
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row


# Appended only for aircraft. An unknown list must not look like zero eligible bases.
LUA_REBASE_ADVICE = LUA_DENSE_LEN + """
local function rebaseAdvice(u,info,x,y)
 if not info or info.Domain~="DOMAIN_AIR" then return end
 local bases=observed(function()
  local op=UnitOperationTypes.REBASE
  if not integer(op) or UI.IsGameCoreBusy()~=false then return end
  if info.IgnoreMoves~=true and info.IgnoreMoves~=1 and u:GetMovesRemaining()<=0 then return A() end
  local plots=UnitManager.GetOperationTargets(u,op)[UnitOperationResults.PLOTS]
  if not _denseLen(plots) then return end
  local seen,out={},A()
  for _,idx in ipairs(plots) do
   if not integer(idx) or idx<0 or seen[idx] then return end
   seen[idx]=true
   local plot=Map.GetPlotByIndex(idx)
   if not plot or plot:GetIndex()~=idx then return end
   local tx,ty=plot:GetX(),plot:GetY()
   if not integer(tx) or not integer(ty) or tx<0 or ty<0 then return end
   if tx~=x or ty~=y then
    local params={[UnitOperationTypes.PARAM_X]=tx,[UnitOperationTypes.PARAM_Y]=ty}
    local allowed=UnitManager.CanStartOperation(u,op,nil,params)
    if type(allowed)~="boolean" then return end
    if allowed then out[#out+1]=A({tx,ty}) end
   end
  end
  return out
 end)
 return bases or NULL
end
"""


def build_rebase(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local token={j(token)}
local ok,r,aircraft=pcall(function()
 assert(__civmcpRebase==nil or type(__civmcpRebase)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 assert(__civmcpRebase==nil or __civmcpRebase.closed==true,"PRIOR_REBASE_UNRESOLVED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local s=wScope(owner)
 local u=wUnit(owner,{unit_id},"UNIT_CHANGED_OR_UNAVAILABLE",true)
 local unitType=u:GetType()
 local row=GameInfo.Units[unitType];assert(row and row.Domain=="DOMAIN_AIR","NOT_AN_AIRCRAFT")
 s.ignoreMoves=row.IgnoreMoves==true or row.IgnoreMoves==1
 local mv=wNonneg(u:GetMovesRemaining(),"MOVES_UNKNOWN")
 assert(s.ignoreMoves or mv>0,"NO_MOVES_OR_UNKNOWN")
 local fx,fy=u:GetX(),u:GetY()
 assert(scopeIndex(fx) and scopeIndex(fy),"ORIGIN_UNKNOWN");assert(fx~={x} or fy~={y},"ALREADY_AT_DESTINATION")
 local op=UnitOperationTypes.REBASE
 assert(scopeInteger(op) and type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 local plot=Map.GetPlot({x},{y});assert(plot,"TARGET_UNKNOWN")
 local plots=UnitManager.GetOperationTargets(u,op)[UnitOperationResults.PLOTS]
 assert(_denseLen(plots),"TARGETS_UNKNOWN")
 local m=0;for _,idx in ipairs(plots) do assert(scopeIndex(idx),"TARGETS_UNKNOWN");if idx==plot:GetIndex() then m=m+1 end end
 assert(m==1,"TARGET_NOT_ELIGIBLE")
 s.x,s.y,s.carrier={x},{y},destinationCarrier(plot,owner)
 local p={{[UnitOperationTypes.PARAM_X]={x},[UnitOperationTypes.PARAM_Y]={y}}}
 local known,allowed=pcall(UnitManager.CanStartOperation,u,op,nil,p)
 assert(known and type(allowed)=="boolean","REBASE_ELIGIBILITY_UNKNOWN")
 assert(allowed,"CANNOT_REBASE")
 -- Do not dispatch to a replacement in the same slot after querying target eligibility.
 if s.carrier then assert(boundCarrier(s),"CARRIER_CHANGED_OR_UNAVAILABLE") end
 local actor=wUnit(owner,{unit_id},"UNIT_CHANGED_OR_UNAVAILABLE",true)
 assert(actor:GetType()==unitType and actor:GetX()==fx and actor:GetY()==fy and actor:GetMovesRemaining()==mv,"AIRCRAFT_CHANGED")
 assert(sameScope(s) and UI.IsGameCoreBusy()==false,"SCOPE_CHANGED")
 s.token,s.id,s.unitType,s.fromX,s.fromY,s.moves,s.params,s.operation=token,{unit_id},unitType,fx,fy,mv,p,op
 return s,actor
end)
if not ok then print("ERR:REBASE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpRebase=r;r.entered=true
local sent,res=pcall(function() return UnitManager.RequestOperation(aircraft,r.operation,r.params) end)
if not sent or res==false then print("ERR:OUTCOME_UNKNOWN|Rebase native request entered without a complete return");print("{SENTINEL}");return end
r.returned=true;print("OK:REBASE_REQUESTED|unit:{unit_id}|at:{x},{y}")''', W_CORE, LUA_DENSE_LEN, LUA_REBASE_CARRIER)


def build_rebase_query(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpRebase
local ok,mv=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.id=={unit_id} and r.x=={x} and r.y=={y},"RECEIPT_MISMATCH")
 assert(sameScope(r),"SCOPE_CHANGED");assert(r.entered==true and r.returned==true,"REQUEST_NOT_RETURNED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and wEntity(r,u,r,{{{{"GetID","id",scopeIndex}},{{"GetOwner","owner",scopePlayer}},{{"GetType","unitType",scopeIndex}}}}),"UNIT_CHANGED")
 assert(u:GetX()==r.x and u:GetY()==r.y,"TRANSFER_UNCONFIRMED")
 local rem=wNonneg(u:GetMovesRemaining(),"MOVES_UNKNOWN")
 assert(rem<r.moves or (r.ignoreMoves==true and rem==r.moves),"MOVES_UNCONFIRMED")
 if r.carrier then assert(aboardBoundCarrier(r),"LANDING_UNCONFIRMED") end
 assert(sameScope(r),"SCOPE_CHANGED");return rem
end)
if type(r)=="table" and r.token=={j(token)} and not sameScope(r) then ok=false end
if ok then
 r.closed=true
 local tag=r.carrier and "REBASE_CARRIER_CONFIRMED|" or "REBASE_CONFIRMED|"
 print(tag..r.token.."|"..r.id.."|"..r.fromX.."|"..r.fromY.."|"..r.x.."|"..r.y.."|"..r.moves.."|"..mv
  ..(r.ignoreMoves and "|IGNORE_MOVES" or "|MOVES_REQUIRED")..(r.carrier and "|"..r.carrier or ""))
else print("REBASE_OBSERVED|{token}|"..tostring(mv)) end''', W_CORE, LUA_DENSE_LEN, LUA_LANDING)


def parse_rebase_confirmation(lines: list[str], unit_id: int, x: int, y: int, token: str) -> str | None:
    row = one_row(lines, ("REBASE_CONFIRMED|", "REBASE_CARRIER_CONFIRMED|"), (9, 10, 11), forbidden=("REBASE_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)] or row[5:7] != [str(x), str(y)]:
        return None
    try:
        origin = tuple(map(int, row[3:5]))
    except ValueError:
        return None
    before, after = finite_num(row[7], minimum=0), finite_num(row[8], minimum=0)
    if min(origin) < 0 or origin == (x, y) or before is None or after is None:
        return None
    carrier = ""
    if row[0] == "REBASE_CARRIER_CONFIRMED":
        if len(row) != 11:
            return None
        try:
            carrier_id = native_integer(row[10], minimum=0, maximum=2**32 - 1)
        except ValueError:
            return None
        carrier = f"|carrier:{carrier_id}"
    elif len(row) == 11:
        return None
    rule = row[9] if len(row) >= 10 else "MOVES_REQUIRED"
    if rule not in {"IGNORE_MOVES", "MOVES_REQUIRED"} or after > before or (after == before and rule != "IGNORE_MOVES"):
        return None
    return f"REBASED|unit:{unit_id}|at:{x},{y}|from:{origin[0]},{origin[1]}|moves:{before:g}->{after:g}{carrier}"
