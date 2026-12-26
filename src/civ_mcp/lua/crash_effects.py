from civ_mcp.lua._helpers import _LUA_ACTION_SCOPE
from civ_mcp.lua._query_lib import LUA_AIR_INTERCEPTOR
from civ_mcp.lua._witness import W_CORE, j
from civ_mcp.lua.prize_ships import PRIZE_WATCH
from civ_mcp.lua.notifications import LUA_TURN_WORLD
from civ_mcp.lua.units import LUA_CLEARED_MOVE
from civ_mcp.lua.slinger import SLINGER_WITNESS
from civ_mcp.lua.carrier import CARRIER_WITNESS

UNIT_ATTACK_WITNESS = W_CORE + LUA_AIR_INTERCEPTOR + PRIZE_WATCH + SLINGER_WITNESS + CARRIER_WITNESS + r'''
local function trackedAttack(token,owner,actor,defender,x,y,operation,params,currentEnemy)
 wRetire(__civmcpUnitAttack)
 local r=wScope(owner,{token=token,actor=actor:GetID(),defender=defender:GetID(),targetOwner=defender:GetOwner(),x=x,y=y,preHP=defender:GetMaxDamage()-defender:GetDamage(),handlers={}})
 if GameInfo.Units[actor:GetType()].UnitType=="UNIT_VAMPIRE" then
  r.vampire={id=r.actor,unitType=actor:GetType(),x=actor:GetX(),y=actor:GetY()}
 end
 r.hussar=operation==UnitOperationTypes.MOVE_TO and GameInfo.Units[actor:GetType()].UnitType=="UNIT_POLISH_HUSSAR"
 __civmcpUnitAttack=r
 local armed=pcall(function()
  wCheckEv({"CombatVisEnd"},"ATTACK_OBSERVER_UNAVAILABLE")
  assert(CombatVisType.ATTACKER~=nil and CombatVisType.DEFENDER~=nil)
  local a,b=actor:GetComponentID(),defender:GetComponentID()
  assert(a.type==ComponentType.UNIT and a.player==owner and b.type==ComponentType.UNIT and b.player==r.targetOwner and scopeIndex(a.id) and scopeIndex(b.id))
  r.handler=function(data)
   if __civmcpUnitAttack~=r or r.entered~=true or not sameScope(r) or type(data)~="table" then return end
   local src,dst=data[CombatVisType.ATTACKER],data[CombatVisType.DEFENDER]
   if type(src)=="table" and src.componentType==a.type and src.playerID==a.player and src.componentID==a.id then
    if type(dst)=="table" and dst.componentType==b.type and dst.playerID==b.player and dst.componentID==b.id then
     r.combat=true
     if operation==UnitOperationTypes.AIR_ATTACK then observeInterceptor(r,data);finishAirDamage(r,data) end
    else r.invalid=true end
   end
   if r.carrierLoss and not r.combat then r.carrierLoss=nil end
  end
  r.handlers.CombatVisEnd=r.handler;assert(wArm(r))
 end)
 if not armed then wRetire(r);return nil end
 if operation==UnitOperationTypes.AIR_ATTACK then pcall(watchAirDamage,r,actor,function() return __civmcpUnitAttack==r and sameScope(r) end) end
 pcall(watchPrize,r,actor,defender)
 if operation==UnitOperationTypes.MOVE_TO and unitInfo.UnitType=="UNIT_AIRCRAFT_CARRIER" then
  pcall(watchCarrier,r,actor)
  local valid=pcall(function()
   local current=wUnit(owner,r.actor,nil,true)
   assert(GameInfo.Units[current:GetType()].UnitType=="UNIT_AIRCRAFT_CARRIER" and current:GetX()==ux and current:GetY()==uy)
   assert(current:GetAttacksRemaining()==attacksRemaining and UnitManager.CanStartOperation(current,operation,nil,params)==true)
   assert(sameScope(r) and UI.IsGameCoreBusy()==false)
   actor=current
  end)
  if not valid then wRetire(r);return nil,"changed" end
 end
 if operation==UnitOperationTypes.RANGE_ATTACK and unitInfo.UnitType=="UNIT_SLINGER" then
  -- The optional Eureka query can dispatch events before submission.
  pcall(observeSlinger,r,actor)
  local valid=pcall(function()
   local current=wUnit(owner,r.actor,nil,true)
   assert(GameInfo.Units[current:GetType()].UnitType=="UNIT_SLINGER" and current:GetX()==ux and current:GetY()==uy)
   assert(current:GetMovesRemaining()>0 and current:GetAttacksRemaining()==attacksRemaining and current:GetRange()>=dist)
   assert(UnitManager.CanStartOperation(current,operation,nil,params)==true)
   assert(attackTargetVisibility(owner,x,y)==true and (r.targetOwner==63 or Players[owner]:GetDiplomacy():IsAtWarWith(r.targetOwner)==true))
   local target=visibleCombatTarget(owner,x,y)
   assert(target and target:GetID()==r.defender and target:GetOwner()==r.targetOwner and target:GetMaxDamage()-target:GetDamage()==r.preHP)
   assert(sameScope(r) and UI.IsGameCoreBusy()==false)
   actor=current
  end)
  if not valid then wRetire(r);return nil,"changed" end
 end
 local checked,contact=pcall(currentEnemy)
 if not checked or not contact then wRetire(r);return nil,"lost" end
 r.armed,r.entered=armed,true;r.returned=UnitManager.RequestOperation(actor,operation,params)~=false;return r.returned
end
'''


