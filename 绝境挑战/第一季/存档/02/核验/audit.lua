local w,h=Map.GetGridSize()
for i=0,63 do
 local p=Players[i]
 if p and p:IsAlive() then
  local sp=p:GetStartingPlot()
  print("P",i,PlayerConfigurations[i]:GetLeaderTypeName(),p:IsHuman(),p:GetCities():GetCount(),p:GetUnits():GetCount(),sp and sp:GetX(),sp and sp:GetY())
  for _,u in p:GetUnits():Members() do print("U",i,GameInfo.Units[u:GetType()].UnitType,u:GetX(),u:GetY(),u:GetMovesRemaining()) end
 end
end
