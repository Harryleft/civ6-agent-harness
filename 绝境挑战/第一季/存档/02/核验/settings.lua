local w,h=Map.GetGridSize()
print("MAP",w,h,Game.GetCurrentGameTurn(),Game.GetLocalPlayer(),MapConfiguration.GetScript(),MapConfiguration.GetValue("RANDOM_SEED"),GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),GameConfiguration.GetRuleSet(),GameConfiguration.GetValue("GAME_REALISM"),GameConfiguration.GetHandicapType(),GameConfiguration.GetGameSpeedType(),GameConfiguration.GetStartEra(),GameConfiguration.GetMaxTurns())
print(Game.GetCurrentGameTurn(),Game.GetLocalPlayer(),GameInfo.Difficulties[GameConfiguration.GetHandicapType()].DifficultyType,GameInfo.GameSpeeds[GameConfiguration.GetGameSpeedType()].GameSpeedType,GameInfo.Eras[GameConfiguration.GetStartEra()].EraType)
for v in GameInfo.Victories() do print(v.VictoryType,Game.IsVictoryEnabled(v.Index)) end
assert(Game.GetCurrentGameTurn()==1 and Game.GetLocalPlayer()==0 and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260223)
for _,u in Players[0]:GetUnits():Members() do
 print(GameInfo.Units[u:GetType()].UnitType,u:GetX(),u:GetY(),u:GetMovesRemaining(),u:GetMaxMoves(),UnitManager.CanStartOperation(u,UnitOperationTypes.FOUND_CITY,nil,false))
end
print(UI.GetAppVersion())
print("LIMIT",GameConfiguration.GetTurnLimitType(),TurnLimitTypes.GAMESPEED,GameConfiguration.GetMaxTurns())
for _,mode in ipairs({"BARBARIAN_CLANS","TREE_RANDOMIZER","APOCALYPSE","DRAMATICAGES","MONOPOLIES","SECRETSOCIETIES","HEROES","TOWERDEFENSE"}) do print(mode,GameConfiguration.GetValue("GAMEMODE_"..mode)) end
