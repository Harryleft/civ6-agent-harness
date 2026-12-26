import re

from civ_mcp.lua._witness import one_row


LUA_INDIVIDUAL_WORKS = '''
local culturalUnits={UNIT_GREAT_WRITER="GREAT_PERSON_CLASS_WRITER",UNIT_GREAT_ARTIST="GREAT_PERSON_CLASS_ARTIST",UNIT_GREAT_MUSICIAN="GREAT_PERSON_CLASS_MUSICIAN"}
-- The Civilopedia also exposes the association via the base GreatWorks table.
local function individualWorks(ind)
 if ind.GreatWorkCollection~=nil then
  assert(type(ind.GreatWorkCollection)=="table","GREAT_WORK_COLLECTION_UNKNOWN")
  return ind.GreatWorkCollection
 end
 local creator=ind.GreatPersonIndividualType
 assert(type(creator)=="string" and creator~="","GREAT_WORK_CREATOR_UNKNOWN")
 local works={}
 for work in GameInfo.GreatWorks() do
  if work.GreatPersonIndividualType==creator then works[#works+1]=work end
 end
 return works
end
local function recordWriterInstance(stored,buildings,index)
 if not stored or index<0 then return end
 local ok,wt=pcall(function()return buildings:GetGreatWorkTypeFromIndex(index)end)
 if ok and type(wt)=="number" then stored[index]=wt end
end
local function writerHistory(owner,id,individual,creator,seed,civ,turn)
 if not __civmcpWriterWorks or not __civmcpWriterWorks.turn or turn<__civmcpWriterWorks.turn then
  __civmcpWriterWorks={}
 end
 __civmcpWriterWorks.turn=turn
 local history=__civmcpWriterWorks[id]
 if not history or history.owner~=owner or history.individual~=individual or history.creator~=creator
    or history.seed~=seed or history.civ~=civ then
  history={owner=owner,individual=individual,creator=creator,seed=seed,civ=civ,works={}}
  __civmcpWriterWorks[id]=history
 end
 return history.works
end
'''

LUA_WRITER_PREVIEW = '''
local function writerPreview(catalog,observed,results)
 if type(results)~="table" then return end
 local details=results[UnitOperationResults.ADDITIONAL_DESCRIPTION]
 if _denseLen(details)~=1 or type(details[1])~="string" then return end
 local kind=GameInfo.GreatWorkObjectTypes.GREATWORKOBJECT_WRITING
 local lines,preview={},{}
 for wt in pairs(catalog) do
  local work=GameInfo.GreatWorks[wt]
  local line=Locale.Lookup("LOC_GREATPERSON_ACTION_EFFECT_GREAT_WORK_OBJECT",
   Locale.Lookup(work.Name),kind.IconString,Locale.Lookup(kind.Name))
  if type(line)~="string" or line=="" or lines[line] then return end
  lines[line]=wt
 end
 for line in (details[1].."[NEWLINE]"):gmatch("(.-)%[NEWLINE%]") do
  local wt=lines[line]
  if not wt or observed[wt] then return end
  preview[#preview+1]=catalog[wt]
  lines[line]=nil
 end
 return preview
end
local function writerEvidence(me,unit,individual,stored,results)
 local ind=GameInfo.GreatPersonIndividuals[individual]
 assert(unit:GetOwner()==me and GameInfo.Units[unit:GetType()].UnitType=="UNIT_GREAT_WRITER")
 assert(ind.GreatPersonClassType=="GREAT_PERSON_CLASS_WRITER" and unit:GetGreatPerson():GetIndividual()==individual)
 local author=ind.GreatPersonIndividualType
 assert(type(author)=="string" and author~="" and type(ind.Name)=="string" and ind.Name~="")
 local turn=Game.GetCurrentGameTurn()
 local seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
 local civ=PlayerConfigurations[me]:GetCivilizationTypeName()
 assert(type(seed)=="number" and seed%1==0 and type(civ)=="string" and civ~="")
 assert(type(turn)=="number" and turn>=0 and turn%1==0)
 local history=writerHistory(me,unit:GetID(),individual,author,seed,civ,turn)
 local catalog,observed={},{}
 for _,work in pairs(individualWorks(ind)) do
  local key,wt=work.GreatWorkType,work.Index
  assert(work.GreatPersonIndividualType==author and work.GreatWorkObjectType=="GREATWORKOBJECT_WRITING")
  assert(type(key)=="string" and key:match("^GREATWORK_[A-Z0-9_]+$") and type(wt)=="number" and wt>=0 and wt%1==0)
  assert(not catalog[wt] and GameInfo.GreatWorks[wt].GreatWorkType==key and GameInfo.GreatWorks[wt].GreatPersonIndividualType==author)
  catalog[wt]=key
 end
 assert(next(catalog))
 local function observe(index,wt,expectedTurn)
  if not catalog[wt] then return end
  local data=Game.GetGreatWorkDataFromIndex(index)
  if not data or data.GreatWorkType~=wt or data.CreatorName~=ind.Name then return end
  local created=data.TurnCreated
  if type(created)~="number" or created<0 or created>turn or created%1~=0 or expectedTurn and created~=expectedTurn then return end
  observed[wt]={index=index,turn=created}
 end
 for index,wt in pairs(stored) do
  if catalog[wt] then
   history[wt]=nil
   pcall(observe,index,wt)
  end
 end
 for wt,prior in pairs(history) do
  if stored[prior.index]~=nil then history[wt]=nil
  elseif prior.turn<=turn then pcall(observe,prior.index,wt,prior.turn) end
 end
 for wt,found in pairs(observed) do history[wt]=found end
 local ok,preview=pcall(writerPreview,catalog,observed,results)
 return ok and preview or nil,catalog,observed
end
'''

