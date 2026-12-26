"""Non-city defenses such as encampments have their own combat component."""

LUA_DISTRICT_TARGET = """
local function districtPillaged(d)
 local plot=Map.GetPlot(d:GetX(),d:GetY())
 local city=Cities.GetPlotPurchaseCity(plot)
 assert(city and city:GetOwner()==d:GetOwner(),"DISTRICT_CITY_UNKNOWN")
 return city:GetDistricts():IsPillaged(d:GetType(),plot:GetIndex())
end
local function combatDistrictAt(x,y,after)
 if not CityManager.GetDistrictAt then return nil end
 local d=CityManager.GetDistrictAt(x,y)
 if not d then return nil end
 assert(d:GetX()==x and d:GetY()==y,"DISTRICT_POSITION_CHANGED")
 local info=GameInfo.Districts[d:GetType()]
 assert(info and type(info.DistrictType)=="string" and info.DistrictType:match("^DISTRICT_[A-Z0-9_]+$") and info.DistrictType~="DISTRICT_CITY_CENTER","DISTRICT_TYPE_UNKNOWN")
 -- A defeated district can lose its defense. Keep it available for readback only.
 if not after then
  local strength=d:GetDefenseStrength()
  assert(type(strength)=="number" and strength>=0 and strength<math.huge,"DISTRICT_STRENGTH_UNKNOWN")
  if strength==0 then return nil end
  assert(d:IsComplete()==true and districtPillaged(d)==false,"DISTRICT_UNAVAILABLE")
 end
 return d
end
local function districtPools(d)
 local function hp(k)
  local m,v=d:GetMaxDamage(k),d:GetDamage(k)
  assert(type(m)=="number" and type(v)=="number" and m<math.huge and v>=0 and v<=m and m%1==0 and v%1==0,"DISTRICT_HP_UNKNOWN")
  return m-v
 end
 return hp(DefenseTypes.DISTRICT_OUTER),hp(DefenseTypes.DISTRICT_GARRISON)
end
"""
