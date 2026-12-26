import re


def parse_resource_cost(text, *, upkeep=False):
    if not text:
        return None
    fields = text.split(":")
    if (len(fields) != (2 if upkeep else 3) or not re.fullmatch(r"RESOURCE_[A-Z0-9_]+", fields[0])
            or any(x != "?" and not re.fullmatch(r"[0-9]+", x) for x in fields[1:])):
        raise ValueError("Malformed strategic resource quote")
    keys = ("amount",) if upkeep else ("amount", "available")
    return dict(resource=fields[0], **{k: None if v == "?" else int(v) for k, v in zip(keys, fields[1:])})


LUA_BASE_UNIT_UPKEEP = r"""
local function baseUnitUpkeep(row)
 if not row then return nil end
 local n,k=row.ResourceMaintenanceAmount,row.ResourceMaintenanceType
 if integer(n) and n>0 and type(k)=="string" and k:match("^RESOURCE_[A-Z0-9_]+$") then
  return k..":"..n
 end
end
"""


LUA_UNIT_MATERIALS = LUA_BASE_UNIT_UPKEEP + r"""
local upkeepByUnit={}
if GameInfo.Units_XP2 then
 for row in GameInfo.Units_XP2() do
  local upkeep=baseUnitUpkeep(row)
  if upkeep then upkeepByUnit[row.UnitType]=upkeep end
 end
end
local function unitMaterials(item)
 local resource,upkeep=item.StrategicResource,upkeepByUnit[item.UnitType] or ""
 local term=""
 if resource~=nil and resource~="" then
  assert(type(resource)=="string" and resource:match("^RESOURCE_[A-Z0-9_]+$"),"Invalid unit resource")
  local ok,cost,stock=pcall(function()
   local r=GameInfo.Resources[resource]
   assert(r.ResourceType==resource and integer(r.Index) and r.Index>=0)
   local amount=bq:GetUnitResourceCost(item.Index,MilitaryFormationTypes.STANDARD_MILITARY_FORMATION)
   return amount,Players[me]:GetResources():GetResourceAmount(r.Index)
  end)
  term=resource..":"..(ok and integer(cost) and cost>=0 and cost or "?")..":"..
       (ok and integer(stock) and stock>=0 and stock or "?")
 end
 if term=="" and upkeep=="" then return "" end
 return "|MATERIALS="..term..","..upkeep
end
"""


LUA_VISIBLE_HOSTILE = r"""
local function visibleHostile(me,x,y)
 local ok,occupied=pcall(function()
  local vis=PlayersVisibility[me]
  if vis:IsVisible(x,y)~=true then return end
  local units=Map.GetUnitsAt(x,y)
  if units then for unit in units:Units() do
   if vis:IsUnitVisible(unit)==true then
    local owner=unit:GetOwner()
    if owner~=me and (owner==63 or Players[me]:GetDiplomacy():IsAtWarWith(owner)==true) then return true end
   end
  end end
 end)
 -- An absent warning never certifies that the path or tile is safe.
 return ok and occupied==true
end
"""


BUILDER_TYPES = ("UNIT_BUILDER", "UNIT_FARMER", "UNIT_GRAZIER", "UNIT_PROSPECTOR", "UNIT_FISHER")
LUA_BUILDER_TYPES = "local builderTypes={" + ",".join(f"{unit}=true" for unit in BUILDER_TYPES) + "}\n"


