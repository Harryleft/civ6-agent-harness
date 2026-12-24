from civ_mcp.lua._query_lib import LUA_DENSE_LEN, end_lua

# The native notification can have NO_ENDTURN_BLOCKING even when the user's
# tactical settings require an explicit choice before ending the turn.
LUA_CITY_RANGE = r'''
 local function turnRead(fn,kind) local ok,v=pcall(fn); if ok and type(v)==kind then return v end end
 local function turnBoth(a,b) if a==false or b==false then return false end; if a==true and b==true then return true end end
local function cityRangeRequired(me,r)
 r=r or {}
 r.city_range_turn_blocking=turnRead(function() return UserConfiguration.IsCityRangeAttackTurnBlocking() end,"boolean")
 r.allow_tactical_commands=turnRead(function() return Game.IsAllowTacticalCommands(me) end,"boolean")
 local rOK,notice=pcall(function() return NotificationManager.FindType(NotificationTypes.CITY_RANGE_ATTACK,me) end)
 if rOK and notice==nil then r.city_range_notification=false
 elseif rOK then local dis=turnRead(function() return notice:IsDismissed() end,"boolean"); if dis~=nil then r.city_range_notification=not dis end end
 r.city_range_attack=turnBoth(turnBoth(r.city_range_turn_blocking,r.allow_tactical_commands),r.city_range_notification)
 return r.city_range_attack
end
'''

