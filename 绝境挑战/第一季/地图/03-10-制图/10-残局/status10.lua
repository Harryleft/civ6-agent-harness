assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410)
local p=Players[0]
local t=p:GetTreasury()
print("turn",Game.GetCurrentGameTurn(),"gold",t:GetGoldBalance(),t:GetGoldYield(),t:GetTotalMaintenance(),"net",t:GetGoldYield()-t:GetTotalMaintenance())
local dip=p:GetDiplomacy()
for i=1,5 do print("dip",i,dip:HasMet(i),dip:IsAtWarWith(i),dip:CanMakePeaceWith(i)) end
for i=0,5 do
 for _,c in Players[i]:GetCities():Members() do
  local l=c:GetCulturalIdentity()
  print("city",i,c:GetID(),Locale.Lookup(c:GetName()),c:GetX(),c:GetY(),c:GetPopulation(),l:GetLoyalty(),l:GetLoyaltyPerTurn(),c:GetBuildQueue():GetCurrentProductionTypeHash())
 end
end
local stats=Players[5]:GetStats()
for _,s in ipairs({"LAUNCH_EARTH_SATELLITE","LAUNCH_MOON_LANDING","LAUNCH_MARS_BASE","LAUNCH_EXOPLANET_EXPEDITION"}) do
 local project=GameInfo.Projects["PROJECT_"..s]
 if project then print(s,stats:GetNumProjectsAdvanced(project.Index),project.Hash) end
end
for _,c in Players[3]:GetCities():Members() do
 local b=c:GetBuildings()
 for _,entry in ipairs({"PALACE","AMPHITHEATER"}) do
  local i=GameInfo.Buildings["BUILDING_"..entry].Index
  if b:HasBuilding(i) then
   for slot=0,b:GetNumGreatWorkSlots(i)-1 do
    local k=b:GetGreatWorkInSlot(i,slot)
    print("slot",c:GetX(),c:GetY(),entry,slot,k)
   end
  end
 end
end
