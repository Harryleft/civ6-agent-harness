"""Shared park highlights and native DESIGNATE_PARK evidence for both actors."""
import re

from civ_mcp.lua._query_lib import LUA_INT
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row

# SelectedUnit_Expansion2 supplies a flat union. Reconstruct possible vertical
# diamonds from their western tile using native adjacency (also at map seams).
# No individual group is guaranteed until EnumerateNationalParks returns it.
LUA_PARKS = '''
local function parkActorType(ut)
 return ut=="UNIT_NATURALIST" or ut=="UNIT_CANADA_MOUNTIE"
end
local function parkIndex(v)
 assert(integer(v) and v>=0,"PARK_DATA_UNKNOWN")
 return v
end
local function parkCity(p,owner,created)
 local player=p:GetOwner()
 assert(integer(player) and player>=-1,"PARK_OWNER_UNKNOWN")
 if player~=owner then return nil end
 local city=Cities.GetPlotPurchaseCity(p)
 assert(city and city:GetOwner()==owner,"PARK_CITY_UNKNOWN")
 local park,imp,district=p:IsNationalPark(),p:GetImprovementType(),p:GetDistrictType()
 assert(type(park)=="boolean" and integer(imp) and imp>=-1 and integer(district) and district>=-1,"PARK_TILE_UNKNOWN")
 if park~=created or imp~=-1 or district~=-1 then return nil end
 return parkIndex(city:GetID())
end
local function parkSites(owner)
 local highlights=Game.GetNationalParks():GetPossibleParkTiles(owner)
 assert(type(highlights)=="table","PARK_CANDIDATES_UNKNOWN")
 local eligible,sites={},{}
 for _,idx in pairs(highlights) do
  local p=Map.GetPlotByIndex(parkIndex(idx))
  assert(p and p:GetIndex()==idx,"PARK_PLOT_UNKNOWN")
  local city=parkCity(p,owner,false)
  if city then eligible[idx]={city=city,x=parkIndex(p:GetX()),y=parkIndex(p:GetY())} end
 end
 for idx,left in pairs(eligible) do
  local plots,seen={idx},{[idx]=true}
  local coords={left.city,left.x,left.y}
  local function add(dir)
   local p=Map.GetAdjacentPlot(left.x,left.y,dir)
   if not p then return end
   local i=parkIndex(p:GetIndex());local t=eligible[i]
   if t and t.city==left.city and not seen[i] then
    seen[i]=true;plots[#plots+1]=i;coords[#coords+1]=t.x;coords[#coords+1]=t.y
   end
  end
  add(DirectionTypes.DIRECTION_EAST)
  add(DirectionTypes.DIRECTION_NORTHEAST)
  add(DirectionTypes.DIRECTION_SOUTHEAST)
  if #plots==4 then
   table.sort(plots)
   sites[table.concat(plots,",")]={city=left.city,contains=seen,coords=coords}
  end
 end
 return sites
end
local function parkHere(u,sites)
 local x,y=u:GetX(),u:GetY()
 local plot=Map.GetPlot(x,y)
 assert(plot and plot:GetX()==x and plot:GetY()==y,"PARK_POSITION_UNKNOWN")
 local idx=parkIndex(plot:GetIndex())
 local choices={}
 for key,site in pairs(sites) do if site.contains[idx] then choices[key]=site.city end end
 return choices,idx
end
local function parkOperation(u)
 local op=GameInfo.UnitOperations.UNITOPERATION_DESIGNATE_PARK
 assert(op and integer(op.Hash),"PARK_OPERATION_UNKNOWN")
 local allowed=UnitManager.CanStartOperation(u,op.Hash,nil,false,OperationResultsTypes.NO_TARGETS)
 assert(type(allowed)=="boolean","PARK_ELIGIBILITY_UNKNOWN")
 return allowed,op.Hash
end
'''

