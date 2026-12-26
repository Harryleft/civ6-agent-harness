"""Explicit Civ VI WMD operations. The target is always a plot, never an inferred enemy."""
from __future__ import annotations

from dataclasses import dataclass

from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row
from civ_mcp.lua.icbm import LUA_ICBM
from civ_mcp.lua.resource_facts import LUA_CITY_TERRITORY
from civ_mcp.operations import WMD_TYPES


_CONTEXT = W_CORE + LUA_DENSE_LEN + """
local function device(name)
 local row=GameInfo.WMDs[name]
 assert(row and row.WeaponType==name and scopeIndex(row.Index),"WMD_TYPE_UNKNOWN")
 return row.Index
end
local function count(o,k)
 return wInt(Players[o]:GetWMDs():GetWeaponCount(k),0,"INVENTORY_UNKNOWN")
end
local function checkSilo(p,o,id)
 local imp=GameInfo.Improvements[p:GetImprovementType()]
 assert(imp and imp.ImprovementType=="IMPROVEMENT_MISSILE_SILO" and imp.WeaponSlots>0,"NOT_A_SILO")
 local c=Cities.GetPlotPurchaseCity(p)
 assert(p:GetOwner()==o and p:GetImprovementOwner()==o and c:GetOwner()==o and c:GetID()==id,"SILO_CITY_CHANGED")
 return wBool(p:IsImprovementPillaged(),"SILO_STATE_UNKNOWN")
end
local function avoidsWar(component,x,y,k)
 local changes=CombatManager.IsAttackChangeWarState(component,x,y,k)
 assert(changes==nil or type(changes)=="table","WAR_STATE_UNKNOWN")
 return changes==nil or next(changes)==nil
end
local function targets(actor,k,sx,sy)
 local plots
 if sx==nil then
  local t=UnitOperationTypes
  plots=UnitManager.GetOperationTargets(actor,t.WMD_STRIKE,{[t.PARAM_WMD_TYPE]=k})[UnitOperationResults.PLOTS]
 else
  local t=CityCommandTypes
  plots=CityManager.GetCommandTargets(actor,t.WMD_STRIKE,{[t.PARAM_WMD_TYPE]=k,[t.PARAM_X0]=sx,[t.PARAM_Y0]=sy})[CityCommandResults.PLOTS]
 end
 if plots==nil then return {} end
 assert(_denseLen(plots),"TARGETS_UNKNOWN")
 local seen={}
 for _,i in ipairs(plots)do assert(scopeIndex(i) and not seen[i],"AMBIGUOUS_TARGETS");seen[i]=true end
 return seen
end
"""