LUA_RESOURCE_FACTS = LUA_BUILDER_TYPES + r'''
local function builderLinks()
 local links={}
 for row in GameInfo.Improvement_ValidBuildUnits() do
  if builderTypes[row.UnitType] and not (row.ValidRepairOnly==true or row.ValidRepairOnly==1) then
   local actors=links[row.ImprovementType] or {}
   actors[row.UnitType]=true
   links[row.ImprovementType]=actors
  end
 end
 return links
end
-- Australia removes the general builder. Resolve specialties from loaded rules, not the current roster.
local scenarioLinks,resourceWorkers
if GameInfo.Units and not GameInfo.Units.UNIT_BUILDER and (GameInfo.Units.UNIT_FARMER or GameInfo.Units.UNIT_GRAZIER or GameInfo.Units.UNIT_PROSPECTOR or GameInfo.Units.UNIT_FISHER) then
 scenarioLinks=builderLinks()
 resourceWorkers={}
 for row in GameInfo.Improvement_ValidResources() do
  for actor in pairs(scenarioLinks[row.ImprovementType] or {}) do
   local previous=resourceWorkers[row.ResourceType]
   resourceWorkers[row.ResourceType]=(previous==nil or previous==actor) and actor or false
  end
 end
end
local function resourceWorkUnit(r)
 local c=r.ResourceClassType
 if c=='RESOURCECLASS_ARTIFACT' or r.ResourceType=='RESOURCE_ANTIQUITY_SITE' or r.ResourceType=='RESOURCE_SHIPWRECK' then return 'UNIT_ARCHAEOLOGIST' end
 if c=='RESOURCECLASS_BONUS' or c=='RESOURCECLASS_LUXURY' or c=='RESOURCECLASS_STRATEGIC' then
  if resourceWorkers then return resourceWorkers[r.ResourceType] or nil end
  return 'UNIT_BUILDER'
 end
end
local function resourcePlotFacts(me,plot,row)
 local function rd(fn) local ok,v=pcall(fn);if ok then return v end end
 local unk={}
 local function miss(f) unk[#unk+1]=f end
 local owner,vis=rd(function()return plot:GetOwner()end),rd(function()return PlayersVisibility[me]:IsVisible(plot:GetIndex())end)
 if type(vis)~='boolean' then vis=nil;miss('visible_now') end
 local res={visible_now=vis,work_unit=resourceWorkUnit(row),unknown_fields=unk}
 if owner==me or vis==true then
  if type(owner)=='number' and owner==owner and owner>=-1 and owner<=63 and owner==math.floor(owner) then res.owner_id=owner else miss('owner_id') end
  local idx=rd(function()return plot:GetImprovementType()end)
  if type(idx)=='number' and idx==idx and math.abs(idx)<math.huge and idx==math.floor(idx) then
   if idx<0 then res.improvement_type,res.pillaged='NONE',false
   else
    local info=rd(function()return GameInfo.Improvements[idx]end)
    res.improvement_type=info and info.ImprovementType or nil
    if type(res.improvement_type)~='string' or res.improvement_type=='' then res.improvement_type=nil;miss('improvement_type') end
    local p=rd(function()return plot:IsImprovementPillaged()end)
    if type(p)=='boolean' then res.pillaged=p else miss('pillaged') end
   end
  else miss('improvement_type');miss('pillaged') end
  res.details_status=#unk==0 and 'current' or 'unknown'
 else res.details_status=vis==false and 'withheld_fog' or 'unknown' end
 return res
end
local function printResourceFacts(scope,me,plot,row,obs)
 local f=obs or resourcePlotFacts(me,plot,row)
 local function w(v) return v==nil and '?' or tostring(v) end
 print('RESOURCE_DETAIL|'..scope..'|'..plot:GetX()..','..plot:GetY()..'|'..w(f.owner_id)..'|'..w(f.visible_now)..'|'..w(f.improvement_type)..'|'..w(f.pillaged)..'|'..w(f.work_unit))
end
'''


LUA_CITY_TERRITORY = """
local function cityTerritory(city)
 local ok,indices=pcall(function() return Map.GetCityPlots():GetPurchasedPlots(city) end)
 local plots,complete={},ok and type(indices)=="table"
 if complete then
  local ordered={}
  for _,index in pairs(indices) do
   if type(index)=="number" and index>=0 and index%1==0 then ordered[#ordered+1]=index else complete=false end
  end
  table.sort(ordered)
  for i,index in ipairs(ordered) do
   local readable,plot=pcall(function()
    local candidate=Map.GetPlotByIndex(index)
    if candidate and candidate:GetIndex()==index and candidate:GetOwner()==city:GetOwner() then return candidate end
   end)
   if ordered[i-1]~=index and readable and plot then
    plots[#plots+1]=plot
   else complete=false end
  end
 end
 return plots,complete
end
"""
