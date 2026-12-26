"""Heroes mode. Both commands use the implicit target selected by UnitPanel."""

from civ_mcp.lua.mode_common import Request
from civ_mcp.lua._helpers import native_integer
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row
from civ_mcp.lua.envoys import _RECIPIENT
from civ_mcp.lua.units import _matches_unit_id

_CTX = W_CORE + _RECIPIENT + '''
local function hero(r)
 local u=wUnit(r.owner,r.id,"HIMIKO_CHANGED",true)
 assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_HERO_HIMIKO","NOT_HIMIKO")
 assert(u:GetX()==r.x and u:GetY()==r.y,"HIMIKO_MOVED")
 assert(wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"LIFESPAN_UNAVAILABLE")==r.life,"LIFESPAN_CHANGED")
 return u
end
local function targetAt(r)
 if r.kind=="force_levy_military" then return Map.GetPlot(r.x,r.y):GetOwner() end
 -- GRANT_ENVOY has no target parameters. Never guess between adjacent cities.
 local target
 for direction=0,DirectionTypes.NUM_DIRECTION_TYPES-1 do
  local plot=Map.GetAdjacentPlot(r.x,r.y,direction)
  local city=plot and CityManager.GetCityAt(plot:GetX(),plot:GetY())
  if city then
   local owner=wInt(city:GetOwner(),0)
   if Players[owner]:IsMajor()==false and Players[owner]:GetInfluence():CanReceiveInfluence()==true then
    assert(not target or target==owner,"AMBIGUOUS_CITY_STATE")
    target=owner
   end
  end
 end
 return target
end
local function observe(r)
 local u=hero(r)
 assert(targetAt(r)==r.target and PlayerConfigurations[r.target]:GetCivilizationTypeName()==r.targetCiv,"TARGET_CHANGED")
 local inf=recipientInfluence(r.target)
 local s={charges=wInt(u:GetActionCharges(),0),moves=wNonneg(u:GetMovesRemaining()),suz=wInt(inf:GetSuzerain(),-1)}
 assert(s.suz==-1 or scopePlayer(s.suz) and s.suz~=r.target,"SUZERAIN_UNKNOWN")
 if r.kind=="grant_envoy" then
  s.envoys=wInt(inf:GetTokensReceived(r.owner),0)
  s.pool=wInt(Players[r.owner]:GetInfluence():GetTokensToGive(),0)
  s.faith=wNonneg(Players[r.owner]:GetReligion():GetFaithBalance())
 else
  s.levy=wInt(inf:GetLevyTurnCounter(),nil)
  s.gold=wNum(Players[r.owner]:GetTreasury():GetGoldBalance())
 end
 return s
end
'''


def build_submit(req: Request) -> str:
    unit_id, kind, token = req.unit_id, req.action, req.token
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local u=wUnit(owner,{unit_id})
 local r=wScope(owner,{{id=wInt(u:GetID(),0),requested={unit_id},kind={j(kind)},token={j(token)},handlers={{}},
  x=wInt(u:GetX(),0),y=wInt(u:GetY(),0),life=wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"NO_LIFESPAN")}})
 hero(r)
 r.target=targetAt(r)
 assert(scopePlayer(r.target) and r.target~=owner,"NO_CITY_STATE")
 r.targetCiv=PlayerConfigurations[r.target]:GetCivilizationTypeName()
 assert(type(r.targetCiv)=="string" and r.targetCiv~="","TARGET_UNKNOWN")
 r.before=observe(r)
 assert(r.before.charges>0 and r.before.moves>0,"NO_CHARGES_OR_MOVES")
 if r.kind=="force_levy_military" then
  assert(r.before.suz==owner,"NOT_SUZERAIN")
  assert(r.before.levy<0,"LEVY_ALREADY_ACTIVE")
 end
 r.cmd=wInt(GameInfo.UnitCommands["UNITCOMMAND_"..string.upper(r.kind)].Hash,nil)
 assert(type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 wCheckEv({{"UnitCommandStarted"}})
 r.handlers.UnitCommandStarted=function(player,id,cmd)
  if cmd==r.cmd and wEvent(r,__civmcpHimiko,player,id) then r.started=true end
 end
 return r
end)
if ok then
 wRetire(__civmcpHimiko);__civmcpHimiko=r
 local valid,actor=pcall(function()
  assert(wArm(r),"OBSERVER_UNAVAILABLE")
  assert(UnitManager.CanStartCommand(hero(r),r.cmd,false,true)==true,"CANNOT_START_COMMAND")
  local current=observe(r)
  for k,v in pairs(r.before) do assert(current[k]==v,"HIMIKO_STATE_CHANGED") end
  assert(Players[r.owner]:IsTurnActive()==true and GameConfiguration.IsPaused()==false,"INACTIVE_TURN")
  assert(UI.IsGameCoreBusy()==false and sameScope(r),"SCOPE_CHANGED")
  return hero(r)
 end)
 if valid then
  r.entered=true
  local response=UnitManager.RequestCommand(actor,r.cmd)
  r.returned=response==nil or response==true
  if not r.returned then print("MAYBE:HIMIKO_RESPONSE_UNKNOWN");print("{SENTINEL}");return end
  print("OK:HIMIKO_REQUESTED|"..r.id);print("{SENTINEL}");return
 end
 wRetire(r);r=actor
end
print("ERR:HIMIKO_REFUSED|"..tostring(r))''', _CTX)


def build_query(req: Request) -> str:
    unit_id, kind, token = req.unit_id, req.action, req.token
    return emit(f'''
local r=__civmcpHimiko
local ok,row=pcall(function()
 assert(r.token=={j(token)} and r.requested=={unit_id} and r.kind=={j(kind)})
 assert(r.entered and r.returned and r.started and sameScope(r) and UI.IsGameCoreBusy()==false)
 local b,s=r.before,observe(r)
 assert(s.charges==b.charges-1 and s.moves==0)
 local effect
 if r.kind=="grant_envoy" then
  assert(s.envoys==b.envoys+1 and s.pool==b.pool)
  local delta=s.faith-b.faith
  if b.suz==r.owner then assert(s.suz==r.owner and delta>0) else assert(delta==0) end
  effect=s.envoys.."|"..delta
 else
  assert(s.suz==r.owner and s.levy>=0 and s.gold==b.gold)
  effect="active|0"
 end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 return table.concat({{"HIMIKO_CONFIRMED",r.token,r.kind,r.id,r.target,s.charges,effect}},"|")
end)
if ok then wRetire(r);print(row) else print("HIMIKO_OBSERVED|UNKNOWN") end''', _CTX)


def confirm(lines: list[str], req: Request) -> str | None:
    unit_id, kind, token = req.unit_id, req.action, req.token
    row = one_row(lines, "HIMIKO_CONFIRMED|", 8, forbidden=("HIMIKO_OBSERVED|",))
    if not row or row[1:3] != [token, kind] or not _matches_unit_id(row[3], unit_id):
        return None
    try:
        target = native_integer(row[4], minimum=0, maximum=63)
        charges = native_integer(row[5], minimum=0)
        prefix = f"{kind.upper()}|unit:{row[3]}|city_state:{target}|charges:{charges}"
        if kind == "grant_envoy" and finite_num(row[7], minimum=0) is not None:
            envoys = native_integer(row[6], minimum=1)
            return f"{prefix}|envoys:{envoys}|faith_delta:{row[7]}"
        if kind == "force_levy_military" and row[6:] == ["active", "0"]:
            return f"{prefix}|levy_active:true|gold_delta:0"
    except ValueError:
        return None
    return None
