"""Sinbad's Fortunes uses a plot command, independent of ordinary combat and pillage."""
import re

from civ_mcp.lua.mode_common import COMMAND_OBSERVER, Request
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row


_CTX = W_CORE + COMMAND_OBSERVER + LUA_DENSE_LEN + '''
local identity={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","unitType",scopeIndex},
                {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function actor(r)
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and wEntity(r,u,r,identity) and GameInfo.Units[r.unitType].UnitType=="UNIT_HERO_SINBAD","SINBAD_CHANGED")
 assert(wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"LIFESPAN_UNKNOWN_OR_EXPIRED")==r.life,"LIFESPAN_CHANGED")
 return u
end
local function balance(r) return wNum(Players[r.owner]:GetTreasury():GetGoldBalance(),"GOLD_UNKNOWN") end
local function visiblePlot(r)
 assert(PlayersVisibility[r.owner]:IsVisible(r.tx,r.ty)==true,"TARGET_NOT_VISIBLE")
 local p=Map.GetPlot(r.tx,r.ty)
 assert(p and p:GetX()==r.tx and p:GetY()==r.ty,"TARGET_PLOT_CHANGED")
 return p
end
local function damage(u)
 local d=wInt(u:GetDamage(),0)
 assert(d<wInt(u:GetMaxDamage(),1),"SHIP_HP_UNKNOWN")
 return d
end
'''


