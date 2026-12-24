-- Castaway / S01.02. Coordinates use the game's odd-row hex grid, north is +Y.
include "MapEnums"
include "MapUtilities"
include "MountainsCliffs"
include "RiversLakes"
include "TerrainGenerator"
include "FeatureGenerator"
include "NaturalWonderGenerator"
include "ResourceGenerator"
include "CoastalLowlands"
include "AssignStartingPlots"

local sites={
 [3]={LEADER_TRAJAN={33,22},LEADER_GILGAMESH={25,32},LEADER_TOMYRIS={44,32},LEADER_AMANITORE={34,9},LEADER_POUNDMAKER={20,21},LEADER_PERICLES={59,22}},
 [4]={LEADER_GORGO={33,12},LEADER_ALEXANDER={33,26},LEADER_CYRUS={21,26},LEADER_SULEIMAN={44,33},LEADER_DIDO={50,21},LEADER_ROBERT_THE_BRUCE={25,39}},
 [5]={LEADER_MANSA_MUSA={32,22},LEADER_AMANITORE={39,28},LEADER_CLEOPATRA={21,22},LEADER_MENELIK={33,11},LEADER_GENGHIS_KHAN={47,22},LEADER_BARBAROSSA={61,30}},
 [6]={LEADER_QIN={32,20},LEADER_TRAJAN={21,24},LEADER_ELEANOR_FRANCE={22,35},LEADER_RAMSES={34,9},LEADER_WILHELMINA={43,24},LEADER_SEONDEOK={61,18}},
 [7]={LEADER_QIN={32,22},LEADER_GENGHIS_KHAN={32,32},LEADER_TOMYRIS={42,22},LEADER_ALEXANDER={19,22},LEADER_SHAKA={32,9},LEADER_LAURIER={60,38}},
 [8]={LEADER_CLEOPATRA={32,38},LEADER_PETER_GREAT={18,37},LEADER_LAURIER={46,38},LEADER_JAYAVARMAN={32,23},LEADER_HARDRADA={60,34},LEADER_PEDRO={19,18}},
 [9]={LEADER_QIN={32,22},LEADER_PACHACUTI={39,30},LEADER_PETER_GREAT={30,38},LEADER_PERICLES={16,22},LEADER_KRISTINA={61,20},LEADER_LAURIER={61,38}},
 [10]={LEADER_TRAJAN={30,22},LEADER_SULEIMAN={17,21},LEADER_SHAKA={25,9},LEADER_ELEANOR_FRANCE={30,35},LEADER_WILHELMINA={45,18},LEADER_SEONDEOK={61,26}},
}
local n=MapConfiguration.GetValue("RANDOM_SEED")%100
local starts=sites[n]
local minors={{7,12},{9,26},{11,35},{18,10},{41,39},{44,9},{59,9},{68,28},{68,15}}
if n==4 then minors[4]={15,20} end
if n==8 then minors[5]={42,29} end
if n==9 then minors[5]={22,33} end
if n==10 then minors[4]={13,6}; minors[5]={45,37} end
local function at(x,y) return Map.GetPlot(x,y) end
local function dist(x,y,a,b) return Map.GetPlotDistance(x,y,a,b) end
local function roll() return TerrainBuilder.GetRandomNumber(1000,"Arena")/1000 end
local function land(x,y)
 if n==4 then
  if y<=18 and (x<27 or x>39 or y<8) and x>=18 and x<=51 then return false end
  if x>=51 and x<=53 and y<=25 then return false end
  if y>=8 and y<=24 and x>=27 and x<=39 then return true end
 end
 if n==5 and x>=13 and x<=20 and y>=21 and y<=23 then return false end
 if n==6 and x>=38 and x<=52 and y>=25 and y<=27 then return false end
 if n==8 and y>=39 and x>=29 and x<=49 or n==8 and y==38 and x>32 and x<39 then return false end
 if n==9 and x==34 and y==21 then return false end
 if n==9 and x>=35 and x<=52 and y>=20 and y<=22 then return false end
 if n==10 and x>=30 and x<=51 and y>=14 and y<=17 then return false end
 if x>=51 and x<=53 then return false end
 for _,v in pairs(starts) do if dist(x,y,v[1],v[2])<=3 then return true end end
 for _,v in ipairs(minors) do if dist(x,y,v[1],v[2])<=2 then return true end end
 if x<2 or x>71 or y<2 or y>43 then return false end
 if x>=17 and x<=48 and y>=8 and y<=39 then return true end
 local v=x<51 and ((x-28)/27)^2+((y-23)/22)^2 or ((x-62)/9)^2+((y-23)/21)^2
 return v<0.79+0.4*roll()
