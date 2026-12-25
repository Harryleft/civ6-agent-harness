-- 仅在制图局第 1 回合执行一次。每行是营地、部落类型、侦察位置、巡逻位置。
local sites={
 {33,26,"CAVALRY",33,23,33,25},
 {37,22,"MELEE",34,22,36,22},
 {33,18,"MELEE",33,20,33,19},
 {29,22,"MELEE",31,22,28,22},
 {41,22,"MELEE",39,22,40,21},
}
assert(Game.GetCurrentGameTurn()==1 and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260434)
assert(Players[0]:GetCities():GetCount()==0 and Players[0]:GetUnits():GetCount()==2)
local barb=Players[63]:GetUnits()
local b=Game.GetBarbarianManager()
local function units()
 local t={}
 for _,u in barb:Members() do t[#t+1]=u end
 return t
end
local scout=GameInfo.Units.UNIT_SCOUT.Index
local old=units()
assert(#old==#sites)
local expected={}
for _,v in ipairs(sites) do
 local p=Map.GetPlot(v[1],v[2])
 assert(p:GetImprovementType()==GameInfo.Improvements.IMPROVEMENT_BARBARIAN_CAMP.Index)
 expected[p:GetIndex()]=true
end
for _,u in ipairs(old) do
 local i=Map.GetPlot(u:GetX(),u:GetY()):GetIndex()
 assert(u:GetType()==scout and expected[i])
 expected[i]=nil
end
for _,u in ipairs(old) do UnitManager.Kill(u) end
for _,v in ipairs(sites) do
 local p=Map.GetPlot(v[1],v[2])
 ImprovementBuilder.SetImprovementType(p,-1,-1)
 local id=b:CreateTribeOfType(GameInfo.BarbarianTribes["TRIBE_"..v[3]].Index,p:GetIndex())
 assert(type(id)=="number" and id>=0)
 v.tribe=id
 print("tribe",id,v[1],v[2],v[3])
end
local scouts=units()
assert(#scouts==#sites)
for _,v in ipairs(sites) do
 local found
 for _,u in ipairs(scouts) do
  if u:GetType()==scout and u:GetX()==v[1] and u:GetY()==v[2] then found=u end
 end
 assert(found,"未找到对应营地的侦察兵")
 UnitManager.PlaceUnit(found,v[4],v[5])
 UnitManager.RestoreMovement(found)
 assert(found:GetX()==v[4] and found:GetY()==v[5])
 print("scout",found:GetID(),v[4],v[5])
end
for _,v in ipairs(sites) do
 local kind=v[3]=="CAVALRY" and "CLASS_LIGHT_CAVALRY" or "CLASS_MELEE"
 b:CreateTribeUnits(v.tribe,kind,1,Map.GetPlot(v[6],v[7]):GetIndex(),1)
end
assert(#units()==10)
for _,v in ipairs(sites) do
 local u=UnitManager.InitUnit(63,GameInfo.Units.UNIT_SPEARMAN.Index,v[1],v[2])
 assert(u and u:GetX()==v[1] and u:GetY()==v[2])
 print("guard",u:GetID(),u:GetX(),u:GetY())
end
assert(#units()==15)
