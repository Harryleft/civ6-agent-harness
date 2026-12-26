"""Current-tile Hercules commands in Heroes & Legends."""
from civ_mcp.lua.mode_common import COMMAND_OBSERVER, Request
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, SENTINEL, native_integer
from civ_mcp.lua._witness import W_CORE, emit, j, one_row

_COMMANDS = {
    "complete_district": ("UNITCOMMAND_COMPLETE_DISTRICT", "DISTRICT_COMPLETED"),
    "destroy_development": ("UNITCOMMAND_DESTROY_DEVELOPMENT", "DEVELOPMENT_DESTROYED"),
}

_CONTEXT = W_CORE + COMMAND_OBSERVER + '''
local function observe(r)
 local u=wUnit(r.owner,r.id,"HERCULES_ID_CHANGED",true)
 assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_HERO_HERCULES","NOT_HERCULES")
 local x,y=wInt(u:GetX(),0),wInt(u:GetY(),0)
 local plot,d=Map.GetPlot(x,y),CityManager.GetDistrictAt(x,y)
 assert(plot and d,"NO_DISTRICT_HERE")
 local city=Cities.GetPlotPurchaseCity(plot)
 local owner=wInt(d:GetOwner(),0)
 assert(city and city:GetOwner()==owner and plot:GetOwner()==owner and d:GetType()==plot:GetDistrictType(),
        "DISTRICT_IDENTITY_UNKNOWN")
 local s={x=x,y=y,owner=owner,plot=wInt(plot:GetIndex(),0),city=wInt(city:GetID(),0),
          district=wInt(d:GetID(),0),kind=wInt(d:GetType(),0),unitType=wInt(u:GetType(),0),
          life=wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"HERCULES_LIFESPAN_UNKNOWN_OR_EXPIRED"),
          charges=wInt(u:GetActionCharges(),0),moves=wNonneg(u:GetMovesRemaining())}
 if owner~=r.owner then s.war=wBool(Players[r.owner]:GetDiplomacy():IsAtWarWith(owner)) end
 if r.action=="complete_district" then
  s.complete=wBool(d:IsComplete())
 else
  s.pillaged=wBool(d:IsPillaged())
  local buildings=city:GetBuildings():GetBuildingsAtLocation(s.plot)
  assert(type(buildings)=="table","BUILDINGS_UNKNOWN")
  local ids={}
  for _,id in pairs(buildings) do ids[#ids+1]=wInt(id,0) end
  table.sort(ids);s.buildings=table.concat(ids,",")
 end
 return u,s
end
'''


def build_submit(req: Request) -> str:
    action, unit_id, token = req.action, req.unit_id, req.token
    return emit(f'''
local pending
local ok,r,actor=pcall(function()
 local r=wScope(nil,{{token={j(token)},action={j(action)},requested={unit_id}}})
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local unit=wUnit(r.owner,r.requested)
 r.id=wInt(unit:GetID(),0)
 assert(r.requested==r.id or r.requested==r.id%65536,"HERCULES_ID_CHANGED")
 local u,s=observe(r)
 assert(s.moves>0 and s.charges>0,"NO_MOVES_OR_CHARGES")
 if r.action=="complete_district" then
  -- Let the native command decide which non-hostile districts are friendly.
  assert(not s.war and not s.complete,"NEED_FRIENDLY_UNFINISHED_DISTRICT")
 else
  assert(s.war,"NEED_ENEMY_DISTRICT")
  assert(not s.pillaged or s.buildings~="","ALREADY_DESTROYED")
 end
 local cmd=GameInfo.UnitCommands[{j(_COMMANDS[action][0])}]
 r.command=wInt(cmd and cmd.Hash,nil,"COMMAND_UNAVAILABLE")
 -- Use the native price check and report the observed charge delta.
 pending=r;armCommand(r,r.command)
 assert(UnitManager.CanStartCommand(u,r.command,false,true)==true,"HERCULES_COMMAND_UNAVAILABLE")
 local current,reviewed=observe(r)
 for k,v in pairs(s) do assert(reviewed[k]==v,"HERCULES_OR_DISTRICT_CHANGED") end
 assert(type(UnitManager.RequestCommand)=="function" and not gameTerminal(r.owner)
   and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true
   and UI.IsGameCoreBusy()==false and sameScope(r),"HERCULES_CONTEXT_CHANGED")
 r.before=s
 return r,current
end)
if not ok then wRetire(pending);print("ERR:HERCULES_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpHercules=r;r.entered=true
local response=UnitManager.RequestCommand(actor,r.command)
r.returned=response==nil or response==true
if r.returned then print("OK:HERCULES_REQUESTED|"..r.id)
else print("MAYBE:HERCULES_RESPONSE_UNCONFIRMED") end
''', _CONTEXT, LUA_GAME_TERMINAL)


def build_query(req: Request) -> str:
    action, unit_id, token = req.action, req.unit_id, req.token
    return emit(f'''
local r=__civmcpHercules
local ok,state=pcall(function()
 assert(r and r.token=={j(token)} and r.action=={j(action)} and r.requested=={unit_id} and r.returned and r.started)
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 local _,s=observe(r)
 for _,key in ipairs({{"x","y","plot","city","owner","district","kind","unitType","life"}}) do
  assert(s[key]==r.before[key])
 end
 assert(s.charges<r.before.charges and s.moves==0)
 if r.action=="complete_district" then assert(s.complete)
 else assert(s.pillaged and s.buildings=="") end
 assert(__civmcpHercules==r and sameScope(r) and UI.IsGameCoreBusy()==false)
 return s
end)
if ok then
 wRetire(r);print(table.concat({{"HERCULES_CONFIRMED",r.token,r.action,r.owner,r.id,state.x,state.y,
        state.district,r.before.charges,state.charges,state.life}},"|"))
else print("HERCULES_OBSERVED|{token}|UNKNOWN") end
''', _CONTEXT)


def confirm(lines: list[str], req: Request) -> str | None:
    action, unit_id, owner, token = req.action, req.unit_id, req.owner, req.token
    row = one_row(lines, "HERCULES_CONFIRMED|", 11, forbidden=("HERCULES_OBSERVED|",))
    if not row or row[1:4] != [token, action, str(owner)]:
        return None
    try:
        full_id, x, y, district, before, remaining, life = (native_integer(v, minimum=0) for v in row[4:])
    except ValueError:
        return None
    if unit_id not in (full_id, full_id % 65536) or remaining >= before or not life:
        return None
    return (f"{_COMMANDS[action][1]}|unit:{full_id}|at:{x},{y}|district:{district}|charges_spent:{before - remaining}"
            f"|charges_remaining:{remaining}|moves_remaining:0|lifespan:{life}")
