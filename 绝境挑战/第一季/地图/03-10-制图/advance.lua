assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260403 and Game.GetCurrentGameTurn()==1)
assert(Players[0]:GetCities():GetCount()==0)
local b=Game.GetBarbarianManager()
local units={}
for _,u in Players[63]:GetUnits():Members() do table.insert(units,u) end
assert(#units==6)
for _,u in ipairs(units) do UnitManager.Kill(u) end
for _,a in ipairs({{33,28,"TRIBE_CAVALRY"},{40,22,"TRIBE_MELEE"},{33,16,"TRIBE_MELEE"}}) do
 local q=Map.GetPlot(a[1],a[2])
 ImprovementBuilder.SetImprovementType(q,-1,-1)
 local id=b:CreateTribeOfType(GameInfo.BarbarianTribes[a[3]].Index,q:GetIndex())
 print("tribe",id,q:GetX(),q:GetY(),q:GetImprovementType())
end
