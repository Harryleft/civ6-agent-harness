"""Anansi removes a known bonus or luxury on his own plot."""
import re

from civ_mcp.lua.mode_common import Request
from civ_mcp.lua._helpers import _LUA_KNOWN_RESOURCE
from civ_mcp.lua._witness import SENTINEL, W_CORE, W_NUM_RE, emit, j, one_row

# A command-start event alone doesn't establish an effect. Keep the evidence
# scoped to the original tile/unit and report only the changes observed there.
_COMMON = W_CORE + _LUA_KNOWN_RESOURCE + '''
local actorFields={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","unitType",scopeIndex},
 {"GetHeroClassType","class",scopeIndex},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function actor(r)
 local u=wUnit(r.owner,r.id,"HERO_ID_CHANGED",true)
 assert(wEntity(r,u,r,actorFields) and sameScope(r),"HERO_CHANGED")
 local hero=GameInfo.HeroClasses[r.class]
 assert(hero.UnitType==GameInfo.Units[r.unitType].UnitType and hero.HeroClassType==r.hero,"HERO_CLASS_CHANGED")
 assert(wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"HERO_EXPIRED_OR_UNKNOWN")==r.life,"LIFESPAN_CHANGED")
 return u
end
local function tile(x,y)
 local p=Map.GetPlot(x,y)
 assert(p and p:GetX()==x and p:GetY()==y and PlayersVisibility[Game.GetLocalPlayer()]:IsVisible(x,y)==true,"PLOT_UNAVAILABLE")
 return p
end
local function resource(r,p)
 local id=wInt(knownResourceIndex(r.owner,p),0,"RESOURCE_UNAVAILABLE")
 local row=GameInfo.Resources[id]
 assert(row and (row.ResourceClassType=="RESOURCECLASS_BONUS" or row.ResourceClassType=="RESOURCECLASS_LUXURY"),"NOT_BONUS_OR_LUXURY")
 return id
end
local function progress(r,science)
 local ok,v=pcall(function()
  if science then
   local tech=Players[r.owner]:GetTechs()
   r.tech=r.tech or wInt(tech:GetResearchingTech(),0)
   return wNonneg(tech:GetResearchProgress(r.tech))
  end
  local culture=Players[r.owner]:GetCulture()
  r.civic=r.civic or wInt(culture:GetProgressingCivic(),0)
  return wNonneg(culture:GetCulturalProgress(r.civic))
 end)
 if ok then return v end
end
local function delta(before,after)
 if before and after and after>before then return tostring(after-before) end
 return "?"
end

local function sample(r)
 local p=tile(r.x,r.y)
 return {resource=resource(r,p),improvement=wInt(p:GetImprovementType(),-1),science=progress(r,true),culture=progress(r,false)}
end
local function effect(r)
 local b,p=r.before,tile(r.x,r.y)
 assert(p:GetResourceType()==-1 and p:GetImprovementType()==-1,"RESOURCE_OR_IMPROVEMENT_REMAINS")
 return "consumed="..b.resource..",improvement_before="..b.improvement..",science_progress="..delta(b.science,progress(r,true))..",culture_progress="..delta(b.culture,progress(r,false))
end
'''


def _intent(unit_id: int, token: str) -> str:
    return f'local id,cmd,token={unit_id},"RESOURCE_INSPIRE",{j(token)}'


