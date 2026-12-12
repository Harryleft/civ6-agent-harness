from civ_mcp.lua._witness import confirmed_effect, SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._helpers import native_integer
from civ_mcp.lua.espionage import SPY_OPERATIONS as OPERATIONS
from civ_mcp.lua.spy_roster import SPY_ROSTER


_CONTEXT = W_CORE + SPY_ROSTER + LUA_DENSE_LEN + '''
local function integer(v) return wInt(v,0) end
local function spyFor(owner,id)
 local spy=wUnit(owner,id,"SPY_ID_CHANGED")
 local full=integer(spy:GetID())
 assert((id<65536 or full==id) and full%65536==id%65536,"SPY_ID_CHANGED")
 local info=GameInfo.Units[spy:GetType()]
 assert(info and info.UnitType=="UNIT_SPY","NOT_A_SPY")
 return spy
end
local assignmentValue=wField
'''


def build_spy_assignment(unit_id: int, mission: str, x: int, y: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local scope=wScope(owner)
 local spy=spyFor(owner,{unit_id})
 local op=GameInfo.UnitOperations[{j(OPERATIONS[mission])}]
 assert(op and type(op.Hash)=="number" and op.OperationType=={j(OPERATIONS[mission])},"OPERATION_UNAVAILABLE")
 integer(op.Index)
 assert(spy:GetSpyOperation()==-1,"SPY_ALREADY_ASSIGNED_OR_UNKNOWN")
 local oldEnd=spy:GetSpyOperationEndTurn()
 assert(type(oldEnd)=="number" and oldEnd==math.floor(oldEnd),"ASSIGNMENT_TIME_UNAVAILABLE")
 local plot=Map.GetPlot({x},{y})
 assert(plot and plot:GetX()=={x} and plot:GetY()=={y},"TARGET_PLOT_UNAVAILABLE")
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city,"TARGET_CITY_UNAVAILABLE")
 local cityId,cityOwner=integer(city:GetID()),integer(city:GetOwner())
 local cityX,cityY=integer(city:GetX()),integer(city:GetY())
 local params={{[UnitOperationTypes.PARAM_X]={x},[UnitOperationTypes.PARAM_Y]={y}}}
 local allowed,noop=false,false
 if "{mission}"=="TRAVEL" then
  assert(cityX=={x} and cityY=={y},"TRAVEL_REQUIRES_CITY_CENTER")
  noop=spy:GetX()==cityX and spy:GetY()==cityY
  if noop then allowed=true else allowed=UnitManager.CanStartOperation(spy,op.Hash,plot,params) end
 else
  local counterspy="{mission}"=="COUNTERSPY"
  assert(counterspy==(cityOwner==owner),"MISSION_CITY_OWNER_MISMATCH")
  local currentPlot=Map.GetPlot(spy:GetX(),spy:GetY())
  local currentCity=currentPlot and Cities.GetPlotPurchaseCity(currentPlot)
  assert(currentCity and currentCity:GetID()==cityId and currentCity:GetOwner()==cityOwner,"SPY_NOT_IN_TARGET_CITY")
  local result
  allowed,result=UnitManager.CanStartOperation(spy,op.Hash,Map.GetPlot(cityX,cityY),false,true)
  if allowed==true then
   local candidates=result and result[UnitOperationResults.PLOTS]
   local count=0
   if candidates~=nil then count=assert(_denseLen(candidates),"TARGETS_UNKNOWN") end
   assert(not counterspy or count>0,"COUNTERSPY_TARGET_UNAVAILABLE")
   if count>0 then
    local found,choices=false,{{}}
    for _,index in ipairs(candidates) do
     if index==plot:GetIndex() then found=true end
     local candidate=Map.GetPlotByIndex(index)
     if candidate then table.insert(choices,candidate:GetX()..","..candidate:GetY()) end
    end
    assert(found,"MISSION_REQUIRES_NATIVE_TARGET_PLOT|"..table.concat(choices,";"))
   else assert({x}==cityX and {y}==cityY,"MISSION_REQUIRES_CITY_CENTER") end
  end
 end
 assert(allowed==true,"CANNOT_ASSIGN_{mission}")
 assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 wCheckEv({{"UnitOperationStarted"}},"OPERATION_OBSERVER_UNAVAILABLE")
 local identity,mapRoster,offRoster,offCount
 if "{mission}"=="TRAVEL" and not noop then
  wCheckEv({{"UnitRemovedFromMap"}},"REMOVAL_OBSERVER_UNAVAILABLE")
  identity=spyIdentity(spy)
  local found=Players[owner]:GetUnits():FindID(spy:GetID())
  assert(found and found:GetID()==spy:GetID() and found:GetOwner()==owner,"SPY_LOOKUP_UNAVAILABLE")
  mapRoster=mapSpyRoster(owner)
  assert(sameSpyIdentity(mapRoster[spy:GetID()],identity),"SPY_ROSTER_ID_UNAVAILABLE")
  for id,other in pairs(mapRoster) do
   assert(id==spy:GetID() or not sameSpyIdentity(other,identity),"SPY_IDENTITY_AMBIGUOUS")
  end
  offRoster,offCount=offMapSpyRoster(owner)
  for _,other in pairs(offRoster) do assert(not sameSpyIdentity(other,identity),"SPY_IDENTITY_ALREADY_OFFMAP") end
 end
 return {{token={j(token)},requested={unit_id},id=spy:GetID(),owner=owner,mission={j(mission)},
  x={x},y={y},plot=integer(plot:GetIndex()),city=cityId,cityOwner=cityOwner,cityX=cityX,cityY=cityY,
  operation=op.Hash,index=op.Index,params=params,noop=noop,unitType=spy:GetType(),
  fromX=spy:GetX(),fromY=spy:GetY(),
  spyIdentity=identity,mapRoster=mapRoster,offRoster=offRoster,offCount=offCount,handlers={{}},
  civ=scope.civ,seed=scope.seed,turn=scope.turn}}
