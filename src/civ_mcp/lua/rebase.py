from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row


def build_rebase(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local token={j(token)}
local ok,r=pcall(function()
 assert(__civmcpRebase==nil or type(__civmcpRebase)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 assert(__civmcpRebase==nil or __civmcpRebase.closed==true,"PRIOR_REBASE_UNRESOLVED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local s=wScope(owner)
 local u=UnitManager.GetUnit(owner,{unit_id})
 assert(u and u:GetID()=={unit_id} and u:GetOwner()==owner,"UNIT_CHANGED_OR_UNAVAILABLE")
 local row=GameInfo.Units[u:GetType()];assert(row and row.Domain=="DOMAIN_AIR","NOT_AN_AIRCRAFT")
 local mv=u:GetMovesRemaining();assert(type(mv)=="number" and mv>0 and mv<math.huge,"NO_MOVES_OR_UNKNOWN")
 local fx,fy=u:GetX(),u:GetY()
 assert(scopeIndex(fx) and scopeIndex(fy),"ORIGIN_UNKNOWN");assert(fx~={x} or fy~={y},"ALREADY_AT_DESTINATION")
 local op=UnitOperationTypes.REBASE
 assert(scopeInteger(op) and type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 local plot=Map.GetPlot({x},{y});assert(plot,"TARGET_UNKNOWN")
 local plots=UnitManager.GetOperationTargets(u,op)[UnitOperationResults.PLOTS]
 assert(type(plots)=="table","TARGETS_UNKNOWN")
 local m=0;for _,idx in pairs(plots) do assert(scopeIndex(idx),"TARGETS_UNKNOWN");if idx==plot:GetIndex() then m=m+1 end end
 assert(m==1,"TARGET_NOT_ELIGIBLE")
 local p={{[UnitOperationTypes.PARAM_X]={x},[UnitOperationTypes.PARAM_Y]={y}}}
 assert(UnitManager.CanStartOperation(u,op,nil,p)==true,"CANNOT_REBASE")
 assert(sameScope(s),"SCOPE_CHANGED")
 s.token,s.id,s.unitType,s.fromX,s.fromY,s.x,s.y,s.moves,s.params,s.operation=token,{unit_id},u:GetType(),fx,fy,{x},{y},mv,p,op
 return s
end)
if not ok then print("ERR:REBASE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpRebase=r;r.entered=true
local sent,res=pcall(function() return UnitManager.RequestOperation(UnitManager.GetUnit(r.owner,r.id),r.operation,r.params) end)
if not sent or res==false then print("ERR:OUTCOME_UNKNOWN|Rebase native request entered without a complete return");print("{SENTINEL}");return end
r.returned=true;print("OK:REBASE_REQUESTED|unit:{unit_id}|at:{x},{y}")''', W_CORE)


def build_rebase_query(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpRebase
local ok,mv=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.id=={unit_id} and r.x=={x} and r.y=={y},"RECEIPT_MISMATCH")
 assert(sameScope(r),"SCOPE_CHANGED");assert(r.entered==true and r.returned==true,"REQUEST_NOT_RETURNED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local u=UnitManager.GetUnit(r.owner,r.id)
 assert(u and u:GetID()==r.id and u:GetOwner()==r.owner and u:GetType()==r.unitType,"UNIT_CHANGED")
 assert(u:GetX()==r.x and u:GetY()==r.y,"TRANSFER_UNCONFIRMED")
 local rem=u:GetMovesRemaining();assert(type(rem)=="number" and rem>=0 and rem<r.moves,"MOVES_UNCONFIRMED")
 assert(sameScope(r),"SCOPE_CHANGED");return rem
end)
if type(r)=="table" and r.token=={j(token)} and not sameScope(r) then ok=false end
if ok then r.closed=true;print("REBASE_CONFIRMED|"..r.token.."|"..r.id.."|"..r.fromX.."|"..r.fromY.."|"..r.x.."|"..r.y.."|"..r.moves.."|"..mv)
else print("REBASE_OBSERVED|{token}|"..tostring(mv)) end''', W_CORE)


def parse_rebase_confirmation(lines: list[str], unit_id: int, x: int, y: int, token: str) -> str | None:
    row = one_row(lines, "REBASE_CONFIRMED|", 9, forbidden=("REBASE_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)] or row[5:7] != [str(x), str(y)]:
        return None
    try:
        origin = tuple(map(int, row[3:5]))
    except ValueError:
        return None
    before, after = finite_num(row[7]), finite_num(row[8], minimum=0)
    if min(origin) < 0 or origin == (x, y) or before is None or after is None or not after < before:
        return None
    return f"REBASED|unit:{unit_id}|at:{x},{y}|from:{origin[0]},{origin[1]}|moves:{before:g}->{after:g}"
