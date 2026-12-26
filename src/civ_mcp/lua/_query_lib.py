from __future__ import annotations

from civ_mcp.lua._helpers import SENTINEL

_BOOL = {"true": True, "false": False}


def part(parts: list[str], idx: int, default: str = "") -> str:
    return parts[idx] if len(parts) > idx else default


def end_lua(code: str) -> str:
    return f'{code}\nprint("{SENTINEL}")\n'


# Shared compact Lua kernels (Lua 5.1 compatible, minimal local slots)
LUA_INT = 'local function integer(v) return type(v)=="number" and v==v and math.abs(v)<math.huge and v==math.floor(v) end\n'
LUA_FINITE_NN = 'local function finiteNonnegative(v) return type(v)=="number" and v==v and v>=0 and v<math.huge end\n'
LUA_READ_SAFE = 'local function observed(fn) local ok,v=pcall(fn); if ok then return v end end\n'
LUA_PROMOTION_AVAILABLE = """
local function promotionAvailable(u)
   if not UnitCommandTypes or not UnitCommandTypes.PROMOTE then return nil end
   local allowed,result=UnitManager.CanStartCommand(u,UnitCommandTypes.PROMOTE,false,true)
   if type(allowed)~="boolean" then return nil end
   if not allowed then return false end
   local candidates=result and result[UnitCommandResults.PROMOTIONS]
   if type(candidates)~="table" then return nil end
   -- Match the detailed promotion query even when one valid option comes first.
   local seen,available={},false
   for _,index in pairs(candidates) do
    if type(index)~="number" or index<0 or index%1~=0 or seen[index] then return nil end
    local promotion=GameInfo.UnitPromotions[index]
    if not promotion or promotion.Index~=index or type(promotion.UnitPromotionType)~="string"
     or promotion.UnitPromotionType=="" then return nil end
    seen[index]=true
    -- Native candidate sets may still contain acquired choices (e.g. rock bands).
    -- Match detailed promotion observations: unknown ownership is not permission.
    local owned=u:GetExperience():HasPromotion(index)
    if type(owned)~="boolean" then return nil end
    if not owned then available=true end
   end
   return available
end
"""
LUA_CURRENT_RESEARCH = """
-- Instant completion (e.g. Moon Landing culture) can leave the old index selected.
local function currentResearch(te,cu)
    local tech,civic=te:GetResearchingTech(),cu:GetProgressingCivic()
    if tech>=0 and GameInfo.Technologies[tech].Repeatable==false and te:HasTech(tech)==true then tech=-1 end
    if civic>=0 and GameInfo.Civics[civic].Repeatable==false and cu:HasCivic(civic)==true then civic=-1 end
    return tech,civic
end
"""
LUA_TRADER_ROUTES = """
local function checkRoute(owner,city,rt)
 for _,k in ipairs({"TraderUnitID","OriginCityID","DestinationCityPlayer","DestinationCityID"}) do
  local v=rt[k];assert(type(v)=="number" and v>=0 and v<math.huge and v==math.floor(v),"IDENTITY_OR_COUNT_UNAVAILABLE")
 end
 assert(rt.TraderUnitPlayer==owner and rt.OriginCityPlayer==owner and rt.OriginCityID==city:GetID(),"ROUTE_SOURCE_UNAVAILABLE")
 assert(rt.DestinationCityPlayer~=owner or rt.DestinationCityID~=rt.OriginCityID,"ROUTE_TO_ORIGIN")
end
local function routesFor(owner)
 local result={}
 for _,city in Players[owner]:GetCities():Members() do
  local routes=city:GetTrade():GetOutgoingRoutes();assert(type(routes)=="table","ROUTES_UNAVAILABLE")
  for _,rt in pairs(routes) do checkRoute(owner,city,rt);table.insert(result,rt) end
 end
 return result
end
"""
# CombatVisEnd distinguishes an interceptor from anti-air fire. Only record
# participation for the matched engagement, never the hidden unit's identity.
LUA_AIR_INTERCEPTOR = """
local function observeInterceptor(r,data)
 local key=CombatVisType.INTERCEPTOR
 if key==nil or key==CombatVisType.ANTI_AIR or key==CombatVisType.DEFENDER or key==CombatVisType.ATTACKER then return end
 local src=data[key]
 if type(src)=="table" and src.componentType==ComponentType.UNIT and scopePlayer(src.playerID)
  and src.playerID~=r.owner and scopeIndex(src.componentID) then r.interceptor=true end
end
"""
LUA_COMBAT_VISIBILITY = """
local function combatUnitVisible(me, unit)
 local ok,visible=pcall(function() return PlayersVisibility[me]:IsUnitVisible(unit) end)
 return ok and visible==true
end
"""
LUA_COMBAT_TARGET = LUA_COMBAT_VISIBILITY + """
local function visibleCombatTarget(me,x,y)
 local stack=Map.GetUnitsAt(x,y)
 if not stack then return nil end
 local military,civilian
 for unit in stack:Units() do
  if not combatUnitVisible(me,unit) then return nil end
  if unit:GetOwner()~=me then
   local info=GameInfo.Units[unit:GetType()]
   if info and (info.Combat or 0)>0 then military=military or unit
   else civilian=civilian or unit end
  end
 end
 return military or civilian
end
"""
LUA_PLAYER_SCOPE = (
    'local function currentScope() local me=Game.GetLocalPlayer(); local seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"); '
    'local civ=PlayerConfigurations[me]:GetCivilizationTypeName(); '
    'if type(me)~="number" or me<0 or type(seed)~="number" or seed%1~=0 or type(civ)~="string" then error("world unknown") end; '
    'return tostring(me).."|"..civ.."|"..string.format("%.0f",seed) end\n'
)
LUA_LOCALIZED = (
    'local function localized(value) if type(value)~="string" or value=="" then return nil end; '
    'local valid,text=pcall(Locale.Lookup,value); if not valid or type(text)~="string" then return nil end; '
    'if text:match("^LOC_") then return nil end; return text end\n'
)
LUA_TOKEN_RECEIPT = 'local function receiptToken(receipt,token) if receipt and receipt.token==token then return receipt end end\n'
LUA_TRADE_EXIT = '''if type(OnRefuseDeal)~="function" then print("TRADE_EXIT|NOT_SUBMITTED"); return end
receipt.exitEntered=true
-- No EQUALIZE/PROPOSED
OnRefuseDeal()
receipt.exitReturned=true
print("TRADE_EXIT|REQUESTED")
'''
LUA_BOOL_FIELD = (
    'local function bool(fn) local ok,v=pcall(fn); if ok and type(v)=="boolean" then return v end end\n'
    'local function field(v) return v==nil and "?" or tostring(v) end\n'
)
LUA_JSON_ESC = (
    'local function _jEsc(s) s=s:gsub("\\\\","\\\\\\\\"):gsub(\'"\',\'\\\\"\'):gsub("\\n","\\\\n"):gsub("\\r","\\\\r"):gsub("\\t","\\\\t")'
    '; return s:gsub("[%z\\1-\\31]",function(c) return string.format("\\\\u%04x",string.byte(c)) end) end\n'
)
LUA_CS_TYPES = (
    'local csTypeMap={LEADER_MINOR_CIV_SCIENTIFIC="Scientific",LEADER_MINOR_CIV_CULTURAL="Cultural",'
    'LEADER_MINOR_CIV_MILITARISTIC="Militaristic",LEADER_MINOR_CIV_RELIGIOUS="Religious",'
    'LEADER_MINOR_CIV_TRADE="Trade",LEADER_MINOR_CIV_INDUSTRIAL="Industrial"}\n'
)
LUA_CIV_IDS = (
    'local function _civIds(cfg) local ct,lt="",""; '
    'pcall(function() local v=cfg:GetCivilizationTypeName(); if type(v)=="string" and v:match("^CIVILIZATION_[A-Z0-9_]+$") then ct=v end end); '
    'pcall(function() local v=cfg:GetLeaderTypeName(); if type(v)=="string" and v:match("^LEADER_[A-Z0-9_]+$") then lt=v end end); '
    'return ct,lt end\n'
)
LUA_DENSE_LEN = (
    'local function _denseLen(t) if type(t)~="table" then return nil end; local n=0; '
    'for k in pairs(t) do if type(k)~="number" or k<1 or k>=math.huge or k~=math.floor(k) then return nil end; n=n+1 end; '
    'for i=1,n do if t[i]==nil then return nil end end; return n end\n'
)
LUA_TRADE_PATH = LUA_DENSE_LEN + """
local function tradeParams(dx,dy,ox,oy)
 local t=UnitOperationTypes
 local p={[t.PARAM_X0]=dx,[t.PARAM_Y0]=dy,[t.PARAM_X1]=ox,[t.PARAM_Y1]=oy}
 local n=0
 for _ in pairs(p) do n=n+1 end
 assert(n==4,"TRADE_PARAMETER_COLLISION")
 return p
end
-- TradeRouteChooser checks the manager again for the last city pair.
-- A path can survive a change in diplomatic eligibility.
local function tradeRoutePermission(tm,unit,owner,origin,target,destination)
 local trade=unit:GetTrade()
 local from=trade:GetLastOriginTradeCityComponentID()
 local to=trade:GetLastDestinationTradeCityComponentID()
 -- Invalid component IDs are negative when a new trader has no prior route.
 -- Missing owner fields, however, cannot establish a different route.
 for _,component in ipairs({from,to}) do
  assert(type(component.player)=="number" and component.player%1==0 and
         type(component.id)=="number" and component.id%1==0,"REPEAT_ROUTE_UNKNOWN")
 end
 if from.player~=owner or from.id~=origin or to.player~=target or to.id~=destination then
  return true,false
 end
 local allowed=tm:CanStartRoute(owner,origin,target,destination)
 assert(type(allowed)=="boolean","REPEAT_ROUTE_UNKNOWN")
 return allowed,true
end
local function tradePath(tm,owner,origin,ox,oy,target,destination,dx,dy)
 local path=tm:GetTradeRoutePath(owner,origin,target,destination)
 if path==nil then return false end
 local n=_denseLen(path)
 assert(n,"TRADE_PATH_UNKNOWN")
 if n==0 then return false end
 for _,plot in ipairs(path) do
  assert(type(plot)=="number" and plot>=0 and plot<math.huge and plot==math.floor(plot),"TRADE_PATH_UNKNOWN")
 end
 assert(n>=2 and path[1]==Map.GetPlot(ox,oy):GetIndex() and path[n]==Map.GetPlot(dx,dy):GetIndex(),"TRADE_PATH_ENDPOINT_CHANGED")
 return true
end
"""

