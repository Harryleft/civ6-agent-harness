import re

from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row

_CTX = W_CORE + '''
local actorSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopeIndex},{"GetType","unitType",scopeIndex},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function actor(owner,id) local u=wUnit(owner,id,"UNIT_ID_CHANGED",true);assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_ARCHAEOLOGIST","NOT_ARCHAEOLOGIST");return u end
local function selection(owner)
 local u=Players[owner]:GetUnits():GetNextExtractingArchaeologist();if u==nil then return nil end;assert(u:GetOwner()==owner,"EXTRACTOR_OWNER_CHANGED")
 local index=u:GetArchaeology():GetArtifactIndex();assert(scopeIndex(index),"ARTIFACT_INDEX_UNKNOWN")
 local a=Game.GetArtifactByIndex(index);assert(a and scopePlayer(a.ActingPlayerID) and scopeIndex(a.Type) and scopeIndex(a.ActingPlayerEra),"ARTIFACT_UNKNOWN")
 local single=a.Type==1 or a.Type==2 or a.Type==5;assert(single or scopePlayer(a.TargetPlayerID),"ARTIFACT_TARGET_UNKNOWN")
 return {id=u:GetID(),index=index,acting=a.ActingPlayerID,target=single and -1 or a.TargetPlayerID,era=a.ActingPlayerEra,kind=a.Type,x=u:GetX(),y=u:GetY()}
end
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
local function sameActor(r)
 local ok,u=pcall(function() return UnitManager.GetUnit(r.owner,r.id%65536) end);local ownOK,owned=pcall(function() return Players[r.owner]:GetUnits():FindID(r.id) end)
 local known=ok and ownOK;for _,unit in pairs({native=u,owned=owned}) do if not wEntity(r,unit,r,actorSpec) then known=false end end
 return known and not r.invalid and ((u~=nil and owned~=nil) or (u==nil and owned==nil and r.kind=="choose_artifact" and r.removed==true))
end
'''


def build_choices() -> str:
    return emit('''
local ok,s=pcall(selection,Game.GetLocalPlayer())
if not ok then print("ERR:ARTIFACT_CHOICES_UNKNOWN|"..tostring(s)) elseif s then print("ARTIFACT_CHOICE|"..selectionText(s)) else print("NO_ARTIFACT_CHOICE") end''', _CTX)


