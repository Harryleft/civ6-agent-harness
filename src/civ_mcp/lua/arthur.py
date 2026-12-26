"""Arthur's Accolade, a plot-targeted TRANSFORM_UNIT command."""

from civ_mcp.lua.mode_common import COMMAND_OBSERVER, Request
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, native_integer
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


_CTX = W_CORE + COMMAND_OBSERVER + """
local function lifespan(u)
 return wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"LIFESPAN_UNAVAILABLE")
end
-- The command takes coordinates, not a unit ID. Bind the only owned land combat
-- unit on the plot and exclude pre-existing knights elsewhere from the result.
local function militaryAt(r)
 local owned,found={},nil
 for _,u in Players[r.owner]:GetUnits():Members() do
  local id=wInt(u:GetID(),0)
  assert(u:GetOwner()==r.owner and not owned[id],"ROSTER_UNKNOWN")
  owned[id]=true
  if u:GetX()==r.x and u:GetY()==r.y then
   local info=GameInfo.Units[u:GetType()]
   if info.Domain=="DOMAIN_LAND" and info.FormationClass=="FORMATION_CLASS_LAND_COMBAT" then
    assert(not found and id~=r.id and type(info.UnitType)=="string","TARGET_AMBIGUOUS")
    found={id=id,kind=u:GetType(),name=info.UnitType}
   end
  end
 end
 assert(found and owned[r.id],"TARGET_UNAVAILABLE")
 return found,owned
end
"""


def build_submit(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    return emit(f'''
local pending
local ok,r,actor=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r=wScope(Game.GetLocalPlayer(),{{id={unit_id},x={x},y={y},token={j(token)}}})
 local u=wUnit(r.owner,r.id,"ARTHUR_CHANGED",true)
 r.unitType=wInt(u:GetType(),0)
 assert(GameInfo.Units[r.unitType].UnitType=="UNIT_HERO_ARTHUR","NOT_ARTHUR")
 r.life,r.charges=lifespan(u),wInt(u:GetActionCharges(),1,"NO_CHARGES_OR_UNKNOWN")
 r.moves=wInt(u:GetMovesRemaining(),1,"NO_MOVES_OR_UNKNOWN")
 r.ax,r.ay=wInt(u:GetX(),0),wInt(u:GetY(),0)
 assert(Map.GetPlotDistance(r.ax,r.ay,r.x,r.y)==1,"TARGET_NOT_ADJACENT")
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot and plot:GetX()==r.x and plot:GetY()==r.y,"INVALID_PLOT")
 local before=militaryAt(r)
 assert(before.name~="UNIT_QUESTING_KNIGHT","ALREADY_KNIGHT")
 r.command=wInt(UnitCommandTypes.TRANSFORM_UNIT)
 local plots=UnitManager.GetCommandTargets(u,r.command)[CityCommandResults.PLOTS]
 assert(_denseLen(plots),"TARGETS_UNKNOWN")
 local n=0
 for _,index in ipairs(plots) do
  if wInt(index,0)==plot:GetIndex() then n=n+1 end
 end
 assert(n==1,"TARGET_NOT_ELIGIBLE")
 assert(UnitCommandTypes.PARAM_X~=UnitCommandTypes.PARAM_Y,"INVALID_COORDINATE_KEYS")
 r.params={{[UnitCommandTypes.PARAM_X]=r.x,[UnitCommandTypes.PARAM_Y]=r.y}}
 pending=r;armCommand(r,r.command)
 assert(UnitManager.CanStartCommand(u,r.command,r.params)==true,"CANNOT_TRANSFORM")
 r.target,r.owned=militaryAt(r)
 assert(before.id==r.target.id and before.kind==r.target.kind,"TARGET_CHANGED")
 local actor=wUnit(r.owner,r.id,"ARTHUR_CHANGED",true)
 assert(actor:GetType()==r.unitType and actor:GetX()==r.ax and actor:GetY()==r.ay
  and actor:GetMovesRemaining()==r.moves and actor:GetActionCharges()==r.charges
  and lifespan(actor)==r.life,"ARTHUR_CHANGED")
 assert(type(UnitManager.RequestCommand)=="function" and not gameTerminal(r.owner)
  and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true
  and UI.IsGameCoreBusy()==false and sameScope(r),"CONTEXT_CHANGED")
 assert(r.params[UnitCommandTypes.PARAM_X]==r.x and r.params[UnitCommandTypes.PARAM_Y]==r.y,"TARGET_CHANGED")
 return r,actor
end)
if not ok then wRetire(pending);print("ERR:TRANSFORM_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpArthur=r;r.entered=true
local sent,res=pcall(UnitManager.RequestCommand,actor,r.command,r.params)
r.returned=sent and (res==nil or res==true)
if r.returned then print("OK:TRANSFORM_REQUESTED|unit:{unit_id}|at:{x},{y}")
else print("MAYBE:TRANSFORM_RESPONSE_UNCONFIRMED") end''', _CTX, LUA_DENSE_LEN, LUA_GAME_TERMINAL)


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    return emit(f'''
local r=__civmcpArthur
local ok,row=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.x=={x} and r.y=={y} and r.returned and r.started)
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and wEntity(r,u,r,{{{{"GetOwner","owner",scopePlayer}},{{"GetID","id",scopeIndex}},
  {{"GetType","unitType",scopeIndex}},{{"GetX","ax",scopeIndex}},{{"GetY","ay",scopeIndex}}}}))
 local charges,moves=wInt(u:GetActionCharges(),0),wInt(u:GetMovesRemaining(),0)
 -- TRANSFORM_UNIT_HELP specifies one charge and one movement per accolade.
 assert(charges==r.charges-1 and moves==r.moves-1 and lifespan(u)==r.life)
 local knight,owned=militaryAt(r)
 assert(knight.name=="UNIT_QUESTING_KNIGHT")
 if knight.id~=r.target.id then
  assert(not owned[r.target.id] and not r.owned[knight.id])
 end
 local k=wUnit(r.owner,knight.id,"KNIGHT_CHANGED",true)
 assert(k:GetType()==knight.kind and k:GetX()==r.x and k:GetY()==r.y)
 local life=lifespan(k)
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 return table.concat({{"TRANSFORM_CONFIRMED",r.token,r.id,r.x,r.y,r.target.id,knight.id,life,
  r.charges,charges,r.moves,moves,r.life}},"|")
end)
if ok then wRetire(r);print(row) else print("TRANSFORM_OBSERVED|{token}") end''', _CTX)


def confirm(lines: list[str], req: Request) -> str | None:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    row = one_row(lines, "TRANSFORM_CONFIRMED|", 13, forbidden=("TRANSFORM_OBSERVED|",))
    if not row or row[1:5] != [token, str(unit_id), str(x), str(y)]:
        return None
    try:
        target, knight, life, charges, left, moves, remaining = (native_integer(v, minimum=0) for v in row[5:12])
        hero_life = native_integer(row[12], minimum=1)
    except ValueError:
        return None
    if unit_id in (target, knight) or not life or charges - left != 1 or moves - remaining != 1:
        return None
    return (f"TRANSFORMED|unit:{unit_id}|at:{x},{y}|target:{target}|knight:{knight}|lifespan:{life}"
            f"|charges:{charges}->{left}|moves:{moves}->{remaining}|arthur_lifespan:{hero_life}")
