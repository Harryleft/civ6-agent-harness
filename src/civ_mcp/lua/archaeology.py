import re
from typing import TYPE_CHECKING

from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row

if TYPE_CHECKING:
    from civ_mcp.actions import _ActionScope


class SessionHistory:
    def __init__(self):
        self._scope: _ActionScope | None = None
        self._digs: dict[int, set[str]] = {}
        self._deposits: dict[int, set[str]] = {}
        self._removed: set[int] = set()

    def observe(self, scope: "_ActionScope") -> None:
        last = self._scope
        if last != scope:
            self._removed.clear()
        if last and (last.identity != scope.identity or last.owner != scope.owner or scope.turn < last.turn):
            self._digs.clear()
            self._deposits.clear()
        self._scope = scope

    def confirmed_removal(self, unit_id: int) -> bool:
        return unit_id in self._removed

    def counts(self, unit_id: int) -> dict[str, int | None]:
        return {
            "session_digs": len(self._digs.get(unit_id, ())),
            "session_deposits": len(self._deposits.get(unit_id, ())),
            "remaining_digs": None,
        }

    def summary(self, unit_id: int) -> str:
        return "".join(f"|{key}:{value if value is not None else 'unknown'}"
                       for key, value in self.counts(unit_id).items())

    def confirm(self, scope: "_ActionScope", rows: list[str], kind: str, unit_id: int,
                token: str, artifact_index: int, player_id: int) -> str | None:
        result = parse_confirmation(rows, kind, unit_id, token, artifact_index, player_id)
        if result is None:
            return None
        self.observe(scope)
        seen = self._digs if kind == "excavate" else self._deposits
        seen.setdefault(unit_id, set()).add(token)
        receipt, _, peers = result.partition("|removed_peers:")
        if receipt.endswith("|unit_state:removed"):
            self._removed.add(unit_id)
            if peers:
                self._removed.update(map(int, peers.split(",")))
        return result + self.summary(unit_id)


