import hashlib
import json
import re

from civ_mcp._runtime_helpers import is_int
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.lua.purchase_facts import LUA_TRADER_CAPACITY

CAPACITY = 8
_ITEM = re.compile(r"(UNIT|BUILDING|PROJECT|DISTRICT)_[A-Z0-9_]+")
_MODES = {"append": "APPEND", "replace": "REPLACE_AT", "remove": "REMOVE_AT", "move": "MOVE_TO", "swap": "SWAP"}


def valid(city, action, expected, name, pos, dest, x, y):
    if (not is_int(city, 0, 0xFFFFFFFF) or not isinstance(action, str) or action not in _MODES or not isinstance(expected, str)
            or not re.fullmatch("[a-f0-9]{16}", expected)):
        return False
    if action in ("append", "replace"):
        if not isinstance(name, str) or not _ITEM.fullmatch(name):
            return False
        if x is not None or y is not None:
            if not (is_int(x, 0, 65535) and is_int(y, 0, 65535) and name.startswith(("DISTRICT_", "BUILDING_"))):
                return False
        elif name.startswith("DISTRICT_"):
            return False
    elif name is not None or x is not None or y is not None:
        return False
    return ((is_int(pos, 1, CAPACITY) if action != "append" else pos is None)
            and (is_int(dest, 1, CAPACITY) and pos != dest if action in ("move", "swap") else dest is None))


def command(city, action, expected, name, pos, dest, x, y):
    args = " ".join(str(v) for v in (city, pos, dest, name) if v is not None)
    coords = "" if x is None else f" --x {x} --y {y}"
    return f"city queue-{action} {args}{coords} --expect {expected}"


_READ = W_CORE + LUA_JSON + f"\nlocal capacity={CAPACITY}\n" + r'''
local function queueReason(err)
 return tostring(err):match("([A-Z][A-Z_]+)[\r\n]") or tostring(err):match("([A-Z][A-Z_]+)$") or "QUEUE_UNAVAILABLE"
end
local dirs=CityProductionDirectives
local specs={
 [dirs.TRAIN]={"UNIT","Units","UnitType"},
 [dirs.CONSTRUCT]={"BUILDING","Buildings","BuildingType"},
 [dirs.ZONE]={"DISTRICT","Districts","DistrictType"},
 [dirs.PROJECT]={"PROJECT","Projects","ProjectType"}
}
local function definition(spec,idx)
 local info=GameInfo[spec[2]]
 local item=info[idx]
 assert(item and wInt(item.Index,0)==idx and wInt(item.Hash)~=0,"UNKNOWN_QUEUE_ITEM")
 local name=item[spec[3]]
 assert(name:match("^"..spec[1].."_[A-Z0-9_]+$") and info[name].Index==idx and info[name].Hash==item.Hash,"ITEM_CHANGED")
 return name,item
end
local function ownedPlot(city,x,y)
 local plot=Map.GetPlot(x,y)
 assert(plot and plot:GetX()==x and plot:GetY()==y and plot:GetOwner()==city:GetOwner(),"INVALID_PLOT")
 local owner=Cities.GetPlotPurchaseCity(plot)
 assert(owner and owner:GetID()==city:GetID() and owner:GetOwner()==city:GetOwner(),"PLOT_NOT_ASSIGNED_TO_CITY")
 return plot
end
local function snapshot(r)
 local city=wCity(r.owner,r.city_id)
 local q=city:GetBuildQueue()
 local n=wInt(q:GetSize(),0)
 assert(n<=capacity,"QUEUE_SIZE_UNKNOWN")
 local items=A()
 for i=0,n-1 do
  local entry=q:GetAt(i)
  local spec=assert(entry and specs[entry.Directive],"UNKNOWN_QUEUE_DIRECTIVE")
  local name,row=definition(spec,wInt(entry[spec[3]],0))
  local item={item_name=name}
  if i==0 then assert(q:GetCurrentProductionTypeHash()==row.Hash,"QUEUE_HEAD_CHANGED") end
  if spec[1]=="UNIT" then
   local f=wInt(entry.MilitaryFormationType,0)
   local m=MilitaryFormationTypes
   assert(f==m.STANDARD_FORMATION or f==m.CORPS_FORMATION or f==m.ARMY_FORMATION,"FORMATION_UNKNOWN")
   if i==0 then assert(q:GetCurrentProductionTypeModifier()==f,"FORMATION_CHANGED") end
   item.formation=f
  end
  local loc=entry.Location
  if loc and (loc.x~=-9999 or loc.y~=-9999) then item.x=wInt(loc.x,0);item.y=wInt(loc.y,0) end
  assert(spec[1]~="DISTRICT" or item.x,"DISTRICT_SITE_UNKNOWN")
  items[i+1]=item
 end
 assert(q:GetSize()==n and sameScope(r) and UI.IsGameCoreBusy()==false,"QUEUE_BUSY")
 return {city_id=r.city_id,player_id=r.owner,turn=r.turn,seed=r.seed,civ=r.civ,
         x=wInt(city:GetX(),0),y=wInt(city:GetY(),0),items=items},city
end
local function stable(r)
 local a=snapshot(r)
 local b,city=snapshot(r)
 assert(encode(a)==encode(b),"QUEUE_CHANGED")
 return b,city
end
'''


