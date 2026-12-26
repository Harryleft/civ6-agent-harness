from civ_mcp.lua.vampire import LUA_CASTLE_COST
import re

from civ_mcp.lua.military_engineer import BUILDER_FIELD
from civ_mcp.lua.units import _matches_unit_id
from civ_mcp.lua._witness import confirmed_effect, SENTINEL, W_CORE, emit, j, one_row


_OPERATIONS = {'improve': ('BUILD_IMPROVEMENT', 'IMPROVED'), 'repair': ('REPAIR', 'REPAIRED'),
    'remove_feature': ('REMOVE_FEATURE', 'REMOVED_FEATURE'),
    'remove_improvement': ('REMOVE_IMPROVEMENT', 'REMOVED_IMPROVEMENT'),
    'harvest_resource': ('HARVEST_RESOURCE', 'HARVESTED'),
    'plant_forest': ('PLANT_FOREST', 'PLANTED'),
    'repair_route': ('REPAIR_ROUTE', 'ROUTE_REPAIRED'),
    'clear_contamination': ('CLEAR_CONTAMINATION', 'CONTAMINATION_CLEARED'),
    'build_route': ('BUILD_ROUTE', 'ROUTE_BUILT')}
_CONTEXT = W_CORE + BUILDER_FIELD + '''
local function integer(v) return wInt(v,0) end
local function unitFor(owner,id)
 local unit=wUnit(owner,id,"UNIT_ID_CHANGED")
 local fullId=integer(unit:GetID())
 assert(id<65536 or fullId==id,"UNIT_ID_CHANGED")
 return unit
end
local function buildsAdjacent(improvement)
 local expansion=GameInfo.Improvements_XP2 and GameInfo.Improvements_XP2[improvement.ImprovementType]
 return expansion~=nil and expansion.BuildOnAdjacentPlot==true
end
local function canStart(unit,op,params,adjacent)
 if params==nil then return UnitManager.CanStartOperation(unit,op,nil,false,OperationResultsTypes.NO_TARGETS) end
 if adjacent then return UnitManager.CanStartOperation(unit,op,nil,params) end
 return UnitManager.CanStartOperation(unit,op,nil,params,true)
end
local function routeCosts(owner,unit)
 local info=GameInfo.Units[unit:GetType()]
 assert(info,"UNIT_TYPE_UNAVAILABLE")
 local valid,costs={},{}
 for row in GameInfo.Route_ValidBuildUnits() do
  if row.UnitType==info.UnitType then valid[row.RouteType]=true end
 end
 for row in GameInfo.Routes_XP2() do
  if valid[row.RouteType] then
   local route=GameInfo.Routes[row.RouteType]
   assert(route and type(route.Index)=="number","ROUTE_UNAVAILABLE")
   costs[route.Index]={cost=integer(row.BuildWithUnitChargeCost),resources={},name=row.RouteType}
  end
 end
 assert(next(costs)~=nil,"ROUTE_COST_UNAVAILABLE")
 for row in GameInfo.Route_ResourceCosts() do
  local route=GameInfo.Routes[row.RouteType]
  local record=route and costs[route.Index]
  if record then
   local resource=GameInfo.Resources[row.ResourceType]
   assert(resource and type(resource.Index)=="number","RESOURCE_UNAVAILABLE")
   record.resources[resource.Index]={cost=integer(row.BuildWithUnitCost),
    before=integer(Players[owner]:GetResources():GetResourceAmount(resource.Index))}
  end
 end
 return costs
end
'''