def build_submit(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit('''
local r=wScope(nil,{id=id,command=cmd,token=token,handlers={}})
local ok,unit=pcall(function()
 assert(UI.IsGameCoreBusy()==false and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true,"INACTIVE_OR_BUSY")
 local u=wUnit(r.owner,id,"HERO_ID_CHANGED",true)
 r.class,r.unitType=wInt(u:GetHeroClassType(),0),wInt(u:GetType(),0)
 r.x,r.y=wInt(u:GetX(),0),wInt(u:GetY(),0)
 r.life=wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"HERO_EXPIRED_OR_UNKNOWN")
 r.hero=GameInfo.HeroClasses[r.class].HeroClassType
 local key="UNITCOMMAND_"..cmd
 local linked=false
 for row in GameInfo.HeroClassUnitCommands() do
  if row.HeroClassType==r.hero and row.UnitCommandType==key then linked=true end
 end
 assert(linked and type(r.hero)=="string","WRONG_HERO_COMMAND")
 r.hash=wInt(GameInfo.UnitCommands[key].Hash,nil,"COMMAND_UNAVAILABLE")
 assert(type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 assert(r.hero=="HEROCLASS_ANANSI" and GameInfo.Units[r.unitType].UnitType=="UNIT_HERO_ANANSI","NOT_ANANSI")
 r.charges=wInt(u:GetActionCharges(),1,"CHARGES_UNAVAILABLE")
 r.moves=wNonneg(u:GetMovesRemaining());assert(r.moves>0,"NO_MOVES")
 r.before=sample(r)
 wRetire(__civmcpAnansi)
 __civmcpAnansi=r
 r.handlers.UnitCommandStarted=function(owner,uid,hash)
  if wEvent(r,__civmcpAnansi,owner,uid) then
   if hash~=r.hash or r.started then r.invalid=true else r.started=true end
  end
 end
 wCheckEv({"UnitCommandStarted"})
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 assert(UnitManager.CanStartCommand(actor(r),r.hash,false,true)==true,"CANNOT_USE_HERO_COMMAND")
 local current=sample(r)
 assert(current.resource==r.before.resource and current.improvement==r.before.improvement,"RESOURCE_CHANGED")
 u=actor(r)
 assert(u:GetActionCharges()==r.charges and u:GetMovesRemaining()==r.moves,"CHARGES_CHANGED")
 assert(GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true and
        UI.IsGameCoreBusy()==false and sameScope(r),"SCOPE_CHANGED")
 return u
end)
if not ok then wRetire(r);print("ERR:HERO_REFUSED|"..tostring(unit));print("''' + SENTINEL + '''");return end
r.entered=true
local response=UnitManager.RequestCommand(unit,r.hash)
r.returned=response==nil or response==true
if r.returned then print("OK:HERO_REQUESTED|"..token) else print("MAYBE:HERO_RESPONSE_UNKNOWN") end''',
                _COMMON, _intent(unit_id, token))


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit('''
local r=__civmcpAnansi
local ok,result=pcall(function()
 assert(r and r.token==token and r.id==id and r.command==cmd ,"WRONG_RECEIPT")
 assert(r.entered and r.returned and r.started and UI.IsGameCoreBusy()==false,"AWAITING_HERO_COMMAND")
 local u=actor(r)
 local remaining=wInt(u:GetActionCharges(),0)
 assert(remaining==r.charges-1,"CHARGES_UNCHANGED")
 local charges=r.charges.."->"..remaining
 local change=effect(r)
 local moves=wNonneg(u:GetMovesRemaining())
 assert(moves==0,"TURN_END_UNCONFIRMED")
 assert(actor(r) and UI.IsGameCoreBusy()==false and __civmcpAnansi==r,"HERO_CHANGED")
 return table.concat({"HERO_CONFIRMED",token,id,cmd,r.x,r.y,charges,moves,r.life,change},"|")
end)
if ok then wRetire(r);print(result) else print("HERO_PENDING|"..tostring(result)) end''',
                _COMMON, _intent(unit_id, token))


_PROGRESS = rf"(?:[?]|{W_NUM_RE})"
_EFFECT = rf"consumed=[0-9]+,improvement_before=(?:-1|[0-9]+),science_progress={_PROGRESS},culture_progress={_PROGRESS}"


def confirm(rows: list[str], req: Request) -> str | None:
    unit_id, token = req.unit_id, req.token
    row = one_row(rows, "HERO_CONFIRMED|", 10, forbidden=("HERO_PENDING|",))
    if not row or row[1:4] != [token, str(unit_id), "RESOURCE_INSPIRE"]:
        return None
    x, y, charges, moves, life, change = row[4:]
    if not all(re.fullmatch(r"[0-9]+", v) for v in (x, y, life)) or life == "0" or moves != "0":
        return None
    spent = re.fullmatch(r"([0-9]+)->([0-9]+)", charges)
    if not spent or int(spent[1]) != int(spent[2])+1 or not re.fullmatch(_EFFECT, change):
        return None
    return f"HERO_COMMAND|unit:{unit_id}|resource_inspire|at:{x},{y}|charges:{charges}|moves:{moves}|lifespan:{life}|{change}"
