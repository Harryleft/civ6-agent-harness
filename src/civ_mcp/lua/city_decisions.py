from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


DIRECTIVES = {'keep': 'KEEP', 'reject': 'REJECT', 'raze': 'RAZE',
              'liberate_founder': 'LIBERATE_FOUNDER', 'liberate_previous': 'LIBERATE_PREVIOUS_OWNER'}
_CONTEXT = W_CORE + '''
local function integer(v) return wInt(v,0) end
local function pendingCity(owner,source)
 local cities=Players[owner]:GetCities()
 if source=="captured" then return cities:GetNextCapturedCity() end
 return cities:GetNextRebelledCity()
end
'''


def build_city_decision(city_id: int, action: str, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local city,source=nil,nil
 for _,candidateSource in ipairs({{"rebelled","captured"}}) do
  local candidate=pendingCity(owner,candidateSource)
  if candidate and candidate:GetID()=={city_id} then
   assert(city==nil,"AMBIGUOUS_PENDING_SOURCE")
   city,source=candidate,candidateSource
  end
 end
 assert(city and city:GetOwner()==owner,"PENDING_CITY_ID_MISMATCH")
 assert("{action}"=="keep" or ("{action}"=="reject" and source=="rebelled")
  or ("{action}"~="reject" and source=="captured"),"WRONG_PENDING_SOURCE")
 local owned=Players[owner]:GetCities():FindID({city_id})
 assert(owned and owned:GetID()=={city_id} and owned:GetOwner()==owner,"OWNED_CITY_ID_MISMATCH")
 local x,y=integer(city:GetX()),integer(city:GetY())
 local plot=Map.GetPlot(x,y)
 local at=CityManager.GetCityAt(x,y)
 assert(plot and at and at:GetID()==city:GetID() and at:GetOwner()==owner,"CITY_PLOT_MISMATCH")
 local expectedOwner,founder=nil,nil
 if "{action}"~="keep" and "{action}"~="raze" then
  founder=integer(city:GetOriginalOwner())
  if "{action}"=="liberate_founder" then expectedOwner=founder
  elseif "{action}"=="liberate_previous" then expectedOwner=integer(city:GetOwnerBeforeOccupation())
  else expectedOwner=integer(PlayerManager.GetFreeCitiesPlayerID()) end
  assert(expectedOwner~=owner and Players[expectedOwner],"DESTINATION_OWNER_UNAVAILABLE")
  wCheckEv({{"CityTransfered"}},"TRANSFER_OBSERVER_UNAVAILABLE")
 end
 local command=CityCommandTypes.DESTROY
 local directive=CityDestroyDirectives.{DIRECTIVES[action]}
 assert(type(command)=="number" and type(directive)=="number" and type(CityManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 local key=UnitOperationTypes.PARAM_FLAGS
 local params={{[key]=directive}}
 assert(CityManager.CanStartCommand(city,command,params)==true,"CANNOT_{action.upper()}")
 wCheckEv({{"CityCommandStarted"}},"COMMAND_OBSERVER_UNAVAILABLE")
 if "{action}"=="raze" then
  wCheckEv({{"CityRemovedFromMap"}},"REMOVAL_OBSERVER_UNAVAILABLE")
 end
 assert(params[key]==directive and next(params)==key and next(params,key)==nil,"DIRECTIVE_CHANGED")
 local r={{key=key,directive=directive,token={j(token)},action={j(action)},id={city_id},owner=owner,source=source,
  x=x,y=y,plot=integer(plot:GetIndex()),command=command,params=params,handlers={{}},
  expectedOwner=expectedOwner,founder=founder,transferredIds={{}}}}
 wScope(owner,r)
 return r
end)
if not ok then print("ERR:CITY_DECISION_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpCityDecision)
__civmcpCityDecision=r
r.handlers.CityCommandStarted=function(owner,id,districtOwner,districtId,command)
 if command==r.command and wEvent(r,__civmcpCityDecision,owner,id) then r.started=true end
end
if r.action=="raze" then
 r.handlers.CityRemovedFromMap=function(owner,id)
  if wEvent(r,__civmcpCityDecision,owner,id) then r.removed=true end
 end
end
if r.expectedOwner~=nil then
 r.handlers.CityTransfered=function(owner,id)
  if __civmcpCityDecision==r and r.entered==true and owner==r.expectedOwner and sameScope(r) then
   if type(id)=="number" then r.transferredIds[id]=true end
  end
 end
end
local armed=wArm(r)
if not armed then wRetire(r);print("ERR:CITY_DECISION_REFUSED|COMMAND_OBSERVER_UNAVAILABLE");print("{SENTINEL}");return end
local function checkedCity()
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"CITY_SCOPE_CHANGED")
 local city=pendingCity(r.owner,r.source)
 assert(city and city:GetID()==r.id and city:GetOwner()==r.owner and city:GetX()==r.x and city:GetY()==r.y,"PENDING_CITY_CHANGED")
 if r.founder then assert(city:GetOriginalOwner()==r.founder,"CITY_FOUNDER_CHANGED") end
 if r.action=="liberate_previous" then assert(city:GetOwnerBeforeOccupation()==r.expectedOwner,"PREVIOUS_OWNER_CHANGED") end
 assert(CityCommandTypes.DESTROY==r.command and UnitOperationTypes.PARAM_FLAGS==r.key
  and CityDestroyDirectives.{DIRECTIVES[action]}==r.directive,"COMMAND_CHANGED")
 assert(r.params[r.key]==r.directive and next(r.params)==r.key and next(r.params,r.key)==nil,"DIRECTIVE_CHANGED")
 return city
end
local ready,selected=pcall(function()
 local city=checkedCity()
 assert(CityManager.CanStartCommand(city,r.command,r.params)==true,"CANNOT_{action.upper()}")
 -- The eligibility callback receives a mutable table. Re-read the pending
 -- city and never send the callback's copy to the destructive command.
 return checkedCity()
end)
if not ready then wRetire(r);print("ERR:CITY_DECISION_REFUSED|"..tostring(selected));print("{SENTINEL}");return end
r.entered=true
CityManager.RequestCommand(selected,r.command,{{[r.key]=r.directive}})
r.returned=true
print("OK:CITY_DECISION_REQUESTED|"..r.id)
''', _CONTEXT)


def build_city_decision_query(city_id: int, action: str, token: str) -> str:
    return emit(f'''
local r=__civmcpCityDecision
local ok=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.id=={city_id} and r.action=={j(action)})
 assert(sameScope(r) and r.entered==true and r.returned==true and r.started==true)
 assert(UI.IsGameCoreBusy()==false)
 local waiting=pendingCity(r.owner,r.source)
 assert(not waiting or waiting:GetID()~=r.id,"ORIGINAL_CITY_STILL_PENDING")
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot and plot:GetIndex()==r.plot)
 local city=CityManager.GetCityAt(r.x,r.y)
 if r.action=="keep" then
  assert(city and city:GetID()==r.id and city:GetOwner()==r.owner and city:GetX()==r.x and city:GetY()==r.y)
 elseif r.action=="raze" then
  assert(r.removed==true and city==nil and Players[r.owner]:GetCities():FindID(r.id)==nil)
 else
  assert(city and r.transferredIds[city:GetID()]==true and city:GetOwner()==r.expectedOwner)
  assert(city:GetX()==r.x and city:GetY()==r.y and city:GetOriginalOwner()==r.founder)
  assert(Players[r.owner]:GetCities():FindID(r.id)==nil)
 end
end)
if ok then
 wRetire(r)
 print("CITY_DECISION_CONFIRMED|{token}|{city_id}|{action}|"..r.source)
else print("CITY_DECISION_OBSERVED|{token}|UNKNOWN") end
''', _CONTEXT)


def parse_city_decision(lines: list[str], city_id: int, action: str, token: str) -> str | None:
    row = one_row(lines, 'CITY_DECISION_CONFIRMED|', 5, forbidden=("CITY_DECISION_OBSERVED|",))
    if not row or row[1:4] != [token, str(city_id), action] or action not in DIRECTIVES:
        return None
    if ((row[4] == "captured" and action != "reject")
            or (row[4] == "rebelled" and action in {"keep", "reject"})):
        return f'{action.upper()}|city:{city_id}|source:{row[4]}'
    return None