def build_tile_action(
    unit_id: int, kind: str, improvement: str, token: str, coordinates: tuple[int, int] | None = None,
) -> str:
    operation, label = _OPERATIONS[kind]
    if coordinates is not None:
        operation = "BUILD_IMPROVEMENT_ADJACENT"
    plot_coordinates = f"{coordinates[0]},{coordinates[1]}" if coordinates is not None else "actorX,actorY"
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local scope=wScope(owner)
 local unit=unitFor(owner,{unit_id})
 local fullId,unitType=integer(unit:GetID()),integer(unit:GetType())
 local actorX,actorY=integer(unit:GetX()),integer(unit:GetY())
 local x,y={plot_coordinates}
 local adjacent={str(coordinates is not None).lower()}
 local plot=Map.GetPlot(x,y)
 assert(plot and plot:GetX()==x and plot:GetY()==y,"PLOT_UNAVAILABLE")
 if adjacent then
  assert(Map.GetPlotDistance(actorX,actorY,x,y)==1,"TARGET_NOT_ADJACENT")
  assert(PlayersVisibility[owner]:IsVisible(x,y)==true,"TARGET_NOT_VISIBLE")
 end
 local plotIndex,plotOwner=integer(plot:GetIndex()),wInt(plot:GetOwner(),-1,"PLOT_OWNER_UNKNOWN")
 local charges=integer(unit:GetBuildCharges())
 local op=GameInfo.UnitOperations["UNITOPERATION_{operation}"]
 assert(op and type(op.Hash)=="number" and type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
 local params={{[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}}
 local target,cost,routes,field,noop,combat=nil,nil,nil,nil,false,false
 local before=plot:GetImprovementType()
 if "{kind}"=="improve" then
  target=GameInfo.Improvements[{j(improvement)}]
  assert(target and type(target.Index)=="number" and type(target.Hash)=="number","IMPROVEMENT_NOT_FOUND")
  if adjacent then
   assert(buildsAdjacent(target),"IMPROVEMENT_NOT_ADJACENT")
  else
   assert(not buildsAdjacent(target),"ADJACENT_TARGET_REQUIRED")
  end
  assert(plot:IsImprovementPillaged()==false,"PILLAGED_IMPROVEMENT_USE_REPAIR")
  noop=plot:GetImprovementType()==target.Index
 elseif "{kind}"=="repair" then
  target=GameInfo.Improvements[plot:GetImprovementType()]
  assert(target and type(target.Hash)=="number","IMPROVEMENT_NOT_FOUND")
  local pillaged=plot:IsImprovementPillaged()
  assert(type(pillaged)=="boolean","PILLAGE_STATE_UNKNOWN")
  noop=not pillaged
 elseif "{kind}"=="harvest_resource" or "{kind}"=="plant_forest" then
  assert(unit:GetID()=={unit_id},"UNIT_ID_CHANGED")
  local index
  before,index,field=builderFieldTarget(owner,unit,plot,"{operation}")
  target={{Index=index}}
  params=nil
 elseif "{kind}"=="repair_route" then
  before=integer(plot:GetRouteType())
  noop=not wBool(plot:IsRoutePillaged(),"ROUTE_PILLAGE_UNKNOWN")
  target={{Index=before}}
  params=nil
 elseif "{kind}"=="clear_contamination" then
  before=integer(Game.GetFalloutManager():GetFalloutTurnsRemaining(plot:GetIndex()))
  noop=before==0
  assert(noop or charges>0,"NO_BUILD_CHARGES")
  target={{Index=0}}
  params=nil
 elseif "{kind}"=="build_route" then
  before=plot:GetRouteType()
  assert(type(before)=="number" and before>=-1 and before==math.floor(before),"ROUTE_UNAVAILABLE")
  routes=routeCosts(owner,unit)
  target={{Index=-1}}
 elseif "{kind}"=="remove_feature" then
  before=plot:GetFeatureType()
  assert(type(before)=="number" and before>=-1 and before==math.floor(before),"FEATURE_UNKNOWN")
  noop=before==-1
  target={{Index=-1}}
 else
  before=plot:GetImprovementType()
  assert(type(before)=="number" and before>=-1 and before==math.floor(before),"IMPROVEMENT_UNKNOWN")
  noop=before==-1
  target={{Index=-1}}
 end
 local castle=target.ImprovementType=="IMPROVEMENT_VAMPIRE_CASTLE" and GameInfo.Units[unit:GetType()].UnitType=="UNIT_VAMPIRE"
 if castle then
  assert(plot:GetOwner()==owner or plot:GetOwner()==-1,"CASTLE_FOREIGN_TERRITORY")
  if noop or "{kind}"=="repair" then assert(plot:GetImprovementOwner()==owner,"CASTLE_NOT_OWNED");cost=0 end
 end
 if target.Hash then params[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE]=target.Hash end
 if not noop then
  local allowed=canStart(unit,op.Hash,params,adjacent)
  if allowed~=true then
   local hint=""
   if "{kind}"=="improve" then
    local alternatives={{}}
    for candidate in GameInfo.Improvements() do
     if buildsAdjacent(candidate)==adjacent then
      local candidateParams={{[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y,
       [UnitOperationTypes.PARAM_IMPROVEMENT_TYPE]=candidate.Hash}}
      local known,canBuild=pcall(canStart,unit,op.Hash,candidateParams,adjacent)
      if known and canBuild==true then table.insert(alternatives,candidate.ImprovementType) end
     end
    end
    if #alternatives>0 then hint="|can build here: "..table.concat(alternatives,", ") end
   end
   error("CANNOT_{operation}"..hint)
  end
 end
 if "{kind}"=="improve" and not noop then
  local info=GameInfo.Units[unitType]
  assert(info,"UNIT_TYPE_UNAVAILABLE")
  combat=scopeIndex(info.Combat) and info.Combat>0
  for row in GameInfo.Improvement_ValidBuildUnits() do
   if row.ImprovementType==target.ImprovementType and row.UnitType==info.UnitType then
    if castle and row.ValidRepairOnly==true and row.ConsumesCharge==false then
     cost=castleCost()
    else
     assert(type(row.ConsumesCharge)=="boolean" and row.ValidRepairOnly==false,"BUILD_COST_UNAVAILABLE")
     cost=row.ConsumesCharge and 1 or 0
    end
   end
  end
  assert(cost~=nil and charges>=cost,"BUILD_COST_UNAVAILABLE_OR_INSUFFICIENT_CHARGES")
 end
 if noop then cost=0 end
 wCheckEv({{"UnitOperationStarted","UnitOperationAdded","UnitOperationDeactivated","UnitChargesChanged","UnitRemovedFromMap"}},"OPERATION_OBSERVER_UNAVAILABLE")
 local r={{token={j(token)},requested={unit_id},kind={j(kind)},improvement={j(improvement)},label={j(label)},
  owner=owner,id=fullId,unitType=unitType,combat=combat,noop=noop,actorX=actorX,actorY=actorY,x=x,y=y,plot=plotIndex,plotOwner=plotOwner,
  before=before,target=target.Index,castle=castle,field=field,charges=charges,cost=cost,routes=routes,op=op.Hash,opIndex=op.Index,params=params,handlers={{}}}}
 r.turn,r.civ,r.seed=scope.turn,scope.civ,scope.seed
 return r
end)
if not ok then print("ERR:TILE_ACTION_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpTileAction)
__civmcpTileAction=r
if r.noop then print("OK:TILE_ACTION_NOOP|"..r.id);print("{SENTINEL}");return end
local function matches(owner,id)
 return wEvent(r,__civmcpTileAction,owner,id)
end
r.handlers.UnitOperationStarted=function(owner,id,op) if matches(owner,id) and op==r.op then r.started=true end end
r.handlers.UnitOperationAdded=function(owner,id,slot,index)
 if matches(owner,id) and scopeIndex(slot) and scopeIndex(index) and index==r.opIndex then r.started=true end
end
r.handlers.UnitOperationDeactivated=function(owner,id,op) if matches(owner,id) and op==r.op then r.ended=true end end
r.handlers.UnitChargesChanged=function(owner,id,after,before)
 if matches(owner,id) then r.chargeBefore=before;r.chargeAfter=after end
end
r.handlers.UnitRemovedFromMap=function(owner,id) if matches(owner,id) then r.removed=true end end
local armed=wArm(r)
if not armed then wRetire(r);print("ERR:TILE_ACTION_REFUSED|OPERATION_OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
-- Rebind after installing observers. A charge, actor or foreign territory may have changed.
local ready,current=pcall(function()
 local unit=unitFor(r.owner,r.id)
 local adjacent={str(coordinates is not None).lower()}
 assert(canStart(unit,r.op,r.params,adjacent)==true,"PERMISSION_CHANGED")
 local actual=unitFor(r.owner,r.id)
 assert(actual:GetType()==r.unitType and actual:GetX()==r.actorX and actual:GetY()==r.actorY
  and actual:GetBuildCharges()==r.charges,"ACTOR_CHANGED")
 local site=Map.GetPlot(r.x,r.y)
 assert(site and site:GetX()==r.x and site:GetY()==r.y and site:GetIndex()==r.plot
  and site:GetOwner()==r.plotOwner,"PLOT_CHANGED")
 if adjacent then assert(PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true,"VISIBILITY_CHANGED") end
 if r.field then
  local before,target,name=builderFieldTarget(r.owner,actual,site,"{operation}")
  assert(before==r.before and target==r.target and name==r.field,"WORK_SITE_CHANGED")
 elseif r.kind=="repair_route" then
  assert(site:GetRouteType()==r.before and site:IsRoutePillaged()==true,"ROAD_CHANGED")
 elseif r.kind=="clear_contamination" then
  assert(Game.GetFalloutManager():GetFalloutTurnsRemaining(r.plot)==r.before,"CONTAMINATION_CHANGED")
 elseif r.kind=="improve" then
  assert(site:GetImprovementType()==r.before and site:IsImprovementPillaged()==false,"IMPROVEMENT_CHANGED")
 end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_CHANGED")
 return actual
end)
if not ready then wRetire(r);print("ERR:TILE_ACTION_REFUSED|"..tostring(current));print("{SENTINEL}");return end
r.entered=true
if r.params then
 if UnitManager.RequestOperation(current,r.op,r.params)==false then
 print("ERR:OUTCOME_UNKNOWN|Tile operation returned false");print("{SENTINEL}");return
end
 r.returned=true
else r.returned=UnitManager.RequestOperation(current,r.op)~=false end
print("OK:TILE_ACTION_REQUESTED|"..r.id)
''', _CONTEXT, LUA_CASTLE_COST)


def build_tile_action_query(
    unit_id: int, kind: str, improvement: str, token: str, coordinates: tuple[int, int] | None = None,
) -> str:
    target_check = f"assert(r.x=={coordinates[0]} and r.y=={coordinates[1]})" if coordinates is not None else ""
    return emit(f'''
local r=__civmcpTileAction
local ok,after=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.requested=={unit_id}
  and r.kind=={j(kind)} and r.improvement=={j(improvement)})
 {target_check}
 assert(sameScope(r))
 if not r.noop then assert(r.entered==true and r.returned==true and r.started==true) end
 assert(UI.IsGameCoreBusy()==false)
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot and plot:GetIndex()==r.plot and plot:GetOwner()==r.plotOwner)
 local cost=r.cost
 if r.kind=="build_route" then
  local actual=integer(plot:GetRouteType())
  local route=r.routes[actual]
  assert(actual~=r.before and route,"ROUTE_EFFECT_UNCONFIRMED")
  assert(plot:IsRoutePillaged()==false,"ROUTE_PILLAGE_STATE_UNCONFIRMED")
  cost=route.cost
  for resource,expected in pairs(route.resources) do
   assert(integer(Players[r.owner]:GetResources():GetResourceAmount(resource))==expected.before-expected.cost)
  end
 elseif r.field then
  if r.kind=="harvest_resource" then assert(plot:GetResourceType()==r.target)
  else assert(plot:GetFeatureType()==r.target) end
  assert(r.chargeBefore==r.charges and scopeIndex(r.chargeAfter) and r.chargeAfter<r.charges)
  cost=r.charges-r.chargeAfter
 elseif r.kind=="repair_route" then
  assert(plot:GetRouteType()==r.before and plot:IsRoutePillaged()==false and (r.noop or r.ended))
 elseif r.kind=="clear_contamination" then
  assert(Game.GetFalloutManager():GetFalloutTurnsRemaining(r.plot)==0)
  if not r.noop then cost=1 end
 elseif r.kind=="remove_feature" then assert(plot:GetFeatureType()==-1)
 elseif r.kind=="remove_improvement" then assert(plot:GetImprovementType()==-1)
 else assert(plot:GetImprovementType()==r.target and plot:IsImprovementPillaged()==false) end
 local unit=UnitManager.GetUnit(r.owner,r.id%65536)
 if r.castle then
  assert(not r.removed and unit and unit:GetID()==r.id and GameInfo.Units[unit:GetType()].UnitType=="UNIT_VAMPIRE")
  assert(plot:GetImprovementOwner()==r.owner)
 end
 if r.field and unit then
  assert(unit:GetID()==r.id and not r.removed and GameInfo.Units[unit:GetType()].UnitType=="UNIT_BUILDER")
 end
 if unit and unit:GetID()==r.id then
  assert(wEntity(r,unit,r,{{{{"GetOwner","owner",scopePlayer}},{{"GetType","unitType",scopeIndex}},
   {{"GetX","actorX",scopeIndex}},{{"GetY","actorY",scopeIndex}}}}) and not r.removed)
  local remaining=integer(unit:GetBuildCharges())
  if cost~=nil then assert(remaining==r.charges-cost)
  else
   assert(r.ended==true and remaining<=r.charges)
   if remaining<r.charges then assert(r.chargeBefore==r.charges and r.chargeAfter==remaining) end
  end
  return remaining
 end
 -- Spending a combat unit's last build charge cannot prove consumption of the unit.
 assert(not unit and not r.combat and r.removed==true and r.charges>0 and (cost==nil or cost==r.charges))
 assert(r.chargeBefore==r.charges and r.chargeAfter==0)
 return 0
end)
if ok then
 wRetire(r)
 print("TILE_ACTION_CONFIRMED|{token}|{unit_id}|{kind}|"..r.id.."|"..(r.noop and "ALREADY_"..r.label or r.label).."|"..r.x..","..r.y.."|charges:"..r.charges.."->"..after..(r.field and "|"..r.field or ""))
else print("TILE_ACTION_OBSERVED|{token}|UNKNOWN") end
''', _CONTEXT)


def parse_tile_action(
    lines: list[str], unit_id: int, kind: str, token: str, coordinates: tuple[int, int] | None = None,
) -> str | None:
    field = kind in {"harvest_resource", "plant_forest"}
    row = one_row(lines, 'TILE_ACTION_CONFIRMED|', 9 if field else 8, forbidden=("TILE_ACTION_OBSERVED|",))
    if row is not None:
        if field:
            if row[5] != _OPERATIONS[kind][1] or row[4] != str(unit_id):
                return None
            if not re.fullmatch("FEATURE_FOREST" if kind == "plant_forest" else r"RESOURCE_[A-Z0-9_]+", row[8]):
                return None
            charges = re.fullmatch(r"charges:([1-9][0-9]*)->([0-9]+)", row[7])
            if not charges or int(charges[1]) <= int(charges[2]):
                return None
        if coordinates is not None and row[6] != f"{coordinates[0]},{coordinates[1]}":
            return None
        if row[1:4] == [token, str(unit_id), kind] and _matches_unit_id(row[4], unit_id) and row[5] in {_OPERATIONS[kind][1], 'ALREADY_' + _OPERATIONS[kind][1]}:
            return confirmed_effect(f'{row[5]}|unit:{row[4]}|at:{row[6]}|{row[7]}' + (f'|{row[8]}' if field else ''), noop=row[5].startswith('ALREADY_'))
    return None
