from civ_mcp.lua._witness import confirmed_effect, SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.lua.units import _LUA_UNIT_READINESS, _matches_unit_id

_TASKS = {'automate': ('AUTOMATE_EXPLORE', 'AUTOMATED', None), 'heal': ('HEAL', 'HEALING', 'ACTIVITY_HEAL'), 'alert': ('ALERT', 'ALERT', 'ACTIVITY_SENTRY'), 'sleep': ('SLEEP', 'SLEEPING', 'ACTIVITY_SLEEP')}
# Public short IDs select a slot only at preflight. Witness IDs pin the full
# entity identity, including generation zero, through dispatch and readback.
_CTX = W_CORE + _LUA_UNIT_READINESS + '''
local function taskUnit(owner,id,exact)
 local u=UnitManager.GetUnit(owner,id%65536);assert(u and u:GetOwner()==owner,"UNIT_ID_CHANGED")
 local f=wInt(u:GetID(),0,"UNIT_ID_UNAVAILABLE");assert((not exact and id<65536) or f==id,"UNIT_ID_CHANGED");assert(u:GetX()~=-9999,"UNIT_CONSUMED");return u
end
local function taskActor(r)
 local u=taskUnit(r.owner,r.id,true)
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"TASK_CONTEXT_CHANGED")
 return u
end
'''

_BEFORE_ENTRY = '''
local valid,actor=pcall(taskActor,r)
if not valid then wRetire(r);print("ERR:UNIT_TASK_REFUSED|"..tostring(actor));print("__END__");return end
r.entered=true
'''.replace("__END__", SENTINEL)


