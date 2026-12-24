assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260405 and Game.GetCurrentGameTurn()==1)
local p=Players[0]
p:GetTreasury():ChangeGoldBalance(1000)
local units={}
for _,u in p:GetUnits():Members() do if GameInfo.Units[u:GetType()].UnitType=="UNIT_SETTLER" then table.insert(units,u) end end
for _,u in ipairs(units) do UnitManager.Kill(u) end