LUA_ARCHAEOLOGY_HOME = '''
local function component(u)
 local a=u:GetArchaeology()
 if a and a.GetUnit then
  local actor=a:GetUnit()
  assert(actor and actor:GetID()==u:GetID() and actor:GetOwner()==u:GetOwner(),"ARCHAEOLOGIST_CHANGED")
 end
 return a
end
local function canExcavate(u,hash)
 assert(component(u),"ARCHAEOLOGY_UNKNOWN")
 return wBool(UnitManager.CanStartOperation(u,hash,nil,false))
end
local function carriedWork(u)
 local work=wInt(u:GetGreatWorkIndex(),-1,"CARRIED_WORK_UNKNOWN")
 local a=component(u)
 if a and a.GetGreatWorkIndex then assert(a:GetGreatWorkIndex()==work,"CARRIED_WORK_CHANGED") end
 return work
end
local function assignment(u)
 local id=wInt(u:GetArchaeologyHomeCity(),1,"HOME_CITY_UNKNOWN")
 local a=component(u)
 if a and a.GetHomeCityID then assert(a:GetHomeCityID()==id,"HOME_CITY_CHANGED") end
 local building
 if a and a.GetHomeBuilding then
  building=wInt(a:GetHomeBuilding(),0,"HOME_BUILDING_UNKNOWN")
  assert(building==GameInfo.Buildings.BUILDING_MUSEUM_ARTIFACT.Index,"HOME_BUILDING_CHANGED")
 end
 return id,building
end
local function ownedCity(owner,id)
 local city=Players[owner]:GetCities():FindID(id)
 assert(city and city:GetID()==id and city:GetOwner()==owner,"HOME_CITY_CHANGED")
 return city
end
local function homeCity(owner,u)
 local id=assignment(u)
 return ownedCity(owner,id)
end
local function museumSpace(city)
 local b=city:GetBuildings()
 local museum=GameInfo.Buildings.BUILDING_MUSEUM_ARTIFACT
 local index=museum and museum.Index
 assert(scopeIndex(index) and b:HasBuilding(index)==true,"HOME_MUSEUM_UNAVAILABLE")
 local total=wInt(b:GetNumGreatWorkSlots(index),0,"SLOT_COUNT_UNKNOWN")
 local free=0
 for i=0,total-1 do
  if wInt(b:GetGreatWorkInSlot(index,i),-1,"SLOT_UNKNOWN")==-1 then free=free+1 end
 end
 return free,total,index
end
local actorSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopeIndex},{"GetType","unitType",scopeIndex},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function actor(owner,id) local u=wUnit(owner,id,"UNIT_ID_CHANGED",true);assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_ARCHAEOLOGIST","NOT_ARCHAEOLOGIST");return u end
local function selection(owner)
 local u=Players[owner]:GetUnits():GetNextExtractingArchaeologist();if u==nil then return nil end;assert(u:GetOwner()==owner,"EXTRACTOR_OWNER_CHANGED")
 local id=wInt(u:GetID(),0,"EXTRACTOR_ID_UNKNOWN")
 local live=actor(owner,id)
 local expected={id=id,owner=owner,unitType=live:GetType(),x=live:GetX(),y=live:GetY()}
 assert(wEntity(expected,u,expected,actorSpec)
  and wEntity(expected,Players[owner]:GetUnits():FindID(id),expected,actorSpec),"EXTRACTOR_CHANGED")
 local archaeology=component(u)
 local museum=GameInfo.Buildings.BUILDING_MUSEUM_ARTIFACT
 if archaeology.GetHomeCityID then assert(archaeology:GetHomeCityID()==u:GetArchaeologyHomeCity(),"HOME_CITY_CHANGED") end
 if museum and archaeology.GetHomeBuilding then assert(archaeology:GetHomeBuilding()==museum.Index,"HOME_BUILDING_CHANGED") end
 local index=archaeology:GetArtifactIndex();assert(scopeIndex(index),"ARTIFACT_INDEX_UNKNOWN")
 local a=Game.GetArtifactByIndex(index);assert(a and scopePlayer(a.ActingPlayerID) and scopeIndex(a.Type) and scopeIndex(a.ActingPlayerEra),"ARTIFACT_UNKNOWN")
 local single=a.Type==1 or a.Type==2 or a.Type==5;assert(single or scopePlayer(a.TargetPlayerID),"ARTIFACT_TARGET_UNKNOWN")
 return {id=id,index=index,acting=a.ActingPlayerID,target=single and -1 or a.TargetPlayerID,era=a.ActingPlayerEra,kind=a.Type,x=u:GetX(),y=u:GetY()}
end
'''

