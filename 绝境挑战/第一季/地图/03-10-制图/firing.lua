assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260404 and Game.GetCurrentGameTurn()==1)
for _,u in Players[0]:GetUnits():Members() do
 if GameInfo.Units[u:GetType()].UnitType=="UNIT_ARCHER" then
  for y=17,18 do
   local a={[UnitOperationTypes.PARAM_X]=33,[UnitOperationTypes.PARAM_Y]=y}
   local ok=UnitManager.CanStartOperation(u,UnitOperationTypes.RANGE_ATTACK,nil,a)
   print("firing",u:GetX(),u:GetY(),33,y,ok)
  end
 end
end