end)
if not ok then print("ERR:SPY_ASSIGNMENT_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpSpyAssignment)
__civmcpSpyAssignment=r
if r.noop then print("OK:SPY_ASSIGNMENT_NOOP|"..r.id);print("{SENTINEL}");return end
r.handlers.UnitOperationStarted=function(owner,id,operation)
 if operation==r.operation and wEvent(r,__civmcpSpyAssignment,owner,id) then r.started=true end
end
if r.mission=="TRAVEL" then
 r.handlers.UnitRemovedFromMap=function(owner,id)
  if wEvent(r,__civmcpSpyAssignment,owner,id) then r.removed=true end
 end
end
local armed=wArm(r)
if not armed then wRetire(r);print("ERR:SPY_ASSIGNMENT_REFUSED|OPERATION_OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
local ready,current=pcall(function()
 assert(sameScope(r),"SCOPE_CHANGED_BEFORE_ENTRY")
 local current=spyFor(r.owner,r.id)
 assert(current:GetType()==r.unitType,"SPY_ID_CHANGED")
 assert(current:GetSpyOperation()==-1 and current:GetX()==r.fromX and current:GetY()==r.fromY,"SPY_STATION_CHANGED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 if r.spyIdentity then assert(sameSpyIdentity(spyIdentity(current),r.spyIdentity),"SPY_ID_CHANGED") end
 local plot=Map.GetPlot(r.x,r.y)
 local target=plot and Cities.GetPlotPurchaseCity(plot)
 assert(plot and plot:GetIndex()==r.plot and target and target:GetID()==r.city
  and target:GetOwner()==r.cityOwner and target:GetX()==r.cityX and target:GetY()==r.cityY,"TARGET_CITY_CHANGED")
 assert(sameScope(r),"SCOPE_CHANGED_BEFORE_ENTRY")
 return current
end)
if not ready then wRetire(r);print("ERR:SPY_ASSIGNMENT_REFUSED|IDENTITY_CHANGED_BEFORE_ENTRY");print("{SENTINEL}");return end
r.entered=true
r.returned=UnitManager.RequestOperation(current,r.operation,r.params)~=false
print("OK:SPY_ASSIGNMENT_REQUESTED|"..r.id)
''', _CONTEXT)


def build_spy_assignment_query(unit_id: int, mission: str, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpSpyAssignment
local ok,finish,nativeAssignment=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.requested=={unit_id}
  and r.mission=={j(mission)} and r.x=={x} and r.y=={y})
 assert(sameScope(r))
 assert(UI.IsGameCoreBusy()==false)
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot)
 local known=assignmentValue(r,function() return plot:GetIndex() end,scopeIndex,r.plot)
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city)
 local function check(read,valid,expected)
  if not assignmentValue(r,read,valid,expected) then known=false end
 end
 check(function() return city:GetID() end,scopeIndex,r.city)
 check(function() return city:GetOwner() end,scopePlayer,r.cityOwner)
 check(function() return city:GetX() end,scopeIndex,r.cityX)
 check(function() return city:GetY() end,scopeIndex,r.cityY)
 local unit=UnitManager.GetUnit(r.owner,r.id%65536)
 if unit then
  check(function() return unit:GetID() end,scopeIndex,r.id)
  check(function() return unit:GetOwner() end,scopePlayer,r.owner)
  check(function() return unit:GetType() end,scopeIndex,r.unitType)
  if r.spyIdentity then
   check(function() return unit:GetName() end,function(v) return type(v)=="string" and #v>0 end,r.spyIdentity.name)
   check(function() return unit:GetExperience():GetLevel() end,function(v) return scopeIndex(v) and v>=1 end,r.spyIdentity.level)
  end
 end
 assert(known and not r.invalid)
 local stateProof=r.mission=="COUNTERSPY" and r.cityOwner==r.owner
 if not r.noop then
  assert(r.entered==true and r.returned==true)
  assert(r.started==true or stateProof)
 end
 if r.mission=="TRAVEL" and not r.noop and unit==nil then
  assert(Players[r.owner]:GetUnits():FindID(r.id)==nil and r.removed==true)
  local remaining=mapSpyRoster(r.owner)
  for id,identity in pairs(remaining) do
   if id==r.id or not sameSpyIdentity(identity,r.mapRoster[id])
    or identity.unitType~=r.mapRoster[id].unitType then r.invalid=true end
  end
  for id,_ in pairs(r.mapRoster) do assert(id==r.id or remaining[id]~=nil) end
  assert(not r.invalid)
  local roster,count=offMapSpyRoster(r.owner,function(key,row)
   local bound=r.offMapIdentity
   if bound and key==bound.key then
    assignmentValue(r,function() return spyName(row.Name) end,function(v) return type(v)=="string" end,bound.row.name)
    assignmentValue(r,function() return spyInteger(row.Level,1) end,scopeIndex,bound.row.level)
    assignmentValue(r,function() return spyInteger(row.XLocation,-9999) end,scopeInteger,bound.row.x)
    assignmentValue(r,function() return spyInteger(row.YLocation,-9999) end,scopeInteger,bound.row.y)
    assignmentValue(r,function() return spyInteger(row.ReturnTurn,-1) end,scopeInteger,bound.row.finish)
   end
  end,function(rows)
   if r.offMapIdentity and rows[r.offMapIdentity.key]==nil then r.invalid=true end
  end)
  assert(not r.invalid)
  assert(count==r.offCount+1)
  for key,old in pairs(r.offRoster) do assert(sameOffMapSpy(roster[key],old)) end
  local found,foundKey=nil,nil
  for key,row in pairs(roster) do
   if r.offRoster[key]==nil then
    assert(found==nil and sameSpyIdentity(row,r.spyIdentity)
     and row.x==r.x and row.y==r.y and row.finish>r.turn)
    found,foundKey=row,key
   end
  end
  assert(found and sameScope(r))
  if not r.offMapIdentity then r.offMapIdentity={{key=foundKey,row=found}} end
  return found.finish
 end
 local spy=spyFor(r.owner,r.id)
 if r.noop then
  assert(spy:GetSpyOperation()==-1 and spy:GetX()==r.x and spy:GetY()==r.y)
  assert(sameScope(r));return 0
 end
 local index=spy:GetSpyOperation()
 local operation=GameInfo.UnitOperations[index]
 assert(index==r.index and operation and operation.Hash==r.operation)
 local ends=integer(spy:GetSpyOperationEndTurn())
 assert(ends>r.turn,"ASSIGNMENT_START_UNCONFIRMED")
 if r.mission~="TRAVEL" then assert(spy:GetX()==r.x and spy:GetY()==r.y) end
 assert(sameScope(r));return ends,stateProof and r.started~=true
end)
if ok then
 print("SPY_ASSIGNMENT_CONFIRMED|{token}|{unit_id}|{mission}|"..r.id.."|"..r.cityOwner..","..r.city.."|{x},{y}|"..finish.."|"..(r.noop and "SPY_ALREADY_AT_DESTINATION" or "SPY_ASSIGNMENT_STARTED")..(nativeAssignment and "|proof:native_counterspy_assignment" or ""))
else print("SPY_ASSIGNMENT_OBSERVED|{token}|UNKNOWN") end
''', _CONTEXT)


def parse_spy_assignment(lines: list[str], unit_id: int, mission: str, token: str,
                         x: int, y: int, owner: int, turn: int) -> str | None:
    row = one_row(lines, "SPY_ASSIGNMENT_CONFIRMED|", (9, 10), forbidden=("ERR:", "SPY_ASSIGNMENT_OBSERVED|"))
    if row is None or row[1:4] != [token, str(unit_id), mission] or row[6] != f"{x},{y}":
        return None
    try:
        full_id = native_integer(row[4], minimum=0)
        city_owner, city_id = row[5].split(",")
        player = native_integer(city_owner, minimum=0, maximum=62)
        native_integer(city_id, minimum=0)
        end = native_integer(row[7], minimum=0)
    except ValueError:
        return None
    if (full_id if unit_id >= 65536 else full_id % 65536) != unit_id:
        return None
    if mission != "TRAVEL" and (mission == "COUNTERSPY") != (player == owner):
        return None
    noop = row[8] == "SPY_ALREADY_AT_DESTINATION"
    if noop:
        if mission != "TRAVEL" or end != 0:
            return None
    elif row[8] != "SPY_ASSIGNMENT_STARTED" or end <= turn:
        return None
    suffix = "" if noop else f"|end_turn:{end}"
    if len(row) == 10:
        if mission != "COUNTERSPY" or row[9] != "proof:native_counterspy_assignment":
            return None
        suffix += "|confirmation:native_assignment|start_event:unobserved"
    message = f"{row[8]}|spy:{full_id}|{mission}|target:{row[6]}|city:{row[5]}" + suffix
    return confirmed_effect(message, noop=noop)
