"""Native plot selection, event receipts and same-turn readback for air actions."""

from civ_mcp.lua._helpers import native_game_identity, native_integer
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row
from civ_mcp.operations import AIR_ACTIONS


# Expansion WorldInput reads CityCommandResults for both jumps, and passes
# params as argument three. Base AIRLIFT uses UnitCommandResults and argument four.
def _context(unit_id: int, action: str) -> str:
    if type(unit_id) is not int or not 0 <= unit_id <= 2147483647 or action not in (*AIR_ACTIONS, "rebase"):
        raise ValueError("Invalid full unit ID or air action")
    name = "REBASE" if action == "rebase" else AIR_ACTIONS[action]
    return W_CORE + LUA_DENSE_LEN + f'''
local id,action,name={unit_id},{j(action)},{j(name)}
''' + '''
local flying=name=="DEPLOY" or name=="REBASE"
local function active(r)
 local u=wUnit(r.owner,id,"UNIT_ID_CHANGED",true)
 assert(u:GetType()==r.unitType and u:GetX()==r.fx and u:GetY()==r.fy
  and u:GetMovesRemaining()==r.moves,"ACTOR_CHANGED")
 if flying then assert(UnitManager.GetActivityType(u)==r.activity,"ACTIVITY_CHANGED") end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_CHANGED")
 return u
end
local function options()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r=wScope();assert(sameScope(r),"SCOPE_UNKNOWN")
 local u=wUnit(r.owner,id,"UNIT_ID_CHANGED",true)
 r.id,r.unitType,r.fx,r.fy=id,wInt(u:GetType(),0),wInt(u:GetX(),0),wInt(u:GetY(),0)
 r.moves=wNonneg(u:GetMovesRemaining(),"MOVES_UNKNOWN")
 local row=GameInfo.Units[r.unitType]
 assert(row and row.Domain==(flying and "DOMAIN_AIR" or "DOMAIN_LAND"),"WRONG_DOMAIN")
 if name=="MOVE_JUMP" then assert(row.UnitType=="UNIT_GIANT_DEATH_ROBOT","NOT_A_GIANT_DEATH_ROBOT") end
 r.ignore=flying and (row.IgnoreMoves==true or row.IgnoreMoves==1)
 r.intercepting=false
 if flying then
  r.intercept=wInt(ActivityTypes.ACTIVITY_INTERCEPT,0,"INTERCEPT_UNKNOWN")
  r.activity=wInt(UnitManager.GetActivityType(u),0,"ACTIVITY_UNKNOWN")
  r.intercepting=r.activity==r.intercept
 end
 local t,plots
 if flying then
  t=UnitOperationTypes;r.op=wInt(t[name],nil,"OPERATION_UNKNOWN")
  plots=UnitManager.GetOperationTargets(u,r.op)[UnitOperationResults.PLOTS]
 else
  t=UnitCommandTypes;r.op=wInt(t[name],nil,"COMMAND_UNKNOWN")
  local results=UnitManager.GetCommandTargets(u,r.op)
  if name=="AIRLIFT" then plots=results[UnitCommandResults.PLOTS] else plots=results[CityCommandResults.PLOTS] end
 end
 assert(t.PARAM_X~=nil and t.PARAM_Y~=nil and t.PARAM_X~=t.PARAM_Y,"INVALID_COORDINATE_KEYS")
 r.px,r.py=t.PARAM_X,t.PARAM_Y
 assert(_denseLen(plots),"TARGETS_UNKNOWN")
 local seen={}
 for _,idx in ipairs(plots) do
  assert(scopeIndex(idx) and not seen[idx],"AMBIGUOUS_TARGETS");seen[idx]=true
 end
 return r,u,plots,seen
end
local function check(r,u,x,y)
 -- The native list can include the current base. A changed activity is
 -- observable there even when the aircraft has not changed coordinates.
 if not r.ignore and r.moves==0 then return false end
 if action=="return_to_base" and not r.intercepting then return false end
 if r.fx==x and r.fy==y and action~="return_to_base" and not (name=="DEPLOY" and not r.intercepting) then return false end
 local p={[r.px]=x,[r.py]=y}
 local allowed
 if flying then allowed=UnitManager.CanStartOperation(u,r.op,nil,p)
 elseif name=="AIRLIFT" then allowed=UnitManager.CanStartCommand(u,r.op,nil,p)
 else allowed=UnitManager.CanStartCommand(u,r.op,p) end
 assert(p[r.px]==x and p[r.py]==y,"PARAMETERS_CHANGED")
 for key in pairs(p) do assert(key==r.px or key==r.py,"PARAMETERS_CHANGED") end
 return wBool(allowed,"ELIGIBILITY_UNKNOWN"),p
end
'''


