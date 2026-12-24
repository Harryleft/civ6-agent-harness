assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410)
local function place(id,t,x,y)
 local p=Map.GetPlot(x,y)
 assert(not p:IsWater() and not p:IsImpassable())
 local unit=UnitManager.InitUnit(id,GameInfo.Units["UNIT_"..t].Index,x,y)
 print("army",id,t,unit and unit:GetX(),unit and unit:GetY())
end
for _,v in ipairs({{24,22},{31,18},{40,26},{28,20}}) do place(0,"LINE_INFANTRY",v[1],v[2]) end
for _,v in ipairs({{25,23},{30,19}}) do place(0,"FIELD_CANNON",v[1],v[2]) end
for _,v in ipairs({{1,21,22},{2,28,15}}) do
 local id,x,y=v[1],v[2],v[3]
 place(id,"BOMBARD",x,y);place(id,"LINE_INFANTRY",x+1,id==1 and y or y+1)
end
for _,u in Players[0]:GetUnits():Members() do
 if u:GetX()==30 and u:GetY()==22 then
  local t=GameInfo.Units[u:GetType()].UnitType
  if t=="UNIT_PIKE_AND_SHOT" then UnitManager.PlaceUnit(u,31,22)
  elseif t=="UNIT_BUILDER" then UnitManager.PlaceUnit(u,30,23) end
 end
end