LUA_TURN_READINESS = LUA_DENSE_LEN + LUA_CITY_RANGE + r'''
local function localTurnReadiness(me,inspectUnit)
 local p,r=Players[me],{details={},queues={},queued_move_current=false}
 local function text(fn) local ok,v=pcall(fn); if not ok or v==nil then return "unknown" end; return tostring(v):gsub("[|\r\n]","/") end
 local function unitDetail(u)
  return "unit_id="..text(function() return u:GetID() end).." at="..text(function() return u:GetX() end)..","..text(function() return u:GetY() end)
   .." moves="..text(function() return u:GetMovesRemaining() end).." ready="..text(function() return u:IsReadyToMove() end)
   .." activity="..text(function() return UnitManager.GetActivityType(u) end)
 end
 r.auto_end_turn=turnRead(function() return UserConfiguration.IsAutoEndTurn() end,"boolean")
 cityRangeRequired(me,r)
 r.core_busy=turnRead(function() return UI.IsGameCoreBusy() end,"boolean")
 local fOK,first=pcall(function() return p:GetUnits():GetFirstReadyUnit() end)
 if fOK and first==nil then r.first_ready_unit_present=false
 elseif fOK and (type(first)=="table" or type(first)=="userdata") then r.first_ready_unit_present=true; r.details[#r.details+1]="first_ready "..unitDetail(first) end
 r.units_have_moves=turnBoth(turnBoth(r.auto_end_turn,r.allow_tactical_commands),r.first_ready_unit_present)
 if r.city_range_attack then r.details[#r.details+1]="city_range_attack: choose an attack or explicitly acknowledge the native city-range notification" end
 local blocker=turnRead(function() return NotificationManager.GetFirstEndTurnBlocking(me) end,"number")
 if blocker~=nil and EndTurnBlockingTypes and type(EndTurnBlockingTypes.NO_ENDTURN_BLOCKING)=="number" then
  r.native_blocker=blocker~=EndTurnBlockingTypes.NO_ENDTURN_BLOCKING
  if r.native_blocker then
   local name="unknown("..blocker..")"
   for k,v in pairs(EndTurnBlockingTypes) do if v==blocker then name=k end end
   r.details[#r.details+1]="native_blocker="..name
  end
 end
 local routes,routeKnown
 local function activeRoute(id)
  if routes==nil then
   routes={}; routeKnown=pcall(function()
    for _,city in p:GetCities():Members() do
     local out=city:GetTrade():GetOutgoingRoutes()
     assert(type(out)=="table","route records unknown")
     for _,rt in pairs(out) do
      local id=rt.TraderUnitID
      assert(type(id)=="number" and id>=0 and id%1==0,"route unit unknown")
      routes[id]=true
     end
    end
   end)
  end
  if routeKnown then return routes[id]==true end
 end
 local function nextTurn(u,target,goal)
  if r.core_busy~=false then return nil end
  local path=UnitManager.GetMoveToPathEx(u,target)
  if type(path)~="table" then return nil end
  local count=_denseLen(path.plots)
  if not count or count<2 or _denseLen(path.turns)~=count then return nil end
  for i=1,count do
   local pid,t=path.plots[i],path.turns[i]
   if type(pid)~="number" or pid<0 or pid%1~=0 or type(t)~="number" or t<1 or t%1~=0 or (i>1 and t<path.turns[i-1]) then return nil end
   local pl=Map.GetPlotByIndex(pid)
   if not pl or (i==1 and (pl:GetX()~=u:GetX() or pl:GetY()~=u:GetY())) or (i==count and (pl:GetX()~=goal:GetX() or pl:GetY()~=goal:GetY())) or (i==2 and pl:GetX()==u:GetX() and pl:GetY()==u:GetY()) then return nil end
  end
  if path.turns[1]~=1 then return nil end
  return path.turns[2]
 end
 local queueUnknown,queueIdUnknown=false,false
 local function queuedUnit(u)
  local x,y=u:GetX(),u:GetY()
  if x==-9999 and y==-9999 then return end
  if type(x)~="number" or type(y)~="number" or x<0 or y<0 or x%1~=0 or y%1~=0 then error("unit position unknown") end
  local moves=u:GetMovesRemaining()
  if type(moves)~="number" or moves~=moves or moves==math.huge or moves<0 then error("unit moves unknown") end
  if moves<=0 and not inspectUnit then return end
  local target=UnitManager.GetQueuedDestination(u)
  if target==nil then return end
  if type(target)~="number" or target<0 or target%1~=0 then error("queue target unknown") end
  local goal=Map.GetPlotByIndex(target)
  if not goal then error("queue plot unknown") end
  local gx,gy=goal:GetX(),goal:GetY()
  if type(gx)~="number" or type(gy)~="number" or gx<0 or gy<0 or gx%1~=0 or gy%1~=0 then error("queue position unknown") end
  if gx==x and gy==y then return end
  local q={id=u:GetID(),x=x,y=y,target=target,goalX=gx,goalY=gy,valid=false}; r.queues[u:GetID()]=q
  local rt=activeRoute(u:GetID()); q.active_route=rt
  local detail="queued_move "..unitDetail(u).." goal="..gx..","..gy
  if rt==true then r.details[#r.details+1]=detail.." active_route=true (excluded)"; return end
  if rt==nil then queueUnknown,queueIdUnknown=true,true; r.details[#r.details+1]=detail.." active_route=unknown"; return end
  local pOK,step=pcall(nextTurn,u,target,goal)
  if not pOK or step==nil then queueUnknown=true; r.details[#r.details+1]=detail.." next_turn=unknown"; return end
  r.details[#r.details+1]=detail.." next_turn="..step.." active_route=false"
  q.valid,q.next_turn=true,step; if step==1 then r.queued_move_current=true end
 end
 local scanOK=pcall(function()
  local function scan(u) if not pcall(queuedUnit,u) then queueUnknown,queueIdUnknown=true,true; r.details[#r.details+1]="queued_move "..unitDetail(u).." target_or_path=unknown" end end
  if inspectUnit then scan(inspectUnit) else for _,u in p:GetUnits():Members() do scan(u) end end
 end)
 if not scanOK then queueUnknown,queueIdUnknown=true,true end
 if queueUnknown and r.queued_move_current~=true then r.queued_move_current=nil end
 r.queue_known,r.queue_identity_known=not queueUnknown,not queueIdUnknown
 r.reason=r.native_blocker and "BLOCKED" or r.queued_move_current and "QUEUED_MOVE_CURRENT" or r.units_have_moves and "UNITS_HAVE_MOVES"
  or r.city_range_attack and "CITY_RANGE_ATTACK"
  or (r.native_blocker==nil or r.queued_move_current==nil or r.units_have_moves==nil or r.city_range_attack==nil) and "READINESS_UNKNOWN" or "NONE"
 return r
end
'''


def build_turn_readiness_query() -> str:
    return end_lua(LUA_TURN_READINESS + '''
local r,fields=localTurnReadiness(Game.GetLocalPlayer()),{}
for _,k in ipairs({"auto_end_turn","city_range_turn_blocking","allow_tactical_commands","core_busy","first_ready_unit_present","city_range_notification","native_blocker","units_have_moves","city_range_attack","queued_move_current"}) do
 local v=r[k]; fields[#fields+1]=k.."="..(v==nil and "?" or v and "1" or "0")
end
print("TURN_LOCAL|"..Game.GetCurrentGameTurn().."|"..r.reason.."|"..table.concat(fields,"|"))
for _,d in ipairs(r.details) do print("TURN_LOCAL_DETAIL|"..d) end
print("TURN_LOCAL_DONE")''')