LUA_ARCHAEOLOGY_STATUS = '''
local function observedHome(owner,u,idle)
 local ok,id,building=pcall(assignment,u)
 if ok then return id,building,building and "component" or "unit" end
 local a=component(u)
 local native=wInt(u:GetArchaeologyHomeCity(),1)
 local other=wInt(a:GetHomeCityID(),0)
 local museum=GameInfo.Buildings.BUILDING_MUSEUM_ARTIFACT.Index
 local index=wInt(a:GetArtifactIndex())
 assert(a:GetUnit() and u:GetGreatWorkIndex()==-1)
 assert(index < -1 or (idle and index>=0 and scopeIndex(a:GetGreatWorkIndex())))
 assert(other~=native and Players[owner]:GetCities():FindID(other)==nil)
 assert(wInt(a:GetHomeBuilding())~=museum and ownedCity(owner,native):GetBuildings():HasBuilding(museum)==true)
 return native,museum,"unit_city_museum"
end
local function archaeologyHomes(owner,idle)
 local homes,seen={},{}
 local ok=pcall(function()
  for _,unit in Players[owner]:GetUnits():Members() do
   local kind=GameInfo.Units[unit:GetType()].UnitType
   assert(kind and unit:GetOwner()==owner)
   if kind=="UNIT_ARCHAEOLOGIST" then
    local id=wInt(unit:GetID(),0)
    local home=observedHome(owner,unit,idle)
    assert(not seen[id])
    seen[id]=true
    homes[home]=homes[home] or {}
    table.insert(homes[home],id)
   end
  end
 end)
 if ok then
  for _,ids in pairs(homes) do table.sort(ids) end
  return homes
 end
end
local function museumReservation(owner,id,d,pending)
 local reserve=0
 for _,member in ipairs(d.home_archaeologists) do
  local work,index,source=d.carried_work,d.artifact_index,d.home_source
  if member~=id then
   local peer=actor(owner,member)
   local home,building,origin=observedHome(owner,peer,pending==nil)
   if home~=d.home_city or building~=d.home_building then return nil end
   source=origin
   if source~="unit_city_museum" then work,index=carriedWork(peer),component(peer):GetArtifactIndex() end
  end
  if source=="unit_city_museum" then
   if pending then return nil end
  elseif work==nil then return nil
  elseif pending and pending.id==member then
   if pending.kind>=5 or pending.index~=index or d.museum_free==0 then return nil end
   reserve=1
  elseif index~=-1 or work~=-1 then return nil end
 end
 return reserve
end
local function archaeologyFacts(owner,u,homes,known,pending)
 local d={}
 pcall(function()
  local home,building,source=observedHome(owner,u,known and pending==nil)
  local city=ownedCity(owner,home)
  d.home_city,d.home_building,d.home_source=home,building,source
  local ids=homes and homes[d.home_city]
  for _,id in ipairs(ids or {}) do
   if id==u:GetID() then d.home_archaeologists=ids;break end
  end
  d.museum_free,d.museum_slots=museumSpace(city)
 end)
 pcall(function() d.carried_work=carriedWork(u) end)
 pcall(function()
  local index=wInt(component(u):GetArtifactIndex(),-1)
  if index==-1 or (known and pending and pending.id==u:GetID() and pending.index==index) then d.artifact_index=index end
 end)
 if not known or UI.IsGameCoreBusy()~=false then return d end
 pcall(function()
  d.can_excavate_here=pending==nil and canExcavate(u,GameInfo.UnitOperations.UNITOPERATION_EXCAVATE.Hash)
 end)
 if not d.home_archaeologists or d.museum_free==nil then return d end
 local shared=#d.home_archaeologists>1
 if shared then d.dig_capacity_basis="shared_unallocated" end
 if d.home_building==nil then return d end
 local ok,reserve=pcall(museumReservation,owner,u:GetID(),d,pending)
 if not ok or reserve==nil then return d end
 d.pending_reserved=reserve
 d.museum_unreserved=d.museum_free-reserve
 if not shared and d.home_source~="unit_city_museum" then
  d.conditional_digs=d.museum_unreserved
  d.dig_capacity_basis="solo_ordinary_no_other_museum_changes"
 end
 return d
end
'''

_CTX = W_CORE + LUA_ARCHAEOLOGY_HOME + '''
local function selectionText(s) return "unit:"..s.id.."|artifact:"..s.index.."|era:"..s.era.."|type:"..s.kind.."|acting_player:"..s.acting.."|target_player:"..s.target end
local function slots(owner)
 local result={}
 for _,city in Players[owner]:GetCities():Members() do
  assert(city:GetOwner()==owner,"CITY_OWNER_CHANGED");local b=city:GetBuildings()
  for bld in GameInfo.Buildings() do if b:HasBuilding(bld.Index) then
   local n=b:GetNumGreatWorkSlots(bld.Index);assert(scopeIndex(n),"SLOT_COUNT_UNKNOWN")
   for slot=0,n-1 do
    local w=b:GetGreatWorkInSlot(bld.Index,slot);assert(scopeInteger(w) and w>=-1,"SLOT_UNKNOWN")
    result[city:GetID()..":"..bld.Index..":"..slot]={work=w,city=city:GetID(),x=city:GetX(),y=city:GetY(),building=bld.Index,slot=slot}
   end
  end end
 end
 return result
end
local function museumPeers(r)
 local function matches(unit)
  local city,building=assignment(unit)
  return city==r.home and building==r.building
 end
 local peers={}
 local units=Players[r.owner]:GetUnits()
 local function inspect(unit)
  local id=unit:GetID()
  if id~=r.id and unit:GetType()==r.unitType then
   local live=actor(r.owner,id)
   local expected={id=id,owner=r.owner,unitType=r.unitType,x=live:GetX(),y=live:GetY()}
   local owned=units:FindID(id)
   if wEntity(expected,unit,expected,actorSpec) and wEntity(expected,owned,expected,actorSpec)
    and matches(live) and matches(owned) then
    peers[id]=false
   end
  end
 end
 for _,unit in units:Members() do pcall(inspect,unit) end
 return peers
end
local function removedPeers(r,city)
 if not r.removed or not r.peers then return "" end
 local free,total,building=museumSpace(city)
 if free~=0 or total~=r.slotCount or building~=r.building then return "" end
 local ids={}
 for id,removed in pairs(r.peers) do
  if removed and UnitManager.GetUnit(r.owner,id%65536)==nil and Players[r.owner]:GetUnits():FindID(id)==nil then
   ids[#ids+1]=id
  end
 end
 table.sort(ids)
 return #ids>0 and "|removed_peers:"..table.concat(ids,",") or ""
end
local function sameActor(r)
 local ok,u=pcall(function() return UnitManager.GetUnit(r.owner,r.id%65536) end);local ownOK,owned=pcall(function() return Players[r.owner]:GetUnits():FindID(r.id) end)
 local known=ok and ownOK;for _,unit in pairs({native=u,owned=owned}) do if not wEntity(r,unit,r,actorSpec) then known=false end end
 return known and not r.invalid and ((u~=nil and owned~=nil and not r.removed) or (u==nil and owned==nil and r.kind=="choose_artifact" and r.removed==true))
end
'''