def build_targets(unit_id: int, action: str) -> str:
    return emit('''
local ok,err=pcall(function()
 local r,u,plots=options()
 local lines={}
 for _,idx in ipairs(plots) do
  local plot=Map.GetPlotByIndex(idx);assert(plot and plot:GetIndex()==idx,"PLOT_UNKNOWN")
  local x,y=wInt(plot:GetX(),0),wInt(plot:GetY(),0)
  local known,allowed=pcall(check,r,u,x,y)
  lines[#lines+1]="AIR_ACTION_PLOT|"..x.."|"..y.."|"..(known and tostring(allowed) or "unknown")
 end
 active(r)
 print("AIR_ACTION_SCOPE|"..r.owner.."|"..string.format("%.0f",r.turn).."|"..string.format("%.0f",r.seed).."|"..r.civ)
 print("AIR_ACTION_UNIT|"..id.."|"..action.."|"..r.fx.."|"..r.fy.."|"..r.moves.."|"..tostring(r.intercepting).."|"..#lines)
 for _,line in ipairs(lines) do print(line) end
end)
if not ok then print("AIR_ACTION_ERROR|"..tostring(err)) end''', _context(unit_id, action))


def parse_targets(lines: list[str], unit_id: int, action: str) -> dict:
    if err := next((s for s in lines if s.startswith("AIR_ACTION_ERROR|")), None):
        raise ValueError(err.split("|", 1)[1])
    scope = one_row(lines, "AIR_ACTION_SCOPE|", 5)
    unit = one_row(lines, "AIR_ACTION_UNIT|", 8)
    if not scope or not unit or unit[1:3] != [str(unit_id), action] or unit[6] not in ("true", "false"):
        raise ValueError("Missing or ambiguous air target report")
    civ, seed = native_game_identity(scope[4], scope[3])
    identity = {"civilization": civ, "seed": seed, "player_id": native_integer(scope[1], minimum=0, maximum=63),
                "turn": native_integer(scope[2], minimum=0)}
    moves = finite_num(unit[5], minimum=0)
    targets, seen = [], set()
    for line in lines:
        if not line.startswith("AIR_ACTION_PLOT|"):
            continue
        _, sx, sy, permission = line.split("|")
        xy = native_integer(sx, minimum=0), native_integer(sy, minimum=0)
        if xy in seen or permission not in {"true", "false", "unknown"}:
            raise ValueError("Ambiguous plot or permission")
        seen.add(xy)
        targets.append({"x": xy[0], "y": xy[1], "allowed": None if permission == "unknown" else permission == "true"})
    if moves is None or len(targets) != native_integer(unit[7], minimum=0):
        raise ValueError("Incomplete air target report")
    return {"status": "partial" if any(t["allowed"] is None for t in targets) else "ready", "identity": identity,
            "data": {"id": unit_id, "action": action, "x": native_integer(unit[3], minimum=0),
                     "y": native_integer(unit[4], minimum=0), "moves": moves, "intercepting": unit[6] == "true", "targets": targets}}


def build_submit(unit_id: int, action: str, x: int, y: int, token: str) -> str:
    return emit(f'''
local targetX,targetY,token={x},{y},{j(token)}
local ok,r=pcall(function()
 assert(__civmcpAir==nil or __civmcpAir.closed==true,"PRIOR_AIR_ACTION_UNRESOLVED")
 local s,u,_,seen=options()
 local plot=Map.GetPlot(targetX,targetY)
 assert(plot and plot:GetX()==targetX and plot:GetY()==targetY and seen[plot:GetIndex()],"TARGET_NOT_ELIGIBLE")
 local allowed,p=check(s,u,targetX,targetY)
 assert(allowed,"CANNOT_START")
 s.token,s.action,s.x,s.y,s.params=token,action,targetX,targetY,p
 local event=flying and "UnitOperationStarted" or "UnitCommandStarted"
 wCheckEv({{event}})
 if flying then s.request=UnitManager.RequestOperation else s.request=UnitManager.RequestCommand end
 assert(type(s.request)=="function","REQUEST_UNAVAILABLE")
 s.handlers={{}}
 s.handlers[event]=function(owner,uid,op)
  if wEvent(s,__civmcpAir,owner,uid) then
   if op~=s.op or s.started then s.invalid=true else s.started=true end
  end
 end
 return s
end)
if not ok then print("ERR:AIR_ACTION_REFUSED|"..tostring(r));print("{SENTINEL}");return end
local ready,actor=pcall(function()
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 return active(r)
end)
if not ready then wRetire(r);print("ERR:AIR_ACTION_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
__civmcpAir=r;r.entered=true
local sent,res=pcall(r.request,actor,r.op,r.params)
if not sent or res==false then print("ERR:OUTCOME_UNKNOWN|Air action entered without a complete return");print("{SENTINEL}");return end
r.returned=true
print("OK:AIR_ACTION_REQUESTED|"..action.."|"..id)''', _context(unit_id, action))


