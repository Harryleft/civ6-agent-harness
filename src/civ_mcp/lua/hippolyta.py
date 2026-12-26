"""Hippolyta's command targets a plot. Bind the occupants before requesting it."""

from civ_mcp.lua.mode_common import COMMAND_OBSERVER, Request
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, fmt_num, j, one_row

_CONTEXT = W_CORE + COMMAND_OBSERVER + LUA_DENSE_LEN + '''
local spec={{"GetOwner","owner",scopePlayer},{"GetID","id",scopeIndex},{"GetType","unitType",scopeIndex},
            {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function identity(u)
 return {owner=u:GetOwner(),id=wInt(u:GetID(),0),unitType=wInt(u:GetType(),0),x=wInt(u:GetX(),0),y=wInt(u:GetY(),0)}
end
local function hero(r)
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and wEntity(r,u,r.actor,spec) and GameInfo.Units[u:GetType()].UnitType=="UNIT_HERO_HIPPOLYTA","HERO_CHANGED")
 assert(wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"HERO_EXPIRED_OR_UNKNOWN")==r.life,"LIFESPAN_CHANGED")
 return u
end
local function occupants(r)
 local vis=PlayersVisibility[r.owner]
 assert(vis:IsVisible(r.x,r.y)==true,"PLOT_NOT_VISIBLE")
 local list=Units.GetUnitsInPlotLayerID(r.x,r.y,MapLayers.ANY)
 assert(_denseLen(list),"OCCUPANTS_UNKNOWN")
 local seen,changed={},nil
 for _,u in ipairs(list) do
  if u:GetOwner()==r.owner or vis:IsUnitVisible(u)==true then
   local now=identity(u)
   assert(scopePlayer(now.owner) and now.x==r.x and now.y==r.y,"TARGET_CHANGED")
   -- Match the slot first so wEntity records a conflicting full ID permanently.
   local key=now.owner..":"..(now.id%65536)
   assert(not seen[key],"DUPLICATE_TARGET")
   local prev=r.before and r.before[key]
   if r.before then assert(prev and wEntity(r,u,prev,spec),"TARGET_CHANGED") end
   now.moves=wNonneg(u:GetMovesRemaining())
   now.maximum=wNonneg(u:GetMaxMoves())
   now.attacks=wInt(u:GetAttacksRemaining(),0)
   if prev then
    assert(now.maximum==prev.maximum,"TARGET_CHANGED")
    if now.moves~=prev.moves or now.attacks~=prev.attacks then
     assert(r.entered and not changed and now.moves==prev.maximum and now.moves>=prev.moves
            and now.attacks>=prev.attacks,"RESTORATION_UNCONFIRMED")
     if now.attacks==0 then
      local info=GameInfo.Units[now.unitType]
      assert(info.Combat==0 and info.RangedCombat==0 and info.Bombard==0,"ATTACKS_UNCONFIRMED")
     end
     changed=key
    end
   end
   seen[key]=now
  end
 end
 assert(next(seen),"NO_VISIBLE_TARGET")
 for key in pairs(r.before or {}) do assert(seen[key],"TARGET_MISSING") end
 return seen,changed
end
'''


def build_submit(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    return emit(f'''
local pending
local ok,r,actor=pcall(function()
 assert(__civmcpHippolyta==nil or __civmcpHippolyta.closed==true,"PRIOR_REQUEST_UNRESOLVED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local s=wScope();s.id,s.x,s.y,s.token={unit_id},{x},{y},{j(token)}
 local u=wUnit(s.owner,s.id,"HERO_CHANGED",true)
 s.actor=identity(u);s.life=wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"HERO_EXPIRED_OR_UNKNOWN")
 hero(s)
 local plot=Map.GetPlot(s.x,s.y)
 assert(plot and plot:GetX()==s.x and plot:GetY()==s.y,"TARGET_UNKNOWN")
 local cmd=UnitCommandTypes.RESTORE_UNIT_MOVES
 assert(scopeInteger(cmd) and type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 -- The engine owns range, friendship, action history and once-per-turn eligibility.
 local plots=UnitManager.GetCommandTargets(u,cmd)[CityCommandResults.PLOTS]
 assert(_denseLen(plots),"TARGETS_UNKNOWN")
 local matches=0
 for _,index in ipairs(plots) do
  assert(scopeIndex(index),"TARGETS_UNKNOWN")
  if index==plot:GetIndex() then matches=matches+1 end
 end
 assert(matches==1,"TARGET_NOT_ELIGIBLE")
 s.before=occupants(s)
 local px,py=UnitCommandTypes.PARAM_X,UnitCommandTypes.PARAM_Y
 assert(px~=py,"COMMAND_PARAMS_UNKNOWN")
 s.cmd,s.params=cmd,{{[px]=s.x,[py]=s.y}}
 pending=s;armCommand(s,cmd)
 assert(UnitManager.CanStartCommand(u,cmd,s.params)==true,"CANNOT_RESTORE")
 occupants(s)
 local current=hero(s)
 assert(s.params[px]==s.x and s.params[py]==s.y and sameScope(s) and UI.IsGameCoreBusy()==false,"SCOPE_CHANGED")
 return s,current
end)
if not ok then wRetire(pending);print("ERR:RESTORE_UNIT_MOVES_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpHippolyta=r;r.entered=true
local sent,result=pcall(UnitManager.RequestCommand,actor,r.cmd,r.params)
if not sent or (result~=nil and result~=true) then
 print("ERR:OUTCOME_UNKNOWN|Hippolyta command interrupted");print("{SENTINEL}");return
end
r.returned=true
print("OK:RESTORE_UNIT_MOVES_REQUESTED|unit:{unit_id}|at:{x},{y}")''', _CONTEXT)


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    return emit(f'''
local r=__civmcpHippolyta
local ok,row=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.x=={x} and r.y=={y},"RECEIPT_MISMATCH")
 assert(r.entered and r.returned and r.started and sameScope(r) and UI.IsGameCoreBusy()==false,"REQUEST_UNCONFIRMED")
 local units,key=occupants(r)
 hero(r)
 assert(key and sameScope(r) and UI.IsGameCoreBusy()==false,"EFFECT_UNCONFIRMED")
 local a,b=r.before[key],units[key]
 return table.concat({{"RESTORE_CONFIRMED",r.token,r.id,r.x,r.y,b.owner,b.id,a.moves,b.moves,b.maximum,a.attacks,b.attacks}},"|")
end)
if ok then wRetire(r);r.closed=true;print(row) else print("RESTORE_OBSERVED|"..tostring(row)) end''', _CONTEXT)


def confirm(lines: list[str], req: Request) -> str | None:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    row = one_row(lines, "RESTORE_CONFIRMED|", 12, forbidden=("RESTORE_OBSERVED|",))
    if not row or row[1:5] != [token, str(unit_id), str(x), str(y)]:
        return None
    if not all(len(v) <= 10 and v.isascii() and v.isdecimal() for v in row[5:7] + row[10:]):
        return None
    before, after, maximum = (finite_num(v, minimum=0) for v in row[7:10])
    attacks, restored = map(int, row[10:])
    if before is None or after is None or after != maximum or before > after or attacks > restored:
        return None
    if before == after and attacks == restored:
        return None
    return (f"UNIT_MOVES_RESTORED|unit:{unit_id}|at:{x},{y}|owner:{row[5]}|target:{row[6]}"
            f"|moves:{fmt_num(before)}->{fmt_num(after)}|attacks:{attacks}->{restored}")
