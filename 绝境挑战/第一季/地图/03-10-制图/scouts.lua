assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260403 and Game.GetCurrentGameTurn()==1)
assert(Players[0]:GetCities():GetCount()==0)
local sites={[65536]={33,24},[131073]={35,22},[196610]={33,20}}
for _,u in Players[63]:GetUnits():Members() do
 local pos=sites[u:GetID()]
 if pos then
  assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_SCOUT")
  UnitManager.PlaceUnit(u,pos[1],pos[2])
  print("scout",u:GetID(),u:GetX(),u:GetY(),u:GetMovesRemaining())
 end
end