def build_submit(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    return emit(f'''
local function target(r)
 local plot=visiblePlot(r)
 local imp=wInt(plot:GetImprovementType(),-1)
 if imp>=0 and GameInfo.Improvements[imp].ImprovementType=="IMPROVEMENT_BARBARIAN_CAMP" then
  return {{camp=imp}}
 end
 local units=Units.GetUnitsInPlotLayerID(r.tx,r.ty,MapLayers.ANY)
 assert(_denseLen(units),"OCCUPANTS_UNKNOWN")
 local ship
 for _,u in ipairs(units) do
  if PlayersVisibility[r.owner]:IsUnitVisible(u)==true and GameInfo.Units[u:GetType()].Domain=="DOMAIN_SEA" then
   local other=u:GetOwner()
   assert(scopePlayer(other) and other~=r.owner and
    (Players[r.owner]:GetDiplomacy():IsAtWarWith(other)==true or Players[other]:IsBarbarian()==true),"NOT_HOSTILE")
   assert(not ship and u:GetX()==r.tx and u:GetY()==r.ty,"SHIP_AMBIGUOUS")
   ship={{owner=other,id=wInt(u:GetID(),0),unitType=wInt(u:GetType(),0),x=r.tx,y=r.ty,damage=damage(u)}}
  end
 end
 assert(ship,"NO_VISIBLE_SHIP_OR_CAMP")
 return ship
end
local r={{id={unit_id},tx={x},ty={y},token={j(token)},handlers={{}}}}
local ok,u=pcall(function()
 wScope(nil,r)
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local a=wUnit(r.owner,r.id,"UNIT_CHANGED",true)
 r.unitType,r.x,r.y=wInt(a:GetType(),0),wInt(a:GetX(),0),wInt(a:GetY(),0)
 assert(GameInfo.Units[r.unitType].UnitType=="UNIT_HERO_SINBAD","NOT_SINBAD")
 r.life=wInt(a:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"LIFESPAN_UNKNOWN_OR_EXPIRED")
 r.charges=wInt(a:GetActionCharges(),1,"NO_CHARGES_OR_UNKNOWN")
 r.moves=wNum(a:GetMovesRemaining());assert(r.moves>0,"NO_MOVES")
 assert(Map.GetPlotDistance(r.x,r.y,r.tx,r.ty)==1,"NOT_ADJACENT")
 r.target,r.gold=target(r),balance(r)
 r.command=wInt(UnitCommandTypes.NAVAL_GOLD_RAID,nil,"COMMAND_UNAVAILABLE")
 assert(type(UnitManager.RequestCommand)=="function" and UnitCommandTypes.PARAM_X~=UnitCommandTypes.PARAM_Y,"COMMAND_UNAVAILABLE")
 r.params={{[UnitCommandTypes.PARAM_X]=r.tx,[UnitCommandTypes.PARAM_Y]=r.ty}}
 local plots=UnitManager.GetCommandTargets(a,r.command)[CityCommandResults.PLOTS]
 assert(_denseLen(plots),"TARGETS_UNKNOWN")
 local idx,hits=wInt(visiblePlot(r):GetIndex(),0),0
 for _,v in ipairs(plots) do if wInt(v,0)==idx then hits=hits+1 end end
 assert(hits==1,"TARGET_NOT_ELIGIBLE")
 if not r.target.camp then
  -- A missing ship alone could mean loss of sight. Require its removal event.
  wCheckEv({{"UnitRemovedFromMap"}})
  r.handlers.UnitRemovedFromMap=function(owner,id)
   if owner==r.target.owner and id==r.target.id and __civmcpSinbad==r and r.entered and sameScope(r) then r.removed=true end
  end
 end
 armCommand(r,r.command)
 assert(UnitManager.CanStartCommand(a,r.command,r.params)==true,"CANNOT_RAID")
 local current=target(r)
 for k,v in pairs(r.target) do assert(current[k]==v,"RAID_TARGET_CHANGED") end
 local unit=actor(r)
 assert(unit:GetActionCharges()==r.charges and unit:GetMovesRemaining()==r.moves and balance(r)==r.gold,"RAID_STATE_CHANGED")
 assert(r.params[UnitCommandTypes.PARAM_X]==r.tx and r.params[UnitCommandTypes.PARAM_Y]==r.ty,"TARGET_CHANGED")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_CHANGED")
 return unit
end)
if not ok then wRetire(r);print("ERR:NAVAL_GOLD_RAID_REFUSED|"..tostring(u));print("{SENTINEL}");return end
wRetire(__civmcpSinbad);__civmcpSinbad=r;r.entered=true
local sent,res=pcall(UnitManager.RequestCommand,u,r.command,r.params)
r.returned=sent and (res==nil or res==true)
if r.returned then print("NAVAL_GOLD_RAID_REQUESTED|"..r.token)
else wRetire(r);print("ERR:OUTCOME_UNKNOWN|Raid native request did not return normally") end''', _CTX)


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    return emit(f'''
local r=__civmcpSinbad
local ok,detail=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.tx=={x} and r.ty=={y} and r.returned and r.started,"RECEIPT_UNKNOWN")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_CHANGED_OR_BUSY")
 local u=actor(r)
 local t,plot,effect=r.target,visiblePlot(r)
 if t.camp then
  assert(plot:GetImprovementType()==-1,"CAMP_NOT_CLEARED")
  effect="camp:cleared"
 else
  local ship=UnitManager.GetUnit(t.owner,t.id%65536)
  effect="ship:"..t.owner..":"..t.id.."|"
  if ship==nil and r.removed then effect=effect.."removed"
  else
   assert(ship and not r.removed and PlayersVisibility[r.owner]:IsUnitVisible(ship)==true and wEntity(r,ship,t,identity),"SHIP_UNKNOWN")
   local d=damage(ship);assert(d>t.damage,"SHIP_DAMAGE_UNCONFIRMED")
   effect=effect.."damage:"..t.damage.."->"..d
  end
 end
 local gold,charges=balance(r),wInt(u:GetActionCharges(),0)
 assert(gold>r.gold and charges==r.charges-1 and u:GetMovesRemaining()==0,"RAID_EFFECT_INCOMPLETE")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_CHANGED_OR_BUSY")
 return table.concat({{r.gold,gold,r.charges,charges,effect}},"|")
end)
if ok then
 wRetire(r);print("RAID_CONFIRMED|"..r.token.."|{unit_id}|{x}|{y}|"..detail)
else
 if r and r.invalid then wRetire(r) end
 print("RAID_OBSERVED|{token}|"..tostring(detail))
end''', _CTX)


def confirm(rows: list[str], req: Request) -> str | None:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    row = one_row(rows, "RAID_CONFIRMED|", (10, 11), forbidden=("RAID_OBSERVED|",))
    if not row or row[1:5] != [token, str(unit_id), str(x), str(y)]:
        return None
    before, after = map(finite_num, row[5:7])
    if before is None or after is None or after <= before:
        return None
    if not all(s.isdecimal() for s in row[7:9]) or int(row[7]) != int(row[8]) + 1:
        return None
    effect = "|".join(row[9:])
    if effect != "camp:cleared":
        ship = re.fullmatch(r"ship:[0-9]+:[0-9]+\|(?:removed|damage:([0-9]+)->([0-9]+))", effect)
        if not ship or (ship[1] and int(ship[1]) >= int(ship[2])):
            return None
    return (f"NAVAL_GOLD_RAID_CONFIRMED|unit:{unit_id}|at:{x},{y}|{effect}"
            f"|gold:{row[5]}->{row[6]}|charges:{row[7]}->{row[8]}|moves:0")
