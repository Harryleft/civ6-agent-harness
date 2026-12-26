"""Beowulf's Challenge targets a plot. Bind the victim by its native removal event."""

from civ_mcp.lua.mode_common import COMMAND_OBSERVER, Request
from civ_mcp.lua._query_lib import LUA_DENSE_LEN
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row


def build_submit(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    return emit(f'''
local r={{id={unit_id},x={x},y={y},token={j(token)}}}
local function opponents()
 local vis=PlayersVisibility[r.owner]
 assert(vis:IsVisible(r.x,r.y)==true,"TARGET_HIDDEN")
 local stack=Units.GetUnitsInPlotLayerID(r.x,r.y,MapLayers.ANY)
 assert(_denseLen(stack),"STACK_UNKNOWN")
 local targets={{}}
 for _,u in ipairs(stack) do
  if vis:IsUnitVisible(u)==true then
   local owner=u:GetOwner();assert(scopePlayer(owner),"TARGET_OWNER_UNKNOWN")
   if owner~=r.owner and (Players[r.owner]:GetDiplomacy():IsAtWarWith(owner)==true or Players[owner]:IsBarbarian()==true) then
    assert(u:GetX()==r.x and u:GetY()==r.y,"TARGET_MOVED")
    local id=wInt(u:GetID(),0)
    targets[owner..":"..id]={{owner=owner,id=id,kind=wInt(u:GetType(),0)}}
   end
  end
 end
 assert(next(targets),"NO_VISIBLE_ENEMY")
 return targets
end
local ok,actor=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY")
 wScope(Game.GetLocalPlayer(),r)
 local u=wUnit(r.owner,r.id,"UNIT_CHANGED",true)
 r.unitType=u:GetType()
 assert(GameInfo.Units[r.unitType].UnitType=="UNIT_HERO_BEOWULF","NOT_BEOWULF")
 r.fx,r.fy=wInt(u:GetX(),0),wInt(u:GetY(),0)
 r.charges=wInt(u:GetActionCharges(),1,"NO_CHARGES")
 r.moves=wNonneg(u:GetMovesRemaining());assert(r.moves>0,"NO_MOVES")
 r.life=wInt(u:GetProperty(UnitPropertyKeys.LifespanRemaining),1,"LIFESPAN_UNAVAILABLE")
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot and plot:GetX()==r.x and plot:GetY()==r.y and Map.GetPlotDistance(r.fx,r.fy,r.x,r.y)==1,"NOT_ADJACENT")
 r.targets=opponents()
 -- The native command decides relative strength, including era changes.
 r.command=UnitCommandTypes.KILL_WEAKER_UNIT
 assert(scopeInteger(r.command) and type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 local plots=UnitManager.GetCommandTargets(u,r.command)[CityCommandResults.PLOTS]
 assert(_denseLen(plots),"TARGETS_UNKNOWN")
 local count=0
 for _,idx in ipairs(plots) do
  assert(scopeIndex(idx),"TARGETS_UNKNOWN")
  if idx==plot:GetIndex() then count=count+1 end
 end
 assert(count==1,"TARGET_NOT_ELIGIBLE")
 assert(UnitCommandTypes.PARAM_X~=UnitCommandTypes.PARAM_Y,"INVALID_COORDINATE_KEYS")
 r.params={{[UnitCommandTypes.PARAM_X]=r.x,[UnitCommandTypes.PARAM_Y]=r.y}}
 assert(UnitManager.CanStartCommand(u,r.command,r.params)==true,"CANNOT_CHALLENGE")
 wCheckEv({{"UnitRemovedFromMap"}})
 r.handlers={{UnitRemovedFromMap=function(owner,id)
  if not r.entered or __civmcpBeowulf~=r or not sameScope(r) then return end
  local victim=r.targets[tostring(owner)..":"..tostring(id)]
  if victim then
   if r.removed and r.removed~=victim then r.invalid=true end
   r.removed=victim
  end
 end}}
 armCommand(r,r.command)
 local now=opponents()
 for key,v in pairs(r.targets) do assert(now[key] and now[key].kind==v.kind,"TARGET_CHANGED") end
 for key in pairs(now) do assert(r.targets[key],"TARGET_CHANGED") end
 local a=wUnit(r.owner,r.id,"UNIT_CHANGED",true)
 assert(a:GetType()==r.unitType and a:GetX()==r.fx and a:GetY()==r.fy and a:GetActionCharges()==r.charges
  and a:GetMovesRemaining()==r.moves and a:GetProperty(UnitPropertyKeys.LifespanRemaining)==r.life,"BEOWULF_CHANGED")
 assert(r.params[UnitCommandTypes.PARAM_X]==r.x and r.params[UnitCommandTypes.PARAM_Y]==r.y,"TARGET_CHANGED")
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"SCOPE_CHANGED")
 return a
end)
if not ok then wRetire(r);print("ERR:BEOWULF_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
wRetire(__civmcpBeowulf);__civmcpBeowulf=r;r.entered=true
local sent,response=pcall(UnitManager.RequestCommand,actor,r.command,r.params)
r.returned=sent and (response==nil or response==true)
if not r.returned then print("ERR:OUTCOME_UNKNOWN|Challenge request interrupted");print("{SENTINEL}");return end
print("OK:BEOWULF_REQUESTED|unit:{unit_id}|at:{x},{y}")''', W_CORE, COMMAND_OBSERVER, LUA_DENSE_LEN)


def build_query(req: Request) -> str:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    return emit(f'''
local r=__civmcpBeowulf
local ok,result=pcall(function()
 assert(r and r.entered and r.returned and r.started and r.token=={j(token)} and r.id=={unit_id} and r.x=={x} and r.y=={y},"RECEIPT_MISMATCH")
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_UNKNOWN")
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and wEntity(r,u,r,{{{{"GetID","id",scopeIndex}},{{"GetOwner","owner",scopePlayer}},{{"GetType","unitType",scopeIndex}},
  {{"GetX","fx",scopeIndex}},{{"GetY","fy",scopeIndex}}}}),"ACTOR_CHANGED")
 local charges,moves=wInt(u:GetActionCharges(),0),wNonneg(u:GetMovesRemaining())
 assert(charges==r.charges-1 and moves<r.moves and u:GetProperty(UnitPropertyKeys.LifespanRemaining)==r.life,"COST_UNCONFIRMED")
 local v=r.removed
 assert(v and PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true,"REMOVAL_UNCONFIRMED")
 assert(UnitManager.GetUnit(v.owner,v.id%65536)==nil and Players[v.owner]:GetUnits():FindID(v.id)==nil,"ENEMY_PRESENT")
 local stack=Units.GetUnitsInPlotLayerID(r.x,r.y,MapLayers.ANY)
 -- UnitFlagManager allows nil for an empty plot. A stack can veto the
 -- event and both identity lookups above, but cannot prove a kill alone.
 if stack~=nil then
  assert(_denseLen(stack),"STACK_UNKNOWN")
  for _,other in ipairs(stack) do
   assert(other:GetOwner()~=v.owner or other:GetID()~=v.id,"ENEMY_STILL_ON_TILE")
  end
 end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_CHANGED")
 return table.concat({{"BEOWULF_CONFIRMED",r.token,r.id,r.x,r.y,v.owner,v.id,r.charges,charges,r.moves,moves,r.life}},"|")
end)
if ok then wRetire(r);print(result) else print("BEOWULF_OBSERVED|"..tostring(result)) end''', W_CORE, LUA_DENSE_LEN)


def confirm(lines: list[str], req: Request) -> str | None:
    unit_id, token = req.unit_id, req.token
    x, y = req.target
    row = one_row(lines, "BEOWULF_CONFIRMED|", 12, forbidden=("BEOWULF_OBSERVED|",))
    if not row or row[1:5] != [token, str(unit_id), str(x), str(y)]:
        return None
    try:
        owner, victim, before, after, life = map(int, (*row[5:9], row[11]))
    except ValueError:
        return None
    moves, left = (finite_num(field, minimum=0) for field in row[9:11])
    if not (0 <= owner <= 63 and victim >= 0 and before == after + 1 and after >= 0 and life > 0
            and moves is not None and left is not None and left < moves):
        return None
    return (f"BEOWULF_CHALLENGED|unit:{unit_id}|at:{x},{y}|destroyed:{owner}:{victim}"
            f"|charges:{before}->{after}|moves:{moves:g}->{left:g}|lifespan:{life}")