LUA_WRITER_ADVICE = LUA_WRITER_PREVIEW + '''
if gpClass=="GREAT_PERSON_CLASS_WRITER" then
 local ok,preview,catalog,observed=pcall(writerEvidence,me,unit,individualId,writerInstances,writerResults)
 if ok then
  local works=A()
  for wt,key in pairs(catalog) do
   local found=observed[wt]
   works[#works+1]=A({key,found and found.index or NULL,found and found.turn or NULL})
  end
  table.sort(works,function(a,b)return a[1]<b[1]end)
  emit("GP_WRITER_WORKS",individualId,works,preview and A(preview) or nil)
 end
end
'''

LUA_GREAT_WORK = LUA_INDIVIDUAL_WORKS + '''
local function prepareGreatWork(r,exp,works)
 local ind,cls=GameInfo.GreatPersonIndividuals[r.individual],GameInfo.GreatPersonClasses[r.class]
 assert(ind and cls and cls.GreatPersonClassType==exp and ind.GreatPersonClassType==exp,"GREAT_WORK_CREATOR_UNKNOWN")
 works=works or individualWorks(ind)
 assert(type(works)=="table","GREAT_WORK_COLLECTION_UNKNOWN")
 assert(type(Game.GetGreatWorkDataFromIndex)=="function","GREAT_WORK_DATA_UNAVAILABLE")
 r.workTypes,r.individualType,r.creatorName={},ind.GreatPersonIndividualType,ind.Name
 assert(type(r.individualType)=="string" and type(r.creatorName)=="string","GREAT_WORK_CREATOR_UNKNOWN")
 for _,w in pairs(works) do
  assert(scopeIndex(w.Index) and type(w.GreatWorkType)=="string" and w.GreatPersonIndividualType==r.individualType and not r.workTypes[w.Index],"GREAT_WORK_COLLECTION_UNKNOWN")
  r.workTypes[w.Index]=w.GreatWorkType
 end
 assert(next(r.workTypes),"NO_GREAT_WORK_COLLECTION")
 r.workCities,r.beforeWorks={},{}
 if exp=="GREAT_PERSON_CLASS_WRITER" then r.writerInstances={} end
 for _,city in Players[r.owner]:GetCities():Members() do
  local id=count(city:GetID())
  assert(city:GetOwner()==r.owner and not r.workCities[id],"GREAT_WORK_CITY_UNKNOWN")
  local before,blds={id=id,owner=r.owner,x=count(city:GetX()),y=count(city:GetY()),slots={}},city:GetBuildings()
  for b in GameInfo.Buildings() do
   if blds:HasBuilding(b.Index) then
    local slots={}
    for s=0,count(blds:GetNumGreatWorkSlots(b.Index))-1 do
     local w=blds:GetGreatWorkInSlot(b.Index,s)
     assert(scopeInteger(w) and w>=-1,"GREAT_WORK_SLOT_UNKNOWN")
     slots[s]=w; if w>=0 then r.beforeWorks[w]=true end
     recordWriterInstance(r.writerInstances,blds,w)
    end
    before.slots[b.Index]=slots
   end
  end
  r.workCities[id]=before
 end
end
local function observeGreatWorkActor(r)
 assert(not r.invalid,"GREAT_WORK_SCOPE_OR_IDENTITY_CHANGED")
 local unit,owned,known=UnitManager.GetUnit(r.owner,r.id%65536),Players[r.owner]:GetUnits():FindID(r.id),true
 for _,actor in pairs({native=unit,owned=owned}) do
  if not sameEffectEntity(r,actor,r) then known=false end
  local gpOK,gp=pcall(function() return actor:GetGreatPerson() end)
  if not gpOK or not gp then known=false else
   for _,f in ipairs({{"GetIndividual",r.individual},{"GetClass",r.class}}) do
    local ok,v=pcall(function() return gp[f[1]](gp) end)
    if not ok or not scopeIndex(v) then known=false elseif v~=f[2] then r.invalid=true end
   end
  end
 end
 assert(known and not r.invalid,"GREAT_WORK_ACTOR_CHANGED_OR_UNKNOWN")
 -- A removal event can precede the roster refresh. Keep the original witness
 -- until both lookups agree with it, rather than reporting a stale survivor.
 assert((unit and owned and not r.removed) or (unit==nil and owned==nil and r.removed==true),"GREAT_WORK_ACTOR_UNKNOWN")
 return unit~=nil and "present" or "removed"
end
local function observeGreatWorkCity(r)
 local w=r.createdWork
 assert(w and scopeIndex(w.x) and scopeIndex(w.y) and scopeIndex(w.building) and scopeIndex(w.index) and not r.beforeWorks[w.index],"GREAT_WORK_EVENT_UNCONFIRMED")
 local city,before=CityManager.GetCityAt(w.x,w.y),nil
 assert(city,"GREAT_WORK_CITY_UNKNOWN")
 for _,c in pairs(r.workCities) do if c.x==w.x and c.y==w.y then before=c end end
 assert(before and sameEffectEntity(r,city,before),"GREAT_WORK_CITY_CHANGED")
 return city,before
end
local function confirmGreatWork(r)
 observeGreatWorkActor(r)
 local city,before=observeGreatWorkCity(r)
 local w=r.createdWork; local slots,blds=before.slots[w.building],city:GetBuildings()
 assert(slots,"GREAT_WORK_BUILDING_UNKNOWN"); assert(blds:HasBuilding(w.building)==true,"GREAT_WORK_BUILDING_MISSING")
 local slotFound
 for s=0,count(blds:GetNumGreatWorkSlots(w.building))-1 do
  if blds:GetGreatWorkInSlot(w.building,s)==w.index then assert(slotFound==nil and slots[s]==-1,"GREAT_WORK_SLOT_NOT_NEW"); slotFound=s end
 end
 assert(slotFound~=nil,"GREAT_WORK_NOT_IN_SLOT")
 local wt=blds:GetGreatWorkTypeFromIndex(w.index)
 local exp,info,data=r.workTypes[wt],GameInfo.GreatWorks[wt],Game.GetGreatWorkDataFromIndex(w.index)
 assert(exp and info and info.GreatWorkType==exp and info.GreatPersonIndividualType==r.individualType,"GREAT_WORK_CREATOR_MISMATCH")
 assert(data and data.GreatWorkType==wt and data.CreatorName==r.creatorName and data.TurnCreated==r.turn,"GREAT_WORK_DATA_UNCONFIRMED")
 local actorState=observeGreatWorkActor(r)
 assert(sameEffectEntity(r,city,before) and sameScope(r),"GREAT_WORK_SCOPE_OR_CITY_CHANGED")
 if GameInfo.Units[r.unitType].UnitType=="UNIT_GREAT_WRITER" then
  local history=writerHistory(r.owner,r.id,r.individual,r.individualType,r.seed,r.civ,r.turn)
  history[wt]={index=w.index,turn=r.turn}
  print("WRITER_PREVIEW|"..r.token.."|"..r.id.."|"..r.individual.."|"..w.index.."|"..(r.writerPreview or "unavailable"))
 end
 return "work:"..exp.." index:"..w.index,"city:"..before.id.." building:"..w.building.." slot:"..slotFound.." unit_state:"..actorState
end
'''


def writer_preview_note(lines: list[str], token: str, unit_id: int, individual: str, work: str, index: str) -> str:
    row = one_row(lines, "WRITER_PREVIEW|", 6)
    if not row or row[1:5] != [token, str(unit_id), individual, index]:
        return ""
    titles = row[5].split(",")
    if len(set(titles)) != len(titles) or not all(re.fullmatch(r"GREATWORK_[A-Z0-9_]+", key) for key in titles):
        return "|writer_preview:unavailable"
    basis = "sole_title" if len(titles) == 1 else "first_candidate"
    match = "hit" if work == titles[0] else "miss"
    position = f"{titles.index(work) + 1}/{len(titles)}" if work in titles else "not_listed"
    return f"|writer_preview:{row[5]}|{basis}:{match}|actual_position:{position}"
