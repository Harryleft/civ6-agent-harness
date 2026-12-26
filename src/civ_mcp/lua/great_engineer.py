import re

from civ_mcp.lua._witness import W_NUM_RE, finite_num


LUA_ENGINEER_RULE = '''
local function needsWonder(individual)
 return individual and individual.GreatPersonClassType=="GREAT_PERSON_CLASS_ENGINEER"
  and (individual.ActionRequiresIncompleteWonder==true or individual.ActionRequiresIncompleteWonder==1)
end
'''

LUA_ENGINEER_WITNESS = LUA_ENGINEER_RULE + '''
local function engineerSite(r)
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot:GetX()==r.x and plot:GetY()==r.y and plot:GetOwner()==r.owner)
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city:GetOwner()==r.owner)
 local index=count(plot:GetWonderType())
 local item=GameInfo.Buildings[index]
 assert(item.Index==index and (item.IsWonder==true or item.IsWonder==1))
 assert(item.BuildingType:match("^BUILDING_[A-Z0-9_]+$") and scopeInteger(item.Hash) and item.Hash~=0)
 local site={city=count(city:GetID()),index=index,name=item.BuildingType,hash=item.Hash}
 site.complete=wBool(plot:IsWonderComplete())
 assert(city:GetBuildings():HasBuilding(index)==site.complete)
 -- The queue may already have advanced when the wonder completes.
 if not site.complete then
  local queue=city:GetBuildQueue()
  assert(queue:GetCurrentProductionTypeHash()==item.Hash)
  site.progress=wNonneg(queue:GetBuildingProgress(index))
  site.cost=wNonneg(queue:GetBuildingCost(index))
  assert(site.progress<site.cost)
 end
 return site
end
local function prepareEngineer(r)
 if GameInfo.Units[r.unitType].UnitType~="UNIT_GREAT_ENGINEER" then return end
 local individual=GameInfo.GreatPersonIndividuals[r.individual]
 if not needsWonder(individual) or (individual.Index~=nil and individual.Index~=r.individual) then return end
 r.wonderAction=true
 local before=engineerSite(r)
 if not before.complete then r.wonderBefore=before end
end
local function engineerResult(r)
 local before=r.wonderBefore
 assert(before)
 local after=engineerSite(r)
 assert(before.city==after.city and before.index==after.index and before.name==after.name and before.hash==after.hash)
 local site=" wonder:"..before.name.." city:"..before.city
 if after.complete then return site.." completed" end
 assert(before.cost==after.cost and after.progress>before.progress)
 return site..string.format(" progress:%.17g->%.17g",before.progress,after.progress)
end
'''


def engineer_observation(target: str) -> str | None:
    match = re.fullmatch(
        rf"at:[0-9]+,[0-9]+ wonder:BUILDING_[A-Z0-9_]+ city:[0-9]+ "
        rf"(?:completed|progress:({W_NUM_RE})->({W_NUM_RE}))", target,
    )
    if not match:
        return None
    if match[1] is not None:
        before, after = (finite_num(v, minimum=0) for v in match.groups())
        if before is None or after is None or after <= before:
            return None
    return "Activation confirmed. Wonder state observed separately."


