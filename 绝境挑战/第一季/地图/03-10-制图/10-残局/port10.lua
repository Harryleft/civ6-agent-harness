assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410)
local function cityAt(id,x,y)
 for _,c in Players[id]:GetCities():Members() do if c:GetX()==x and c:GetY()==y then return c end end
end
local function build(id,cx,cy,x,y,d,buildings)
 local c=assert(cityAt(id,cx,cy))
 local q=c:GetBuildQueue()
 local idx=Map.GetPlot(x,y):GetIndex()
 print("place",id,cx,cy,x,y,d,q:CreateIncompleteDistrict(GameInfo.Districts["DISTRICT_"..d].Index,idx,100))
 for _,b in ipairs(buildings) do
  local i=GameInfo.Buildings["BUILDING_"..b].Index
  q:CreateIncompleteBuilding(i,idx,100)
  print("building",b,c:GetBuildings():HasBuilding(i))
 end
end
local function finishTech(id,name)
 local p=Players[id]:GetTechs()
 local index=GameInfo.Technologies[name].Index
 if p:HasTech(index) then return end
 for req in GameInfo.TechnologyPrereqs() do
  if req.Technology==name then finishTech(id,req.PrereqTech) end
 end
 p:SetTech(index,true)
end
build(0,30,18,30,17,"HARBOR",{"LIGHTHOUSE","SHIPYARD"})
