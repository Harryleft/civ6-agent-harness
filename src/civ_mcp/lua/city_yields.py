import math
from urllib.parse import unquote

from civ_mcp.lua._query_lib import LUA_DENSE_LEN

from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua.notifications import LUA_TURN_WORLD


_LUA_YIELD_ROWS = r'''
local function wire(v)
 if v==nil then return '~' end
 if type(v)=='number' then return string.format('%.17g',v) end
 return tostring(v):gsub('%%','%%25'):gsub('|','%%7C'):gsub('\r','%%0D'):gsub('\n','%%0A')
end
local function emit(tag,...)
 local row={tag}
 for i=1,select('#',...) do row[#row+1]=wire(select(i,...)) end
 print(table.concat(row,'|'))
end
'''


def build_engine_query(city_id=None):
    return LUA_TURN_WORLD + LUA_DENSE_LEN + _LUA_YIELD_ROWS + r'''
local before=turnWorld()
local me=Game.GetLocalPlayer()
local wantedCity=CITY_FILTER
local cities={}
for _,c in Players[me]:GetCities():Members() do
 if c:GetOwner()==me then cities[c:GetID()]=c end
end
local wanted={}
for row in GameInfo.PolicyModifiers() do if row.PolicyType=='POLICY_RATIONALISM' then wanted[row.ModifierId]=true end end
local ok,err=pcall(function()
 local modifiers=GameEffects.GetModifiers();assert(_denseLen(modifiers),'MODIFIER_SCAN_UNKNOWN')
 for _,inst in ipairs(modifiers) do
  local def=GameEffects.GetModifierDefinition(inst)
  if def and wanted[def.Id] then
   local owner=GameEffects.GetModifierOwner(inst)
   if GameEffects.GetObjectsPlayerId(owner)==me then
    local subjectCount=GameEffects.GetModifierSubjectCount(inst)
    local trackedCount=GameEffects.GetModifierTrackedObjectCount(inst)
    emit('CY_ENGINE_MOD',inst,def.Id,GameEffects.GetModifierActive(inst),subjectCount,trackedCount)
    local subjects=GameEffects.GetModifierSubjects(inst) or {};local tracked=GameEffects.GetModifierTrackedObjects(inst) or {}
    assert(_denseLen(subjects)==subjectCount and _denseLen(tracked)==trackedCount and type(subjectCount)=='number' and type(trackedCount)=='number','SUBJECT_SCAN_UNKNOWN')
    local seenTracked={};for _,obj in ipairs(tracked)do assert(not seenTracked[obj],'DUPLICATE_TRACKED_OBJECT');seenTracked[obj]=true end
    local met={};for _,obj in ipairs(subjects)do assert(not met[obj],"DUPLICATE_SUBJECT");met[obj]=true end
    for _,obj in ipairs(subjects)do assert(seenTracked[obj],'SUBJECT_OUTSIDE_TRACKED_SCOPE')end
    for _,obj in ipairs(tracked) do
     if GameEffects.GetObjectsPlayerId(obj)==me then
      local typ=GameEffects.GetObjectType(obj);local name=GameEffects.GetObjectName(obj);local debug=GameEffects.GetObjectString(obj)
      local cid,co,rawName=tostring(debug):match('^City %((%d+)%), Owner: (%d+), Name: (.*)$')
      cid=tonumber(cid);co=tonumber(co)
      local c=cid and cities[cid]
      local bound=typ=='LOC_MODIFIER_OBJECT_CITY' and co==me and c and c:GetName()==name and rawName==name
      if not bound then cid=nil;co=nil end
      if wantedCity==nil or cid==wantedCity then
      emit('CY_ENGINE_OBJECT',inst,obj,typ,name,debug,met[obj]==true,cid,co)
      local set=GameEffects.GetModifierTrackedOjectRequirementSet(inst,obj)
      if set then
       emit('CY_ENGINE_SET',inst,obj,set,GameEffects.GetRequirementSetState(set),GameEffects.GetRequirementSetDefinition(set).Id)
       local requirements=GameEffects.GetRequirementSetInnerRequirements(set)
       assert(_denseLen(requirements),'INCOMPLETE_REQUIREMENTS')
       for _,req in ipairs(requirements) do
        local r=GameEffects.GetRequirementDefinition(req)
        emit('CY_ENGINE_REQUIREMENT',inst,obj,req,r.Id,GameEffects.GetRequirementState(req))
       end
      end
      end
     end
    end
   end
  end
 end
end)
emit('CY_ENGINE_SCAN',ok,not ok and err or nil)
printTurnWorld(before)
print('SENTINEL')
'''.replace('CITY_FILTER', 'nil' if city_id is None else str(city_id)).replace("'SENTINEL'", repr(SENTINEL))


