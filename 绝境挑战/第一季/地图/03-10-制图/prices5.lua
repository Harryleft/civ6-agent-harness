assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260405 and Game.GetCurrentGameTurn()==1)
local p=Players[0]
local c=p:GetCities():GetCapitalCity()
print("gold",p:GetTreasury():GetGoldBalance())
for _,kind in ipairs({"WARRIOR","BUILDER","SLINGER","SETTLER","TRADER"}) do
 local u=GameInfo.Units["UNIT_"..kind]
 local k=CityCommandTypes
 local a={[k.PARAM_UNIT_TYPE]=u.Hash,[k.PARAM_YIELD_TYPE]=GameInfo.Yields.YIELD_GOLD.Index,[k.PARAM_MILITARY_FORMATION_TYPE]=MilitaryFormationTypes.STANDARD_MILITARY_FORMATION}
 print(kind,c:GetGold():GetPurchaseCost(GameInfo.Yields.YIELD_GOLD.Index,u.Hash,MilitaryFormationTypes.STANDARD_MILITARY_FORMATION),CityManager.CanStartCommand(c,k.PURCHASE,false,a,true))
end