def build_status() -> str:
    names = ",".join(f"{a}={j(n)}" for a, n in WMD_TYPES.items())
    return emit("local names={" + names + "}\n" + '''
local scope=wScope()
local o=scope.owner
local report={schema_version=1,status="observed",player_id=o,turn=scope.turn,inventory={},units=A(),silos=A(),unknown_fields=A()}
local function read(label,fn)
 local ok,v=pcall(fn)
 if ok then return v end
 report.status="partial";table.insert(report.unknown_fields,label);return NULL
end
for action,name in pairs(names)do
 report.inventory[action]={weapon_type=name,count=read(action,function()return count(o,device(name)) end)}
end
local function options(label,check)
 local values={}
 for action,name in pairs(names)do
  values[action]=read(label.."."..action,function()
   local allowed=check(device(name))
   return wBool(allowed)
  end)
 end
 return values
end
local function visibleTargets(u,k)
 local t,component=UnitOperationTypes,u:GetComponentID()
 local visible=A()
 for i in pairs(targets(u,k))do
  local p=Map.GetPlotByIndex(i)
  assert(p and p:GetIndex()==i,"PLOT_UNKNOWN")
  local x,y=wInt(p:GetX(),0),wInt(p:GetY(),0)
  if wBool(PlayersVisibility[o]:IsVisible(x,y)) then
   local params={[t.PARAM_WMD_TYPE]=k,[t.PARAM_X]=x,[t.PARAM_Y]=y}
   local allowed=UnitManager.CanStartOperation(u,t.WMD_STRIKE,nil,params)
   if wBool(allowed) and avoidsWar(component,x,y,k) then visible[#visible+1]=A({x,y}) end
  end
 end
 table.sort(visible,function(a,b)return a[1]<b[1] or a[1]==b[1] and a[2]<b[2] end)
 return visible
end
read("units",function()
 local t=UnitOperationTypes
 for _,u in Players[o]:GetUnits():Members()do
  local id=wInt(u:GetID(),0)
  read("unit:"..id,function()
   assert(u:GetOwner()==o and scopeInteger(t.WMD_STRIKE))
   local eligible=UnitManager.CanStartOperation(u,t.WMD_STRIKE,nil,true)
   if wBool(eligible) then
    local flags=options("unit:"..id,function(k)
     return UnitManager.CanStartOperation(u,t.WMD_STRIKE,nil,{[t.PARAM_WMD_TYPE]=k},true)
    end)
    local lists={}
    for action,name in pairs(names)do
     local stock=report.inventory[action].count
     if flags[action]==NULL or stock==NULL then lists[action]=NULL
     elseif not flags[action] or stock==0 then lists[action]=A()
     else
      lists[action]=read("unit:"..id..".visible_targets."..action,function()
       return visibleTargets(u,device(name))
      end)
     end
    end
    local kind=GameInfo.Units[u:GetType()].UnitType
    assert(u:GetID()==id and u:GetOwner()==o and type(kind)=="string")
    table.insert(report.units,{unit_id=id,unit_type=kind,x=wInt(u:GetX(),0),y=wInt(u:GetY(),0),can_start=flags,visible_targets=lists})
   end
  end)
 end
end)
read("silos",function()
 for _,c in Players[o]:GetCities():Members()do
  local id=wInt(c:GetID(),0)
  assert(c:GetOwner()==o)
  local plots,complete=cityTerritory(c)
  for _,p in ipairs(plots)do
   local i=wInt(p:GetImprovementType(),-1)
   if i>=0 and GameInfo.Improvements[i].ImprovementType=="IMPROVEMENT_MISSILE_SILO" then
    local x,y=wInt(p:GetX(),0),wInt(p:GetY(),0)
    local pillaged=checkSilo(p,o,id)
    local flags=options("silo:"..x..","..y,function(k)return not pillaged and next(targets(c,k,x,y))~=nil end)
    table.insert(report.silos,{city_id=id,source_x=x,source_y=y,pillaged=pillaged,has_targets=flags})
   end
  end
  assert(complete)
 end
end)
assert(sameScope(scope),"WORLD_CHANGED")
print("WMD_STATUS|"..encode(report))''', _CONTEXT, LUA_CITY_TERRITORY, LUA_JSON)


def parse_status(lines: list[str]) -> dict:
    data = decode_frame(lines, "WMD_STATUS")
    if (not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("status") not in ("observed", "partial")
            or not isinstance(data.get("inventory"), dict) or data["inventory"].keys() != WMD_TYPES.keys()
            or any(not isinstance(data.get(k), list) for k in ("units", "silos", "unknown_fields"))):
        raise ValueError("Incomplete WMD status")
    for action, name in WMD_TYPES.items():
        row = data["inventory"][action]
        if not isinstance(row, dict) or row.get("weapon_type") != name or "count" not in row:
            raise ValueError("Missing WMD type")
        n = row["count"]
        if not (n is None and data["status"] == "partial") and not (type(n) is int and n >= 0):
            raise ValueError("Invalid WMD count")
    return data