# Only follow a displaced defender after a matching native combat event.
LUA_VISIBLE_RETREAT = """
local function visibleRetreat(r,u)
 if not r.hussar or r.invalid or r.combat~=true or not u or u:GetOwner()~=r.targetOwner or u:GetID()~=r.defender then return end
 local x,y=u:GetX(),u:GetY()
 if scopeIndex(x) and scopeIndex(y) and (x~=r.x or y~=r.y) and Map.GetPlotDistance(r.x,r.y,x,y)==1
  and PlayersVisibility[r.owner]:IsVisible(x,y)==true and PlayersVisibility[r.owner]:IsUnitVisible(u)==true then return x,y end
end
"""


def _move_receipt(unit: int, x: int, y: int, token: str, *, interrupted: bool = False) -> str:
    extra_pre = '' if interrupted else 'and r.done==true'
    check = (f'local px,py=u:GetX(),u:GetY();assert((px~={x} or py~={y}) and clearedMove(r,u));'
             'assert(u:GetMovesRemaining()>0 and sameScope(r));return r.id,px,py'
             if interrupted else f'assert((r.fromX~={x} or r.fromY~={y}) and u:GetX()=={x} and u:GetY()=={y} and sameScope(r));return r.id')
    out = f'print("DETACHED_INTERRUPTED|{token}|{unit}|{x}|{y}|"..id.."|"..px.."|"..py)' if interrupted else f'print("DETACHED_MOVE|{token}|{unit}|{x}|{y}|"..id)'
    return W_CORE + (LUA_CLEARED_MOVE if interrupted else "") + f'''
local r=__civmcpMoveSegment
local ok,id,px,py=pcall(function()
 assert(r and r.token=={j(token)} and r.targetX=={x} and r.targetY=={y} and sameScope(r) and r.entered==true and r.returned==true {extra_pre} and UI.IsGameCoreBusy()==false)
 local u=UnitManager.GetUnit(r.owner,r.id%65536);assert(u and u:GetOwner()==r.owner and u:GetID()==r.id and r.id%65536=={unit}%65536 and ({unit}<65536 or r.id=={unit}))
 {check}
end)
if ok then r.closed=true;pcall(function() Events.UnitOperationSegmentComplete.Remove(r.handler) end);for n,h in pairs(r.moveHandlers or {{}}) do pcall(function() Events[n].Remove(h) end) end;{out} end'''


def move_receipt(unit: int, x: int, y: int, token: str) -> str:
    return _move_receipt(unit, x, y, token)


def interrupted_move_receipt(unit: int, x: int, y: int, token: str) -> str:
    return _move_receipt(unit, x, y, token, interrupted=True)


