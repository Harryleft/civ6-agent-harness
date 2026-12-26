"""Recruit Followers is a parameterless unit command, not religious spread."""
import re

from civ_mcp.lua.mode_common import Request
from civ_mcp.lua._witness import SENTINEL, W_CORE, W_NUM_RE, emit, finite_num, j, one_row


_CONTEXT = W_CORE + '''
local citySpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local actorSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex},{"GetType","unitType",scopeIndex}}
local function charges(r,after)
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 local owned=Players[r.owner]:GetUnits():FindID(r.id)
 for _,actor in pairs({native=u,owned=owned}) do
  assert(wEntity(r,actor,r,actorSpec),"CULTIST_CHANGED")
 end
 if after and r.charges==1 then
  assert(r.removed and u==nil and owned==nil,"FINAL_CONSUMPTION_UNKNOWN")
  return 0
 end
 assert(not r.removed and u and owned,"CULTIST_MISSING")
 local n=wInt(u:GetActionCharges(),1,"NO_ACTION_CHARGES")
 assert(n==owned:GetActionCharges() and n==r.charges-(after and 1 or 0),"CHARGE_CHANGE_UNCONFIRMED")
 return n,u
end
local function loyalty(c) return wNonneg(c:GetCulturalIdentity():GetLoyalty(),"LOYALTY_UNKNOWN") end
local function observedLoyalty(r)
 local c=r.city
 local visible=PlayersVisibility[r.owner]:IsVisible(c.x,c.y)
 if visible==false and r.charges==1 then return r.visibleLoyalty end
 assert(visible==true,"TARGET_NOT_VISIBLE")
 local current=CityManager.GetCityAt(c.x,c.y)
 if current==nil then r.invalid=true end
 assert(wEntity(r,current,c,citySpec),"CITY_CHANGED")
 return loyalty(current)
end
'''

_SUBMIT = '''
-- UnitPanel sends only the command hash. Coordinates constrain the receipt,
-- never select a city for the engine.
local function adjacent(r)
 local target
 for d=0,5 do
  local plot=Map.GetAdjacentPlot(r.x,r.y,d)
  if plot then
   local x,y=wInt(plot:GetX(),0),wInt(plot:GetY(),0)
   assert(PlayersVisibility[r.owner]:IsVisible(x,y)==true,"ADJACENCY_UNKNOWN")
   local c=CityManager.GetCityAt(x,y)
   if c then
    assert(c:GetX()==x and c:GetY()==y and scopePlayer(c:GetOwner()),"CITY_UNKNOWN")
    if c:GetOwner()~=r.owner then
     assert(not target,"AMBIGUOUS_FOREIGN_CITY")
     target=c
    end
   end
  end
 end
 assert(target,"ADJACENT_FOREIGN_CITY_REQUIRED")
 return target
end
'''


def build_submit(req: Request) -> str:
    unit_id, token, target = req.unit_id, req.token, req.target
    expected = f'assert(r.city.x=={target[0]} and r.city.y=={target[1]},"CITY_MISMATCH")' if target else ""
    return emit(f'''
local r=wScope(nil,{{token={j(token)},id={unit_id},handlers={{}}}})
local ok,actor=pcall(function()
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"CORE_OR_SCOPE_UNKNOWN")
 local u=wUnit(r.owner,r.id,"ORIGINAL_CULTIST_REQUIRED",true)
 r.unitType,r.x,r.y=wInt(u:GetType(),0),wInt(u:GetX(),0),wInt(u:GetY(),0)
 assert(GameInfo.Units[r.unitType].UnitType=="UNIT_CULTIST","CULTIST_REQUIRED")
 r.charges=wInt(u:GetActionCharges(),1,"NO_ACTION_CHARGES")
 local cmd=GameInfo.UnitCommands.UNITCOMMAND_SPREAD_DISSENT
 assert(cmd and cmd.CommandType=="UNITCOMMAND_SPREAD_DISSENT" and scopeInteger(cmd.Hash)
  and type(UnitManager.RequestCommand)=="function","SPREAD_DISSENT_UNAVAILABLE")
 r.command=cmd.Hash
 local city=adjacent(r)
 r.city={{owner=city:GetOwner(),id=wInt(city:GetID(),0),x=city:GetX(),y=city:GetY()}}
 {expected}
 r.loyalty=loyalty(city)
 wCheckEv({{"UnitCommandStarted","UnitRemovedFromMap"}})
 wRetire(__civmcpCultist);__civmcpCultist=r
 r.handlers.UnitCommandStarted=function(owner,id,command)
  if wEvent(r,__civmcpCultist,owner,id) then
   if command==r.command then r.started=true else r.invalid=true end
  end
 end
 r.handlers.UnitRemovedFromMap=function(owner,id)
  if wEvent(r,__civmcpCultist,owner,id) then r.removed=true end
 end
 -- A final sacrifice can remove our only sight of the target.
 if r.charges==1 and Events.CityLoyaltyChanged then
  r.handlers.CityLoyaltyChanged=function(owner,id)
   if owner==r.city.owner and id==r.city.id and r.started and wOwnerEvent(r,__civmcpCultist,r.owner) then
    r.visibleLoyalty=nil
    local known,value=pcall(observedLoyalty,r)
    if known then r.visibleLoyalty=value end
   end
  end
 end
 if r.charges==1 and Events.GreatWorkCreated then
  r.handlers.GreatWorkCreated=function(owner,id,x,y,building,index)
   if wEvent(r,__civmcpCultist,owner,id) then r.work={{x=x,y=y,building=building,index=index}} end
  end
 end
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 assert(UnitManager.CanStartCommand(u,r.command,false,true)==true,"CANNOT_RECRUIT_FOLLOWERS")
 local current=adjacent(r)
 assert(wEntity(r,current,r.city,citySpec) and loyalty(current)==r.loyalty,"CITY_CHANGED")
 local _,actor=charges(r,false)
 assert(wNonneg(actor:GetMovesRemaining())>0 and sameScope(r) and UI.IsGameCoreBusy()==false,"NOT_READY")
 return actor
end)
if not ok then wRetire(r);print("ERR:RECRUIT_FOLLOWERS_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
r.entered=true
local result=UnitManager.RequestCommand(actor,r.command)
r.returned=result==nil or result==true
if not r.returned then print("MAYBE:RECRUIT_FOLLOWERS_RESPONSE_UNKNOWN");print("{SENTINEL}");return end
print("OK:RECRUIT_FOLLOWERS_REQUESTED|unit:{unit_id}")''', _CONTEXT, _SUBMIT)


