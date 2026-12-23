from civ_mcp.lua._witness import W_CORE, emit, j, one_row


def build_core_preflight(unit_id: int, token: str, owner: int, civ: str, seed: int, turn: int) -> str:
    return emit(f'''
local ok,r=pcall(function()
 local r={{token={j(token)},id={unit_id},owner={owner},civ={j(civ)},seed={seed},turn={turn}}}
 assert(sameScope(r),"CORE_SCOPE_UNKNOWN_OR_CHANGED")
 local rel=Players[r.owner]:GetReligion();local created=rel:GetReligionTypeCreated()
 assert(scopeIndex(created) and created>0,"CORE_FOUNDED_RELIGION_UNKNOWN")
 assert(rel:HasLaunchedInquisition()==false,"CORE_PREFLAG_NOT_FALSE")
 assert(sameScope(r),"CORE_SCOPE_UNKNOWN_OR_CHANGED")
 r.created,r.before=created,false;return r
end)
if ok then __civmcpInquisitionCore=r;print("INQUISITION_CORE_PREPARED|"..r.token.."|"..r.id.."|"..r.owner.."|"..r.created.."|"..r.civ.."|"..string.format("%.0f",r.seed).."|"..string.format("%.0f",r.turn))
else print("INQUISITION_CORE_REFUSED|"..tostring(r)) end''', W_CORE)


def parse_core_preflight(lines: list[str], unit_id: int, token: str, owner: int, civ: str, seed: int, turn: int) -> int | None:
    row = one_row(lines, "INQUISITION_CORE_PREPARED|", 8) if len(lines) == 1 else None
    if row and row[1:4] == [token, str(unit_id), str(owner)] and row[5:] == [civ, str(seed), str(turn)] and row[4].isdigit() and int(row[4]) > 0:
        return int(row[4])
    return None


def build_core_query(unit_id: int, token: str, created: int) -> str:
    return emit(f'''
local r,reason=__civmcpInquisitionCore,"CORE_RECEIPT_MISSING_OR_MISMATCHED"
local ok=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.id=={unit_id} and r.created=={created} and r.before==false)
 local sk,known,flag=sameScope(r),true,nil
 local rOK,rel=pcall(function() return Players[r.owner]:GetReligion() end)
 if rOK and rel then
  if not wField(r,function() return rel:GetReligionTypeCreated() end,function(v) return scopeInteger(v) and v>=-1 end,r.created) then known=false end
  local fOK,v=pcall(function() return rel:HasLaunchedInquisition() end)
  if not fOK or type(v)~="boolean" then known=false
  else flag=v;if v then r.launchedObserved=true elseif r.launchedObserved then r.invalid=true end end
 else known=false end
 local fs=sameScope(r)
 reason="CORE_SCOPE_RELIGION_OR_FLAG_CHANGED";assert(not r.invalid)
 reason="CORE_SCOPE_UNKNOWN";assert(sk and fs)
 reason="CORE_RELIGION_OR_FLAG_UNKNOWN";assert(known)
 reason="CORE_LAUNCH_FLAG_STILL_FALSE";assert(flag==true)
end)
if ok then print("INQUISITION_CORE_CONFIRMED|"..r.token.."|"..r.id.."|"..r.owner.."|"..r.created.."|"..r.civ.."|"..string.format("%.0f",r.seed).."|"..string.format("%.0f",r.turn).."|false->true")
else print("INQUISITION_CORE_OBSERVED|{token}|"..reason) end''', W_CORE)