# A base may store its roster on a plot, district (including the city center)
# or carrier. Capacity alone does not establish that this aircraft arrived.
_BASED = '''
local function stationed(r)
 local function has(list)
  if not _denseLen(list) then return false end
  local count=0
  for _,u in ipairs(list) do
   if u:GetOwner()==r.owner and u:GetID()==r.id then count=count+1 end
  end
  return count==1
 end
 local p=Map.GetPlot(r.x,r.y)
 if has(p:GetAirUnits()) then return true end
 local districtId=p:GetDistrictID()
 if scopeIndex(districtId) and Players[p:GetOwner()] then
  local district=Players[p:GetOwner()]:GetDistricts():FindID(districtId)
  if district then
   local present,units=district:GetAirUnits()
   if present==true and has(units) then return true end
  end
 end
 for _,carrier in ipairs(Units.GetUnitsInPlot(p)) do
  if carrier:GetAirSlots()>0 then
   local present,units=carrier:GetAirUnits()
   if present==true and has(units) then return true end
  end
 end
 return false
end
'''


def build_query(unit_id: int, action: str, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpAir
local ok,left=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.id=={unit_id} and r.action=={j(action)} and r.x=={x} and r.y=={y})
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and wEntity(r,u,r,{{{{"GetID","id",scopeIndex}},{{"GetOwner","owner",scopePlayer}},{{"GetType","unitType",scopeIndex}}}}))
 assert(r.entered==true and r.returned==true and r.started==true)
 assert(u:GetX()==r.x and u:GetY()==r.y)
 local mv=wNonneg(u:GetMovesRemaining())
 assert(mv<r.moves or (r.ignore and mv==r.moves))
 if r.intercept~=nil then
  local current=wInt(UnitManager.GetActivityType(u),0)
  if r.action=="return_to_base" then assert(current~=r.intercept and stationed(r))
  else assert(current==r.intercept) end
 end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 return mv
end)
if ok then
 r.closed=true;wRetire(r)
 print("AIR_ACTION_CONFIRMED|"..r.token.."|"..r.id.."|"..r.action.."|"..r.fx.."|"..r.fy.."|"..r.x.."|"..r.y.."|"..r.moves.."|"..left.."|"..tostring(r.ignore).."|"..tostring(r.intercepting).."|"..(r.intercept==nil and "LANDED" or r.action=="return_to_base" and "STATIONED" or "INTERCEPT"))
else print("AIR_ACTION_OBSERVED|{token}|UNKNOWN") end''', W_CORE, LUA_DENSE_LEN, _BASED if action == "return_to_base" else "")


def parse_confirmation(lines: list[str], unit_id: int, action: str, x: int, y: int, token: str) -> str | None:
    row = one_row(lines, "AIR_ACTION_CONFIRMED|", 13, forbidden=("AIR_ACTION_OBSERVED|",))
    if not row or row[1:4] != [token, str(unit_id), action] or row[6:8] != [str(x), str(y)]:
        return None
    try:
        origin = tuple(native_integer(v, minimum=0) for v in row[4:6])
    except ValueError:
        return None
    before, after = (finite_num(v, minimum=0) for v in row[8:10])
    if before is None or after is None or after > before or any(v not in ("true", "false") for v in row[10:12]):
        return None
    ignore, patrolling = (v == "true" for v in row[10:12])
    expected = {"DEPLOY": "INTERCEPT", "REBASE": "STATIONED"}.get(AIR_ACTIONS[action], "LANDED")
    if row[12] != expected or (before == after and not ignore):
        return None
    if expected == "LANDED" and (ignore or patrolling or origin == (x, y)):
        return None
    if expected == "STATIONED" and not patrolling or expected == "INTERCEPT" and patrolling and origin == (x, y):
        return None
    return (f"AIR_ACTION_CONFIRMED|{action}|unit:{unit_id}|at:{x},{y}|from:{origin[0]},{origin[1]}"
            f"|moves:{before:g}->{after:g}|effect:{expected}")