LUA_ENGINEER_TURN = '''
local engineers={}
local function engineerSnapshot(id)
 local function index(v) assert(integer(v) and v>=0);return v end
 local function read(u)
  assert(u:GetOwner()==me and u:GetID()==id)
  local info=GameInfo.Units[u:GetType()]
  assert(info.UnitType=="UNIT_GREAT_ENGINEER")
  local gp=u:GetGreatPerson()
  local person,class=index(gp:GetIndividual()),index(gp:GetClass())
  local kind=GameInfo.GreatPersonClasses[class].GreatPersonClassType
  assert(kind=="GREAT_PERSON_CLASS_ENGINEER" and GameInfo.GreatPersonIndividuals[person].GreatPersonClassType==kind)
  local ok,charges=pcall(function()return index(gp:GetActionCharges())end)
  return {person=person,class=class,x=index(u:GetX()),y=index(u:GetY()),charges=ok and charges or "unknown"}
 end
 local a=read(Players[me]:GetUnits():FindID(index(id)))
 local b=read(UnitManager.GetUnit(me,id%65536))
 assert(a.person==b.person and a.class==b.class and a.x==b.x and a.y==b.y)
 if a.charges~=b.charges then a.charges="unknown" end
 return a
end
local function trackEngineer(u)
 local id=u:GetID()
 engineers[id]=engineerSnapshot(id)
end
local function watchEngineers(production)
 if not next(engineers) or not advance.armed then return end
 local function betweenTurns()
  if __civmcpAdvance~=advance or not advance.ended or advance.began or advance.invalid then return false end
  local scope=turnWorld()
  return scope==advance.original or scope==nextScope
 end
 local function teleport(owner,id,x,y)
  local e=engineers[id]
  if owner~=me or not e or not betweenTurns() then return end
  if e.tx~=nil and (e.tx~=x or e.ty~=y) then e.conflict=true end
  e.tx,e.ty=x,y
 end
 local function retreat(owner,nid)
  if owner~=me or not betweenTurns() then return end
  local notice=NotificationManager.Find(me,nid)
  if notice:IsTargetValid()~=true then return end
  local player,id,kind=notice:GetTarget()
  local e=engineers[id]
  if not e or player~=me or not kind or kind~=PlayerComponentTypes.UNIT then return end
  local added=notice:GetAddedTurn()
  if added~=expected and added~=expected+1 then return end
  local key="LOC_NOTIFICATION_UNIT_RETREAT_FROM_OCCUPATION"
  local name=Locale.Lookup(GameInfo.GreatPersonIndividuals[e.person].Name)
  local text=Locale.Lookup(key,name)
  if type(name)=="string" and name~="" and type(text)=="string" and text~=key and text:find(name,1,true)
    and Locale.Lookup(notice:GetMessage())==text then e.retreat=true end
 end
 production.engineerNotice=retreat
 production.engineerTeleport=teleport
 local function cityAt(site)
  local city=CityManager.GetCityAt(site.x,site.y)
  if city and city:GetOwner()==me and city:GetX()==site.x and city:GetY()==site.y then
   local id=city:GetID()
   if integer(id) and id>=0 then return id end
  end
 end
 local function enemyAt(site)
  local vis=PlayersVisibility[me]
  if vis:IsVisible(site.x,site.y)~=true then return end
  for _,unit in ipairs(Units.GetUnitsInPlot(Map.GetPlot(site.x,site.y))) do
   if vis:IsUnitVisible(unit)==true and unit:IsDelayedDeath()==false and unit:GetX()==site.x and unit:GetY()==site.y then
    local owner,id=unit:GetOwner(),unit:GetID()
    if integer(owner) and owner>=0 and owner~=me and integer(id) and id>=0
      and Players[me]:GetDiplomacy():IsAtWarWith(owner)==true then return owner.."/"..id end
   end
  end
 end
 production.reportEngineers=function(emit)
  for id,before in pairs(engineers) do
   pcall(function()
    if production.combatDeaths[id] then return end
    local after=engineerSnapshot(id)
    if before.person~=after.person or before.class~=after.class or before.x==after.x and before.y==after.y then return end
    local known,city=pcall(cityAt,after)
    local visible,enemy=pcall(enemyAt,before)
    if UI.IsGameCoreBusy()~=false or advance.invalid or __civmcpAdvance~=advance or turnWorld()~=nextScope then return end
    local landed=not before.conflict and before.tx==after.x and before.ty==after.y
    emit(table.concat({"ENGINEER_RELOCATED",production.token,id,before.person,before.x,before.y,after.x,after.y,
     before.charges,after.charges,before.retreat and 1 or 0,landed and 1 or 0,known and city or "unknown",visible and enemy or "unknown"},"|"))
   end)
  end
 end
end
'''


def engineer_relocations(rows: list[str], token: str, previous) -> list[str]:
    changes = {}
    for line in rows:
        if not line.startswith("ENGINEER_RELOCATED|"):
            continue
        cells = line.split("|")
        if len(cells) != 14 or cells[1] != token or not all(re.fullmatch("[0-9]+", v) for v in cells[2:8]):
            continue
        uid, person, x, y, tx, ty = map(int, cells[2:8])
        before, after, retreat, landed, city, enemy = cells[8:]
        unit = previous.units.get(uid)
        if (not unit or unit.unit_type != "UNIT_GREAT_ENGINEER" or (unit.x, unit.y) != (x, y)
                or (x, y) == (tx, ty) or not all(re.fullmatch("unknown|[0-9]+", v) for v in (before, after, city))
                or retreat not in ("0", "1") or landed not in ("0", "1")):
            continue
        cause = "occupation retreat notice" if retreat == "1" else "cause unknown"
        destination = ", teleport destination verified" if landed == "1" else ""
        if city != "unknown":
            destination += f", own city:{city}"
        if re.fullmatch("[0-9]+/[0-9]+", enemy):
            destination += f", visible enemy at origin:{enemy}"
        if uid in previous.captured_after:
            cause += ", capture event"
        changes[uid] = None if uid in changes else (
            f"Great Engineer id:{uid} individual:{person} ({x},{y})->({tx},{ty}), "
            f"activation charges:{before}->{after}, {cause}{destination}."
        )
    return [line for line in changes.values() if line]