def build_query(city_id=None, *, evidence=False):
    if city_id is not None and (type(city_id) is not int or city_id < 0):
        raise ValueError("Expected an owned native city ID")
    return LUA_TURN_WORLD + _LUA_YIELD_ROWS + r'''
local before=turnWorld()
local wanted=CITY_ID
local audit=AUDIT
local me=Game.GetLocalPlayer()
local function read(fn) local ok,v=pcall(fn);if ok then return v end end
local function finite(v) if type(v)=='number' and v==v and math.abs(v)<math.huge then return v end;return nil end
local function boolean(v) if type(v)=='boolean' then return v end;return nil end
local owner=Players[me]
local function baseDistrict(kind)
 if not kind then return nil end
 local replacement=GameInfo.DistrictReplaces[kind]
 return replacement and replacement.ReplacesDistrictType or kind
end
local names={'FOOD','PRODUCTION','GOLD','SCIENCE','CULTURE','FAITH'}
local bonuses=read(function()
 local result={}
 for row in GameInfo.Building_YieldChangesBonusWithPower() do
  local kind=row.BuildingType
  result[kind]=result[kind] or {}
  result[kind][row.YieldType]=assert(finite(row.YieldChange))
 end
 return result
end)
local found,count,ownershipKnown=false,0,true
local scan,scanError=pcall(function()
 for _,city in owner:GetCities():Members() do
  local id=city:GetID()
  assert(city:GetOwner()==me,'OWN_CITY_SCOPE_MISMATCH')
  if wanted==nil or id==wanted then
   found=true;count=count+1
   local districtCount,buildingCount=0,0
   emit('CY_CITY',id,me,Locale.Lookup(city:GetName()),finite(read(function()return city:GetPopulation()end)),
    finite(read(function()return city:GetGrowth():GetFoodSurplus()end)),
    finite(read(function()return city:GetGrowth():GetHappinessNonFoodYieldModifier()end)))
   local power=read(function()return city:GetPower()end)
   emit('CY_POWER',id,finite(read(function()return power:GetFreePower()end)),
    finite(read(function()return power:GetTemporaryPower()end)),finite(read(function()return power:GetRequiredPower()end)),
    boolean(read(function()return power:IsFullyPowered()end)),boolean(read(function()return power:IsFullyPoweredByActiveProject()end)))
   for _,name in ipairs(names) do
    local key='YIELD_'..name
    local idx=read(function()return GameInfo.Yields[key].Index end)
    local tooltip
    if audit then tooltip=read(function()return city:GetYieldToolTip(idx)end) end
    emit('CY_CITY_YIELD',id,key,finite(read(function()return city:GetYield(idx)end)),tooltip)
   end
   for _,d in city:GetDistricts():Members() do
    local did=d:GetID();local info=GameInfo.Districts[d:GetType()]
    assert(info and type(did)=='number','DISTRICT_IDENTITY_UNKNOWN')
    districtCount=districtCount+1
    local x,y=d:GetX(),d:GetY()
    local function belongs()
     if d:GetOwner()~=me or d:GetID()~=did or d:GetType()~=info.Index or d:GetX()~=x or d:GetY()~=y then return false end
     local c=d:GetCity()
     return c:GetOwner()==me and c:GetID()==id
    end
    local bound=read(belongs)==true
    local complete,pillaged,values=nil,nil,{}
    if bound then
     complete=boolean(read(function()return d:IsComplete()end))
     pillaged=boolean(read(function()return d:IsPillaged()end))
     for _,name in ipairs(names) do
      local idx=read(function()return GameInfo.Yields['YIELD_'..name].Index end)
      values[name]={finite(read(function()return d:GetAdjacencyYield(idx)end)),
       finite(read(function()return d:GetYield(idx)end)),
       finite(read(function()return Map.GetPlot(x,y):GetAdjacencyYield(me,id,info.Index,idx)end))}
     end
     bound=read(belongs)==true
    end
    if not bound then
     ownershipKnown=false;complete=nil;pillaged=nil;values={}
     emit('CY_ERROR','cities','DISTRICT_OWNERSHIP_UNKNOWN:'..id..':'..did)
    end
    emit('CY_DISTRICT',id,did,info.DistrictType,x,y,complete,pillaged,baseDistrict(info.DistrictType))
    for _,name in ipairs(names) do
     local v=values[name] or {}
     emit('CY_YIELD',id,did,'YIELD_'..name,v[1],v[2],v[3])
    end
   end
   local b=city:GetBuildings()
   for row in GameInfo.Buildings() do
    local present=b:HasBuilding(row.Index)
    assert(type(present)=='boolean','BUILDING_PRESENCE_UNKNOWN')
    if present then
     buildingCount=buildingCount+1
     local xp=read(function()return GameInfo.Buildings_XP2[row.BuildingType]end)
     local bonus=bonuses and bonuses[row.BuildingType]
     emit('CY_BUILDING',id,row.BuildingType,row.PrereqDistrict,boolean(read(function()return b:IsPillaged(row.Index)end)),
      baseDistrict(row.PrereqDistrict),xp and finite(xp.RequiredPower),xp and finite(xp.EntertainmentBonusWithPower))
     for _,name in ipairs(names) do
      local key='YIELD_'..name
      emit('CY_BUILDING_YIELD',id,row.BuildingType,key,finite(read(function()return city:GetBuildingYield(row.Index,key)end)),
       bonuses and (bonus and bonus[key] or 0))
     end
    end
   end
   assert(city:GetOwner()==me and city:GetID()==id,'CITY_CHANGED_DURING_SCAN')
   emit('CY_CONTENTS',id,districtCount,buildingCount)
  end
 end
end)
emit('CY_SCAN',scan and ownershipKnown,count,wanted==nil or found)
if not scan then emit('CY_ERROR','cities',scanError) end
local policy=read(function()return GameInfo.Policies.POLICY_RATIONALISM end)
local culture=read(function()return owner:GetCulture()end)
local slotsOK,slotted,canSlot=true,false,false
local slotScan=pcall(function()
 assert(policy,'POLICY_UNAVAILABLE')
 for slot=0,culture:GetNumPolicySlots()-1 do
  if culture:GetSlotPolicy(slot)==policy.Index then slotted=true end
  local can= culture:CanSlotPolicy(policy.Index,slot)
  assert(type(can)=='boolean','POLICY_ELIGIBILITY_UNKNOWN')
  if can then canSlot=true end
 end
end)
if not slotScan then slotted=nil;canSlot=nil end
emit('CY_POLICY','POLICY_RATIONALISM',boolean(read(function()return culture:IsPolicyUnlocked(policy.Hash)end)),canSlot,slotted)

local seen={}
local function record(tab,key,row)
 if seen[tab..':'..key] then return end;seen[tab..':'..key]=true
 assert(row,'RULE_ROW_MISSING:'..tab..':'..key)
 local fields={};for k in pairs(row) do fields[#fields+1]=k end;table.sort(fields)
 for _,k in ipairs(fields) do
  local v=row[k];local typ=type(v)
  if typ=='table' then emit('CY_RELATION',tab,key,k)
  else
   assert(typ=='string' or typ=='number' or typ=='boolean' or typ=='nil','RULE_FIELD_UNSUPPORTED:'..tab..':'..tostring(k)..':'..typ)
   emit('CY_RULE',tab,key,k,typ,v)
  end
 end
 emit('CY_ROW',tab,key)
end
local function rows(tab,field,value)
 local list={}
 for row in GameInfo[tab]() do if row[field]==value then list[#list+1]=row end end
 return list
end
local visitSet,visitRequirement,visitModifier
visitRequirement=function(id)
 if seen['r:'..id] then return end;seen['r:'..id]=true
 record('Requirements',id,GameInfo.Requirements[id])
 for i,row in ipairs(rows('RequirementArguments','RequirementId',id)) do
  record('RequirementArguments',id..':'..i,row)
  if row.Name=='RequirementSetId' then visitSet(row.Value) end
 end
end
visitSet=function(id)
 if seen['s:'..id] then return end;seen['s:'..id]=true
 record('RequirementSets',id,GameInfo.RequirementSets[id])
 for i,row in ipairs(rows('RequirementSetRequirements','RequirementSetId',id)) do
  record('RequirementSetRequirements',id..':'..i,row);visitRequirement(row.RequirementId)
 end
end
visitModifier=function(id)
 if seen['m:'..id] then return end;seen['m:'..id]=true
 local row=GameInfo.Modifiers[id];record('Modifiers',id,row)
 record('DynamicModifiers',row.ModifierType,GameInfo.DynamicModifiers[row.ModifierType])
 for i,arg in ipairs(rows('ModifierArguments','ModifierId',id)) do
  record('ModifierArguments',id..':'..i,arg)
  if arg.Name=='ModifierId' then visitModifier(arg.Value) end
 end
 if row.OwnerRequirementSetId then visitSet(row.OwnerRequirementSetId) end
 if row.SubjectRequirementSetId then visitSet(row.SubjectRequirementSetId) end
end
local ruleOK,ruleError=pcall(function()
 record('Policies','POLICY_RATIONALISM',policy)
 for i,row in ipairs(rows('PolicyModifiers','PolicyType','POLICY_RATIONALISM')) do
  record('PolicyModifiers',tostring(i),row);visitModifier(row.ModifierId)
 end
end)
emit('CY_RULE_DONE',ruleOK)
if not ruleOK then emit('CY_ERROR','rules',ruleError) end
printTurnWorld(before)
print('SENTINEL')
'''.replace('CITY_ID', 'nil' if city_id is None else str(city_id)).replace('AUDIT', 'true' if evidence else 'false').replace("'SENTINEL'", repr(SENTINEL))


