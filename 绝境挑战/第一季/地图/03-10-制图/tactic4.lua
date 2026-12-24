assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260404 and Game.GetCurrentGameTurn()==1)
for _,a in ipairs({{0,"ARCHER",33,16},{0,"ARCHER",34,16},{63,"WARRIOR",33,17},{63,"WARRIOR",33,18}}) do
 local u=UnitManager.InitUnit(a[1],GameInfo.Units["UNIT_"..a[2]].Index,a[3],a[4])
 print("place",a[1],a[2],u:GetX(),u:GetY(),u:GetMovesRemaining())
end
