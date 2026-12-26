"""Priority targeting for aircraft and Spec Ops uses a unit command, independent of RANGE_ATTACK."""
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


# WorldInput_Expansion1 reads CityCommandResults even for this unit command.
# UnitPanel's priority preview passes nil for the regular attack mode.
_CONTEXT = W_CORE + '''
local function prioritySupportPresent(x,y,owner,id)
 for u in Map.GetUnitsAt(x,y):Units() do
  if u:GetOwner()==owner and u:GetID()==id then return true end
 end
 return false
end
local function priorityMobile(u)
 local info=GameInfo.Units[u:GetType()]
 return info.IgnoreMoves==true or info.IgnoreMoves==1 or wNonneg(u:GetMovesRemaining())>0
end
local function priorityHP(u)
 local max,damage=u:GetMaxDamage(),u:GetDamage()
 assert(scopeIndex(max) and scopeIndex(damage) and max>0 and damage<=max,"HP_UNKNOWN")
 return max-damage
end

'''

_TARGETS = _CONTEXT + LUA_DENSE_LEN + '''
local function priorityPlots(u)
 local cmd=UnitCommandTypes.PRIORITY_TARGET
 assert(scopeInteger(cmd),"COMMAND_UNKNOWN")
 local result=UnitManager.GetCommandTargets(u,cmd)
 local k=CityCommandResults
 assert(type(result)=="table" and k.MODIFIER_IS_TARGET~=nil,"TARGETS_UNKNOWN")
 local plots,mods=result[k.PLOTS],result[k.MODIFIERS]
 local n=_denseLen(plots)
 assert(n and n==_denseLen(mods),"TARGETS_UNKNOWN")
 local selected,seen={},{}
 for i=1,n do
  local index=plots[i]
  assert(scopeIndex(index) and scopeInteger(mods[i]) and not seen[index],"TARGETS_UNKNOWN")
  seen[index]=true
  if mods[i]==k.MODIFIER_IS_TARGET then selected[#selected+1]=index end
 end
 return selected,cmd
end

local function prioritySupport(u,x,y)
 local owner=u:GetOwner()
 local vis=PlayersVisibility[owner]
 assert(vis:IsVisible(x,y)==true,"TARGET_NOT_VISIBLE")
 local target
 for other in Map.GetUnitsAt(x,y):Units() do
  if vis:IsUnitVisible(other)==true and other:GetOwner()~=owner then
   local info=GameInfo.Units[other:GetType()]
   if info and info.FormationClass=="FORMATION_CLASS_SUPPORT" then
    assert(not target,"AMBIGUOUS_SUPPORT")
    target=other
   end
  end
 end
 assert(target and target:GetX()==x and target:GetY()==y,"NO_VISIBLE_SUPPORT")
 local to=target:GetOwner()
 assert(scopePlayer(to) and (to==63 or Players[owner]:GetDiplomacy():IsAtWarWith(to)==true),"NOT_HOSTILE")
 return target
end

local function priorityChoice(u,cmd,x,y)
 local t=UnitCommandTypes
 assert(t.PARAM_X~=t.PARAM_Y,"PARAMETERS_UNKNOWN")
 local params={[t.PARAM_X]=x,[t.PARAM_Y]=y}
 local target=prioritySupport(u,x,y)
 local a,b=u:GetComponentID(),target:GetComponentID()
 local id,owner,unitType,hp=target:GetID(),target:GetOwner(),target:GetType(),priorityHP(target)
 assert(hp>0 and scopeIndex(id),"TARGET_UNKNOWN")
 local changes=CombatManager.IsAttackChangeWarState(a,x,y)
 assert(changes==nil or type(changes)=="table" and not next(changes),"WAR_CHANGE_OR_UNKNOWN")
 local known,allowed=pcall(UnitManager.CanStartCommand,u,cmd,params)
 assert(known and type(allowed)=="boolean","ELIGIBILITY_UNKNOWN")
 if not allowed then return nil end
 local preview=CombatManager.SimulatePriorityAttackInto(a,nil,x,y)
 local function matches(key,c,owner)
  local id=preview[key][CombatResultParameters.ID]
  return c.type==ComponentType.UNIT and c.player==owner and scopeIndex(c.id)
   and id.type==c.type and id.player==c.player and id.id==c.id
 end
 assert(matches(CombatResultParameters.ATTACKER,a,u:GetOwner())
  and matches(CombatResultParameters.DEFENDER,b,target:GetOwner()),"PREVIEW_MISMATCH")
 assert(UnitManager.CanStartCommand(u,cmd,params)==true and params[t.PARAM_X]==x and params[t.PARAM_Y]==y,"PERMISSION_CHANGED")
 local current=prioritySupport(u,x,y)
 assert(current:GetOwner()==owner and current:GetID()==id and current:GetType()==unitType
  and current:GetComponentID().id==b.id and priorityHP(current)==hp,"TARGET_CHANGED")
 return {owner=owner,id=id,unitType=unitType,hp=hp,
  actorComponent=a.id,targetComponent=b.id,params=params}
end
'''