end
local function makeTerrain(x,y)
 local h=roll()
 local b=roll()<0.47 and "PLAINS" or "GRASS"
 if y<=4 or y>=41 then b="SNOW" elseif y<8 or y>=36 then b="TUNDRA"
 elseif y>=13 and y<=19 and (x<=16 or x>58) then b="DESERT" end
 local mountain=h<0.075 or (x==47 and y>26 and y<=35 and y~=31 and n==3)
 for _,v in pairs(starts) do if dist(x,y,v[1],v[2])<=2 then mountain=false end end
 for _,v in ipairs(minors) do if dist(x,y,v[1],v[2])<=1 then mountain=false end end
 if n==4 and x>=27 and x<=39 and (y==17 or y==18) then mountain=x~=33 end
 if n==5 and dist(x,y,32,22)<=8 then
  if y>22 or x>33 then b="DESERT" end
  mountain=false
 end
 if n==6 then
  local d=dist(x,y,32,20)
  if d<=2 then mountain=d==2 and not (x==32 and y==22) end
 end
 if n==7 and dist(x,y,32,22)<=7 then mountain=false end
 if n==9 then local d=dist(x,y,32,22); if d<=3 then mountain=d==1 or d==2 end end
 if n==10 and x>13 and x<48 and y>7 and y<38 then mountain=false end
 return GameInfo.Terrains["TERRAIN_"..b..(mountain and "_MOUNTAIN" or (h<0.35 and "_HILLS" or ""))].Index
end
local function clear(p)
 ResourceBuilder.SetResourceType(p,-1)
 TerrainBuilder.SetFeatureType(p,-1)
end
local function set(x,y,t,r,f)
 local p=at(x,y)
 clear(p)
 TerrainBuilder.SetTerrainType(p,GameInfo.Terrains["TERRAIN_"..t].Index)
 if f then TerrainBuilder.SetFeatureType(p,GameInfo.Features["FEATURE_"..f].Index) end
 if r then ResourceBuilder.SetResourceType(p,GameInfo.Resources["RESOURCE_"..r].Index,1) end
end
local function river(x,y,len,id)
 for dy=0,len-1 do
  local p=at(x,y+dy)
  TerrainBuilder.SetWOfRiver(p,true,FlowDirectionTypes.FLOWDIRECTION_NORTH,id)
  if dy<len-1 then
   if (y+dy)%2==0 then TerrainBuilder.SetNEOfRiver(at(x,y+dy+1),true,FlowDirectionTypes.FLOWDIRECTION_NORTHWEST,id)
   else TerrainBuilder.SetNWOfRiver(at(x+1,y+dy+1),true,FlowDirectionTypes.FLOWDIRECTION_NORTHEAST,id) end
  end
 end
end
local camps={{33,28},{40,22},{33,16}}
local function stage()
 for _,v in pairs(starts) do set(v[1],v[2],v[2]>=36 and "TUNDRA_HILLS" or "PLAINS_HILLS") end
 for _,v in ipairs(minors) do set(v[1],v[2],"GRASS") end
 if n==3 then
  for x=26,34 do set(x,22,"GRASS") end
  for y=16,28 do if y~=22 then set(33,y,"PLAINS") end end
  set(34,28,"GRASS","HORSES")
  for x=35,40 do set(x,22,"PLAINS_HILLS",nil,x<40 and "FOREST" or nil) end
  for x=30,36 do
   TerrainBuilder.SetNEOfRiver(at(x,18),true,FlowDirectionTypes.FLOWDIRECTION_NORTHWEST,700)
   TerrainBuilder.SetNWOfRiver(at(x,18),true,FlowDirectionTypes.FLOWDIRECTION_SOUTHWEST,700)
   if x~=33 then set(x,18,"PLAINS_MOUNTAIN") end
  end
  set(33,18,"PLAINS")
  river(32,21,4,701)
 elseif n==4 then
  for x=27,39 do for y=17,18 do set(x,y,x==33 and "PLAINS" or "PLAINS_MOUNTAIN") end end
  for y=13,25 do set(33,y,"GRASS") end
  set(34,16,"PLAINS_HILLS"); set(33,16,"GRASS_HILLS")
  set(32,19,"GRASS","HORSES"); set(29,12,"GRASS"); set(38,12,"PLAINS")
  river(32,9,6,701); river(25,36,5,702)
 elseif n==5 then
  for x=22,46 do set(x,22,x>33 and "DESERT" or "PLAINS") end
  set(31,23,"DESERT"); set(32,23,"DESERT"); set(33,22,"DESERT_HILLS","SILVER")
  set(31,21,"GRASS"); set(32,21,"PLAINS","WHEAT"); set(31,22,"PLAINS","SALT")
  set(34,23,"DESERT","SILVER"); set(33,24,"DESERT","SALT")
  river(32,21,3,701); river(39,25,6,702); river(21,19,5,703); river(61,26,6,704)
  set(46,23,"PLAINS","HORSES")
 elseif n==6 then
  for x=30,34 do for y=18,22 do if dist(x,y,32,20)==2 then set(x,y,"GRASS_MOUNTAIN") end end end
  set(32,20,"PLAINS_HILLS"); set(31,20,"GRASS","CATTLE"); set(33,20,"PLAINS_HILLS","GYPSUM")
  set(31,19,"PLAINS","WHEAT"); set(32,19,"GRASS_HILLS",nil,"FOREST")
  set(31,21,"PLAINS","MERCURY"); set(32,21,"GRASS")
  for y=22,24 do set(32,y,"PLAINS") end
  for x=22,37 do set(x,24,x>33 and "DESERT" or "GRASS") end
  set(30,24,"GRASS","HORSES"); set(28,24,"PLAINS","WHEAT")
  river(32,19,3,701); river(29,23,5,702); river(21,22,8,703); river(34,5,9,704); river(43,21,4,705)
 elseif n==7 then
  for x=20,41 do set(x,22,"PLAINS") end
  for y=10,31 do set(32,y,y<22 and "PLAINS" or "GRASS") end
  set(37,27,"GRASS","HORSES"); set(38,26,"PLAINS","HORSES")
  set(25,15,"PLAINS_HILLS","IRON"); set(26,16,"GRASS_HILLS","IRON")
  river(32,18,9,701)
 elseif n==8 then
  for x=32,52 do set(x,39,"COAST") end
  for y=34,38 do set(52,y,"COAST") end
  set(33,38,"COAST","FISH"); set(31,38,"TUNDRA_HILLS",nil,"FOREST")
  set(30,39,"SNOW"); set(31,39,"SNOW"); set(32,38,"TUNDRA")
  for y=32,37 do set(32,y,y>=35 and "TUNDRA" or "GRASS") end
  set(31,36,"TUNDRA_HILLS",nil,"FOREST"); set(31,33,"PLAINS","WHEAT")
  river(32,29,5,701); river(30,34,3,702)
  for x=16,22 do if x~=19 then set(x,18,"PLAINS",nil,"JUNGLE") end end
 elseif n==9 then
  for x=30,34 do for y=20,24 do local d=dist(x,y,32,22); if d>0 and d<=2 then set(x,y,"GRASS_MOUNTAIN") end end end
  set(29,22,"GRASS","CATTLE"); set(30,25,"GRASS"); set(33,25,"PLAINS")
  set(35,22,"COAST","FISH"); set(34,21,"COAST"); set(35,21,"COAST"); set(36,21,"COAST")
 elseif n==10 then
  for _,v in ipairs({{30,22},{30,18},{24,22},{27,28},{33,28},{40,26},{17,21},{21,16},{25,9},{27,13},{30,35},{28,32},{34,32},{45,18},{61,26},{61,20}}) do set(v[1],v[2],"PLAINS") end
  for _,v in ipairs({{30,23},{31,35},{29,32},{35,32},{62,26},{62,20}}) do set(v[1],v[2],"PLAINS") end
  set(60,26,"GRASS_HILLS")
  set(25,22,"PLAINS_HILLS"); set(31,17,"COAST"); set(46,18,"PLAINS","SALT")
  river(30,19,6,701)
 end