LUA_NOTIFICATION_IDS = LUA_DENSE_LEN + """
local function validNotificationIDs(ids)
    if not _denseLen(ids) then return false end
    local seen = {}
    for _,id in ipairs(ids) do
        if type(id)~="number" or id%1~=0 or seen[id] then return false end
        seen[id]=true
    end
    return true
end
"""
LUA_CITY_CENTER = (
    'local function _cityCenter(city) local cc=GameInfo.Districts["DISTRICT_CITY_CENTER"]; '
    'if not cc then return nil end; for _,d in city:GetDistricts():Members() do if d:GetType()==cc.Index then return d end end end\n'
)
LUA_CLEAN_BAR = 'local function _cleanBar(s) return tostring(s or ""):gsub("|","/"):gsub("[\\r\\n]"," ") end\n'


# ReligionScreen uses the world's founded list and the loaded map's prophet limit.
LUA_RELIGION_SLOTS = """
local function religionSlots()
 local countOK,count=pcall(function()
  local religion=Game.GetReligion()
  local founded=0
  for _,entry in ipairs(religion:GetReligions()) do
   local id=entry.Religion
   if GameInfo.Religions[id].Pantheon==false then
    local created=religion:HasBeenFounded(id)
    assert(type(created)=="boolean")
    if created then founded=founded+1 end
   end
  end
  return founded
 end)
 local limitOK,limit=pcall(function()
  local size=GameInfo.Maps[Map.GetMapSize()].MapSizeType
  for row in GameInfo.Map_GreatPersonClasses() do
   if row.MapSizeType==size and row.GreatPersonClassType=="GREAT_PERSON_CLASS_PROPHET" then
    local n=row.MaxWorldInstances
    if type(n)=="number" and n>=0 and n%1==0 then return n end
   end
  end
 end)
 return countOK and count or nil, limitOK and limit or nil
end
"""


LUA_RELIGION_NAME = """
local function foundedReligionName(id)
    local ok, name = pcall(function() return Game.GetReligion():GetName(id) end)
    if ok and type(name) == "string" and name ~= "" then return Locale.Lookup(name) end
    local entry = GameInfo.Religions[id]
    if entry and not entry.RequiresCustomName then return Locale.Lookup(entry.Name) end
    return "Unknown"
end
"""


LUA_GOVERNOR_COUNTDOWN = """
local function governorCountdown(governor)
    local ok, total, elapsed = pcall(function()
        return governor:GetTurnsToEstablish(), governor:GetTurnsOnSite()
    end)
    if ok and type(total) == "number" and type(elapsed) == "number"
            and total%1 == 0 and elapsed%1 == 0 and elapsed >= 0 and total >= elapsed then
        return total - elapsed
    end
end
"""
