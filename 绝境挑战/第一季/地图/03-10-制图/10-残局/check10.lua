assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410)
for i=0,2 do for _,u in Players[i]:GetUnits():Members() do
 if i==0 or Map.GetPlotDistance(24,22,u:GetX(),u:GetY())<=5 or Map.GetPlotDistance(30,18,u:GetX(),u:GetY())<=5 then
 print(i,GameInfo.Units[u:GetType()].UnitType,u:GetX(),u:GetY())
 end
end end
for _,c in Players[0]:GetCities():Members() do
 for _,b in ipairs({"WORKSHOP","FACTORY","LIGHTHOUSE","SHIPYARD"}) do
  if c:GetBuildings():HasBuilding(GameInfo.Buildings["BUILDING_"..b].Index) then print(c:GetName(),b,true) end
 end
end
