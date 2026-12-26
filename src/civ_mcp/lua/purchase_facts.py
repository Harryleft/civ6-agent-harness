LUA_TRADER_CAPACITY = r'''
local function traderCapacity(owner)
 local ok,count,cap=pcall(function()
  local n,seen=0,{}
  for _,u in Players[owner]:GetUnits():Members() do
   local id,idx=u:GetID(),u:GetType()
   assert(u:GetOwner()==owner and type(id)=="number" and id>=0 and id%1==0 and not seen[id])
   seen[id]=true
   local def=GameInfo.Units[idx]
   assert(type(idx)=="number" and idx>=0 and idx%1==0 and def.Index==idx)
   local kind=def.UnitType
   assert(type(kind)=="string" and kind:match("^UNIT_[A-Z0-9_]+$"))
   if kind=="UNIT_TRADER" then n=n+1 end
  end
  return n,Players[owner]:GetTrade():GetOutgoingRouteCapacity()
 end)
 if ok and type(cap)=="number" and cap>=0 and cap<math.huge and cap%1==0 then
  return {count=count,limit=cap,full=count>=cap}
 end
 return {}
end
'''

LUA_PURCHASE_FACTS = LUA_TRADER_CAPACITY + r'''
local function purchaseNumber(v) return type(v)=="number" and v==v and math.abs(v)<math.huge end
local function purchaseFacts(city,kind,item,currency,withVis,capacity,formation)
 local q={currency=currency,reasons={}}
 local function addR(v,localized)
  table.insert(q.reasons,tostring(v))
  if not localized and not q.reason then q.reason=v:match("^[A-Z_]+") end
 end
 local yr=GameInfo.Yields[currency];if not yr then addR("CURRENCY_UNAVAILABLE");return q end
 q.params={[CityCommandTypes.PARAM_YIELD_TYPE]=yr.Index}
 if kind=="UNIT" then
  q.formation=formation or MilitaryFormationTypes.STANDARD_MILITARY_FORMATION
  if q.formation==nil then addR("FORMATION_UNAVAILABLE");return q end
  q.params[CityCommandTypes.PARAM_UNIT_TYPE],q.params[CityCommandTypes.PARAM_MILITARY_FORMATION_TYPE]=item.Hash,q.formation
 else q.params[CityCommandTypes.PARAM_BUILDING_TYPE]=item.Hash end
 if currency=="YIELD_GOLD" or item.PurchaseYield==currency then q.currency_enabled=item.PurchaseYield==currency
 else
  local ok,en=pcall(function() local g=city:GetGold()
   if kind=="UNIT" then return g:IsUnitFaithPurchaseEnabled(item.Hash) end
   return g:IsBuildingFaithPurchaseEnabled(item.Hash)
  end)
  if ok and type(en)=="boolean" then q.currency_enabled=en end
 end
 if q.currency_enabled==false then q.visible,q.can_purchase=false,false;addR("CURRENCY_NOT_SUPPORTED")
 elseif q.currency_enabled==nil then addR("CURRENCY_ELIGIBILITY_UNAVAILABLE")
 else
  if withVis then
   local ok,v=pcall(CityManager.CanStartCommand,city,CityCommandTypes.PURCHASE,true,q.params,false)
   if ok and type(v)=="boolean" then q.visible=v end
  end
  local ok,al,res=pcall(CityManager.CanStartCommand,city,CityCommandTypes.PURCHASE,false,q.params,true)
  if ok and type(al)=="boolean" then q.can_purchase=al else addR("ELIGIBILITY_UNAVAILABLE") end
  if q.can_purchase==false and type(res)=="table" then
   local rs=CityCommandResults and res[CityCommandResults.FAILURE_REASONS]
   if type(rs)=="table" then for _,k in ipairs(rs) do local tr,tx=pcall(Locale.Lookup,k);addR(tr and tx~=k and (tostring(k)..": "..tostring(tx)) or k,true) end end
  end
  if q.visible==false and q.can_purchase~=true then addR("NOT_OFFERED")
  else
   local ok2,c=pcall(function() local g=city:GetGold()
   if kind=="UNIT" then return g:GetPurchaseCost(yr.Index,item.Hash,q.formation) end
   return g:GetPurchaseCost(yr.Index,item.Hash)
  end)
   if ok2 and purchaseNumber(c) and c>=0 then q.cost=c else addR("PRICE_UNAVAILABLE") end
  end
 end
 local okB,bal=pcall(function() local p=Players[city:GetOwner()]
   if currency=="YIELD_FAITH" then return p:GetReligion():GetFaithBalance() end
   return p:GetTreasury():GetGoldBalance()
  end)
 if okB and purchaseNumber(bal) then q.balance=bal else addR("BALANCE_UNAVAILABLE") end
 if q.cost~=nil and q.balance~=nil and q.balance<q.cost then q.can_purchase=false;addR("INSUFFICIENT_BALANCE") end
 if kind=="BUILDING" then
  local okP,pr=pcall(function() return city:GetBuildings():HasBuilding(item.Index) end)
  if okP and pr==true then q.can_purchase=false;addR("BUILDING_ALREADY_PRESENT")
  elseif not okP or pr~=false then if q.can_purchase==true then q.can_purchase=nil end;addR("BUILDING_PRESENCE_UNAVAILABLE") end
 elseif item.UnitType=="UNIT_TRADER" then
  local slots=capacity or traderCapacity(city:GetOwner())
  if slots.full then
   q.can_purchase=false;addR("TRADER_CAPACITY_REACHED ("..slots.count.."/"..slots.limit..")")
  elseif slots.full==nil then
   if q.can_purchase==true then q.can_purchase=nil end
   addR("TRADER_CAPACITY_UNAVAILABLE")
  end
 end
 if q.can_purchase==false and q.currency_enabled==true and kind=="UNIT" then
  pcall(function()
   local miss,seen,known,anyP={},0,true,false
   for row in GameInfo.Unit_BuildingPrereqs() do if row.Unit==item.UnitType then
    local b=GameInfo.Buildings[row.PrereqBuilding];local pr=b and city:GetBuildings():HasBuilding(b.Index);seen=seen+1
    if pr==true then anyP=true elseif pr==false then table.insert(miss,row.PrereqBuilding) else known=false end
   end end
   if seen>0 and known and not anyP then addR("PREREQUISITE_BUILDINGS_ABSENT: "..table.concat(miss,", ")) end
  end)
  if item.RequiresInquisition==1 or item.RequiresInquisition==true then
   pcall(function() if Players[city:GetOwner()]:GetReligion():HasLaunchedInquisition()==false then addR("INQUISITION_NOT_LAUNCHED") end end)
  end
 end
 if q.can_purchase==true and (q.cost==nil or q.balance==nil) then q.can_purchase=nil end
 if q.can_purchase==false and #q.reasons==0 then addR("NATIVE_PURCHASE_REFUSED_NO_REASON") end
 return q
end
local function purchaseEscape(v) return (tostring(v):gsub("%%","%%25"):gsub("|","%%7C"):gsub(";","%%3B"):gsub("\n","%%0A"):gsub("\r","%%0D")) end
local function printPurchase(kind,name,q)
 local rs={};for _,v in ipairs(q.reasons) do table.insert(rs,purchaseEscape(v)) end
 print("PURCHASE|"..kind.."|"..name.."|"..q.currency.."|"..tostring(q.cost).."|"..tostring(q.balance).."|"..tostring(q.can_purchase).."|"..tostring(q.visible).."|"..table.concat(rs,";"))
end
'''