@dataclass(frozen=True)
class Strike:
    actor_id: int
    action: str
    x: int
    y: int
    silo: tuple[int, int] | None = None

    def __post_init__(self):
        if not isinstance(self.action, str) or self.action not in WMD_TYPES:
            raise ValueError("Select nuclear_strike or thermonuclear_strike")
        if any(type(v) is not int or not 0 <= v <= 2147483647 for v in (self.actor_id, self.x, self.y, *(self.silo or ()))):
            raise ValueError("Expected a native ID and nonnegative plot coordinates")

    @property
    def intent(self) -> tuple:
        return self.action, self.x, self.y, self.silo

    def _expected(self, token: str) -> str:
        sx, sy = self.silo if self.silo is not None else ("nil", "nil")
        return (f'local expected={{token={j(token)},id={self.actor_id},name={j(WMD_TYPES[self.action])},'
                f'x={self.x},y={self.y},sx={sx},sy={sy}}}\n')

    def submit(self, token: str) -> str:
        return emit(self._expected(token) + _SUBMIT, _CONTEXT, _SOURCE, LUA_ICBM)

    def query(self, token: str) -> str:
        return emit(self._expected(token) + _QUERY, _CONTEXT, _SOURCE)

    def confirm(self, lines: list[str], token: str) -> str | None:
        row = one_row(lines, ("WMD_CONFIRMED|", "WMD_INTERCEPTED|"), (11, 16), forbidden=("WMD_OBSERVED|",))
        sx, sy = self.silo or ("nil", "nil")
        if not row or row[1:8] != [token, str(self.actor_id), WMD_TYPES[self.action], str(self.x), str(self.y), str(sx), str(sy)]:
            return None
        try:
            before, after = map(int, row[8:10])
        except ValueError:
            return None
        if before - after != 1 or after < 0:
            return None
        source = f"city:{self.actor_id}|silo:{sx},{sy}" if self.silo else f"unit:{self.actor_id}"
        if row[0] == "WMD_INTERCEPTED" and len(row) == 16:
            delivery, damage, fate, fighter = row[12:]
            if (not all(s.isascii() and s.isdecimal() and len(s) <= 10 for s in row[10:12])
                    or int(row[10]) > 63 or int(row[11]) > 2**31 - 1
                    or delivery not in ({"SILO"} if self.silo else {"UNIT_ICBM", "AIR"})
                    or (finite_num(damage) or 0) <= 0
                    or fighter != "?" and not (fighter.isascii() and fighter.isdecimal() and len(fighter) <= 10)
                    or fate not in ({"destroyed", "survived"} if delivery == "AIR" else {"-"})):
                return None
            aircraft = f"|aircraft:{fate}" if delivery == "AIR" else ""
            role, detail = "interceptor", ""
            if fighter != "0":
                role = "anti_air_source"
                attribution = "unknown" if fighter == "?" else "multiple_sources"
                detail = f"|attribution:{attribution}|interceptor_damage:{'unknown' if fighter == '?' else fighter}"
            return (f"WMD_INTERCEPTED|{self.action}|{source}|at:{self.x},{self.y}|stock:{before}->{after}"
                    f"|{role}:UNIT_MOBILE_SAM|player:{row[10]}|id:{row[11]}"
                    f"|delivery:{delivery}|anti_air_damage:{damage}{detail}{aircraft}")
        if row[0] != "WMD_CONFIRMED" or len(row) != 11 or row[10] not in ("WMDDetonated", "fallout_increased"):
            return None
        return f"WMD_CONFIRMED|{self.action}|{source}|at:{self.x},{self.y}|stock:{before}->{after}|effect:{row[10]}"


_SOURCE = """
local function plotAt(x,y)
 local p=Map.GetPlot(x,y)
 assert(p and p:GetX()==x and p:GetY()==y and scopeIndex(p:GetIndex()),"PLOT_UNKNOWN")
 return p
end
local function actor(r)
 local a,kind,sourceType
 if r.sx then a=CityManager.GetCity(r.owner,r.id%65536)
 else a=UnitManager.GetUnit(r.owner,r.id%65536) end
 assert(a and wEntity(r,a,r,{{"GetOwner","owner",scopePlayer},{"GetID","id",scopeIndex}}),"ACTOR_CHANGED")
 if r.sx then
  kind=ComponentType.CITY
  local p=plotAt(r.sx,r.sy)
  assert(not checkSilo(p,r.owner,r.id),"SILO_PILLAGED")
  sourceType=p:GetImprovementType()
 else
  kind=ComponentType.UNIT;sourceType=a:GetType()
 end
 local c=a:GetComponentID()
 assert(scopeInteger(kind) and c.type==kind and c.player==r.owner and scopeIndex(c.id),"COMPONENT_UNKNOWN")
 local x,y=a:GetX(),a:GetY()
 assert(scopeIndex(x) and scopeIndex(y) and scopeIndex(sourceType),"ACTOR_UNKNOWN")
 if r.component then
  if r.component~=c.id or r.actorType~=sourceType or x~=r.ax or y~=r.ay then r.invalid=true;error("ACTOR_CHANGED") end
 else
  r.component,r.actorType,r.ax,r.ay=c.id,sourceType,x,y
 end
 return a,c
end
local function target(r)
 assert(PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true,"TARGET_NOT_VISIBLE")
 local idx=plotAt(r.x,r.y):GetIndex()
 assert(not r.plot or r.plot==idx,"PLOT_CHANGED")
 return idx
end
local function fallout(r)
 local n=Game.GetFalloutManager():GetFalloutTurnsRemaining(r.plot)
 return wInt(n,0,"FALLOUT_UNKNOWN")
end
"""

