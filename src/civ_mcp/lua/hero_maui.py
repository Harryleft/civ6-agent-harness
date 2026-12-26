"""Maui's Inventions uses the actor's plot and a native random resource roll."""
import re

from civ_mcp.lua.mode_common import Request
from civ_mcp.lua._helpers import _LUA_KNOWN_RESOURCE
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row

_CTX = W_CORE + _LUA_KNOWN_RESOURCE + """
local identity={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","unitType",scopeIndex},
                {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function current(r)
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and wEntity(r,u,r,identity) and GameInfo.Units[r.unitType].UnitType=="UNIT_HERO_MAUI","MAUI_REQUIRED")
 assert(u:GetProperty(UnitPropertyKeys.LifespanRemaining)==r.life,"LIFESPAN_CHANGED")
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot and plot:GetX()==r.x and plot:GetY()==r.y and PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true,
        "PLOT_UNAVAILABLE")
 assert(plot:GetOwner()==-1 and plot:GetImprovementType()==-1 and plot:GetDistrictType()==-1,"EMPTY_UNOWNED_PLOT_REQUIRED")
 return u,plot
end
"""


def build_submit(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit(f"""
local r={{id={unit_id},token={j(token)},handlers={{}}}}
local ok,actor=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 wScope(Game.GetLocalPlayer(),r)
 local u=wUnit(r.owner,r.id,"ORIGINAL_UNIT_REQUIRED",true)
 r.unitType,r.x,r.y=wInt(u:GetType(),0),wInt(u:GetX(),0),wInt(u:GetY(),0)
 r.charges=wInt(u:GetActionCharges(),1,"NO_ACTION_CHARGES")
 r.life=wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"LIFESPAN_UNAVAILABLE")
 local cmd=GameInfo.UnitCommands.UNITCOMMAND_CREATE_RANDOM_RESOURCE
 assert(cmd and cmd.CommandType=="UNITCOMMAND_CREATE_RANDOM_RESOURCE" and type(UnitManager.RequestCommand)=="function",
        "COMMAND_UNAVAILABLE")
 r.command=wInt(cmd.Hash)
 local function eligible()
  local unit,plot=current(r)
  assert(unit:GetActionCharges()==r.charges and wNum(unit:GetMovesRemaining())>0,"MAUI_NOT_READY")
  return unit,plot
 end
 assert(UnitManager.CanStartCommand(eligible(),r.command,false,true)==true,"CANNOT_CREATE_RESOURCE")
 wCheckEv({{"UnitCommandStarted","UnitRemovedFromMap"}})
 wRetire(__civmcpMaui)
 __civmcpMaui=r
 r.handlers.UnitCommandStarted=function(owner,id,command)
  if wEvent(r,__civmcpMaui,owner,id) then
   if command==r.command then r.started=true else r.invalid=true end
  end
 end
 r.handlers.UnitRemovedFromMap=function(owner,id)
  if wEvent(r,__civmcpMaui,owner,id) then r.invalid=true end
 end
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 local unit,plot=eligible()
 -- A visibility-filtered resource read cannot prove absence. Do not expose hidden types.
 assert(plot:GetResourceType()==-1,"CANNOT_CREATE_RESOURCE")
 assert(Players[r.owner]:IsTurnActive()==true and GameConfiguration.IsPaused()==false,"INACTIVE_TURN")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_CHANGED_OR_BUSY")
 return unit
end)
if not ok then wRetire(r);print("ERR:MAUI_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
r.entered=true
local response=UnitManager.RequestCommand(actor,r.command)
r.returned=response==nil or response==true
if not r.returned then print("MAYBE:MAUI_RESPONSE_UNKNOWN");print("{SENTINEL}");return end
print("OK:MAUI_REQUESTED|unit:{unit_id}")""", _CTX)


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit(f"""
local r=__civmcpMaui
local ok,detail=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and sameScope(r))
 assert(r.entered and r.returned and r.started and UI.IsGameCoreBusy()==false)
 local unit,plot=current(r)
 local index=wInt(knownResourceIndex(r.owner,plot),0)
 local resource=GameInfo.Resources[index]
 local class=resource.ResourceClassType
 assert(class=="RESOURCECLASS_BONUS" or class=="RESOURCECLASS_LUXURY")
 assert(resource.ResourceType:match("^RESOURCE_[A-Z0-9_]+$"))
 -- The last charge is not evidence of hero death. Require the same actor at zero.
 local left=unit:GetActionCharges()
 assert(left==r.charges-1 and unit:GetMovesRemaining()==0)
 assert(sameScope(r) and __civmcpMaui==r)
 return r.x..","..r.y.."|"..resource.ResourceType.."|"..class.."|"..left.."|"..r.life
end)
if ok then
 wRetire(r)
 print("MAUI_CONFIRMED|"..r.token.."|"..r.id.."|"..detail)
else print("MAUI_UNCONFIRMED|{token}") end""", _CTX)


def confirm(lines: list[str], req: Request) -> str | None:
    unit_id, token = req.unit_id, req.token
    row = one_row(lines, "MAUI_CONFIRMED|", 8, forbidden=("MAUI_UNCONFIRMED|",))
    if not row or row[1:3] != [token, str(unit_id)]:
        return None
    location, resource, category, charges, life = row[3:]
    if not (re.fullmatch(r"[0-9]+,[0-9]+", location) and re.fullmatch(r"RESOURCE_[A-Z0-9_]+", resource)
            and category in {"RESOURCECLASS_BONUS", "RESOURCECLASS_LUXURY"}
            and re.fullmatch(r"[0-9]+", charges) and re.fullmatch(r"[1-9][0-9]*", life)):
        return None
    return (f"RESOURCE_CREATED|unit:{unit_id}|at:{location}|{resource}|{category}"
            f"|charges_remaining:{charges}|moves_remaining:0|lifespan_remaining:{life}")
