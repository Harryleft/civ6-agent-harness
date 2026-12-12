SPY_ROSTER = '''
local function spyInteger(v,m)
 assert(type(v)=="number" and v<math.huge and v>-math.huge and v==math.floor(v) and v>=m,"SPY_ROSTER_NUMBER_UNAVAILABLE");return v
end
local function spyName(v) assert(type(v)=="string" and #v>0 and not v:find("[|\\r\\n]"),"SPY_NAME_UNAVAILABLE");return v end
local function spyIdentity(u) return {name=spyName(u:GetName()),level=spyInteger(u:GetExperience():GetLevel(),1),unitType=u:GetType()} end
local function mapSpyRoster(owner)
 local r={}
 for _,u in Players[owner]:GetUnits():Members() do
  local info=GameInfo.Units[u:GetType()];assert(info,"SPY_ROSTER_TYPE_UNAVAILABLE")
  if info.UnitType=="UNIT_SPY" then
   local id=spyInteger(u:GetID(),0);assert(u:GetOwner()==owner and r[id]==nil,"SPY_ROSTER_ID_UNAVAILABLE");r[id]=spyIdentity(u)
  end
 end
 return r
end
local function offMapSpyRoster(owner,observeRow,observeKeys)
 local d=Players[owner]:GetDiplomacy()
 assert(type(d.GetNumSpiesOffMap)=="function" and type(d.GetNthOffMapSpy)=="function","SPY_OFFMAP_API_UNAVAILABLE")
 local count,rows,complete=spyInteger(d:GetNumSpiesOffMap(),0),{},true
 for i=0,count-1 do
  if not pcall(function()
   local row=d:GetNthOffMapSpy(owner,i);assert(type(row)=="table","SPY_OFFMAP_ROW_UNAVAILABLE")
   local key=spyInteger(row.NameIndex,0);if observeRow then observeRow(key,row) end
   assert(rows[key]==nil,"SPY_OFFMAP_DUPLICATE_IDENTITY");rows[key]=row
  end) then complete=false end
 end
 if complete and observeKeys then observeKeys(rows) end
 assert(complete,"SPY_OFFMAP_ROSTER_UNKNOWN")
 local r={}
 for k,row in pairs(rows) do
  r[k]={name=spyName(row.Name),level=spyInteger(row.Level,1),x=spyInteger(row.XLocation,-9999),y=spyInteger(row.YLocation,-9999),finish=spyInteger(row.ReturnTurn,-1)}
 end
 return r,count
end
local function sameSpyIdentity(a,b) return a and b and a.name==b.name and a.level==b.level end
local function sameOffMapSpy(a,b) return sameSpyIdentity(a,b) and a.x==b.x and a.y==b.y and a.finish==b.finish end
'''


# Use the same native chooser in discovery and immediately before submission.
SPY_TARGETS = '''
local function sameStation(a,b)
 return a and b and a:GetID()==b:GetID() and a:GetOwner()==b:GetOwner()
end
local function travelContact(owner,id)
 if id==owner then return true end
 local p=Players[id]
 if not p then return false end
 local alive=p:IsAlive()
 if alive~=true then return alive end
 return Players[owner]:GetDiplomacy():HasMet(id)
end
local function travelAllowed(owner,spy,hash,city,station)
 local id=city:GetOwner()
 if sameStation(city,station) then return false end
 local x,y=spyInteger(city:GetX(),0),spyInteger(city:GetY(),0)
 if id~=owner then
  local revealed=PlayersVisibility[owner]:IsRevealed(x,y)
  if revealed~=true then return revealed end
 end
 local plot=Map.GetPlot(x,y)
 if not plot or plot:GetX()~=x or plot:GetY()~=y or not sameStation(city,Cities.GetPlotPurchaseCity(plot)) then return nil end
 return UnitManager.CanStartOperation(spy,hash,plot,{[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y})
end
local function missionPlots(spy,hash,city,counter)
 local center=Map.GetPlot(city:GetX(),city:GetY())
 local allowed,result=UnitManager.CanStartOperation(spy,hash,center,false,true)
 if allowed~=true then return allowed end
 local indices=result and result[UnitOperationResults.PLOTS]
 if indices==nil then indices={} end
 local count=assert(_denseLen(indices),"TARGETS_UNKNOWN")
 if count==0 then
  if counter then return false,nil,"COUNTERSPY_TARGET_UNAVAILABLE" end
  return true,{center},"MISSION_REQUIRES_CITY_CENTER"
 end
 local plots,seen={},{}
 for i,idx in ipairs(indices) do
  spyInteger(idx,0)
  local plot=Map.GetPlotByIndex(idx)
  assert(not seen[idx] and plot and plot:GetIndex()==idx and sameStation(Cities.GetPlotPurchaseCity(plot),city),"TARGETS_UNKNOWN")
  seen[idx]=true
  plots[i]=plot
 end
 return true,plots
end
'''