_CONFIRM = '''
-- Losing the final charge does not itself prove that a relic entered a slot.
local function relic(r)
 local w=r.work
 assert(w and scopeIndex(w.index) and scopeIndex(w.building))
 local city=CityManager.GetCityAt(w.x,w.y)
 assert(city:GetOwner()==r.owner and city:GetX()==w.x and city:GetY()==w.y)
 local b=city:GetBuildings()
 local data=Game.GetGreatWorkDataFromIndex(w.index)
 local t=b:GetGreatWorkTypeFromIndex(w.index)
 local info=GameInfo.GreatWorks[t]
 assert(data.TurnCreated==r.turn and data.GreatWorkType==t and info.GreatWorkObjectType=="GREATWORKOBJECT_RELIC")
 for row in GameInfo.GreatWorks_MODE() do
  if row.GreatWorkType==info.GreatWorkType and row.RequiredGovernor=="GOVERNOR_VOIDSINGERS" then
   for i=0,wInt(b:GetNumGreatWorkSlots(w.building),0)-1 do
    if b:GetGreatWorkInSlot(w.building,i)==w.index then return info.GreatWorkType end
   end
  end
 end
end
'''


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    return emit(f'''
local r=__civmcpCultist
local ok,result=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and sameScope(r),"RECEIPT_UNKNOWN")
 assert(r.entered and r.returned and r.started and UI.IsGameCoreBusy()==false,"COMMAND_UNCONFIRMED")
 local c=r.city
 local after=observedLoyalty(r)
 local remaining=charges(r,true)
 assert(after and after<r.loyalty,"LOYALTY_LOSS_UNCONFIRMED")
 local reward="n/a"
 if remaining==0 then local known,work=pcall(relic,r);reward=known and work or "unknown" end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_UNKNOWN")
 return table.concat({{r.token,r.id,c.owner,c.id,c.x,c.y,r.loyalty,after,remaining,reward}},"|")
end)
if ok then wRetire(r);print("RECRUIT_CONFIRMED|"..result)
else print("RECRUIT_PENDING|"..tostring(result)) end''', _CONTEXT, _CONFIRM)


def confirm(rows: list[str], req: Request) -> str | None:
    unit_id, token, target = req.unit_id, req.token, req.target
    row = one_row(rows, "RECRUIT_CONFIRMED|", 11, forbidden=("RECRUIT_PENDING|",))
    if not row or row[1:3] != [token, str(unit_id)]:
        return None
    owner, city, x, y, before, after, remaining, relic = row[3:]
    if not all(re.fullmatch(r"[0-9]+", v) for v in (owner, city, x, y, remaining)):
        return None
    if target and (x, y) != (str(target[0]), str(target[1])):
        return None
    if not all(re.fullmatch(W_NUM_RE, v) and finite_num(v, minimum=0) is not None for v in (before, after)) or float(after) >= float(before):
        return None
    if not re.fullmatch(r"unknown|GREATWORK_[A-Z0-9_]+" if remaining == "0" else "n/a", relic):
        return None
    return (f"FOLLOWERS_RECRUITED|unit:{unit_id}|city:{owner}:{city}|at:{x},{y}|loyalty:{before}->{after}"
            f"|charges_remaining:{remaining}|void_relic:{relic}")
