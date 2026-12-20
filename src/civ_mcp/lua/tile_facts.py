LUA_TILE_PURCHASE_FACTS = '''
local function tilePurchaseWindow(owner)
 local ok,allowed=pcall(function()
  return UI.IsGameCoreBusy()==false and GameConfiguration.IsPaused()==false
   and Players[owner]:IsTurnActive()==true and Game.IsAllowStrategicCommands(owner)==true
 end)
 return ok and allowed==true
end
local function tilePurchaseQuote(city,owner,plot)
 local function amt(fn) local ok,v=pcall(fn);if ok and type(v)=='number' and v==v and v>=0 and v<math.huge then return v end end
 local x,y=plot:GetX(),plot:GetY()
 local cost,balance=amt(function()return city:GetGold():GetPlotPurchaseCost(x,y)end),amt(function()return Players[owner]:GetTreasury():GetGoldBalance()end)
 local ok,el=pcall(function()return CityManager.CanStartCommand(city,CityCommandTypes.PURCHASE,{[CityCommandTypes.PARAM_PLOT_PURCHASE]=1,[CityCommandTypes.PARAM_X]=x,[CityCommandTypes.PARAM_Y]=y})end)
 if not ok or type(el)~='boolean' then el=nil end
 local ok2,r=nil,'OBSERVATION_UNAVAILABLE'
 if cost~=nil and balance~=nil and balance<cost then ok2,r=false,'INSUFFICIENT_GOLD'
 elseif el==false then ok2,r=false,'NATIVE_INELIGIBLE'
 elseif el==true and cost~=nil and balance~=nil then ok2,r=true,'ELIGIBLE' end
 return cost,balance,ok2,r
end
'''