end
function GenerateMap()
 local w,h=Map.GetGridSize()
 assert(w==74 and h==46, "Arena needs MAPSIZE_SMALL")
 print("S1: geography",w,h)
 local coast=GameInfo.Terrains.TERRAIN_COAST.Index
 local ocean=GameInfo.Terrains.TERRAIN_OCEAN.Index
 for y=0,h-1 do
  for x=0,w-1 do
   TerrainBuilder.SetTerrainType(at(x,y),land(x,y) and makeTerrain(x,y) or ocean)
  end
 end
 for y=0,h-1 do
  for x=0,w-1 do
   local p=at(x,y)
   if p:IsWater() then
    local shallow=false
    for k=0,5 do
     local q=Map.GetAdjacentPlot(x,y,k)
     if q and not q:IsWater() then shallow=true end
    end
    if shallow then TerrainBuilder.SetTerrainType(p,coast) end
   end
  end
 end
 AreaBuilder.Recalculate()
 TerrainBuilder.StampContinents()
 AreaBuilder.Recalculate()
 AddRivers()
 local gen=FeatureGenerator.Create({rainfall=2})
 gen:AddFeatures(true,true)
 TerrainBuilder.AnalyzeChokepoints()
 NaturalWonderGenerator.Create({numberToPlace=GameInfo.Maps[Map.GetMapSize()].NumNaturalWonders})
 gen:AddFeaturesFromContinents()
 MarkCoastalLowlands()
 ResourceGenerator.Create({resources=2,START_CONFIG=2})
 stage(); AreaBuilder.Recalculate(); TerrainBuilder.AnalyzeChokepoints()
 for _,id in ipairs(PlayerManager.GetAliveMajorIDs()) do
  local leader=PlayerConfigurations[id]:GetLeaderTypeName()
  local v=assert(starts[leader],"Unexpected leader "..tostring(leader))
  local p=at(v[1],v[2])
  clear(p)
  Players[id]:SetStartingPlot(p)
  print("S02: major",id,leader,v[1],v[2])
 end
 for i,id in ipairs(PlayerManager.GetAliveMinorIDs()) do
  local v=assert(minors[i],"Use nine city-states")
  local p=at(v[1],v[2])
  clear(p)
  Players[id]:SetStartingPlot(p)
 end
 AddGoodies(w,h)
 if n==3 then
  for _,v in ipairs(camps) do
   ImprovementBuilder.SetImprovementType(at(v[1],v[2]),GameInfo.Improvements.IMPROVEMENT_BARBARIAN_CAMP.Index,63)
  end
 end
end
