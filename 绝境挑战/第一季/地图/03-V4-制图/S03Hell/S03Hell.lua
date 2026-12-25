-- 第三关地狱版。沿用本季 S1Cast 的原生地貌、河流和资源生成流程。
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


local starts={
 LEADER_TRAJAN={33,22}, LEADER_MONTEZUMA={23,22}, LEADER_GENGHIS_KHAN={31,34},
 LEADER_ALEXANDER={24,13}, LEADER_SHAKA={36,10}, LEADER_HARDRADA={47,23}
}
local minors={{7,12},{9,26},{11,35},{18,8},{42,39},{49,9},{59,12},{67,29},{68,17}}
local camps={{33,26},{37,22},{33,18},{29,22},{41,22}}
local function at(x,y) return Map.GetPlot(x,y) end
local function dist(x,y,a,b) return Map.GetPlotDistance(x,y,a,b) end
local function roll() return TerrainBuilder.GetRandomNumber(1000,"Arena")/1000 end

-- 北南贯通的海峡，最窄处仍有远洋。挪威的大陆与罗马的东门隔海相对。
local function land(x,y)
 if x>=42 and x<=46 and y>=12 and y<=37 then return false end
 if y<=1 or y>=44 or x<2 or x>71 then return false end
 for _,v in pairs(starts) do if dist(x,y,v[1],v[2])<=3 then return true end end
 for _,v in ipairs(minors) do if dist(x,y,v[1],v[2])<=2 then return true end end
 if x>=15 and x<=55 and y>=8 and y<=38 then return true end
 return ((x-36)/35)^2+((y-23)/22)^2 < 0.85+0.32*roll()
end

-- 内圈留两圈耕地。三至五环的每条峡谷只有一格宽，四环正中是部落。
local function basin(x,y)
 local d=dist(x,y,33,22)
 if d<=2 then return "PLAINS" end
 if d<=5 then
  if x~=33 and y~=22 then return "DESERT_MOUNTAIN" end
  return "PLAINS"
 end
 if d<=8 then return "DESERT" end
end

local function makeTerrain(x,y)
 local fixed=basin(x,y)
 if fixed then return GameInfo.Terrains["TERRAIN_"..fixed].Index end
 local h=roll()
 local b=roll()<0.47 and "PLAINS" or "GRASS"
 if y<=4 or y>=41 then b="SNOW" elseif y<8 or y>=37 then b="TUNDRA" end
 local mountain=h<0.065
 for _,v in pairs(starts) do if dist(x,y,v[1],v[2])<=2 then mountain=false end end
 for _,v in ipairs(minors) do if dist(x,y,v[1],v[2])<=1 then mountain=false end end
 return GameInfo.Terrains["TERRAIN_"..b..(mountain and "_MOUNTAIN" or (h<0.32 and "_HILLS" or ""))].Index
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

local function stage()
 -- 清空八环内随机资源，防止首都绕过营地取得马、铁或大片可砍森林。
 for y=14,30 do for x=25,41 do
  local t=basin(x,y)
  if t then set(x,y,t) end
 end end
 for _,v in pairs(starts) do set(v[1],v[2],"PLAINS_HILLS") end
 for _,v in ipairs(minors) do set(v[1],v[2],"GRASS") end
 set(33,22,"PLAINS")
 set(32,22,"GRASS"); set(32,23,"GRASS","RICE")
 set(34,22,"PLAINS_HILLS",nil,"FOREST"); set(33,21,"GRASS_HILLS")
 set(33,20,"PLAINS","WHEAT"); set(31,22,"GRASS")
 river(32,21,3,701)
 -- 营外各有不同的生存条件，西粮、北马、南铁、东港。
 for x=23,27 do set(x,22,"GRASS") end
 set(27,23,"PLAINS","WHEAT"); set(26,21,"PLAINS_HILLS","GYPSUM")
 set(26,22,"GRASS","CATTLE"); river(26,21,4,702)
 for y=28,33 do set(33,y,"PLAINS") end
 set(33,27,"PLAINS","HORSES"); set(32,28,"GRASS","HORSES")
 set(31,33,"GRASS","HORSES"); set(33,29,"PLAINS","WHEAT")
 for y=11,16 do set(33,y,"PLAINS") end
 set(33,17,"PLAINS_HILLS","IRON"); set(32,16,"GRASS_HILLS","IRON")
 set(34,15,"GRASS","CATTLE"); set(24,14,"PLAINS_HILLS","IRON")
 for x=39,41 do set(x,22,"PLAINS") end
 set(40,21,"GRASS_HILLS"); set(41,23,"GRASS")
 set(42,22,"COAST","FISH"); set(42,23,"COAST"); set(42,24,"COAST","CRABS")
 set(46,23,"COAST","FISH"); set(46,22,"COAST")
 set(22,23,"PLAINS_HILLS","SILVER"); set(23,21,"GRASS","CATTLE")
 set(36,11,"GRASS","CATTLE"); set(35,11,"PLAINS_HILLS","IRON")
 river(22,21,4,703); river(30,33,4,704)
 river(23,12,4,705); river(35,9,4,706); river(47,22,4,707)
end
function GenerateMap()
 local w,h=Map.GetGridSize()
 assert(w==74 and h==46, "Arena needs MAPSIZE_SMALL")
 print("S03V4: geography",w,h)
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
  print("S03V4: major",id,leader,v[1],v[2])
 end
 for i,id in ipairs(PlayerManager.GetAliveMinorIDs()) do
  local v=assert(minors[i],"Use nine city-states")
  local p=at(v[1],v[2])
  clear(p)
  Players[id]:SetStartingPlot(p)
 end

 AddGoodies(w,h)
 for y=14,30 do for x=25,41 do
  local p=at(x,y)
  if basin(x,y) and p:GetImprovementType()>=0 then ImprovementBuilder.SetImprovementType(p,-1,-1) end
 end end
 for _,v in ipairs(camps) do
  ImprovementBuilder.SetImprovementType(at(v[1],v[2]),GameInfo.Improvements.IMPROVEMENT_BARBARIAN_CAMP.Index,63)
 end
end
