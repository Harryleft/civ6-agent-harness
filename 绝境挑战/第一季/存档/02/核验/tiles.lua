assert(Game.GetCurrentGameTurn()==1)
for i=0,Map.GetPlotCount()-1 do
 local p=Map.GetPlotByIndex(i)
 local r=GameInfo.Resources[p:GetResourceType()]
 local f=GameInfo.Features[p:GetFeatureType()]
 local im=GameInfo.Improvements[p:GetImprovementType()]
 print(i,p:GetX(),p:GetY(),GameInfo.Terrains[p:GetTerrainType()].TerrainType,f and f.FeatureType or "-",r and r.ResourceType or "-",p:GetYield(0),p:GetYield(1),p:IsRiver(),p:GetContinentType(),im and im.ImprovementType or "-",p:IsImpassable())
end