# WorldInput uses different parameter sets for unit operations and city commands.
# The UI's war check accepts nil or an empty list. Never take its declare-war branch.
_SUBMIT = '''
local r=expected
local ok,request,source,params=pcall(function()
 assert(not __civmcpWmd or __civmcpWmd.closed==true,"PRIOR_WMD_UNRESOLVED")
 wScope(nil,r)
 local function ready()
  assert(UI.IsGameCoreBusy()==false and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true,"TURN_INACTIVE_OR_BUSY")
  assert(sameScope(r),"SCOPE_CHANGED")
 end
 ready()
 r.k=device(r.name);r.before=count(r.owner,r.k);assert(r.before>0,"NO_STOCK")
 r.plot=target(r)
 local a,c=actor(r)
 local t=r.sx and CityCommandTypes or UnitOperationTypes
 r.op=wInt(t.WMD_STRIKE,nil,"OPERATION_UNKNOWN")
 local send,eventName
 local p={[t.PARAM_WMD_TYPE]=r.k}
 if r.sx then
  send,eventName=CityManager.RequestCommand,"CityCommandStarted"
  p[t.PARAM_X0],p[t.PARAM_Y0],p[t.PARAM_X1],p[t.PARAM_Y1]=r.sx,r.sy,r.x,r.y
 else
  send,eventName=UnitManager.RequestOperation,"UnitOperationStarted"
  p[t.PARAM_X],p[t.PARAM_Y]=r.x,r.y
 end
 local n=0;for _ in pairs(p)do n=n+1 end
 assert(n==(r.sx and 5 or 3) and type(send)=="function","REQUEST_UNAVAILABLE")
 local operation=not r.sx and GameInfo.UnitOperations.UNITOPERATION_WMD_STRIKE
 local queued=operation and operation.Hash==r.op and scopeIndex(operation.Index)
  and Events.UnitOperationAdded and Events.UnitOperationDeactivated
 if queued then wCheckEv({"UnitOperationAdded","UnitOperationDeactivated"}) end
 if not queued or Events[eventName] then wCheckEv({eventName}) end
 local function started(o,id,op,district)
  if op==r.op and wEvent(r,__civmcpWmd,o,id) then
   if r.sx and r.started and r.district~=district then r.invalid=true end
   r.started=true;r.district=district
  end
 end
 r.handlers={}
 if r.sx then r.handlers.CityCommandStarted=function(o,id,doID,dID,cmd)started(o,id,cmd,dID)end
 else
  if Events.UnitOperationStarted then r.handlers.UnitOperationStarted=started end
  if queued then
   r.handlers.UnitOperationAdded=function(o,id,slot,idx)
    if wEvent(r,__civmcpWmd,o,id) and slot==0 and idx==operation.Index then r.added=true end
   end
   r.handlers.UnitOperationDeactivated=function(o,id,op)
    if r.added and op==r.op and wEvent(r,__civmcpWmd,o,id) then r.ended=true end
   end
  end
 end
 -- The scenario documents this event. If unavailable, require a visible change on the exact plot.
 if Events.WMDDetonated then
  wCheckEv({"WMDDetonated"})
  r.handlers.WMDDetonated=function(x,y,o,k)
   if wOwnerEvent(r,__civmcpWmd,o) and x==r.x and y==r.y and k==r.k then r.detonated=true end
  end
 else r.fallout=fallout(r) end
 r.icbm=watchIcbm(r.handlers,r.owner,function() return wOwnerEvent(r,__civmcpWmd,r.owner) end,r)
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 if not r.sx then
  assert(UnitManager.CanStartOperation(a,r.op,nil,true)==true,"UNIT_INELIGIBLE")
  assert(UnitManager.CanStartOperation(a,r.op,nil,{[t.PARAM_WMD_TYPE]=r.k},true)==true,"TYPE_INELIGIBLE")
 end
 assert(targets(a,r.k,r.sx,r.sy)[r.plot],"TARGET_INELIGIBLE")
 assert(avoidsWar(c,r.x,r.y,r.k),"WAR_STATE_CHANGE_OR_UNKNOWN")
 if r.sx then assert(CityManager.CanStartCommand(a,r.op,p)==true,"COMMAND_REFUSED")
 else assert(UnitManager.CanStartOperation(a,r.op,nil,p)==true,"OPERATION_REFUSED") end
 assert(device(r.name)==r.k and count(r.owner,r.k)==r.before,"INVENTORY_CHANGED")
 target(r)
 if r.fallout then assert(fallout(r)==r.fallout,"FALLOUT_CHANGED") end
 local current=actor(r)
 ready()
 return send,current,p
end)
if not ok then wRetire(r);print("ERR:WMD_REFUSED|"..tostring(request));print("''' + SENTINEL + '''");return end
__civmcpWmd=r;r.entered=true
local sent,result=pcall(request,source,r.op,params)
if sent and result~=false then r.returned=true;print("OK:WMD_REQUESTED|"..r.token)
else print("ERR:OUTCOME_UNKNOWN|WMD request did not return normally") end
'''