LUA_PRIORITY_ADVICE = _TARGETS + '''
local function priorityAdvice(u)
 assert(UI.IsGameCoreBusy()==false)
 local rows=A()
 if not priorityMobile(u) or wInt(u:GetAttacksRemaining(),0)==0 then return rows end
 local plots,cmd=priorityPlots(u)
 for _,index in ipairs(plots) do
  local plot=Map.GetPlotByIndex(index)
  assert(plot:GetIndex()==index)
  local x,y=plot:GetX(),plot:GetY()
  local tgt=priorityChoice(u,cmd,x,y)
  if tgt then
   local name=GameInfo.Units[tgt.unitType].UnitType
   assert(type(name)=="string" and name:match("^UNIT_[A-Z0-9_]+$"))
   rows[#rows+1]=A({x,y,tgt.owner,tgt.id,name,tgt.hp})
  end
 end
 return rows
end
'''


def build_submit(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local ok,r,actor=pcall(function()
 local s=wScope(nil,{{token={j(token)},id={unit_id},x={x},y={y},handlers={{}}}})
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local u=wUnit(s.owner,s.id,"ACTOR_CHANGED",true)
 s.unitType,s.ox,s.oy=u:GetType(),u:GetX(),u:GetY()
 local info=GameInfo.Units[s.unitType]
 assert(info and (info.UnitType=="UNIT_SPEC_OPS" or info.Domain=="DOMAIN_AIR"),"NOT_PRIORITY_ACTOR")
 assert(scopeIndex(s.ox) and scopeIndex(s.oy),"ACTOR_OFF_MAP")
 s.attacks=wInt(u:GetAttacksRemaining(),0,"ATTACKS_UNKNOWN")
 assert(s.attacks>0 and priorityMobile(u),"NO_ATTACKS_OR_MOVES")
 local plots,cmd=priorityPlots(u)
 local plot=Map.GetPlot(s.x,s.y)
 assert(plot and plot:GetX()==s.x and plot:GetY()==s.y,"PLOT_UNKNOWN")
 local valid=false
 for _,index in ipairs(plots) do if index==plot:GetIndex() then valid=true end end
 assert(valid,"NOT_A_PRIORITY_TARGET")
 local b=priorityChoice(u,cmd,s.x,s.y)
 assert(b,"CANNOT_PRIORITY_TARGET")
 wCheckEv({{"CombatVisEnd","UnitRemovedFromMap"}})
 assert(CombatVisType.ATTACKER~=nil and CombatVisType.DEFENDER~=nil and type(UnitManager.RequestCommand)=="function","COMMAND_UNKNOWN")
 local current=wUnit(s.owner,s.id,"ACTOR_CHANGED",true)
 assert(current:GetType()==s.unitType and current:GetX()==s.ox and current:GetY()==s.oy
  and current:GetComponentID().id==b.actorComponent and current:GetAttacksRemaining()==s.attacks
  and priorityMobile(current),"ACTOR_CHANGED")
 assert(UI.IsGameCoreBusy()==false and sameScope(s),"SCOPE_CHANGED_OR_BUSY")
 s.target,s.command=b,cmd
 return s,current
end)
if not ok then print("ERR:PRIORITY_TARGET_REFUSED|"..tostring(r));print("{SENTINEL}");return end
local b=r.target
local function active() return __civmcpPriorityTarget==r and r.entered and not r.closed and sameScope(r) end
r.handlers.CombatVisEnd=function(data)
 if not active() or type(data)~="table" then return end
 local function side(key,owner,id)
  local v=data[key]
  return type(v)=="table" and v.componentType==ComponentType.UNIT and v.playerID==owner and v.componentID==id
 end
 if side(CombatVisType.ATTACKER,r.owner,b.actorComponent) then
  if side(CombatVisType.DEFENDER,b.owner,b.targetComponent) then r.combat=true else r.invalid=true end
 end
end
r.handlers.UnitRemovedFromMap=function(owner,id)
 if active() and owner==b.owner and id==b.id then r.removed=true end
end
if not wArm(r) then wRetire(r);print("ERR:PRIORITY_TARGET_REFUSED|OBSERVER_UNKNOWN");print("{SENTINEL}");return end
wRetire(__civmcpPriorityTarget);__civmcpPriorityTarget=r
r.entered=true
local sent,response=pcall(UnitManager.RequestCommand,actor,r.command,b.params)
r.returned=sent and (response==nil or response==true)
if r.returned then print("OK:PRIORITY_TARGET_REQUESTED|unit:{unit_id}|at:{x},{y}")
else print("ERR:OUTCOME_UNKNOWN|Priority target command return unconfirmed") end''', _TARGETS)


def build_query(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpPriorityTarget
local ok,after=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and r.x=={x} and r.y=={y})
 assert(sameScope(r) and r.entered and r.returned and UI.IsGameCoreBusy()==false)
 local spec={{{{"GetOwner","owner",scopePlayer}},{{"GetID","id",scopeIndex}},{{"GetType","unitType",scopeIndex}}}}
 local actor=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(actor and wEntity(r,actor,r,spec) and wInt(actor:GetAttacksRemaining(),0)<r.attacks)
 local b=r.target
 local vis=PlayersVisibility[r.owner]
 assert(vis:IsVisible(r.x,r.y)==true)
 local target=UnitManager.GetUnit(b.owner,b.id%65536)
 local result
 if r.removed then
  assert(target==nil and not prioritySupportPresent(r.x,r.y,b.owner,b.id))
  result="removed"
 else
  assert(target and vis:IsUnitVisible(target)==true and wEntity(r,target,b,spec))
  assert(target:GetX()==r.x and target:GetY()==r.y and target:GetComponentID().id==b.targetComponent)
  result=priorityHP(target)
  assert(result<b.hp)
 end
 assert(r.combat and sameScope(r) and UI.IsGameCoreBusy()==false)
 return result
end)
if ok then
 r.closed=true;wRetire(r)
 print("PRIORITY_TARGET_CONFIRMED|"..r.token.."|{unit_id}|{x}|{y}|"..r.target.owner.."|"..r.target.id.."|"..r.target.hp.."|"..after)
else print("PRIORITY_TARGET_OBSERVED|{token}|UNKNOWN") end''', _CONTEXT)


def confirm(rows: list[str], unit_id: int, x: int, y: int, token: str) -> str | None:
    row = one_row(rows, 'PRIORITY_TARGET_CONFIRMED|', 9, forbidden=('PRIORITY_TARGET_OBSERVED|',))
    if not row or row[1:5] != [token, str(unit_id), str(x), str(y)]:
        return None
    owner, target, before, after = row[5:]
    if not all(v.isdecimal() for v in (owner, target, before)) or int(owner) > 63 or not int(before):
        return None
    if after != 'removed' and (not after.isdecimal() or int(after) >= int(before)):
        return None
    effect = (f'pre_hp:{before}|target_removed' if after == 'removed' else f'defender_hp:{before}->{after}')
    return f'PRIORITY_TARGET_CONFIRMED|unit:{unit_id}|at:{x},{y}|target:{owner}:{target}|{effect}'