def build_choices(scope_probe: str = "") -> str:
    return emit('''
local owner=Game.GetLocalPlayer()
local ok,s=pcall(selection,owner)
if not ok then print("ERR:ARTIFACT_CHOICES_UNKNOWN|"..tostring(s)) elseif s then print("ARTIFACT_CHOICE|"..selectionText(s)) else print("NO_ARTIFACT_CHOICE") end

local function highlights(u)
 local plots=component(u):GetActivationHighlightPlots()
 assert(_denseLen(plots))
 local visible={}
 for _,index in ipairs(plots) do
  assert(scopeIndex(index))
  if wBool(PlayersVisibility[owner]:IsRevealed(index)) then
   local p=Map.GetPlotByIndex(index)
   assert(p and p:GetIndex()==index)
   visible[#visible+1]=wInt(p:GetX(),0)..","..wInt(p:GetY(),0)
  end
 end
 return #visible==0 and "none" or table.concat(visible,";")
end
local homes=archaeologyHomes(owner,ok and s==nil)
local function report(u)
 local id=wInt(u:GetID(),0)
 assert(u:GetOwner()==owner)
 local d=archaeologyFacts(owner,u,homes,ok,s)
 local space=d.museum_free and d.museum_free.."/"..d.museum_slots or "unknown"
 local work=d.carried_work==-1 and "none" or d.carried_work or "unknown"
 local team=d.home_archaeologists and table.concat(d.home_archaeologists,",") or "unknown"
 local can=d.can_excavate_here==nil and "unknown" or tostring(d.can_excavate_here)
 local sites="unknown"
 if ok and UI.IsGameCoreBusy()==false then
  pcall(function() sites=highlights(u) end)
 end
 print("ARCHAEOLOGIST|unit:"..id.."|home_city:"..(d.home_city or "unknown").."|museum_free:"..space
  .."|carried_work:"..work.."|can_excavate_here:"..can.."|revealed_highlights:"..sites
  .."|home_building:"..(d.home_building or "unknown").."|home_archaeologists:"..team.."|artifact_index:"..(d.artifact_index or "unknown")
  .."|conditional_digs:"..(d.conditional_digs or "unknown").."|dig_capacity_basis:"..(d.dig_capacity_basis or "unknown")
  .."|pending_reserved:"..(d.pending_reserved or "unknown").."|museum_unreserved:"..(d.museum_unreserved or "unknown")
  .."|home_source:"..(d.home_source or "unknown"))
end
local known=pcall(function()
 for _,u in Players[owner]:GetUnits():Members() do
  if GameInfo.Units[u:GetType()].UnitType=="UNIT_ARCHAEOLOGIST" then report(u) end
 end
end)
if not known then print("ARCHAEOLOGIST_ROSTER_UNKNOWN") end''' + scope_probe, scope_probe, _CTX, LUA_ARCHAEOLOGY_STATUS, LUA_DENSE_LEN)


