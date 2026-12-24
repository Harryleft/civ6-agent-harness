assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260405 and Game.GetCurrentGameTurn()==1)
local p=Players[0]
local a=p:GetCities():GetCapitalCity()
local b=Players[2]:GetCities():GetCapitalCity()
local tm=Game.GetTradeManager()
local path=tm:GetTradeRoutePath(0,a:GetID(),2,b:GetID())
print("path",path and #path,a:GetName(),b:GetName())
local k=UnitOperationTypes
local params={[k.PARAM_X0]=21,[k.PARAM_Y0]=22,[k.PARAM_X1]=32,[k.PARAM_Y1]=22}
for _,u in p:GetUnits():Members() do
 if GameInfo.Units[u:GetType()].UnitType=="UNIT_TRADER" then
  local ok=UnitManager.CanStartOperation(u,k.MAKE_TRADE_ROUTE,nil,params)
  print("can_trade",ok,"gold per turn",p:GetTreasury():GetGoldYield())
  if ok then UnitManager.RequestOperation(u,k.MAKE_TRADE_ROUTE,params) end
 end
end