LUA_PARK_REPORT = LUA_PARKS + '''
local cachedSites
local function parkReport(u,owner,charges)
 local report={}
 if charges==0 then report.allowed=false;report.sites=A();return report end
 if charges==nil or u:GetOwner()~=owner or UI.IsGameCoreBusy()~=false then return report end
 cachedSites=cachedSites or parkSites(owner)
 local rows=A()
 for _,site in pairs(cachedSites) do rows[#rows+1]=A(site.coords) end
 report.sites=rows
 local choices=parkHere(u,cachedSites)
 if not next(choices) or u:GetMovesRemaining()<=0 then report.allowed=false
 else report.allowed=observed(function() return parkOperation(u) end) end
 return report
end
'''


def read_report(unit, report: dict) -> None:
    if unit.unit_type not in ("UNIT_NATURALIST", "UNIT_CANADA_MOUNTIE") or not isinstance(report, dict):
        raise ValueError("Invalid park actor")
    allowed, sites = report.get("allowed"), report.get("sites")
    if allowed is not None and type(allowed) is not bool:
        raise ValueError("Invalid park eligibility")
    if sites is not None:
        if not isinstance(sites, list):
            raise ValueError("Invalid park candidates")
        candidates = []
        for site in sites:
            if not isinstance(site, list) or len(site) != 9 or any(type(n) is not int or n < 0 for n in site):
                raise ValueError("Invalid park diamond")
            tiles = list(zip(site[1::2], site[2::2]))
            if len(set(tiles)) != 4:
                raise ValueError("Repeated park tile")
            candidates.append({"city_id": site[0], "tiles": tiles})
        unit.park_candidates = sorted(candidates, key=lambda s: (s["city_id"], s["tiles"]))
    if allowed and (not unit.action_charges or unit.moves_remaining <= 0 or
                    not any((unit.x, unit.y) in site["tiles"] for site in unit.park_candidates or [])):
        raise ValueError("Park eligibility contradicts actor or site")
    unit.can_designate_park = allowed


_CONTEXT = W_CORE + LUA_INT + LUA_PARKS + '''
local function checkActor(r)
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"PARK_SCOPE_OR_CORE_UNKNOWN")
 local u=wUnit(r.owner,r.id,"UNIT_ID_CHANGED",true)
 local kind=GameInfo.Units[u:GetType()].UnitType
 assert(parkActorType(kind),"NOT_PARK_ACTOR")
 local charges=wInt(u:GetParkCharges(),0,"PARK_CHARGES_UNKNOWN")
 assert(charges>0,"NO_PARK_CHARGES")
 assert(wNonneg(u:GetMovesRemaining(),"MOVES_UNKNOWN")>0,"NO_MOVES")
 local allowed,op=parkOperation(u)
 assert(allowed,"CANNOT_DESIGNATE_PARK")
 local choices,idx=parkHere(u,parkSites(r.owner))
 assert(next(choices),"NO_CURRENT_PARK_DIAMOND")
 if r.operation then
  assert(kind==r.kind and op==r.operation and charges==r.charges and idx==r.plot,"PARK_ACTOR_CHANGED")
  for key,city in pairs(choices) do assert(r.choices[key]==city,"PARK_SITE_CHANGED") end
 end
 r.operation,r.charges,r.kind,r.plot,r.choices=op,charges,kind,idx,choices
 return u
end
local function parkAt(idx)
 local found
 for _,park in pairs(Game.GetNationalParks():EnumerateNationalParks()) do
  local ids,seen={},{}
  for _,i in pairs(park.Plots) do
   ids[#ids+1]=parkIndex(i);seen[i]=true
  end
  if seen[idx] then
   assert(not found and #ids==4,"PARK_FOUR_TILES_UNKNOWN")
   table.sort(ids);found=ids
  end
 end
 return found
end
'''