def build_submit(kind: str, unit_id: int, token: str, artifact_index: int = -1, player_id: int = -1) -> str:
    return emit(f'''
local kind,owner,id={j(kind)},Game.GetLocalPlayer(),{unit_id}
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN");local u=actor(owner,id)
 local r=wScope(owner,{{token={j(token)},kind=kind,id=id,x=u:GetX(),y=u:GetY(),unitType=u:GetType(),handlers={{}},entered=false,returned=false}})
 if kind=="excavate" then
  assert(type(UnitManager.RequestOperation)=="function","EXCAVATE_REQUEST_UNAVAILABLE")
  assert(selection(owner)==nil,"ARTIFACT_CHOICE_ALREADY_PENDING");local op=GameInfo.UnitOperations.UNITOPERATION_EXCAVATE
  assert(op and scopeInteger(op.Hash),"EXCAVATE_OPERATION_UNAVAILABLE");assert(canExcavate(u,op.Hash),"CANNOT_EXCAVATE");r.operation=op.Hash
 else
  assert(type(UI.RequestPlayerOperation)=="function","ARTIFACT_REQUEST_UNAVAILABLE")
  local s=selection(owner);assert(s and s.id==id and s.index=={artifact_index},"ARTIFACT_CHOICE_CHANGED")
  assert(s.kind<=5,"UNKNOWN_ARTIFACT_TYPE");assert({player_id}==s.acting or (s.target>=0 and {player_id}==s.target),"INVALID_ARTIFACT_PLAYER")
  assert(scopeInteger(PlayerOperations.CHOOSE_ARTIFACT_PLAYER) and PlayerOperations.PARAM_PLAYER_ONE~=nil,"ARTIFACT_OPERATION_UNAVAILABLE")
  r.selection,r.operation,r.artifact,r.player=s,PlayerOperations.CHOOSE_ARTIFACT_PLAYER,s.index,{player_id}
  if s.kind==5 then
   assert(GameInfo.HeroClasses and GameInfo.Buildings.BUILDING_MONUMENT,"HEROIC_SYMBOL_UNAVAILABLE")
   r.building=GameInfo.Buildings.BUILDING_MONUMENT.Index
  else
   r.home=homeCity(owner,u):GetID()
   r.carried=carriedWork(u)
  end
 end;return r
end)
if not ok then print("ERR:ARCHAEOLOGY_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if __civmcpArchaeology~=nil and type(__civmcpArchaeology)~="table" then print("ERR:ARCHAEOLOGY_REFUSED|RECEIPT_STORAGE_UNKNOWN");print("{SENTINEL}");return end
wRetire(__civmcpArchaeology);__civmcpArchaeology=r
r.handlers.UnitOperationStarted=function(p,uid,op) if wEvent(r,__civmcpArchaeology,p,uid) then if kind=="excavate" and op==r.operation then r.started=true else r.invalid=true end end end
r.handlers.UnitRemovedFromMap=function(p,uid)
 if uid==r.id and wEvent(r,__civmcpArchaeology,p,uid) then r.removed=true
 elseif r.peers and r.peers[uid]~=nil and wOwnerEvent(r,__civmcpArchaeology,p) then r.peers[uid]=true end
end
r.handlers.GreatWorkCreated=function(p,creator,x,y,building,index)
 if not wEvent(r,__civmcpArchaeology,p,creator) then return end;if r.work and r.work.index~=index then r.invalid=true end;r.work={{x=x,y=y,building=building,index=index}}
end
local armed,reason=pcall(function() wCheckEv({{"UnitOperationStarted","UnitRemovedFromMap","GreatWorkCreated"}});assert(wArm(r),"OBSERVER_UNAVAILABLE") end)
if not armed then wRetire(r);print("ERR:ARCHAEOLOGY_REFUSED|"..tostring(reason));print("{SENTINEL}");return end
local ready,prepared=pcall(function()
 assert(sameScope(r) and sameActor(r),"PRE_SUBMIT_SCOPE_OR_ACTOR_CHANGED");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN");local u=actor(owner,id)
 if kind=="excavate" then
  assert(type(UnitManager.RequestOperation)=="function","EXCAVATE_REQUEST_UNAVAILABLE")
  local op=GameInfo.UnitOperations.UNITOPERATION_EXCAVATE;assert(op and op.Hash==r.operation,"EXCAVATE_OPERATION_CHANGED")
  assert(canExcavate(u,r.operation),"CANNOT_EXCAVATE");assert(selection(owner)==nil,"ARTIFACT_CHOICE_ALREADY_PENDING")
 else
  assert(type(UI.RequestPlayerOperation)=="function","ARTIFACT_REQUEST_UNAVAILABLE")
  assert(PlayerOperations.CHOOSE_ARTIFACT_PLAYER==r.operation,"ARTIFACT_OPERATION_CHANGED")
  if r.home then
   local city=homeCity(owner,u)
   assert(city:GetID()==r.home,"HOME_CITY_CHANGED")
   assert(carriedWork(u)==r.carried,"CARRIED_WORK_CHANGED")
   local free,total,index=museumSpace(city)
   assert(free>0,"HOME_MUSEUM_FULL")
   r.building=index
   if free==1 then
    local known,peers=pcall(museumPeers,r)
    if known and next(peers) then r.peers,r.slotCount=peers,total end
   end
  end
  r.before=slots(owner)
  local cur=selection(owner);assert(cur,"ARTIFACT_CHOICE_CHANGED");for _,k in ipairs({{"id","index","acting","target","era","kind","x","y"}}) do assert(cur[k]==r.selection[k],"ARTIFACT_CHOICE_CHANGED") end
 end
 assert(sameScope(r) and sameActor(r),"PRE_SUBMIT_SCOPE_OR_ACTOR_CHANGED");return u
end)
if not ready then wRetire(r);print("ERR:ARCHAEOLOGY_REFUSED|"..tostring(prepared));print("{SENTINEL}");return end
r.entered=true
if kind=="excavate" then
 r.returned=UnitManager.RequestOperation(prepared,r.operation)~=false
else
 r.returned=UI.RequestPlayerOperation(owner,r.operation,{{[PlayerOperations.PARAM_PLAYER_ONE]=r.player}})~=false
end
if not r.returned then wRetire(r) end
print("ARCHAEOLOGY_REQUESTED|"..r.token)''', _CTX)


