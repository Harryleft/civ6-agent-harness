from civ_mcp.lua._witness import W_CORE, emit, j, one_row


def build_preflight(unit_id, token, owner, civ, seed, turn, *, target=None):
    city_x, city_y = ("r.actorX", "r.actorY") if target is None else target
    return emit(f'''
local ok,r=pcall(function()
 local r={{token={j(token)},id={unit_id},owner={owner},civ={j(civ)},seed={seed},turn={turn}}}
 assert(sameScope(r))
 local u=Players[r.owner]:GetUnits():FindID(r.id);assert(u and u:GetID()==r.id and u:GetOwner()==r.owner)
 r.actorX,r.actorY=u:GetX(),u:GetY();r.cityX,r.cityY,r.religion={city_x},{city_y},u:GetReligion():GetReligionType()
 assert(scopeIndex(r.actorX) and scopeIndex(r.actorY) and scopeIndex(r.cityX) and scopeIndex(r.cityY) and scopeIndex(r.religion) and r.religion>0)
 local found
 for _,c in Players[r.owner]:GetCities():Members() do
  if c:GetX()==r.cityX and c:GetY()==r.cityY then assert(not found);found=c end
 end
 assert(found and found:GetOwner()==r.owner)
 r.city,r.before=found:GetID(),found:GetReligion():GetNumFollowers(r.religion)
 assert(scopeIndex(r.city) and scopeIndex(r.before) and sameScope(r));return r
end)
if ok then
 __civmcpSpreadCore=r
 print("SPREAD_CORE_PREPARED|"..r.token.."|"..r.id.."|"..r.owner.."|"..r.city.."|"..r.cityX.."|"..r.cityY.."|"..r.religion.."|"..r.before.."|"..r.actorX.."|"..r.actorY)
else print("SPREAD_CORE_UNAVAILABLE|"..tostring(r)) end''', W_CORE)


def parse_preflight(lines, unit_id, token, owner):
    row = one_row(lines, "SPREAD_CORE_PREPARED|", 11)
    if row and row[1:4] == [token, str(unit_id), str(owner)] and all(x.isdigit() for x in row[4:]):
        return tuple(int(x) for x in row[4:])
    return None


def build_query(unit_id, token):
    return emit(f'''
local r=__civmcpSpreadCore
local cSpec={{{"{"}"GetID","city",scopeIndex{"},"}{"{"}"GetOwner","owner",scopeIndex{"},"}{"{"}"GetX","cityX",scopeIndex{"},"}{"{"}"GetY","cityY",scopeIndex{"}"}}}
local ok,after,unitState,charges=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={unit_id})
 local scoped,c=sameScope(r),Players[r.owner]:GetCities():FindID(r.city)
 if c==nil then r.invalid=true end;assert(c)
 local known=wEntity(r,c,r,cSpec)
 local after=c:GetReligion():GetNumFollowers(r.religion)
 assert(scoped and known and wEntity(r,c,r,cSpec) and scopeIndex(after) and after>=r.before and sameScope(r))
 local unitState,charges
 if after==r.before then
  local unit=Players[r.owner]:GetUnits():FindID(r.id)
  if unit==nil then unitState="absent"
  else
   local known=true;local valid,delayed=pcall(function() return unit:IsDelayedDeath() end)
   if not valid or type(delayed)~="boolean" then known=false end
   local function fact(fn,exp) if not wField(r,fn,scopeIndex,exp) then known=false end end
   local function matchingActor()
    fact(function() return unit:GetID() end,r.id);fact(function() return unit:GetOwner() end,r.owner)
    fact(function() return unit:GetReligion():GetReligionType() end,r.religion)
    if valid and delayed==false then fact(function() return unit:GetX() end,r.actorX);fact(function() return unit:GetY() end,r.actorY) end
   end
   matchingActor()
   if valid and delayed==false then
    local readable,v=pcall(function() return unit:GetReligion():GetSpreadCharges() end)
    if readable and scopeIndex(v) and v>0 then charges=v else known=false end
   end
   matchingActor()
   local finalOK,finalDelayed=pcall(function() return unit:IsDelayedDeath() end)
   if not finalOK or finalDelayed~=delayed then known=false end
   assert(known and not r.invalid);unitState=delayed and "delayed_death" or "active"
  end
  assert(wEntity(r,c,r,cSpec) and sameScope(r))
 end
 return after,unitState,charges
end)
if ok then
 local out=after>r.before and "SPREAD_CORE_CONFIRMED|" or "SPREAD_CORE_UNCHANGED|"
 print(out..r.token.."|"..r.id.."|"..r.owner.."|"..r.religion.."|"..r.city.."|"..r.civ.."|"..string.format("%.0f",r.seed).."|"..string.format("%.0f",r.turn).."|"..r.before.."|"..after..(unitState and "|unit_state:"..unitState or "")..(charges and "|charges_remaining:"..charges or ""))
else print("SPREAD_CORE_OBSERVED|{token}") end''', W_CORE)