def build_submit(kind: str, unit_id: int, token: str, artifact_index: int = -1, player_id: int = -1) -> str:
    return emit(f'''
local kind,owner,id={j(kind)},Game.GetLocalPlayer(),{unit_id}
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN");local u=actor(owner,id)
 local r=wScope(owner,{{token={j(token)},kind=kind,id=id,x=u:GetX(),y=u:GetY(),unitType=u:GetType(),handlers={{}},entered=false,returned=false}})
 if kind=="excavate" then
  assert(type(UnitManager.RequestOperation)=="function","EXCAVATE_REQUEST_UNAVAILABLE")
  assert(selection(owner)==nil,"ARTIFACT_CHOICE_ALREADY_PENDING");local op=GameInfo.UnitOperations.UNITOPERATION_EXCAVATE
  assert(op and scopeInteger(op.Hash),"EXCAVATE_OPERATION_UNAVAILABLE");assert(UnitManager.CanStartOperation(u,op.Hash,nil,false)==true,"CANNOT_EXCAVATE");r.operation=op.Hash
 else
  assert(type(UI.RequestPlayerOperation)=="function","ARTIFACT_REQUEST_UNAVAILABLE")
  local s=selection(owner);assert(s and s.id==id and s.index=={artifact_index},"ARTIFACT_CHOICE_CHANGED")
  assert(s.kind<=4,"HEROIC_RELIC_NOT_SUPPORTED");assert({player_id}==s.acting or (s.target>=0 and {player_id}==s.target),"INVALID_ARTIFACT_PLAYER")
  assert(scopeInteger(PlayerOperations.CHOOSE_ARTIFACT_PLAYER) and PlayerOperations.PARAM_PLAYER_ONE~=nil,"ARTIFACT_OPERATION_UNAVAILABLE")
  r.selection,r.operation,r.artifact,r.player,r.era,r.before=s,PlayerOperations.CHOOSE_ARTIFACT_PLAYER,s.index,{player_id},s.era,slots(owner)
 end;return r
end)
if not ok then print("ERR:ARCHAEOLOGY_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if __civmcpArchaeology~=nil and type(__civmcpArchaeology)~="table" then print("ERR:ARCHAEOLOGY_REFUSED|RECEIPT_STORAGE_UNKNOWN");print("{SENTINEL}");return end
wRetire(__civmcpArchaeology);__civmcpArchaeology=r
r.handlers.UnitOperationStarted=function(p,uid,op) if wEvent(r,__civmcpArchaeology,p,uid) then if kind=="excavate" and op==r.operation then r.started=true else r.invalid=true end end end
r.handlers.UnitRemovedFromMap=function(p,uid) if wEvent(r,__civmcpArchaeology,p,uid) then r.removed=true end end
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
  assert(UnitManager.CanStartOperation(u,r.operation,nil,false)==true,"CANNOT_EXCAVATE");assert(selection(owner)==nil,"ARTIFACT_CHOICE_ALREADY_PENDING")
 else
  assert(type(UI.RequestPlayerOperation)=="function","ARTIFACT_REQUEST_UNAVAILABLE")
  assert(PlayerOperations.CHOOSE_ARTIFACT_PLAYER==r.operation,"ARTIFACT_OPERATION_CHANGED")
  local cur=selection(owner);assert(cur,"ARTIFACT_CHOICE_CHANGED");for _,k in ipairs({{"id","index","acting","target","era","kind","x","y"}}) do assert(cur[k]==r.selection[k],"ARTIFACT_CHOICE_CHANGED") end
 end
 assert(sameScope(r) and sameActor(r),"PRE_SUBMIT_SCOPE_OR_ACTOR_CHANGED");return u
end)
if not ready then wRetire(r);print("ERR:ARCHAEOLOGY_REFUSED|"..tostring(prepared));print("{SENTINEL}");return end
r.entered=true
if kind=="excavate" then UnitManager.RequestOperation(prepared,r.operation) else UI.RequestPlayerOperation(owner,r.operation,{{[PlayerOperations.PARAM_PLAYER_ONE]=r.player}}) end
r.returned=true;print("ARCHAEOLOGY_REQUESTED|"..r.token)''', _CTX)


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
 for key,slot in pairs(slots(r.owner)) do
  if slot.work==w.index then
   local before=r.before[key];assert(not found and before and before.work==-1 and before.x==slot.x and before.y==slot.y and w.x==slot.x and w.y==slot.y and w.building==slot.building,"ARTIFACT_SLOT_CHANGED");found=slot
  end
 end
 assert(found,"ARTIFACT_NOT_IN_OWNED_SLOT");for _,before in pairs(r.before) do assert(before.work~=w.index,"ARTIFACT_ALREADY_EXISTED") end
 local city=CityManager.GetCityAt(found.x,found.y);assert(city and city:GetID()==found.city and city:GetOwner()==r.owner,"ARTIFACT_CITY_CHANGED")
 local info=GameInfo.GreatWorks[city:GetBuildings():GetGreatWorkTypeFromIndex(w.index)]
 assert(info and info.GreatWorkObjectType=="GREATWORKOBJECT_ARTIFACT","NOT_ARTIFACT");assert(Game.GetGreatWorkPlayer(w.index)==r.player,"ARTIFACT_PLAYER_UNCONFIRMED")
 assert(GameInfo.Eras[r.era] and info.EraType==GameInfo.Eras[r.era].EraType,"ARTIFACT_ERA_UNCONFIRMED");assert(sameScope(r) and sameActor(r),"SCOPE_OR_ACTOR_UNKNOWN")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 return "ARTIFACT_CHOSEN|unit:"..r.id.."|artifact:"..r.artifact.."|player:"..r.player.."|work:"..w.index.."|city:"..found.city.."|building:"..found.building.."|slot:"..found.slot
end)
if ok then wRetire(r);print("ARCHAEOLOGY_CONFIRMED|"..r.token.."|"..r.kind.."|"..r.id.."|"..result)
else print("ARCHAEOLOGY_PENDING|"..tostring(result)) end''', _CTX)


def parse_confirmation(rows: list[str], kind: str, unit_id: int, token: str,
                       artifact_index: int, player_id: int) -> str | None:
    row = one_row(rows, "ARCHAEOLOGY_CONFIRMED|", 12, forbidden=("ARCHAEOLOGY_PENDING|", "ERR:"))
    if not row or row[1:4] != [token, kind, str(unit_id)]:
        return None
    result = "|".join(row[4:])
    if kind == "choose_artifact":
        pattern = (rf"ARTIFACT_CHOSEN\|unit:{unit_id}\|artifact:{artifact_index}\|player:{player_id}"
                   r"\|work:[0-9]+\|city:[0-9]+\|building:[0-9]+\|slot:[0-9]+")
        return result if re.fullmatch(pattern, result) else None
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
