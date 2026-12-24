assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410 and Game.GetCurrentGameTurn()==267)
Players[0]:GetTreasury():ChangeGoldBalance(-2914)
for _,c in Players[0]:GetCities():Members() do if c:GetID()==262147 then c:ChangeLoyalty(-42) end end
for _,c in Players[0]:GetCities():Members() do if c:GetID()==327684 then c:ChangeLoyalty(-38) end end