def build_confirm(kind: str, unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpArchaeology
local ok,result=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.kind=={j(kind)} and r.id=={unit_id},"RECEIPT_MISMATCH")
 assert(sameScope(r) and sameActor(r) and not r.invalid,"SCOPE_OR_ACTOR_UNKNOWN");assert(r.entered and r.returned,"REQUEST_NOT_RETURNED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 if r.kind=="excavate" then
  assert(r.started,"EXCAVATE_EVENT_UNCONFIRMED");local s=selection(r.owner);assert(s and s.id==r.id and s.x==r.x and s.y==r.y,"EXCAVATION_SELECTION_UNCONFIRMED")
  assert(sameScope(r) and sameActor(r),"SCOPE_OR_ACTOR_UNKNOWN");assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
  return "EXCAVATED|"..selectionText(s).."|artifact selection still required"
 end
 local s=selection(r.owner);assert(not s or s.id~=r.id or s.index~=r.artifact,"ARTIFACT_SELECTION_STILL_PENDING")
 local w=r.work;assert(w and scopeIndex(w.index),"ARTIFACT_CREATED_EVENT_UNCONFIRMED");local found
 if r.home then assert(r.carried==-1 or r.carried==w.index,"CARRIED_WORK_UNCONFIRMED") end
 for key,slot in pairs(slots(r.owner)) do
  if slot.work==w.index then
   local before=r.before[key];assert(not found and before and before.work==-1 and before.x==slot.x and before.y==slot.y and w.x==slot.x and w.y==slot.y and w.building==slot.building,"ARTIFACT_SLOT_CHANGED");found=slot
  end
 end
 assert(found,"ARTIFACT_NOT_IN_OWNED_SLOT");for _,before in pairs(r.before) do assert(before.work~=w.index,"ARTIFACT_ALREADY_EXISTED") end
 assert(found.building==r.building and (not r.home or found.city==r.home),"ARTIFACT_DESTINATION_CHANGED")
 local city=CityManager.GetCityAt(found.x,found.y);assert(city and city:GetID()==found.city and city:GetOwner()==r.owner,"ARTIFACT_CITY_CHANGED")
 local info=GameInfo.GreatWorks[city:GetBuildings():GetGreatWorkTypeFromIndex(w.index)]
 assert(Game.GetGreatWorkPlayer(w.index)==r.player,"ARTIFACT_PLAYER_UNCONFIRMED")
 local status="ARTIFACT_CHOSEN"
 if r.selection.kind==5 then
  -- Heroic symbols use monument slots and have no ordinary artifact era.
  assert(info and info.GreatWorkObjectType=="GREATWORKOBJECT_HERO" and info.GreatWorkType,"NOT_HEROIC_RELIC")
  local symbol=false
  for hero in GameInfo.HeroClasses() do
   if hero.ArtifactGreatWorkType==info.GreatWorkType then symbol=true;break end
  end
  assert(symbol,"NOT_HEROIC_SYMBOL")
  status="HEROIC_SYMBOL_CHOSEN"
 else
  assert(info and info.GreatWorkObjectType=="GREATWORKOBJECT_ARTIFACT","NOT_ARTIFACT")
  local era=GameInfo.Eras[r.selection.era]
  assert(era and era.EraType and info.EraType==era.EraType,"ARTIFACT_ERA_UNCONFIRMED")
  if not r.removed then assert(homeCity(r.owner,actor(r.owner,r.id)):GetID()==r.home,"HOME_CITY_CHANGED") end
 end
 local known,peers=pcall(removedPeers,r,city)
 assert(sameScope(r) and sameActor(r),"SCOPE_OR_ACTOR_UNKNOWN")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 return status.."|unit:"..r.id.."|artifact:"..r.artifact.."|player:"..r.player.."|work:"..w.index.."|city:"..found.city.."|building:"..found.building.."|slot:"..found.slot
  .."|unit_state:"..(r.removed and "removed" or "present")..(known and peers or "")
end)
if ok then wRetire(r);print("ARCHAEOLOGY_CONFIRMED|"..r.token.."|"..r.kind.."|"..r.id.."|"..result)
else print("ARCHAEOLOGY_PENDING|"..tostring(result)) end''', _CTX)


def parse_confirmation(rows: list[str], kind: str, unit_id: int, token: str,
                       artifact_index: int, player_id: int) -> str | None:
    row = one_row(rows, "ARCHAEOLOGY_CONFIRMED|", (13, 14) if kind == "choose_artifact" else 12, forbidden=("ARCHAEOLOGY_PENDING|", "ERR:"))
    if not row or row[1:4] != [token, kind, str(unit_id)]:
        return None
    result = "|".join(row[4:])
    if kind == "choose_artifact":
        pattern = (rf"(?:ARTIFACT|HEROIC_SYMBOL)_CHOSEN\|unit:{unit_id}\|artifact:{artifact_index}\|player:{player_id}"
                   r"\|work:[0-9]+\|city:[0-9]+\|building:[0-9]+\|slot:[0-9]+\|unit_state:(?:present|removed)")
        receipt, sep, peers = result.partition("|removed_peers:")
        if not re.fullmatch(pattern, receipt):
            return None
        if sep:
            if (not receipt.startswith("ARTIFACT_CHOSEN|") or not receipt.endswith("|unit_state:removed")
                    or not re.fullmatch(r"[0-9]{1,10}(?:,[0-9]{1,10})*", peers)):
                return None
            ids = list(map(int, peers.split(",")))
            if unit_id in ids or ids != sorted(set(ids)) or ids[-1] > 2147483647:
                return None
        return result
    if kind != "excavate":
        return None
    match = re.fullmatch(
        rf"EXCAVATED\|unit:{unit_id}\|artifact:[0-9]+\|era:[0-9]+\|type:([0-9]+)"
        r"\|acting_player:([0-9]{1,2})\|target_player:(-1|[0-9]{1,2})\|artifact selection still required",
        result,
    )
    if not match:
        return None
    artifact_type, acting, target = match.groups()
    single_player = artifact_type in {"1", "2", "5"}
    if int(acting) > 63 or int(target) > 63 or (target == "-1") != single_player:
        return None
    return result
