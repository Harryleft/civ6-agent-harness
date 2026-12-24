local p=Players[0]
print("gold",p:GetTreasury():GetGoldBalance())
for id=0,5 do
 local a=PlayerConfigurations[id]
 print(id,a:GetCivilizationTypeName(),a:GetLeaderTypeName(),a:GetHandicapTypeID(),Players[0]:GetDiplomacy():HasMet(id))
end
for i=0,Map.GetPlotCount()-1 do
 local q=Map.GetPlotByIndex(i)
 if PlayersVisibility[0]:IsRevealed(q:GetX(),q:GetY()) then print("view",q:GetX(),q:GetY(),q:IsRiver()) end
end
