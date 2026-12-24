assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260405 and Game.GetCurrentGameTurn()==1)
local p=Players[0]
local a=p:GetCities():Create(32,22)
local b=Players[2]:GetCities():Create(21,22)
p:GetDiplomacy():SetHasMet(2)
p:GetCulture():SetCivic(GameInfo.Civics.CIVIC_CODE_OF_LAWS.Index,true)
p:GetCulture():SetCivic(GameInfo.Civics.CIVIC_FOREIGN_TRADE.Index,true)
local v=PlayersVisibility[0]
for x=21,32 do
 local q=Map.GetPlot(x,22)
 if not v:IsRevealed(x,22) then v:ChangeVisibilityCount(q:GetIndex(),1); v:ChangeVisibilityCount(q:GetIndex(),-1) end
end
local u=UnitManager.InitUnit(0,GameInfo.Units.UNIT_TRADER.Index,32,22)
print("trader",u:GetX(),u:GetY())