def _build_wake(unit_id: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local unit=taskUnit(owner,{unit_id})
 local awake=wInt(ActivityTypes.ACTIVITY_AWAKE,nil,"ACTIVITY_UNAVAILABLE")
 local activity=wInt(UnitManager.GetActivityType(unit),nil,"ACTIVITY_UNAVAILABLE")
 local r=wScope(owner,{{token={j(token)},requested={unit_id},kind="wake",label="AWAKE",id=unit:GetID(),activity=awake,handlers={{}}}})
 if activity==awake then r.noop="ALREADY_AWAKE";return r end
 local cmd=wInt(UnitCommandTypes.WAKE,nil,"WAKE_UNAVAILABLE")
 local allowed=UnitManager.CanStartCommand(unit,cmd,false,true)
 assert(type(allowed)=="boolean","ELIGIBILITY_UNKNOWN");assert(allowed,"CANNOT_WAKE")
 assert(type(UnitManager.RequestCommand)=="function","WAKE_UNAVAILABLE")
 wCheckEv({{"UnitCommandStarted"}})
 -- WorldTracker observes this event for the WAKE command in particular.
 r.cmd=cmd;r.handlers.UnitCommandStarted=function(player,id,action)
  if action==cmd and wEvent(r,__civmcpUnitTask,player,id) then r.started=true end
 end
 return r
end)
if not ok then print("ERR:UNIT_TASK_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpUnitTask);__civmcpUnitTask=r
if r.noop then print("OK:UNIT_TASK_NOOP|"..r.id);print("{SENTINEL}");return end
if not wArm(r) then wRetire(r);print("ERR:UNIT_TASK_REFUSED|COMMAND_OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
{_BEFORE_ENTRY}
r.returned=UnitManager.RequestCommand(actor,r.cmd)~=false
print("OK:UNIT_TASK_REQUESTED|"..r.id)''', _CTX)


def build_task(unit_id: int, kind: str, token: str) -> str:
    if kind == 'wake':
        return _build_wake(unit_id, token)
    operation, label, activity = _TASKS[kind]
    expected_activity = f"(ActivityTypes and ActivityTypes.{activity})" if activity else "nil"
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN");local owner=Game.GetLocalPlayer();local unit=taskUnit(owner,{unit_id})
 assert(type(unitReady(unit))=="boolean","READINESS_UNKNOWN");local activity={expected_activity};assert(activity==nil or type(activity)=="number","ACTIVITY_UNAVAILABLE")
 if "{kind}"=="sleep" then assert(activity~=nil,"ACTIVITY_UNAVAILABLE") end
 local r=wScope(owner,{{token={j(token)},requested={unit_id},kind={j(kind)},label={j(label)},id=unit:GetID(),activity=activity,handlers={{}}}})
 if "{kind}"=="heal" and wNonneg(unit:GetDamage(),"DAMAGE_UNKNOWN")==0 then r.noop="ALREADY_HEALTHY";return r end
 if activity~=nil and unitReady(unit)==false and UnitManager.GetActivityType(unit)==activity then r.noop="ALREADY_{label}";return r end
 -- UnitPanel_CivRoyaleScenario.IsActionLimited also restricts the heal button.
 local info="{kind}"=="heal" and GameInfo.Units and GameInfo.Units[unit:GetType()]
 if info and info.UnitType=="UNIT_CRIPPLED_GDR" then
  local heal=GameInfo.UnitPromotions.PROMOTION_GDR_LIMITED_HEAL
  assert(heal and scopeIndex(heal.Index) and unit:GetExperience():HasPromotion(heal.Index)==true,"GDR_LIMITED_HEAL_REQUIRED")
 end
 local op=GameInfo.UnitOperations["UNITOPERATION_{operation}"];assert(op and type(op.Hash)=="number","OPERATION_UNAVAILABLE")
 -- UnitPanel's fourth argument true is only its loose UI visibility check.
 local allowed=UnitManager.CanStartOperation(unit,op.Hash,nil,false)
 if "{kind}"=="heal" and allowed==false then
  local repair=GameInfo.UnitOperations["UNITOPERATION_REST_REPAIR"]
  if repair and type(repair.Hash)=="number" then op=repair;allowed=UnitManager.CanStartOperation(unit,op.Hash,nil,false) end
 end
 assert(type(allowed)=="boolean","ELIGIBILITY_UNKNOWN");assert(allowed,"CANNOT_OPERATE");assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 if "{kind}"=="automate" then assert(scopeIndex(op.Index),"OPERATION_INDEX_UNAVAILABLE") end
 local events,addedAvailable={{}},false
 for _,name in ipairs({{"UnitOperationStarted","UnitOperationAdded"}}) do
  local ev=Events and Events[name]
  if ev and type(ev.Add)=="function" and type(ev.Remove)=="function" and (name~="UnitOperationAdded" or scopeIndex(op.Index)) then
   table.insert(events,name);if name=="UnitOperationAdded" then addedAvailable=true end
  end
 end
 assert(#events>0 and ("{kind}"~="automate" or addedAvailable),"OPERATION_OBSERVER_UNAVAILABLE");r.op,r.opIndex,r.events=op.Hash,op.Index,events;return r
end)
if not ok then print("ERR:UNIT_TASK_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpUnitTask);__civmcpUnitTask=r
if r.noop then print("OK:UNIT_TASK_NOOP|"..r.id);print("{SENTINEL}");return end
local armed=pcall(function()
 for _,name in ipairs(r.events) do
  local function accept(owner,id,matches) if matches and wEvent(r,__civmcpUnitTask,owner,id) then r.started=true end end
  if name=="UnitOperationStarted" then r.handlers[name]=function(owner,id,opHash) accept(owner,id,opHash==r.op) end
  else r.handlers[name]=function(owner,id,_,opIdx) accept(owner,id,r.opIndex~=nil and opIdx==r.opIndex) end end
  assert(Events[name].Add(r.handlers[name])~=false)
 end
end)
if not armed then wRetire(r);print("ERR:UNIT_TASK_REFUSED|OPERATION_OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
{_BEFORE_ENTRY}
r.returned=UnitManager.RequestOperation(actor,r.op,{{}})~=false;print("OK:UNIT_TASK_REQUESTED|"..r.id)''', _CTX)


def build_task_query(unit_id: int, kind: str, token: str) -> str:
    return emit(f'''
local r=__civmcpUnitTask
local ok=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.requested=={unit_id} and r.kind=={j(kind)} and sameScope(r) and UI.IsGameCoreBusy()==false)
 local unit=taskUnit(r.owner,r.id,true);if r.noop=="ALREADY_HEALTHY" then assert(unit:GetDamage()==0);return end
 if r.kind=="wake" then
  assert(UnitManager.GetActivityType(unit)==r.activity)
  assert(r.noop=="ALREADY_AWAKE" or (r.entered==true and r.returned==true and r.started==true))
  return
 end
 local ready=unitReady(unit);assert(type(ready)=="boolean" and (ready==false or (r.kind=="automate" and not r.noop)))
 if r.noop then assert(r.activity~=nil and UnitManager.GetActivityType(unit)==r.activity);return end
 assert(r.entered==true and r.returned==true and r.started==true)
 if r.activity~=nil then
  local cur,op,hold=UnitManager.GetActivityType(unit),ActivityTypes and ActivityTypes.ACTIVITY_OPERATION,ActivityTypes and ActivityTypes.ACTIVITY_HOLD
  assert(cur==r.activity or ((r.kind=="alert" or r.kind=="heal") and scopeInteger(op) and cur==op)
   or (r.kind=="alert" and scopeInteger(hold) and cur==hold) or (r.kind=="heal" and scopeInteger(hold) and cur==hold and unit:GetMovesRemaining()==0))
 end
 assert(sameScope(r))
end)
if ok then wRetire(r);print("UNIT_TASK_CONFIRMED|{token}|{unit_id}|{kind}|"..r.id.."|"..(r.noop or r.label)) else print("UNIT_TASK_OBSERVED|{token}|UNKNOWN") end''', _CTX)


def parse_task_confirmation(lines: list[str], unit_id: int, kind: str, token: str) -> str | None:
    row = one_row(lines, 'UNIT_TASK_CONFIRMED|', 6, forbidden=("UNIT_TASK_OBSERVED|",))
    label = 'AWAKE' if kind == 'wake' else _TASKS[kind][1]
    labels = {label} | ({f'ALREADY_{label}'} if kind != 'automate' else set()) | ({'ALREADY_HEALTHY'} if kind == 'heal' else set())
    if row and row[1:4] == [token, str(unit_id), kind] and _matches_unit_id(row[4], unit_id) and row[5] in labels:
        detail = 'No new operation submitted.' if row[5].startswith('ALREADY_') else ('Native exploration request accepted; movement and continued exploration not measured.' if kind == 'automate' else 'Native task started; completion not measured.')
        if row[5] == 'AWAKE':
            detail = 'Native wake command observed and awake activity confirmed.'
        return confirmed_effect(f'{row[5]}|unit:{row[4]}|{detail}', noop=row[5].startswith('ALREADY_'))
    return None
