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
finishTech(5,"TECH_ROCKETRY")
finishTech(0,"TECH_INDUSTRIALIZATION")
finishTech(0,"TECH_MASS_PRODUCTION")
build(0,24,22,25,22,"INDUSTRIAL_ZONE",{"WORKSHOP","FACTORY"})
build(0,30,18,31,17,"HARBOR",{"LIGHTHOUSE","SHIPYARD"})
build(0,30,22,30,23,"CAMPUS",{"LIBRARY","UNIVERSITY"})
build(3,30,35,31,35,"THEATER",{"AMPHITHEATER"})
build(3,28,32,29,32,"THEATER",{"AMPHITHEATER"})
build(3,34,32,35,32,"THEATER",{"AMPHITHEATER"})
build(4,45,18,45,17,"HARBOR",{"LIGHTHOUSE"})
build(5,61,26,62,26,"SPACEPORT",{})
build(5,61,20,62,20,"SPACEPORT",{})
build(5,61,26,60,26,"SEOWON",{"LIBRARY","UNIVERSITY"})
for _,name in ipairs({"HOMER","OVID","QU_YUAN"}) do
 local individual=GameInfo.GreatPersonIndividuals["GREAT_PERSON_INDIVIDUAL_"..name]
 if individual then Game.GetGreatPeople():GrantPerson(individual.Hash,GameInfo.GreatPersonClasses.GREAT_PERSON_CLASS_WRITER.Hash,GameInfo.Eras[individual.EraType].Hash,0,3,false) end
end
for i=1,5 do
 local d=Players[0]:GetDiplomacy()
 if not d:HasMet(i) then d:SetHasMet(i) end
end
for i=1,2 do
 local d=Players[i]:GetDiplomacy()
 if not d:IsAtWarWith(0) then d:DeclareWarOn(0,WarTypes.FORMAL_WAR,true) end
 print("war",i,d:IsAtWarWith(0))
end
Players[0]:GetTreasury():ChangeGoldBalance(3000)