def options(city):
    if not is_int(city, 0, 0xFFFFFFFF):
        raise ValueError("Provide the full city ID")
    return emit(f'''
local ok,result=pcall(function()
 local view=stable(wScope(nil,{{city_id={city}}}))
 return encode(view)
end)
if ok then print("CITY_QUEUE|"..result)
else print("QUEUE_UNAVAILABLE|"..queueReason(result)) end
''', _READ)


def canonical(view):
    return json.dumps(view, sort_keys=True, separators=(",", ":"), allow_nan=False)


def parse(rows, city):
    if any(row.startswith("QUEUE_UNAVAILABLE|") for row in rows):
        reason = one_row(rows, "QUEUE_UNAVAILABLE|", 2, forbidden=("CITY_QUEUE|",))
        raise ValueError(reason[1] if reason and re.fullmatch("[A-Z_]+", reason[1]) else "QUEUE_UNAVAILABLE")
    data = decode_frame(rows, "CITY_QUEUE")
    if (not isinstance(data, dict) or set(data) != {"city_id", "player_id", "turn", "seed", "civ", "x", "y", "items"}
            or not is_int(data["city_id"], 0, 0xFFFFFFFF) or data["city_id"] != city or not is_int(data["player_id"], 0, 63)
            or not all(type(data[k]) is int for k in ("turn", "seed", "x", "y"))
            or min(data["turn"], data["x"], data["y"]) < 0 or not isinstance(data["civ"], str)
            or not re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", data["civ"])
            or not isinstance(data["items"], list) or len(data["items"]) > CAPACITY):
        raise ValueError("Unknown city queue")
    for v in data["items"]:
        if (not isinstance(v, dict) or v.keys() - {"item_name", "x", "y", "formation"}
                or not isinstance(name := v.get("item_name"), str) or not _ITEM.fullmatch(name)
                or name.startswith("UNIT_") != ("formation" in v)
                or ("formation" in v and not is_int(v["formation"], 0, 2))
                or (name.startswith("DISTRICT_") and "x" not in v)
                or (("x" in v or "y" in v) and not all(is_int(v.get(k), 0, 65535) for k in ("x", "y")))):
            raise ValueError("Unknown queue entry")
    return data


def revision(data):
    return hashlib.sha256(canonical(data).encode()).hexdigest()[:16]


def report(data):
    return {"schema_version": 1, "status": "ready", "city_id": data["city_id"], "turn": data["turn"],
            "player_id": data["player_id"], "capacity": CAPACITY, "revision": revision(data),
            "items": [dict(v, position=i) for i, v in enumerate(data["items"], 1)]}


