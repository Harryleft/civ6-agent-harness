assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410)
for _,c in Players[0]:GetCities():Members() do
 if c:GetY()==28 then
  c:ChangeLoyalty(100)
  print("hold",c:GetX())
 end
end
for _,c in Players[5]:GetCities():Members() do
 local q=c:GetBuildQueue()
 local k=q:CurrentlyBuilding()
 print("Korea",c:GetName(),k)
 if k=="PROJECT_LAUNCH_EARTH_SATELLITE" then q:FinishProgress();print("satellite",c:GetName()) end
end
