LUA_ICBM = """
local function watchIcbm(handlers,me,active,launch)
 local pending,completed,blasts=nil,{},{}
 local function index(n)
  return type(n)=="number" and n>=0 and n<=2147483647 and n==math.floor(n)
 end
 local function clearPlot(x,y)
  if PlayersVisibility[me]:IsVisible(x,y)~=true then return end
  local plot=Map.GetPlot(x,y)
  if plot:GetX()~=x or plot:GetY()~=y then return end
  local id=plot:GetIndex()
  if index(id) and Game.GetFalloutManager():GetFalloutTurnsRemaining(id)==0 then return id end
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
 local function candidate(data)
  local t=CombatResultParameters
  if type(CombatTypes.ICBM)~="number" or data[t.COMBAT_TYPE]~=CombatTypes.ICBM then return end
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
   or not index(a.type) or a.type~=ComponentType.DISTRICT or not index(id.type) or id.type~=ComponentType.UNIT then return end
  if launch then
   local src=data[t.ALT_SOURCE_LOCATION]
   if a.player~=me or device~=launch.name or weapon~=launch.k or pos.x~=launch.x or pos.y~=launch.y
    or src.x~=launch.sx or src.y~=launch.sy then return end
  elseif id.player~=me then return end
  local v={attacker=a.player,district=a.id,owner=id.player,id=id.id,x=pos.x,y=pos.y,weapon=weapon,device=device}
  if not vehicle(v) then return end
  v.plot=clearPlot(v.x,v.y)
  if v.plot then return v end
 end
 local function matches(data,v)
  local a,b=data[CombatVisType.ATTACKER],data[CombatVisType.ANTI_AIR]
  return a.playerID==v.attacker and a.componentType==ComponentType.DISTRICT and a.componentID==v.district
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
  if v and not v.began and matches(data,v) and data.combatType==CombatTypes.ICBM
   and data.wmdType==v.weapon and data.x==v.x and data.y==v.y then v.began=true;pending=v end
 end)
 hook("WMDDetonated",function(x,y)
  blasts[x.."|"..y]=true
 end)
 hook("CombatVisEnd",function(data)
  local v=pending
  pending=nil
  if v and v.began and matches(data,v) then completed[#completed+1]=v end
 end)
 return function(record)
  for _,v in ipairs(completed) do
   if not blasts[v.x.."|"..v.y] and vehicle(v) and clearPlot(v.x,v.y)==v.plot then record(v) end
  end
 end
end
"""
