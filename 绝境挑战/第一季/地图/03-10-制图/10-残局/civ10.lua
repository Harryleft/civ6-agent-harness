assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410)
for id,sites in ipairs({
 {{30,22,11},{30,18,8},{24,22,8},{27,28,3},{33,28,3},{40,26,5}},
 {{17,21,10},{21,16,6}},
 {{25,9,10},{27,13,5}},
 {{30,35,15},{28,32,12},{34,32,12}},
 {{45,18,10}},
 {{61,26,14},{61,20,11}}
}) do
 local p=Players[id-1]
 assert(p:GetCities():GetCount()==0)
 local settlers={}
 for _,u in p:GetUnits():Members() do if GameInfo.Units[u:GetType()].UnitType=="UNIT_SETTLER" then table.insert(settlers,u) end end
 for _,v in ipairs(sites) do
  local c=p:GetCities():Create(v[1],v[2])
  assert(c)
  c:ChangePopulation(v[3]-c:GetPopulation())
  print("created",id-1,c:GetName(),c:GetX(),c:GetY(),c:GetPopulation())
 end
 for _,u in ipairs(settlers) do UnitManager.Kill(u) end
end