def attack_receipt(kind: str, actor: int, x: int, y: int, token: str) -> str:
    city = kind == "city_attack"
    record, coords = ("__civmcpCityAttack", f"r.targetX=={x} and r.targetY=={y}") if city else ("__civmcpUnitAttack", f"r.x=={x} and r.y=={y}")
    source = (f'local city=wCity(r.owner,{actor});assert(city:GetID()==r.cityId);local found=0;for _,d in city:GetDistricts():Members() do '
              f'if d:GetType()==GameInfo.Districts.DISTRICT_CITY_CENTER.Index and d:GetOwner()==r.districtOwner and d:GetID()==r.districtId then found=found+1 end end;'
              f'assert(found==1 and r.started==true and r.command==CityCommandTypes.RANGE_ATTACK)' if city else
              f'assert(r.actor%65536=={actor}%65536 and ({actor}<65536 or r.actor=={actor}) and r.armed==true and r.combat==true and not r.invalid);'
              'if r.carrierLoss then local hit=r.carrierLoss();if hit then return hit end end;'
              'local u=wUnit(r.owner,r.actor,nil,true);if r.slingerKill then local hit=r.slingerKill(u);if hit then return hit end end')
    defender = "r.targetId" if city else "r.defender"
    close = "r.closed=true;pcall(function() Events.CityCommandStarted.Remove(r.handler) end)" if city else "wRetire(r);pcall(function() Events.CombatVisEnd.Remove(r.handler) end)"
    return W_CORE + LUA_VISIBLE_RETREAT + f'''
local r={record}
local ok,damage=pcall(function()
 assert(r and r.token=={j(token)} and {coords} and sameScope(r) and r.entered==true and r.returned==true and UI.IsGameCoreBusy()==false)
 {source}
 assert(PlayersVisibility[r.owner]:IsVisible({x},{y})==true and r.targetOwner~=r.owner)
 local tgt=Players[r.targetOwner]:GetUnits():FindID({defender})
 assert(tgt and tgt:GetOwner()==r.targetOwner and tgt:GetID()=={defender})
 assert((tgt:GetX()=={x} and tgt:GetY()=={y}) or visibleRetreat(r,tgt))
 -- A visible tile can still contain an undetected submarine.
 assert(PlayersVisibility[r.owner]:IsUnitVisible(tgt)==true)
 local after=tgt:GetMaxDamage()-tgt:GetDamage();assert(scopeIndex(after) and scopeIndex(r.preHP) and after<r.preHP and sameScope(r));return r.preHP-after
end)
if ok then
 {close}
 if type(damage)=="string" then print(damage) else print("DETACHED_DAMAGE|{token}|{actor}|{x}|{y}|"..damage) end
end'''


def siege_receipt(unit: int, x: int, y: int, token: str) -> str:
    from civ_mcp.lua.siege import build_city_attack_observation
    return f'local r=__civmcpSiege;if not r or r.token~={j(token)} or r.x~={x} or r.y~={y} then return end\n' + build_city_attack_observation(unit, token)


def turn_receipt(token: str, world: tuple[str, int, int], before: int) -> str:
    key, next_key = "|".join(map(str, (*world, before))), "|".join(map(str, (*world, before + 1)))
    return _LUA_ACTION_SCOPE + LUA_TURN_WORLD + f'''
local original,nextTurn={j(key)},{j(next_key)}
local expected={{owner={world[2]},turn={before},civ={j(world[0])},seed={world[1]}}}
local r=__civmcpAdvance
local function current()
 local location=turnWorld()
 -- A probe may start on the original turn. Once it sees the next
 -- turn, a return to the original one within this read is a conflict.
 if location==nextTurn then expected.turn={before+1} end
 local here=sameScope(expected,expected.turn=={before})
 if expected.invalid or (location and location~=original and location~=nextTurn) then
  print("DETACHED_ACTION_SCOPE_CONFLICT")
  return false
 end
 return here and location==nextTurn and type(r)=="table" and rawequal(__civmcpAdvance,r)
  and r.token=={j(token)} and r.original==original and r.entered==true and r.returned==true and r.armed==true
  and r.ended==true and r.began==true and not r.invalid
end
if current() then
 local ok,ready=pcall(function()
  local p=Players[{world[2]}]
  return p:IsTurnActive()==true and p:IsTurnActiveComplete()==true and UI.IsProcessingMessages()==false and UI.HasSentTurnComplete()==false
 end)
 -- Native UI queries may dispatch turn events. Check again even on
 -- failure so the journal can retain a newly observed scope conflict.
 if current() and ok and ready then print("DETACHED_TURN|{token}|{before}|{before+1}") end
end
'''
