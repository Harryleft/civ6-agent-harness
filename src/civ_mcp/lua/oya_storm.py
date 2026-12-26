"""Oya's Storm is a self-centred command. Confirm effects on visible neighbours only."""

from civ_mcp.lua.mode_common import Request
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row

_CTX = W_CORE + '''
local identity={{"GetOwner","owner",scopePlayer},{"GetID","id",scopeIndex},{"GetType","unitType",scopeIndex},
                {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function original(r,s)
 local a=UnitManager.GetUnit(s.owner,s.id%65536)
 local b=Players[s.owner]:GetUnits():FindID(s.id)
 if s.removed and not a and not b then return nil end
 assert(a and b and wEntity(r,a,s,identity) and wEntity(r,b,s,identity) and not s.removed,"UNIT_CHANGED")
 return a
end
local function actor(r)
 local u=original(r,r)
 assert(GameInfo.Units[r.unitType].UnitType=="UNIT_HERO_OYA","NOT_OYA")
 assert(wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"LIFESPAN_UNKNOWN_OR_EXPIRED")==r.life,"LIFESPAN_CHANGED")
 return u
end
'''

_PREPARE = LUA_GAME_TERMINAL + '''
local function affected(r,u,x,y)
 local owner=u:GetOwner()
 local own=owner==r.owner
 if not own and Players[r.owner]:GetDiplomacy():IsAtWarWith(owner)~=true
    and Players[owner]:IsBarbarian()~=true then return end
 local max,damage=wInt(u:GetMaxDamage(),1),wInt(u:GetDamage(),0)
 assert(damage<max,"INVALID_HEALTH")
 if own and damage==0 then return end
 local s={owner=owner,id=u:GetID(),unitType=u:GetType(),x=x,y=y,max=max,before=damage}
 s.after=own and math.max(0,damage-r.strength) or math.min(max,damage+r.strength)
 assert(original(r,s):GetDamage()==damage,"TARGET_CHANGED")
 return s
end
local function neighbours(r)
 local vis=PlayersVisibility[r.owner]
 local targets={}
 for d=0,DirectionTypes.NUM_DIRECTION_TYPES-1 do
  local plot=Map.GetAdjacentPlot(r.x,r.y,d)
  if plot then
   local x,y=plot:GetX(),plot:GetY()
   if vis:IsVisible(x,y)==true then
    for _,u in ipairs(Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY)) do
     if vis:IsUnitVisible(u)==true then
      local s=affected(r,u,x,y)
      if s then targets[s.owner..":"..s.id]=s end
     end
    end
   end
  end
 end
 assert(next(targets),"NO_OBSERVABLE_STORM_TARGET")
 return targets
end
local function eligible(r)
 local u=actor(r)
 assert(not gameTerminal(r.owner) and Players[r.owner]:IsTurnActive()==true and GameConfiguration.IsPaused()==false,"INACTIVE_TURN")
 assert(UnitManager.CanStartCommand(u,r.command,false,true)==true,"CANNOT_START_STORM")
 assert(actor(r):GetActionCharges()==r.charges and wNum(u:GetMovesRemaining())>0,"NO_CHARGE_OR_MOVES")
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"BUSY_OR_SCOPE_CHANGED")
 return u
end
'''