def build_submit(unit_id: int, token: str) -> str:
    return emit(f'''
local r=wScope(Game.GetLocalPlayer(),{{id={unit_id},token={j(token)},handlers={{}}}})
local ready,actor=pcall(function()
 checkActor(r)
 assert(type(UnitManager.RequestOperation)=="function","PARK_OPERATION_UNAVAILABLE")
 wCheckEv({{"UnitOperationStarted","UnitRemovedFromMap"}},"PARK_OBSERVER_UNAVAILABLE")
 r.handlers.UnitOperationStarted=function(owner,id,op)
  if wEvent(r,__civmcpPark,owner,id) and op==r.operation then r.started=true end
 end
 r.handlers.UnitRemovedFromMap=function(owner,id)
  if wEvent(r,__civmcpPark,owner,id) then r.removed=true end
 end
 assert(wArm(r),"PARK_OBSERVER_UNAVAILABLE")
 local u=checkActor(r)
 assert(not parkAt(r.plot),"PARK_ALREADY_EXISTS")
 assert(sameScope(r),"PARK_SCOPE_CHANGED")
 return u
end)
if not ready then wRetire(r);print("ERR:PARK_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
wRetire(__civmcpPark);__civmcpPark=r;r.entered=true
local result=UnitManager.RequestOperation(actor,r.operation)
if result==false then print("ERR:OUTCOME_UNKNOWN|Park request entered");print("{SENTINEL}");return end
r.returned=true
print("OK:PARK_REQUESTED|"..r.id)
''', _CONTEXT)


def build_confirm(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpPark
local ok,result=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id} and sameScope(r),"PARK_SCOPE_UNKNOWN")
 assert(r.entered and r.returned and r.started and UI.IsGameCoreBusy()==false,"PARK_START_UNCONFIRMED")
 local tiles=parkAt(r.plot)
 assert(tiles,"NEW_PARK_UNCONFIRMED")
 local key=table.concat(tiles,",");local city=r.choices[key]
 assert(city,"PARK_SITE_UNCONFIRMED")
 for _,idx in ipairs(tiles) do
  local p=Map.GetPlotByIndex(idx)
  assert(p and p:GetIndex()==idx and parkCity(p,r.owner,true)==city,"PARK_OWNER_UNCONFIRMED")
 end
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 local consumed=r.kind=="UNIT_NATURALIST" and r.charges==1
 if consumed then
  assert(r.removed and u==nil,"PARK_CONSUMPTION_UNCONFIRMED")
  for _,owned in Players[r.owner]:GetUnits():Members() do assert(owned:GetID()~=r.id,"PARK_ACTOR_STILL_PRESENT") end
 else
  assert(not r.removed and u and u:GetOwner()==r.owner and u:GetID()==r.id and
   GameInfo.Units[u:GetType()].UnitType==r.kind,"PARK_ACTOR_CHANGED")
  assert(Map.GetPlot(u:GetX(),u:GetY()):GetIndex()==r.plot and u:GetParkCharges()==r.charges-1,"PARK_CHARGE_UNCONFIRMED")
 end
 assert(sameScope(r),"PARK_SCOPE_CHANGED")
 return city.."|"..key.."|"..r.kind.."|"..r.charges.."|"..(r.charges-1).."|"..tostring(consumed)
end)
if ok then wRetire(r);print("PARK_CONFIRMED|{token}|{unit_id}|"..result)
else print("PARK_PENDING|"..tostring(result)) end
''', _CONTEXT)


def parse_confirmation(lines: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(lines, "PARK_CONFIRMED|", 9, forbidden=("PARK_PENDING|",))
    if not row or row[1:3] != [token, str(unit_id)]:
        return None
    city, plots, kind, before, after, consumed = row[3:]
    ids = plots.split(",")
    if kind not in ("UNIT_NATURALIST", "UNIT_CANADA_MOUNTIE") or len(ids) != 4:
        return None
    if not all(re.fullmatch(r"0|[1-9][0-9]{0,9}", n) for n in [city, *ids, before, after]):
        return None
    if len(set(ids)) != 4 or int(before) != int(after) + 1:
        return None
    if consumed != str(kind == "UNIT_NATURALIST" and after == "0").lower():
        return None
    return (f"NATIONAL_PARK_CREATED|unit:{unit_id}|city:{city}|plots:{plots}"
            f"|charges:{before}->{after}|consumed:{consumed}")