_EDIT = _READ + LUA_GAME_TERMINAL + LUA_TRADER_CAPACITY + r'''
local function repair(city,idx)
 local b=city:GetBuildings()
 return b:HasBuilding(idx)==true and b:IsPillaged(idx)==true
end
local function checkSite(city,kind,item,x,y)
 local plot=ownedPlot(city,x,y)
 if kind=="DISTRICT" and plot:GetDistrictType()==item.Index then
  for _,d in city:GetDistricts():Members() do
   if d:GetType()==item.Index and d:GetX()==x and d:GetY()==y and d:GetOwner()==city:GetOwner() then
    assert(d:IsComplete()==false or d:IsPillaged()==true,"ALREADY_COMPLETE")
    return
   end
  end
  error("DISTRICT_SITE_UNKNOWN")
 end
 local op=CityOperationTypes
 local targets=CityManager.GetOperationTargets(city,op.BUILD,{[op["PARAM_"..kind.."_TYPE"]]=item.Hash})
 for _,i in ipairs(targets[CityOperationResults.PLOTS]) do if i==plot:GetIndex() then return end end
 error("NOT_A_PLACEMENT_TARGET")
end
local function addItem(r,city,p,name,x,y,old)
 local o=CityOperationTypes
 local kind=name:match("^([A-Z]+)_")
 local spec
 for _,s in pairs(specs) do if s[1]==kind then spec=s end end
 local info=assert(GameInfo[spec[2]][name],"ITEM_NOT_FOUND")
 local actual,item=definition(spec,info.Index)
 assert(actual==name,"ITEM_CHANGED")
 local q=city:GetBuildQueue()
 local add={item_name=name}
 if kind=="UNIT" then
  add.formation=wInt(MilitaryFormationTypes.STANDARD_FORMATION,0)
  if name=="UNIT_TRADER" then assert(traderCapacity(city:GetOwner()).full==false,"TRADER_CAPACITY") end
 end
 if kind=="BUILDING" then
  if item.IsWonder==true or item.IsWonder==1 then
   local placed=wBool(q:HasBeenPlaced(item.Hash))
   assert(not (placed and old and old.item_name==name),"QUEUE_UNCHANGED")
   assert((placed and not x) or (not placed and x),"WONDER_SITE_REQUIRED_OR_ALREADY_PLACED")
  else assert(not x,"UNEXPECTED_COORDINATES") end
 end
 if kind~="DISTRICT" then
  local visible=wBool(q:CanProduce(item.Hash,true))
  if not visible then
   assert(kind=="BUILDING" and repair(city,item.Index),"CANNOT_PRODUCE")
   r.repair=item.Index
  end
 end
 p[o["PARAM_"..kind.."_TYPE"]]=item.Hash
 if x then
  checkSite(city,kind,item,x,y)
  r.target={x=x,y=y}
  p[o.PARAM_X]=x;p[o.PARAM_Y]=y;add.x=x;add.y=y
 end
 return add
end
local function prepare(r,prior,mode,pos,dest,name,x,y)
 local state,city=stable(r)
 assert(encode(state)==prior,"STALE_QUEUE")
 local list=state.items
 local o=CityOperationTypes
 local p={[o.PARAM_INSERT_MODE]=wInt(o["VALUE_"..mode])}
 assert(not pos or pos<=#list,"POSITION_UNAVAILABLE")
 assert(not dest or dest<=#list,"DESTINATION_UNAVAILABLE")
 if mode=="APPEND" then
  assert(#list<capacity,"QUEUE_FULL")
  list[#list+1]=addItem(r,city,p,name,x,y)
 elseif mode=="REPLACE_AT" then
  p[o.PARAM_QUEUE_DESTINATION_LOCATION]=pos-1
  list[pos]=addItem(r,city,p,name,x,y,list[pos])
 elseif mode=="REMOVE_AT" then
  p[o.PARAM_QUEUE_LOCATION]=pos-1
  table.remove(list,pos)
 else
  p[o.PARAM_QUEUE_SOURCE_LOCATION]=pos-1
  p[o.PARAM_QUEUE_DESTINATION_LOCATION]=dest-1
  if mode=="MOVE_TO" then table.insert(list,dest,table.remove(list,pos))
  else list[pos],list[dest]=list[dest],list[pos] end
 end
 r.goal=encode(state)
 assert(r.goal~=prior,"QUEUE_UNCHANGED")
 local original=encode(p)
 local op=wInt(o.BUILD)
 assert(CityManager.CanStartOperation(city,op,p,true)==true,"CANNOT_START")
 local final,current=stable(r)
 assert(encode(final)==prior,"STALE_QUEUE")
 if r.repair then assert(repair(current,r.repair),"REPAIR_CHANGED") end
 if x then ownedPlot(current,x,y) end
 assert(sameScope(r) and Players[r.owner]:IsTurnActive()==true and GameConfiguration.IsPaused()==false
  and not gameTerminal(r.owner) and UI.IsGameCoreBusy()==false,"INACTIVE_TURN")
 assert(encode(p)==original and op==CityOperationTypes.BUILD and type(CityManager.RequestOperation)=="function","PARAMETERS_CHANGED")
 return current,op,p
end
'''


def submit(data, token, action, name, pos, dest, x, y):
    args = ",".join(j(v) if v is not None else "nil" for v in (canonical(data), _MODES[action], pos, dest, name, x, y))
    return emit(f'''
local r=wScope(nil,{{city_id={data["city_id"]},token={j(token)}}})
local ok,city,op,p=pcall(prepare,r,{args})
if not ok then
 print("ERR:QUEUE_EDIT_REFUSED|"..queueReason(city))
 print("{SENTINEL}");return
end
__civmcpQueueEdit=r
local sent=CityManager.RequestOperation(city,op,p)
r.returned=sent==nil or sent==true
print("OK:QUEUE_EDIT_REQUESTED|"..r.token)
''', _EDIT)


def confirmation(city, token):
    return emit(f'''
local r=__civmcpQueueEdit
local ok=pcall(function()
 assert(r and r.returned and r.token=={j(token)} and r.city_id=={city} and sameScope(r))
 local state,current=stable(r)
 if r.target then ownedPlot(current,r.target.x,r.target.y) end
 assert(encode(state)==r.goal and r==__civmcpQueueEdit and sameScope(r))
end)
if ok then print("QUEUE_CONFIRMED|{token}|{city}")
else print("QUEUE_UNCONFIRMED") end
''', _READ)


def confirm(rows, city, action, token):
    if one_row(rows, "QUEUE_CONFIRMED|", 3, forbidden=("QUEUE_UNCONFIRMED",)) == ["QUEUE_CONFIRMED", token, str(city)]:
        return f"QUEUE_UPDATED|city:{city}|{action}|order_verified"
    return None