def build_submit(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit(f'''
local ok,r=pcall(function()
 local r=wScope(nil,{{token={j(token)},id={unit_id},handlers={{}}}})
 local u=wUnit(r.owner,r.id,"OYA_ID_CHANGED",true)
 r.unitType,r.x,r.y=u:GetType(),u:GetX(),u:GetY()
 r.life=u:GetProperty(UnitPropertyKeys.LifespanRemaining)
 r.charges=wInt(u:GetActionCharges(),1,"NO_CHARGE")
 r.command=wInt(GameInfo.UnitCommands.UNITCOMMAND_AREA_DAMAGE_HEAL.Hash)
 local rows=DB.Query("SELECT Value FROM TypeProperties WHERE Type='UNITCOMMAND_AREA_DAMAGE_HEAL' AND Name='STRENGTH'")
 assert(#rows==1,"STRENGTH_UNKNOWN")
 r.strength=wInt(tonumber(rows[1].Value),1,"STRENGTH_UNKNOWN")
 assert(type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 wCheckEv({{"UnitCommandStarted","UnitRemovedFromMap"}})
 eligible(r)
 r.targets=neighbours(r)
 return r
end)
if not ok then print("ERR:OYA_STORM_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpOyaStorm);__civmcpOyaStorm=r
r.handlers.UnitCommandStarted=function(owner,id,command)
 if wEvent(r,__civmcpOyaStorm,owner,id) then
  if command==r.command then r.started=true else r.invalid=true end
 end
end
r.handlers.UnitRemovedFromMap=function(owner,id)
 if __civmcpOyaStorm~=r or not r.entered or not sameScope(r) then return end
 if owner==r.owner and id==r.id then r.invalid=true end
 for _,s in pairs(r.targets) do if owner==s.owner and id==s.id then s.removed=true end end
end
local ready,u=pcall(function()
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 local u=eligible(r)
 local current=neighbours(r)
 for key,s in pairs(r.targets) do
  local now=current[key]
  assert(now and now.unitType==s.unitType and now.x==s.x and now.y==s.y
         and now.before==s.before and now.max==s.max,"TARGET_CHANGED")
  current[key]=nil
 end
 assert(not next(current),"TARGET_CHANGED")
 assert(sameScope(r),"SCOPE_CHANGED")
 return u
end)
if not ready then wRetire(r);print("ERR:OYA_STORM_REFUSED|"..tostring(u));print("{SENTINEL}");return end
r.entered=true
local sent,response=pcall(UnitManager.RequestCommand,u,r.command)
r.returned=sent and (response==nil or response==true)
if r.returned then print("OYA_STORM_REQUESTED|"..r.token)
else print("OYA_STORM_ENTERED_UNKNOWN|"..r.token) end''', _CTX, _PREPARE)


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit(f'''
local r=__civmcpOyaStorm
local ok,details=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and sameScope(r),"RECEIPT_OR_SCOPE_CHANGED")
 local u=actor(r)
 assert(r.entered and r.returned and r.started and UI.IsGameCoreBusy()==false,"COMMAND_PENDING")
 local charges=u:GetActionCharges()
 assert(charges==r.charges-1 and u:GetMovesRemaining()==0,"COST_PENDING")
 local damage,healing,kills=0,0,0
 for _,s in pairs(r.targets) do
  local target=original(r,s)
  if s.after==s.max then
   assert(s.removed and target==nil,"KILL_PENDING")
   kills=kills+1
  else
   assert(target and PlayersVisibility[r.owner]:IsUnitVisible(target)==true,"TARGET_UNKNOWN")
   assert(target:GetMaxDamage()==s.max and target:GetDamage()==s.after,"HEALTH_PENDING")
  end
  if s.owner==r.owner then healing=healing+s.before-s.after else damage=damage+s.after-s.before end
 end
 assert(sameScope(r),"SCOPE_CHANGED")
 return table.concat({{charges,r.life,damage,healing,kills}},"|")
end)
if ok then wRetire(r);print("OYA_STORM_CONFIRMED|"..r.token.."|{unit_id}|"..details)
else print("OYA_STORM_OBSERVED|{token}|"..tostring(details)) end''', _CTX)


def confirm(rows: list[str], req: Request) -> str | None:
    unit_id, token = req.unit_id, req.token
    row = one_row(rows, "OYA_STORM_CONFIRMED|", 8, forbidden=("OYA_STORM_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)]:
        return None
    if not all(v.isascii() and v.isdecimal() and len(v) <= 10 for v in row[3:]):
        return None
    charges, life, damage, healing, kills = map(int, row[3:])
    if not life or not (damage or healing) or kills > damage:
        return None
    return (f"OYA_STORM|unit:{unit_id}|charges_remaining:{charges}|lifespan:{life}|moves_remaining:0"
            f"|visible_damage:{damage}|healing:{healing}|kills:{kills}")
