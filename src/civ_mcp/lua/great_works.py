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
 return "work:"..exp.." index:"..w.index,"city:"..before.id.." building:"..w.building.." slot:"..slotFound.." unit_state:"..actorState
end
'''