_QUERY = '''
local r=__civmcpWmd
local ok,observation=pcall(function()
 assert(type(r)=="table" and r.token==expected.token and r.entered==true,"RECEIPT_UNKNOWN")
 for _,key in ipairs({"id","name","x","y","sx","sy"})do assert(r[key]==expected[key],"REQUEST_MISMATCH") end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_CHANGED")
 assert(r.returned==true,"REQUEST_NOT_RETURNED")
 local absent=not r.sx and UnitManager.GetUnit(r.owner,r.id%65536)==nil
 if not absent then actor(r) end
 if device(r.name)~=r.k then r.invalid=true;error("TYPE_CHANGED") end
 local now=count(r.owner,r.k)
 local balance=tostring(r.before).."->"..tostring(now)
 if now>r.before or now<r.before-1 then r.invalid=true end
 assert(now==r.before-1,"CONSUMPTION_UNCONFIRMED:"..balance)
 assert(r.started or r.ended,"START_UNCONFIRMED:stock="..balance)
 local effect
 if r.fallout then
  target(r)
  if fallout(r)>r.fallout then effect="fallout_increased" end
 elseif r.detonated then effect="WMDDetonated" end
 if not effect and r.icbm then
  local sam
  r.icbm(function(v)
   if not r.sx or v.source==r.district then assert(not sam,"AMBIGUOUS_INTERCEPTION");sam=v end
  end)
  if sam then
   target(r)
   if absent then
    assert(sam.delivery=="AIR" and sam.killed and sam.removed,"AIRCRAFT_LOSS_UNCONFIRMED")
   else
    assert(not sam.killed and not sam.removed,"AIRCRAFT_LOSS_CONFLICT")
    actor(r)
   end
   local fate=sam.delivery=="AIR" and (absent and "destroyed" or "survived") or "-"
   assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_CHANGED")
   return table.concat({"WMD_INTERCEPTED",r.token,r.id,r.name,r.x,r.y,tostring(r.sx),tostring(r.sy),r.before,now,
    sam.owner,sam.id,sam.delivery,sam.damage,fate,sam.fighterDamage},"|")
  end
 end
 assert(effect,"EFFECT_UNCONFIRMED:stock="..balance)
 actor(r)
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_CHANGED")
 return table.concat({"WMD_CONFIRMED",r.token,r.id,r.name,r.x,r.y,tostring(r.sx),tostring(r.sy),r.before,now,effect},"|")
end)
if ok then r.closed=true;wRetire(r);print(observation)
else print("WMD_OBSERVED|"..tostring(observation)) end
'''
