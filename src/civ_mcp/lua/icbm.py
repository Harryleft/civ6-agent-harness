LUA_ICBM = """
local function watchIcbm(handlers,me,active,launch)
 local pending,completed,blasts=nil,{},{}
 local function index(n)
  return type(n)=="number" and n>=0 and n<=2147483647 and n==math.floor(n)
 end
 local function plotFallout(x,y)
  if PlayersVisibility[me]:IsVisible(x,y)~=true then return end
  local plot=Map.GetPlot(x,y)
  if plot:GetX()~=x or plot:GetY()~=y then return end
  local id=plot:GetIndex()
  if not index(id) then return end
  local n=Game.GetFalloutManager():GetFalloutTurnsRemaining(id)
  if index(n) then return id,n end
 end
 local initial
 if launch then
  local ok,id,n=pcall(plotFallout,launch.x,launch.y)
  if not ok or id~=launch.plot then return end
  initial=n
 end
 local function vehicle(v)
  local unit=UnitManager.GetUnit(v.owner,v.id%65536)
  if not unit then return false end
  if launch then
   local vis=PlayersVisibility[me]
   if vis:IsUnitVisible(unit)~=true or vis:IsVisible(unit:GetX(),unit:GetY())~=true then return false end
  end
  return unit:GetID()==v.id and unit:GetOwner()==v.owner and GameInfo.Units[unit:GetType()].UnitType=="UNIT_MOBILE_SAM"
 end
 local function interceptor(data,t,v,limit)
  local role=data[t.INTERCEPTOR]
  local c=type(role)=="table" and role[t.ID]
  if type(c)~="table" or not index(c.type) then return end
  local n=role[t.DAMAGE_FROM]
  if not index(n) or n>limit then return end
  local empty=c.player==-1 and c.id==-1 and c.type~=ComponentType.UNIT and n==0
  if not empty and (c.type~=ComponentType.UNIT or not index(c.player) or c.player>63
   or c.player==v.attacker or not index(c.id) or c.player==v.owner and c.id==v.id) then return end
  return {owner=c.player,id=c.id,kind=c.type,damage=n}
 end
 local function candidate(data)
  local t=CombatResultParameters
  local mode=data[t.COMBAT_TYPE]
  if type(mode)~="number" or (mode~=CombatTypes.ICBM and mode~=CombatTypes.AIR) then return end
  local failed=WMDStatus and WMDStatus.WMD_FAIL_ATTACKER_LOW_HEALTH
  if type(failed)~="number" or failed==WMDStatus.WMD_OK or data[t.WMD_STATUS]~=failed then return end
  local weapon=data[t.WMD_TYPE]
  if not index(weapon) then return end
  local device
  for _,name in ipairs({"WMD_NUCLEAR_DEVICE","WMD_THERMONUCLEAR_DEVICE"}) do
   local row=GameInfo.WMDs[name]
   if row and row.Index==weapon then
    if device then return end
    device=name
   end
  end
  if not device then return end
  local a,b=data[t.ATTACKER][t.ID],data[t.ANTI_AIR]
  local id,pos=b[t.ID],data[t.LOCATION]
  local damage,limit=b[t.DAMAGE_FROM],tonumber(GlobalParameters.COMBAT_MAX_HIT_POINTS)
  if not index(limit) or type(damage)~="number" or not (damage>0 and damage<=limit) then return end
  if not index(a.player) or a.player>63 or not index(a.id) or not index(id.player) or id.player>63
   or id.player==a.player or not index(id.id) or not index(pos.x) or not index(pos.y)
   or not index(a.type) or not index(id.type) or id.type~=ComponentType.UNIT then return end
  local delivery
  if a.type==ComponentType.DISTRICT and mode==CombatTypes.ICBM then delivery="SILO"
  elseif a.type==ComponentType.UNIT then delivery=mode==CombatTypes.ICBM and "UNIT_ICBM" or "AIR"
  else return end
  if launch then
   if a.player~=me or device~=launch.name or weapon~=launch.k or pos.x~=launch.x or pos.y~=launch.y then return end
   if launch.sx then
    local src=data[t.ALT_SOURCE_LOCATION]
    if delivery~="SILO" or src.x~=launch.sx or src.y~=launch.sy then return end
   else
    local src=data[t.ATTACKER][t.LOCATION]
    if a.id~=launch.id or a.id~=launch.component or src.x~=launch.ax or src.y~=launch.ay then return end
    local kind=GameInfo.Units[launch.actorType].UnitType
    if delivery=="UNIT_ICBM" then
     if kind~="UNIT_NUCLEAR_SUBMARINE" then return end
    elseif delivery~="AIR" or (kind~="UNIT_BOMBER" and kind~="UNIT_JET_BOMBER") then return end
   end
  elseif id.player~=me then return end
  local v={attacker=a.player,source=a.id,sourceType=a.type,mode=mode,delivery=delivery,damage=damage,
   owner=id.player,id=id.id,x=pos.x,y=pos.y,weapon=weapon,device=device}
  if not vehicle(v) then return end
  v.fighter=interceptor(data,t,v,limit)
  v.plot,v.fallout=plotFallout(v.x,v.y)
  if v.plot and (not launch or v.plot==launch.plot and v.fallout==initial) then return v end
 end
 local function matches(data,v)
  local a,b=data[CombatVisType.ATTACKER],data[CombatVisType.ANTI_AIR]
  local f,side=v.fighter,data[CombatVisType.INTERCEPTOR]
  if f and (type(side)~="table" or side.playerID~=f.owner or side.componentID~=f.id
   or side.componentType~=f.kind) then v.fighter=nil end
  return a.playerID==v.attacker and a.componentType==v.sourceType and a.componentID==v.source
   and b.playerID==v.owner and b.componentType==ComponentType.UNIT and b.componentID==v.id
 end
 local function hook(name,fn)
  local prior=handlers[name]
  handlers[name]=function(...)
   if prior then prior(...) end
   local ok,valid=pcall(active)
   if not ok or not valid or not pcall(fn,...) then pending=nil end
  end
 end
 for _,name in ipairs({"Combat","CombatVisBegin","CombatVisEnd","WMDDetonated"}) do
  local event=Events and Events[name]
  if not event or type(event.Add)~="function" or type(event.Remove)~="function" then return end
 end
 hook("Combat",function(data)
  pending=candidate(data)
 end)
 hook("CombatVisBegin",function(data)
  local v=pending
  pending=nil
  if v and not v.began and matches(data,v) and data.combatType==v.mode
   and data.wmdType==v.weapon and data.x==v.x and data.y==v.y then v.began=true;pending=v end
 end)
 hook("WMDDetonated",function(x,y)
  blasts[x.."|"..y]=true
 end)
 if launch and not launch.sx and Events.UnitKilledInCombat and Events.UnitRemovedFromMap then
  hook("UnitRemovedFromMap",function(owner,id)
   if pending and pending.began and pending.delivery=="AIR" and owner==me and id==launch.id then pending.removed=true end
  end)
  hook("UnitKilledInCombat",function(owner,id,killer,source)
   if owner~=me or id~=launch.id then return end
   if not pending or not pending.began or pending.delivery~="AIR" then launch.invalid=true;return end
   local f=pending.fighter
   local role
   if killer==pending.owner and source==pending.id then role="ANTI_AIR"
   elseif f and f.damage>0 and killer==f.owner and source==f.id then role="INTERCEPTOR" end
   if not role or pending.killed and pending.killed~=role then launch.invalid=true;return end
   pending.killed=role
  end)
 end
 hook("CombatVisEnd",function(data)
  local v=pending
  pending=nil
  if v and v.began and matches(data,v) then
   if v.killed=="INTERCEPTOR" and not v.fighter then launch.invalid=true;return end
   v.fighterDamage=v.fighter and v.fighter.damage or "?"
   completed[#completed+1]=v
  end
 end)
 return function(record)
  for _,v in ipairs(completed) do
   local id,n=plotFallout(v.x,v.y)
   if id==v.plot and n==v.fallout and not blasts[v.x.."|"..v.y] and vehicle(v) then record(v) end
  end
 end
end
"""
