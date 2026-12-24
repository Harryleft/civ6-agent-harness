local p=Players[0]
print("turn",Game.GetCurrentGameTurn(),"active",p:IsTurnActive(),"cities",p:GetCities():GetCount(),"gold",p:GetTreasury():GetGoldBalance())
for _,v in ipairs({"SAILING","ASTROLOGY","CELESTIAL_NAVIGATION","SHIPBUILDING","CARTOGRAPHY"}) do
 print(v,p:GetTechs():HasTech(GameInfo.Technologies["TECH_"..v].Index))
end
local known=0;local visible=0
for i=0,Map.GetPlotCount()-1 do local q=Map.GetPlotByIndex(i)
 if PlayersVisibility[0]:IsRevealed(q:GetX(),q:GetY()) then known=known+1 end
 if PlayersVisibility[0]:IsVisible(q:GetX(),q:GetY()) then visible=visible+1 end
end
print("revealed",known,"visible",visible)
for i=1,5 do
 local s=Players[i]:GetStartingPlot()
 print(PlayerConfigurations[i]:GetCivilizationTypeName(), PlayerConfigurations[i]:GetLeaderTypeName(),Map.GetPlotDistance(34,23,s:GetX(),s:GetY()),s:IsCoastalLand(),s:IsHills(),p:GetDiplomacy():HasMet(i))
end
