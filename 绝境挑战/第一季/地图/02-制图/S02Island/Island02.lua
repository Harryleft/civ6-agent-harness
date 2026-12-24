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

local starts = {
 LEADER_QIN={34,23}, LEADER_HARDRADA={23,30}, LEADER_GITARJA={59,22},
 LEADER_JOAO_III={18,13}, LEADER_VICTORIA={54,36}, LEADER_SEONDEOK={63,10}
}
local minors={{6,9},{10,22},{9,36},{20,39},{49,8},{49,28},{66,34},{69,18},{35,39}}
-- Irregular shores are clipped around the two open-ocean channels.
local lobes={
 {11,22,11,18},{12,10,9,7},{13,34,10,8},{21,37,5,5},{19,29,6,4},
 {21,21,5,5},{20,11,5,4},{7,25,6,6},
 {54,36,8,6},{61,39,6,4},{67,34,4,5},{49,28,4,3},{47,22,3,3},
 {51,18,3,3},{45,15,2,2},{59,22,5,5},{60,28,3,2},{68,19,4,3},
 {61,10,11,6},{64,7,6,4},{49,8,5,4},{35,39,4,3},{33,7,4,3}
}
local function at(x,y) return Map.GetPlot(x,y) end
local function dist(x,y,a,b) return Map.GetPlotDistance(x,y,a,b) end
local function roll() return TerrainBuilder.GetRandomNumber(1000, "Castaway") / 1000 end
local function land(x,y)
 local d=dist(x,y,34,23)
 if (x==47 and (y==22 or y==23)) or x==48 and y==21 then return true end
 if d<8 then return d==0 end
 -- Carve navigable bays before protecting the surrounding land starts.
 if y==30 and x>=24 and x<=29 or y==31 and x>=23 and x<=28 then return false end
 if y==13 and x>=19 and x<=27 or y==14 and x>=18 and x<=27 or y==15 and x>=21 and x<=26 then return false end
 if y==22 and x>=53 and x<=58 or y==21 and x>=53 and x<=59 then return false end
 if x==54 and y>=29 and y<=35 or x==55 and y>=30 and y<=34 then return false end
 if y==30 and x>=44 and x<=56 or y==31 and x>=44 and x<=55 then return false end
 if x>=44 and x<=55 and (y==25 or y==19 or y==12) then return false end
 if x>=53 and x<=55 and y>=12 and y<=29 then return false end
 if y>=15 and y<=16 and x>=54 and x<=71 then return false end
 if x>=58 and x<=66 and y==26 then return false end
 -- Dry west cape is closer than the eastern landing, even through the wrap.
 if x<=26 and x>=22 and y>=21 and y<=23 then return true end
 if x>=38 and x<=45 and y>=11 and y<=32 then return false end

 for _,p in pairs(starts) do
  if p[1]~=34 and dist(x,y,p[1],p[2])<=2 then return true end
 end
 for _,p in ipairs(minors) do if dist(x,y,p[1],p[2])<=1 then return true end end
 if x<2 or x>71 or y<2 or y>43 then return false end
 if x>=27 and x<=43 and y>=12 and y<=32 then return false end
 if x>=4 and x<=9 and y>=16 and y<=18 then return false end
 if y==27 and x<=12 then return false end
 if y==35 and x<=7 then return false end
 local score=1000
 for _,v in ipairs(lobes) do
  score=math.min(score,((x-v[1])/v[3])^2+((y-v[2])/v[4])^2)
 end
 return score<0.77+roll()*0.46
end
local function makeTerrain(x,y)
 if x==47 and y==22 or x==48 and y==21 then return GameInfo.Terrains.TERRAIN_GRASS.Index end
 if x==47 and y==23 then return GameInfo.Terrains.TERRAIN_PLAINS.Index end
 local latitude=math.min(y,45-y)
 local base="GRASS"
 if latitude<4 then base="SNOW"
 elseif latitude<7 then base="TUNDRA"
 elseif (x<=14 and y>=14 and y<=19) or (x>59 and y>25 and y<31) then base="DESERT"
 elseif roll()<0.46 then base="PLAINS" end
 local h=roll()
 if h<0.095 then base=base.."_MOUNTAIN"
 elseif h<0.41 then base=base.."_HILLS" end
 for _,v in pairs(starts) do
  if dist(x,y,v[1],v[2])<=2 and h<0.44 then base="GRASS_HILLS" end
  if x==v[1] and y==v[2] then base="PLAINS_HILLS" end
 end
 for _,v in ipairs(minors) do if x==v[1] and y==v[2] then base="GRASS" end end
 return GameInfo.Terrains["TERRAIN_"..base].Index
end
local function clear(p)
 ResourceBuilder.SetResourceType(p,-1)
 TerrainBuilder.SetFeatureType(p,-1)
end
local function place(x,y,name)
 local p=at(x,y)
 clear(p)
 if name=="REEF" then TerrainBuilder.SetFeatureType(p, GameInfo.Features.FEATURE_REEF.Index)
 else ResourceBuilder.SetResourceType(p,GameInfo.Resources["RESOURCE_"..name].Index,1) end
end
function GenerateMap()
 local w,h=Map.GetGridSize()
 assert(w==74 and h==46, "Castaway needs MAPSIZE_SMALL")
 print("S02: geography",w,h)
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
    local shallow=dist(x,y,34,23)<=3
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
 print("S02: resources")
 for x=31,37 do for y=20,26 do
  if dist(x,y,34,23)<=3 then clear(at(x,y)) end
 end end
 -- A small resource-rich chain east of the ocean gap.
 -- Rainfall can change a tile after initial placement. Keep bonuses legal.
 for _,v in ipairs({{47,22,"GRASS"},{48,21,"GRASS"},{47,23,"PLAINS"}}) do
  local tile=at(v[1],v[2])
  clear(tile)
  TerrainBuilder.SetTerrainType(tile,GameInfo.Terrains["TERRAIN_"..v[3]].Index)
 end
 place(47,22,"STONE")
 place(48,21,"CATTLE")
 place(47,23,"WHEAT")
 place(33,23,"WHALES")
 place(35,23,"FISH")
 place(35,24,"REEF")
 place(36,23,"REEF")
 place(33,22,"REEF")
 place(34,25,"FISH")
 place(36,22,"CRABS")
 place(32,24,"REEF")
 -- Leave the southern nearshore empty for a harbor and a ship launch.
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
 print("S02: ready")
end