def parse_response(rows):
    result = {'cities': [], 'policy': {}, 'rules': {}, 'rules_complete': False,
              'scan_complete': False, 'requested_city_found': False, 'errors': [], 'cached_relations': []}
    cities, districts, buildings, completed_rows = {}, {}, {}, set()
    summaries, contents = set(), {}
    sizes = {"CY_CITY": 7, "CY_DISTRICT": 9, "CY_YIELD": 7, "CY_BUILDING": 8,
             "CY_BUILDING_YIELD": 6, "CY_CONTENTS": 4, "CY_POWER": 7, "CY_CITY_YIELD": 5,
             "CY_POLICY": 5, "CY_RULE": 6, "CY_ROW": 3, "CY_RELATION": 4,
             "CY_SCAN": 4, "CY_RULE_DONE": 2, "CY_ERROR": 3}

    def scalar(v):
        if v == '~':
            return None
        if v in ('true', 'false'):
            return v == 'true'
        value = float(v)
        if not math.isfinite(value):
            raise ValueError("Non-finite native yield")
        return value

    def amount(v):
        value = scalar(v)
        if isinstance(value, bool):
            raise ValueError("Boolean native yield")
        return value

    def flag(v):
        if v not in ('true', 'false', '~'):
            raise ValueError("Invalid native flag")
        return scalar(v)

    for line in rows:
        p = [unquote(v) for v in line.split('|')]
        tag = p[0]
        if not tag.startswith("CY_"):
            continue
        if sizes.get(tag) != len(p):
            raise ValueError("Malformed city yield row")
        if tag in {"CY_SCAN", "CY_RULE_DONE", "CY_POLICY"}:
            if tag in summaries:
                raise ValueError("Duplicate yield summary")
            summaries.add(tag)
        if tag == 'CY_CITY':
            cid = int(p[1])
            if cid in cities:
                raise ValueError('Duplicate city observation')
            population = amount(p[4])
            if cid < 0 or (population is not None and (not population.is_integer() or population <= 0)):
                raise ValueError("Invalid city or population")
            c = dict(city_id=cid, owner=int(p[2]), name=p[3], population=population,
                     food_surplus=amount(p[5]), happiness_nonfood_yield_percent=amount(p[6]),
                     science=None, yields={}, districts=[], buildings=[])
            cities[cid] = c; result['cities'].append(c)
        elif tag == 'CY_POWER':
            c = cities[int(p[1])]
            values = [amount(v) for v in p[2:5]]
            if 'power' in c or any(v is not None and v < 0 for v in values):
                raise ValueError('Invalid city power observation')
            c['power'] = dict(free=values[0], temporary=values[1], required=values[2],
                              fully_powered=flag(p[5]), by_project=flag(p[6]))
        elif tag == 'CY_CITY_YIELD':
            c = cities[int(p[1])]
            if p[2] in c['yields']:
                raise ValueError('Duplicate city yield observation')
            c['yields'][p[2]] = amount(p[3])
            if p[4] != '~':
                c.setdefault('yield_tooltips', {})[p[2]] = p[4]
            if p[2] == 'YIELD_SCIENCE':
                c['science'] = c['yields'][p[2]]
        elif tag == 'CY_DISTRICT':
            cid, did = int(p[1]), int(p[2])
            if (cid, did) in districts:
                raise ValueError('Duplicate district observation')
            if min(did, int(p[4]), int(p[5])) < 0:
                raise ValueError("Invalid district identity")
            d = dict(district_id=did, district_type=p[3], base_district_type=p[8], x=int(p[4]), y=int(p[5]),
                     complete=flag(p[6]), pillaged=flag(p[7]), adjacency={}, yields={}, plot_adjacency={})
            districts[cid, did] = d; cities[cid]['districts'].append(d)
        elif tag == 'CY_YIELD':
            d = districts[int(p[1]), int(p[2])]
            if p[3] in d['adjacency']:
                raise ValueError('Duplicate yield observation')
            d['adjacency'][p[3]], d['yields'][p[3]] = amount(p[4]), amount(p[5])
            d['plot_adjacency'][p[3]] = amount(p[6])
        elif tag == 'CY_BUILDING':
            key = (int(p[1]), p[2])
            if key in buildings:
                raise ValueError('Duplicate building observation')
            b = dict(building_type=p[2], district_type=p[3], base_district_type=p[5], pillaged=flag(p[4]), yields={},
                     required_power=amount(p[6]), entertainment_bonus_with_power=amount(p[7]), bonus_with_power={})
            if b['required_power'] is not None and b['required_power'] < 0:
                raise ValueError('Invalid building power requirement')
            buildings[key] = b
            cities[key[0]]['buildings'].append(b)
        elif tag == 'CY_BUILDING_YIELD':
            b = buildings[int(p[1]), p[2]]
            if p[3] in b['yields']:
                raise ValueError('Duplicate building yield observation')
            b['yields'][p[3]] = amount(p[4])
            bonus = amount(p[5])
            if bonus is None:
                b['bonus_with_power'] = None
            elif bonus and b['bonus_with_power'] is not None:
                b['bonus_with_power'][p[3]] = bonus
        elif tag == 'CY_CONTENTS':
            cid = int(p[1])
            if cid in contents:
                raise ValueError("Duplicate city inventory")
            contents[cid] = (int(p[2]), int(p[3]))
        elif tag == 'CY_POLICY':
            if p[1] != 'POLICY_RATIONALISM':
                raise ValueError("Wrong policy")
            result['policy'] = dict(policy_type=p[1], unlocked=flag(p[2]), can_slot=flag(p[3]), slotted=flag(p[4]))
        elif tag == 'CY_RULE':
            target = result['rules'].setdefault(p[1], {}).setdefault(p[2], {})
            if p[3] in target:
                raise ValueError('Duplicate rule field')
            target[p[3]] = scalar(p[5]) if p[4] in ('number', 'boolean', 'nil') else p[5]
        elif tag == 'CY_ROW':
            if (p[1], p[2]) in completed_rows:
                raise ValueError("Repeated policy rule")
            completed_rows.add((p[1], p[2]))
        elif tag == 'CY_RELATION':
            result['cached_relations'].append(p[1:])
        elif tag == 'CY_RULE_DONE':
            result['rules_complete'] = p[1] == 'true'
        elif tag == 'CY_SCAN':
            result['scan_complete'] = p[1] == 'true' and int(p[2]) == len(cities)
            result['requested_city_found'] = p[3] == 'true'
        elif tag == 'CY_ERROR':
            result['errors'].append({'section': p[1], 'error': p[2]})
    keys = {(tab, key) for tab, values in result['rules'].items() for key in values}
    result['rules_complete'] &= keys == completed_rows and bool(keys)
    expected = {'YIELD_' + v for v in ('FOOD', 'PRODUCTION', 'GOLD', 'SCIENCE', 'CULTURE', 'FAITH')}
    if result['scan_complete'] and (
            contents != {cid: (len(c['districts']), len(c['buildings'])) for cid, c in cities.items()}
            or any('power' not in c or set(c['yields']) != expected for c in cities.values())
            or any(set(d['adjacency']) != expected for d in districts.values())
            or any(set(b['yields']) != expected for b in buildings.values())):
        raise ValueError("City districts, buildings or yield types incomplete")
    return result
