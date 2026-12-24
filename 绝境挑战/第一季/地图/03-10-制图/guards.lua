assert(Game.GetCurrentGameTurn()==1 and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260403)
assert(Players[63]:GetUnits():GetCount()==3)
for _,pos in ipairs({{33,28},{40,22},{33,16}}) do
 local u=UnitManager.InitUnit(63,GameInfo.Units.UNIT_SPEARMAN.Index,pos[1],pos[2])
 print("guard",u and u:GetX(),u and u:GetY())
end
