assert(Game.GetCurrentGameTurn()==1 and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260403)
local b=Game.GetBarbarianManager()
local moves={}
for _,u in Players[63]:GetUnits():Members() do
 if GameInfo.Units[u:GetType()].UnitType=="UNIT_SCOUT" then
  local x,y=u:GetX(),u:GetY()
  if y>=26 then moves[#moves+1]={u,33,23} elseif x>=38 then moves[#moves+1]={u,34,22} elseif y<=18 then moves[#moves+1]={u,33,21} end
 end
end
for _,v in ipairs(moves) do
 UnitManager.PlaceUnit(v[1],v[2],v[3])
 UnitManager.RestoreMovement(v[1])
 print("scout",v[1]:GetID(),v[1]:GetX(),v[1]:GetY())
end
for _,v in ipairs({{3,33,28,33,26},{4,40,22,37,22},{5,33,16,33,18}}) do
 b:CreateTribeUnits(v[1],"CLASS_ANTI_CAVALRY",1,Map.GetPlot(v[2],v[3]):GetIndex(),0)
 b:CreateTribeUnits(v[1],v[1]==3 and "CLASS_LIGHT_CAVALRY" or "CLASS_MELEE",1,Map.GetPlot(v[4],v[5]):GetIndex(),1)
end
