from __future__ import annotations

import json
import re

from civ_mcp.lua._helpers import SENTINEL, _bail, _lua_get_unit
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, valid_cells
from civ_mcp.lua.great_works import LUA_INDIVIDUAL_WORKS, LUA_WRITER_ADVICE
from civ_mcp.lua.admiral import LUA_ADMIRAL_ADVICE
from civ_mcp.lua.great_engineer import LUA_ENGINEER_RULE
from civ_mcp.lua.great_general import LUA_GENERAL_ADVISOR, parse_general
from civ_mcp.lua.great_person_sites import LUA_PERSON_SITES, PERSON_UNITS
from civ_mcp.lua.models import GPAdvisorCity, GPAdvisorResult, GreatPersonInfo, GreatPeopleReport


def build_great_people_query(individual_id: int | None = None, class_type: str | None = None) -> str:
    if individual_id is not None and (type(individual_id) is not int or individual_id < 0):
        raise ValueError('individual_id must be a nonnegative integer')
    if class_type is not None and (not isinstance(class_type, str) or not re.fullmatch(r'GREAT_PERSON_CLASS_[A-Z0-9_]+', class_type)):
        raise ValueError('class_type must be a GREAT_PERSON_CLASS_ identifier')
    return LUA_JSON + f"""
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local requestedId = {json.dumps(str(individual_id)) if individual_id is not None else 'nil'}
local requestedClass = {json.dumps(class_type) if class_type is not None else 'nil'}
local gp = Game.GetGreatPeople()
if gp == nil then {_bail("ERR:NO_GP_SYSTEM|Great People system not available")} end
local timelineOK,timeline = pcall(function()return gp:GetTimeline()end)
if not timelineOK or type(timeline)~='table' then {_bail("ERR:NO_TIMELINE|No complete great people timeline")} end
""" + r'''
local function number(fn)
 local ok,v=pcall(fn)
 if ok and type(v)=='number' and v==v and v>=0 and v<2147483647 then return v end
end
local function boolean(fn)
 local ok,v=pcall(fn);if ok and type(v)=='boolean'then return v end
end
local function name(row)
 local ok,value=pcall(function()return Locale.Lookup(row.Name)end)
 return ok and type(value)=='string' and value or 'Unknown'
end
local function integer(v)return type(v)=='number'and v==v and v>=0 and v<2147483647 and v==math.floor(v)end
local scanComplete=true
local reasons={}
local function incomplete(reason)
 scanComplete=false
 if not reasons[reason]then reasons[reason]=true;emit('GP_TIMELINE_ERROR',reason)end
end
local function getAbility(entry,ind)
    local parts={}
    for _,pair in ipairs({{"action",entry.ActionNameText},{"usage",entry.ActionUsageText},
        {"effect",entry.ActionEffectText},{"passive",entry.PassiveEffectText}}) do
        if type(pair[2])=="string" and pair[2]~="" then parts[#parts+1]=pair[1]..": "..pair[2] end
    end
    if ind.ActionCharges~=nil then parts[#parts+1]="definition action charges "..tostring(ind.ActionCharges) end
    local ok,conditions=pcall(function()return gp:GetEarnConditionsText(me,entry.Individual)end)
    if ok and type(conditions)=="string" and conditions~="" then parts[#parts+1]="earn conditions: "..conditions end
    if #parts==0 then parts[1]="Native timeline description unavailable; expand current rules before judging effects" end
    return table.concat(parts,"; ")
end
local slots={};local nativeTotal=0
for key in pairs(timeline)do
 nativeTotal=nativeTotal+1
 if integer(key)and key>=1 then slots[#slots+1]=key else incomplete('TIMELINE_SHAPE_UNKNOWN')end
end
table.sort(slots)
for index,key in ipairs(slots)do if index~=key then incomplete('TIMELINE_SHAPE_UNKNOWN')end end
local matched,shown=0,0
local seen={}
local exhaustedCount=0
local exhaustedClasses={}
for _,key in ipairs(slots)do
 local entry=timeline[key]
 if type(entry)~='table'or not integer(entry.Class)then
  incomplete('ENTRY_IDENTITY_UNKNOWN')
 elseif entry.Individual==nil and entry.Cost==2147483647 then
  local bound,classInfo=pcall(function()return GameInfo.GreatPersonClasses[entry.Class]end)
  local currentClass=bound and classInfo and classInfo.GreatPersonClassType
  if type(currentClass)~='string'or not currentClass:match('^GREAT_PERSON_CLASS_[A-Z0-9_]+$')then
   incomplete('EXHAUSTED_CLASS_BINDING_UNKNOWN')
  elseif exhaustedClasses[currentClass]then incomplete('DUPLICATE_EXHAUSTED_CLASS')
  else
   exhaustedClasses[currentClass]=true;exhaustedCount=exhaustedCount+1
   emit('GP_EXHAUSTED',entry.Class,currentClass)
  end
 elseif not integer(entry.Individual)then
  incomplete('ENTRY_IDENTITY_UNKNOWN')
 elseif seen[entry.Individual]then incomplete('DUPLICATE_INDIVIDUAL')
 else
  seen[entry.Individual]=true
  local bound,classInfo,indivInfo=pcall(function()return GameInfo.GreatPersonClasses[entry.Class],GameInfo.GreatPersonIndividuals[entry.Individual]end)
  if not bound or not classInfo or not indivInfo then incomplete('ENTRY_BINDING_UNKNOWN')
  else
   local currentClass=classInfo.GreatPersonClassType
   local classKnown=type(currentClass)=='string'and currentClass:match('^GREAT_PERSON_CLASS_[A-Z0-9_]+$')~=nil
   if not classKnown then incomplete('CLASS_TYPE_UNKNOWN')end
   local classConsistent=indivInfo.GreatPersonClassType==nil or indivInfo.GreatPersonClassType==currentClass
   local idConsistent=indivInfo.Index==nil or indivInfo.Index==entry.Individual
   if not classConsistent or not idConsistent then incomplete('ENTRY_BINDING_MISMATCH')
   elseif (requestedId==nil or requestedId==string.format('%.17g',entry.Individual))and
       (requestedClass==nil or(classKnown and requestedClass==currentClass))then
    matched=matched+1
    local observed=pcall(function()
        local className=name(classInfo)
        local indivName=name(indivInfo)
        local eraInfo=entry.Era~=nil and GameInfo.Eras and GameInfo.Eras[entry.Era]
        local eraName=eraInfo and name(eraInfo)or 'Unknown'
        local claimant = "Unclaimed"
        if entry.Claimant and entry.Claimant >= 0 then
            local cfg = PlayerConfigurations[entry.Claimant]
            if cfg then claimant = Locale.Lookup(cfg:GetCivilizationShortDescription()) end
        end
        local myPoints=number(function()return Players[me]:GetGreatPeoplePoints():GetPointsTotal(entry.Class)end)
        local threshold=number(function()return entry.Cost end)
        local ability=getAbility(entry,indivInfo)
        local goldCost=number(function()return gp:GetPatronizeCost(me,entry.Individual,YieldTypes.GOLD)end)
        local faithCost=number(function()return gp:GetPatronizeCost(me,entry.Individual,YieldTypes.FAITH)end)
        local canRecruit=boolean(function()return gp:CanRecruitPerson(me,entry.Individual)end)
        local canGold=boolean(function()return gp:CanPatronizePerson(me,entry.Individual,YieldTypes.GOLD)end)
        local canFaith=boolean(function()return gp:CanPatronizePerson(me,entry.Individual,YieldTypes.FAITH)end)
        local goldBalance=number(function()return Players[me]:GetTreasury():GetGoldBalance()end)
        local faithBalance=number(function()return Players[me]:GetReligion():GetFaithBalance()end)
        emit('GP',className,indivName,eraName,threshold,claimant,myPoints,ability,goldCost,faithCost,
          canRecruit,entry.Individual,canGold,canFaith,goldBalance,faithBalance,currentClass)
    end)
    if observed then shown=shown+1 else incomplete('ENTRY_OBSERVATION_UNKNOWN')end
   end
  end
 end
end
emit('GP_TIMELINE',nativeTotal,matched,shown,scanComplete,requestedId,requestedClass,exhaustedCount)
print('GP_JSON|'..encode({schema_version=1,rows=rows}))
''' + f'print("{SENTINEL}")'


def _person(parts: list) -> GreatPersonInfo:
    if (len(parts) != 17 or not valid_cells(parts[1:16], "sssNsNsNNBiBBNN")
            or type(parts[11]) is not int or parts[11] < 0
            or any(isinstance(parts[i], str) for i in (4, 6, 8, 9, 10, 12, 13, 14, 15))):
        raise ValueError('malformed candidate')
    if parts[16] is not None and (type(parts[16]) is not str
                                  or not re.fullmatch(r'GREAT_PERSON_CLASS_[A-Z0-9_]+', parts[16])):
        raise ValueError('invalid candidate class')
    if any(parts[i] is not None and not 0 <= parts[i] < 2147483647 for i in (4, 6, 8, 9, 14, 15)):
        raise ValueError('invalid candidate number')
    return GreatPersonInfo(*parts[1:])


def parse_great_people_response(lines: list[str]) -> list[GreatPersonInfo]:
    return [_person(row) for row in decode_rows(lines, "GP_JSON") if row[0] == "GP"]


def _index(value) -> int:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    raise ValueError('nonnegative integer required')


def parse_great_people_report(lines: list[str]) -> GreatPeopleReport:
    records = decode_rows(lines, "GP_JSON")
    people, errors = [], []
    markers = [row for row in records if row[0] == 'GP_TIMELINE']
    for row in records:
        tag = row[0]
        if tag == 'GP_TIMELINE_ERROR':
            if len(row) == 2 and isinstance(row[1], str):
                errors.append(row[1])
            else:
                errors.append('TIMELINE_ERROR_INVALID')
        elif tag == 'GP':
            try:
                parsed = _person(row)
                people.append(parsed)
                if markers and parsed.class_type is None:
                    errors.append('CANDIDATE_IDENTITY_INCOMPLETE')
            except (ValueError, TypeError, IndexError, OverflowError):
                errors.append('CANDIDATE_ROW_INVALID')
    result = GreatPeopleReport(people=people, shown=len(people), errors=errors)
    for row in records:
        if row[0] != 'GP_EXHAUSTED':
            continue
        try:
            class_type = row[2]
            if len(row) != 3 or not re.fullmatch(r'GREAT_PERSON_CLASS_[A-Z0-9_]+', class_type):
                raise ValueError('invalid exhausted class')
            _index(row[1])
        except (ValueError, TypeError):
            result.errors.append('EXHAUSTED_CLASS_INVALID')
        else:
            if class_type in result.exhausted_classes:
                result.errors.append('EXHAUSTED_CLASS_DUPLICATED')
            else:
                result.exhausted_classes.append(class_type)
    if len(markers) != 1 or len(markers[0]) != 8:
        result.errors.append('TIMELINE_COMPLETENESS_UNKNOWN')
        return result
    meta = markers[0]
    try:
        result.native_total, result.matched, native_shown = [_index(value) for value in meta[1:4]]
        complete = meta[4]
        if type(complete) is not bool:
            raise ValueError('invalid completeness')
    except (ValueError, TypeError, IndexError):
        result.errors.append('TIMELINE_METADATA_INVALID')
        return result
    try:
        result.exhausted_count = _index(meta[7])
    except (ValueError, TypeError):
        result.errors.append('TIMELINE_METADATA_INVALID')
    if meta[5] is not None:
        try:
            result.individual_id = _index(meta[5])
        except (ValueError, TypeError):
            result.errors.append('TIMELINE_FILTER_INVALID')
    if meta[6] is not None:
        try:
            if not isinstance(meta[6], str):
                raise ValueError('invalid class filter')
            result.class_type = meta[6]
            if not re.fullmatch(r'GREAT_PERSON_CLASS_[A-Z0-9_]+', result.class_type):
                raise ValueError('invalid class filter')
        except (ValueError, TypeError):
            result.errors.append('TIMELINE_FILTER_INVALID')
    if result.exhausted_count != len(result.exhausted_classes):
        result.errors.append('EXHAUSTED_COUNT_MISMATCH')
    if (not result.native_total >= result.matched + result.exhausted_count
            or not result.matched >= native_shown or native_shown != len(people)):
        result.errors.append('TIMELINE_COUNT_MISMATCH')
    if len({p.individual_id for p in people}) != len(people):
        result.errors.append('TIMELINE_IDENTITY_DUPLICATED')
    if any((result.individual_id is not None and p.individual_id != result.individual_id)
           or (result.class_type is not None and p.class_type != result.class_type) for p in people):
        result.errors.append('TIMELINE_FILTER_MISMATCH')
    result.scan_complete = complete and not result.errors
    return result


_PERSON_ADVICE = '''
local prophet=gpClass=="GREAT_PERSON_CLASS_PROPHET"
if prophet or merchant or gpClass=="GREAT_PERSON_CLASS_SCIENTIST" or gpClass=="GREAT_PERSON_CLASS_ENGINEER" then
    local function read(fn)
        local ok,value=pcall(fn)
        if ok then return value end
    end
    local function text(v)
        if type(v)=="string" and v:find("%S") then return v end
    end
    local individual=individualId
    -- The recruitment list no longer contains this unit. Only use its own
    -- matching past entry, not the next candidate of the same class.
    local entry=individual and read(function()
        local found
        for _,e in ipairs(Game.GetGreatPeople():GetPastTimeline()) do
            if e.Claimant==me and e.Individual==individual and e.Class==gp:GetClass() then
                assert(not found)
                found=e
            end
        end
        return found
    end)
    local passive=read(function() return gp:HasPassiveEffect() end)
    if type(passive)~="boolean" then passive=nil end
    local description
    if passive then description=text(read(function() return gp:GetPassiveEffectText() end)) end
    local allowed=read(function()
        if prophet then
            local operation=GameInfo.UnitOperations.UNITOPERATION_FOUND_RELIGION
            assert(operation.InterfaceMode==nil and type(operation.Hash)=="number")
            local mode=assert(OperationResultsTypes.NO_TARGETS)
            return unit:GetMovesRemaining()>0 and UnitManager.CanStartOperation(unit,operation.Hash,nil,false,mode)
        end
        local hash=GameInfo.UnitCommands.UNITCOMMAND_ACTIVATE_GREAT_PERSON.Hash
        assert(type(hash)=="number")
        return UnitManager.CanStartCommand(unit,hash,false,true)
    end)
    if not prophet and charges==0 then allowed=false
    elseif type(allowed)~="boolean" or (allowed and (not prophet and charges<0 or not individual)) then allowed=nil end
    emit("GP_PROFILE",gpClass,individual,entry and text(entry.ActionUsageText),entry and text(entry.ActionEffectText),
         passive,description,allowed,site)
end
'''


def build_gp_advisor_query(unit_index: int) -> str:
    sentinel = SENTINEL
    return LUA_JSON + LUA_ENGINEER_RULE + LUA_INDIVIDUAL_WORKS + f"""
local rows,emit=rowSink()
{_lua_get_unit(unit_index)}
local uInfo = GameInfo.Units[unit:GetType()]
if not uInfo then {_bail("ERR:UNIT_INFO_NOT_FOUND")} end
local gp=unit:GetGreatPerson()
if not gp then {_bail("ERR:NOT_A_GREAT_PERSON")} end
local classInfo=GameInfo.GreatPersonClasses[gp:GetClass()]
local gpClass=classInfo and classInfo.GreatPersonClassType
if not gpClass then {_bail("ERR:UNKNOWN_GP_CLASS")} end
local classFacts = {{
    GREAT_PERSON_CLASS_SCIENTIST = {{"DISTRICT_CAMPUS", "YIELD_SCIENCE"}},
    GREAT_PERSON_CLASS_ENGINEER = {{"DISTRICT_INDUSTRIAL_ZONE", "YIELD_PRODUCTION"}},
    GREAT_PERSON_CLASS_MERCHANT = {{"DISTRICT_COMMERCIAL_HUB", "YIELD_GOLD"}},
    GREAT_PERSON_CLASS_WRITER = {{"DISTRICT_THEATER", "YIELD_CULTURE"}},
    GREAT_PERSON_CLASS_ARTIST = {{"DISTRICT_THEATER", "YIELD_CULTURE"}},
    GREAT_PERSON_CLASS_MUSICIAN = {{"DISTRICT_THEATER", "YIELD_CULTURE"}},
    GREAT_PERSON_CLASS_PROPHET = {{"DISTRICT_HOLY_SITE", "YIELD_FAITH"}},
    GREAT_PERSON_CLASS_COMANDANTE_GENERAL = {{"NONE"}},
    GREAT_PERSON_CLASS_GENERAL = {{"DISTRICT_ENCAMPMENT", "YIELD_PRODUCTION"}},
    GREAT_PERSON_CLASS_ADMIRAL = {{"DISTRICT_HARBOR", "YIELD_GOLD"}},
}}
local facts = classFacts[gpClass]
if not facts then {_bail("ERR:UNKNOWN_GP_CLASS")} end
local targetDist,yieldType = facts[1],facts[2]
-- Some individuals require a different district from their class default.
local individualId,site,wonder,requiresDistrict
local merchant=gpClass=="GREAT_PERSON_CLASS_MERCHANT"
pcall(function()
    local id=gp:GetIndividual()
    if type(id)~="number" or id<0 or id%1~=0 then return end
    individualId=id
    local person=GameInfo.GreatPersonIndividuals[id]
    if person.GreatPersonClassType and person.GreatPersonClassType~=gpClass then return end
    local required=person.ActionRequiresCompletedDistrictType
    wonder=gpClass=="GREAT_PERSON_CLASS_ENGINEER" and needsWonder(person)
    requiresDistrict=type(required)=="string" and required~=""
    if requiresDistrict then targetDist=required
    elseif wonder then targetDist="DISTRICT_WONDER"
    elseif merchant then
        local function enabled(v) return v==true or v==1 end
        if enabled(person.ActionRequiresVisibleLuxury) then site="visible luxury"
        elseif enabled(person.ActionRequiresUnownedTile) and enabled(person.ActionRequiresAdjacentOwnedTile) then
            site="unowned tile adjacent to owned territory"
        end
    end
end)
local charges = -1
pcall(function()
    local value=gp:GetActionCharges()
    if type(value)=="number" and value>=0 and value<math.huge and value%1==0 then charges=value end
end)
emit("GP_INFO",Locale.Lookup(unit:GetName()),gpClass,site and "" or targetDist,unit:GetX(),unit:GetY(),charges)
if gpClass=="GREAT_PERSON_CLASS_COMANDANTE_GENERAL" then
    if uInfo.UnitType~="UNIT_COMANDANTE_GENERAL" then {_bail("ERR:INVALID_COMANDANTE")} end
    local permission,passive
    pcall(function()
        local cmd=GameInfo.UnitCommands["UNITCOMMAND_ACTIVATE_GREAT_PERSON"]
        local allowed=UnitManager.CanStartCommand(unit,cmd.Hash,false,true)
        if type(allowed)=="boolean" then permission=allowed end
    end)
    pcall(function()
        local text=gp:GetPassiveEffectText()
        if type(text)=="string" and text~="" then passive=text end
    end)
    local effect
    pcall(function()
        local individual=GameInfo.GreatPersonIndividuals[gp:GetIndividual()]
        assert(individual.GreatPersonClassType==gpClass)
        local modifiers={{}}
        for row in GameInfo.GreatPersonIndividualActionModifiers() do
            if row.GreatPersonIndividualType==individual.GreatPersonIndividualType then modifiers[row.ModifierId]=true end
        end
        for row in GameInfo.ModifierStrings() do
            if modifiers[row.ModifierId] and row.Context=="Summary" then
                effect=Locale.Lookup(row.Text)
                break
            end
        end
    end)
    emit("GP_RETIREMENT",permission,passive,effect)
    emit("GP_ACTIVATION_PLOTS",nil)
    emit("GP_SCAN",true)
    print("GP_ADVISOR_JSON|"..encode({{schema_version=1,rows=rows}}))
    print("{sentinel}")
    return
end
{LUA_PERSON_SITES}
{LUA_ADMIRAL_ADVICE}
{LUA_GENERAL_ADVISOR}
{_PERSON_ADVICE}
local validPlotSet = {{}}
local highlightKnown = highlightEnabled and not generalHighlightsDisabled and pcall(function()
    local plots = gp:GetActivationHighlightPlots()
    assert(type(plots)=="table")
    local count=0
    for key,index in pairs(plots) do
        assert(type(key)=="number" and key>=1 and key%1==0)
        assert(type(index)=="number" and index>=0 and index%1==0 and not validPlotSet[index])
        count=count+1;validPlotSet[index]=true
    end
    for i=1,count do assert(plots[i]~=nil) end
end)
local coords=A()
local coordsKnown=highlightKnown and pcall(function()
    local vis=PlayersVisibility[me]
    for index in pairs(validPlotSet) do
        local revealed=vis:IsRevealed(index)
        assert(type(revealed)=="boolean")
        if revealed then
            local plot=Map.GetPlotByIndex(index)
            assert(plot and plot:GetIndex()==index)
            coords[#coords+1]=A({{plot:GetX(),plot:GetY()}})
        end
    end
    table.sort(coords,function(a,b)return a[2]==b[2] and a[1]<b[1] or a[2]<b[2] end)
end)
emit("GP_ACTIVATION_PLOTS",coordsKnown and coords or nil)
if site then
    emit("GP_SCAN",true)
    print("GP_ADVISOR_JSON|"..encode({{schema_version=1,rows=rows}}))
    print("{sentinel}")
    return
end
local citiesKnown=true
local yieldIdx = -1
if yieldType then pcall(function() yieldIdx = GameInfo.Yields[yieldType].Index end) end
local isCultural = gpClass == "GREAT_PERSON_CLASS_WRITER" or gpClass == "GREAT_PERSON_CLASS_ARTIST" or gpClass == "GREAT_PERSON_CLASS_MUSICIAN"
-- Capacity is compatibility with this individual's collection, not readiness
-- or a remaining-work count. Native highlights remain separate evidence.
local writerDetails
local writerInstances=gpClass=="GREAT_PERSON_CLASS_WRITER" and {{}} or nil
local isArtist=gpClass=="GREAT_PERSON_CLASS_ARTIST"
local artistName
local compatibleSlotsKnown,compatibleSlots=false,{{}}
if isCultural then
    local canCreate
    pcall(function()
        assert(culturalUnits[uInfo.UnitType]==gpClass and unit:GetOwner()==me)
        local command=GameInfo.UnitCommands["UNITCOMMAND_ACTIVATE_GREAT_PERSON"]
        assert(type(command.Hash)=="number")
        local allowed,results=UnitManager.CanStartCommand(unit,command.Hash,false,true)
        if type(allowed)=="boolean" then
            canCreate=allowed
            if allowed and writerInstances and type(results)=="table" then
                writerDetails=results[UnitOperationResults.ADDITIONAL_DESCRIPTION]
            end
        end
    end)
    emit("GP_CREATE_NOW",canCreate)
    compatibleSlotsKnown,compatibleSlots=pcall(function()
        local individual=GameInfo.GreatPersonIndividuals[gp:GetIndividual()]
        assert(individual and individual.GreatPersonClassType==gpClass)
        if isArtist then artistName=individual.Name end
        local objects,matched,allowed={{}},{{}},{{}}
        for _,work in pairs(individualWorks(individual)) do
            if work.GreatPersonIndividualType and individual.GreatPersonIndividualType then
                assert(work.GreatPersonIndividualType==individual.GreatPersonIndividualType)
            end
            assert(type(work.GreatWorkObjectType)=="string" and work.GreatWorkObjectType~="")
            objects[work.GreatWorkObjectType]=true
        end
        assert(next(objects))
        for rule in GameInfo.GreatWork_ValidSubTypes() do
            if objects[rule.GreatWorkObjectType] then
                assert(type(rule.GreatWorkSlotType)=="string" and rule.GreatWorkSlotType~="")
                allowed[rule.GreatWorkSlotType]=true;matched[rule.GreatWorkObjectType]=true
            end
        end
        for object in pairs(objects) do assert(matched[object]) end
        return allowed
    end)
end
local function slotCompatible(bldgs,building,slot)
    local typ=bldgs:GetGreatWorkSlotType(building,slot)
    assert(type(typ)=="number" and typ>=0 and typ<math.huge and typ==math.floor(typ), "GREAT_WORK_SLOT_TYPE_UNKNOWN")
    local info=GameInfo.GreatWorkSlotTypes[typ]
    assert(info and type(info.GreatWorkSlotType)=="string", "GREAT_WORK_SLOT_TYPE_UNKNOWN")
    return compatibleSlots[info.GreatWorkSlotType]==true
end
-- A work elsewhere in the city does not affect this building's theme.
local function displaysArtist(bldgs,works)
    if #works==0 then return false end
    assert(type(artistName)=="string" and artistName~="")
    local known=true
    for _,index in ipairs(works) do
        local ok,creator=pcall(function() return bldgs:GetCreatorNameFromIndex(index) end)
        if ok and creator==artistName then return true end
        if not ok or type(creator)~="string" or creator=="" then known=false end
    end
    assert(known)
    return false
end
local targetDistInfo = GameInfo.Districts[targetDist]
if not targetDistInfo then {_bail("ERR:DISTRICT_NOT_FOUND")} end
for i, city in Players[me]:GetCities():Members() do
    local cityOK = pcall(function()
        assert(city:GetOwner()==me, "CITY_OWNER_CHANGED")
        local sites={{}}
        -- HasDistrict(base) is false for a replacement such as Mali's Suguba.
        -- Resolve the actual site and keep the native highlight independent.
        for _,dObj in city:GetDistricts():Members() do
            local kind=GameInfo.Districts[dObj:GetType()].DistrictType
            local replacement=GameInfo.DistrictReplaces[kind]
            if kind==targetDist or (replacement and replacement.ReplacesDistrictType==targetDist) then
                local suitable
                if wonder then
                    local finished=Map.GetPlot(dObj:GetX(),dObj:GetY()):IsWonderComplete()
                    assert(type(finished)=="boolean")
                    suitable=not finished
                else
                    suitable=dObj:IsComplete()
                    assert(type(suitable)=="boolean")
                end
                if suitable then
                    sites[#sites+1]=dObj
                    if not wonder then break end
                end
            end
        end
        -- Use the center as a reference for palace and wonder capacity without a required district.
        if #sites==0 and isCultural and not requiresDistrict then sites[1]=city end
        for _,site in ipairs(sites) do
            local district=site~=city
            local dx,dy=site:GetX(),site:GetY()
            local pPlot = Map.GetPlot(dx, dy)
            local plotIdx = pPlot:GetIndex()
            local canAct = nil
            if highlightKnown then canAct = validPlotSet[plotIdx] == true end
            local dist = Map.GetPlotDistance(unit:GetX(), unit:GetY(), dx, dy)
            local cityYield = nil
            if yieldIdx >= 0 then
                pcall(function() local v=city:GetYield(yieldIdx);if type(v)=="number" and v==v and math.abs(v)<math.huge then cityYield=v end end)
            end
            local slotsFree = -1
            local slotsTotal = -1
            local sameArtistFree = -1
            local cityWorks=writerInstances and {{}}
            if isCultural then
                pcall(function()
                    local capacityKnown=compatibleSlotsKnown
                    if not capacityKnown and not cityWorks then return end
                    local bldgs = city:GetBuildings()
                    local free = 0
                    local total = 0
                    local repeatFree = 0
                    for bld in GameInfo.Buildings() do
                        local has=bldgs:HasBuilding(bld.Index)
                        assert(type(has)=="boolean", "BUILDING_PRESENCE_UNKNOWN")
                        if has then
                            local priorFree,stored=free,{{}}
                            local count=bldgs:GetNumGreatWorkSlots(bld.Index)
                            assert(type(count)=="number" and count>=0 and count<math.huge and count==math.floor(count), "GREAT_WORK_SLOT_COUNT_UNKNOWN")
                            for slot=0,count-1 do
                                local work=bldgs:GetGreatWorkInSlot(bld.Index,slot)
                                assert(type(work)=="number" and work>=-1 and work<math.huge and work==math.floor(work), "GREAT_WORK_SLOT_UNKNOWN")
                                if cityWorks and work>=0 then
                                    local ok,wt=pcall(function()return bldgs:GetGreatWorkTypeFromIndex(work)end)
                                    if ok and type(wt)=="number" then cityWorks[work]=wt end
                                end
                                if isArtist and work>=0 then stored[#stored+1]=work end
                                if capacityKnown then
                                    local compatible
                                    capacityKnown,compatible=pcall(slotCompatible,bldgs,bld.Index,slot)
                                    if capacityKnown and compatible then
                                        total=total+1
                                        if work==-1 then free=free+1 end
                                    end
                                end
                            end
                            if isArtist and free>priorFree and repeatFree>=0 then
                                local known,same=pcall(displaysArtist,bldgs,stored)
                                if not known then repeatFree=-1
                                elseif same then repeatFree=repeatFree+(free-priorFree) end
                            end
                        end
                    end
                    if not capacityKnown then return end
                    if isArtist then sameArtistFree=repeatFree end
                    slotsFree = free
                    slotsTotal = total
                end)
            end
            assert(city:GetOwner()==me, "CITY_OWNER_CHANGED")
            if cityWorks then for index,wt in pairs(cityWorks) do writerInstances[index]=wt end end
            if district or slotsTotal>0 or canAct==true then
                local tag=district and "GP_CITY" or "GP_CITY_CENTER"
                if isArtist then
                    emit(tag,Locale.Lookup(city:GetName()),city:GetID(),dx,dy,canAct,dist,cityYield,slotsFree,slotsTotal,sameArtistFree)
                else
                    emit(tag,Locale.Lookup(city:GetName()),city:GetID(),dx,dy,canAct,dist,cityYield,slotsFree,slotsTotal)
                end
            elseif slotsTotal<0 then
                citiesKnown=false
            end
        end
    end)
    if not cityOK then citiesKnown=false end
end
{LUA_WRITER_ADVICE}
emit("GP_SCAN",citiesKnown)
print("GP_ADVISOR_JSON|"..encode({{schema_version=1,rows=rows}}))
print("{sentinel}")
"""


def _advisor_plots(value):
    if value is None:
        return None
    if type(value) is not list or any(type(xy) is not list or not valid_cells(xy, "ii") for xy in value):
        raise ValueError("Malformed native great person highlights")
    plots = [tuple(xy) for xy in value]
    if len(set(plots)) != len(plots) or any(min(xy) < 0 for xy in plots):
        raise ValueError("Invalid or repeated activation plot")
    return plots


def parse_gp_advisor_response(lines: list[str]) -> GPAdvisorResult | None:
    gp_name = gp_class = target_district = ""
    gp_x = gp_y = 0
    charges = -1
    cities: list[GPAdvisorCity] = []
    cities_known = None
    activation_plots = transfer_plots = general = None
    admiral = {}
    profile = {}
    profile_class = site_hint = None
    can_retire = passive_effect = retirement_effect = None
    can_create_now = None
    seen, city_ids, sites = set(), set(), set()
    for row in decode_rows(lines, "GP_ADVISOR_JSON"):
        tag = row[0]
        if tag not in {"GP_CITY", "GP_CITY_CENTER"}:
            if tag in seen or tag not in {"GP_INFO", "GP_ACTIVATION_PLOTS", "GP_SCAN", "GP_PROFILE", "GP_TRANSFERS", "GP_GENERAL", "GP_ADMIRAL", "GP_RETIREMENT", "GP_CREATE_NOW", "GP_WRITER_WORKS"}:
                raise ValueError("Unexpected or repeated GP advisor evidence")
            seen.add(tag)
        if tag == "GP_INFO":
            if len(row) != 7 or not valid_cells(row[1:], "sssiii"):
                raise ValueError('Malformed GP advisor identity')
            if not all(row[1:3]) or min(row[4:6]) < 0 or row[6] < -1:
                raise ValueError("Invalid GP advisor identity")
            gp_name, gp_class, target_district = row[1:4]
            gp_x, gp_y, charges = int(row[4]), int(row[5]), int(row[6])
        elif tag == "GP_RETIREMENT":
            if len(row) != 4 or not valid_cells(row[1:], "BSS"):
                raise ValueError("Malformed Comandante retirement observation")
            can_retire, passive_effect, retirement_effect = row[1:]
        elif tag == "GP_GENERAL":
            general = parse_general(row)
        elif tag == "GP_PROFILE":
            if (len(row) != 9 or not valid_cells(row[3:], "SSBSBS")
                    or row[1] not in ("GREAT_PERSON_CLASS_MERCHANT", "GREAT_PERSON_CLASS_SCIENTIST",
                                      "GREAT_PERSON_CLASS_ENGINEER", "GREAT_PERSON_CLASS_PROPHET")
                    or row[2] is not None and (type(row[2]) is not int or row[2] < 0)
                    or (row[5] is not True and row[6] is not None)
                    or row[8] not in (None, "visible luxury", "unowned tile adjacent to owned territory")
                    or row[8] and row[1] != "GREAT_PERSON_CLASS_MERCHANT"):
                raise ValueError("Invalid Great Person observations")
            profile_class, site_hint = row[1], row[8]
            profile = dict(individual_id=row[2], action_usage=row[3], action_effect=row[4],
                           has_passive=row[5], passive_effect=row[6], can_activate_here=row[7])
        elif tag == "GP_ACTIVATION_PLOTS":
            if len(row) != 2:
                raise ValueError("Malformed native great person highlights")
            activation_plots = _advisor_plots(row[1])
        elif tag == "GP_TRANSFERS":
            if len(row) != 2:
                raise ValueError("Malformed Great Person transfer sites")
            transfer_plots = _advisor_plots(row[1])
        elif tag == "GP_ADMIRAL":
            if (len(row) != 5 or not valid_cells(row[2:4], "SB")
                    or row[1] is not None and (type(row[1]) is not int or row[1] < 0)):
                raise ValueError("Malformed Admiral observations")
            admiral = dict(admiral_individual=row[1], admiral_passive=row[2], admiral_can_retire=row[3],
                           admiral_area=_advisor_plots(row[4]))
        elif tag == "GP_SCAN":
            if len(row) != 2 or type(row[1]) is not bool:
                raise ValueError('Malformed GP advisor scan marker')
            cities_known = row[1]
        elif tag == "GP_WRITER_WORKS":
            if (len(row) != 4 or type(row[1]) is not int or row[1] < 0
                    or type(row[2]) is not list or not row[2]):
                raise ValueError("Malformed writer catalog")
            works, indices = {}, set()
            for item in row[2]:
                if (type(item) is not list or len(item) != 3 or type(item[0]) is not str
                        or not re.fullmatch(r"GREATWORK_[A-Z0-9_]+", item[0]) or item[0] in works):
                    raise ValueError("Invalid or repeated writer title")
                key, index, turn = item
                if index is None and turn is None:
                    works[key] = None
                elif type(index) is not int or type(turn) is not int or min(index, turn) < 0 or index in indices:
                    raise ValueError("Invalid or repeated writer instance")
                else:
                    works[key] = (index, turn)
                    indices.add(index)
            preview = row[3]
            if preview is not None:
                if (type(preview) is not list or not preview
                        or any(type(key) is not str or key not in works for key in preview)
                        or len(set(preview)) != len(preview)):
                    raise ValueError("Invalid writer command preview")
                if all(works[key] is None for key in preview):
                    profile["writer_preview"] = tuple(preview)
            profile.update(individual_id=row[1], writer_works=works)
        elif tag == "GP_CREATE_NOW":
            if len(row) != 2 or row[1] is not None and type(row[1]) is not bool:
                raise ValueError("Malformed great work eligibility")
            can_create_now = row[1]
        elif tag in {"GP_CITY", "GP_CITY_CENTER"}:
            if (len(row) not in (10, 11) or len(row) == 11 and gp_class != "GREAT_PERSON_CLASS_ARTIST"
                    or not valid_cells(row[1:10], "siiiBiNii")):
                raise ValueError('malformed advisor city')
            site = tuple(row[3:5])
            # A city can have multiple wonder sites, each with its own highlight.
            wonder = gp_class == "GREAT_PERSON_CLASS_ENGINEER" and target_district == "DISTRICT_WONDER"
            if min(row[2], *site, row[6]) < 0 or (row[2] in city_ids and not wonder) or site in sites:
                raise ValueError("Invalid or repeated GP advisor city or site")
            city_ids.add(row[2])
            sites.add(site)
            if row[8:10] != [-1, -1] and not 0 <= row[8] <= row[9]:
                raise ValueError("Inconsistent GP advisor slot counts")
            same_artist_free = row[10] if len(row) == 11 else -1
            if type(same_artist_free) is not int or not -1 <= same_artist_free <= row[8]:
                raise ValueError("Inconsistent same-artist slot count")
            cities.append(GPAdvisorCity(
                city_name=row[1], city_id=int(row[2]), district_x=int(row[3]), district_y=int(row[4]),
                can_activate=row[5], distance=int(row[6]), city_yield=row[7],
                slots_free=int(row[8]), slots_total=int(row[9]), city_center_reference=tag == "GP_CITY_CENTER",
                same_artist_slots_free=same_artist_free,
            ))
    if profile_class and gp_class != profile_class:
        raise ValueError("Great Person evidence for a different class")
    if bool(target_district) == bool(site_hint) or (site_hint and cities):
        raise ValueError("Conflicting or missing activation site")
    expected = {"GP_INFO", "GP_ACTIVATION_PLOTS", "GP_SCAN"}
    if gp_class in ("GREAT_PERSON_CLASS_GENERAL", "GREAT_PERSON_CLASS_ADMIRAL"):
        expected.add("GP_" + gp_class.removeprefix("GREAT_PERSON_CLASS_"))
    if gp_class == "GREAT_PERSON_CLASS_COMANDANTE_GENERAL":
        expected.add("GP_RETIREMENT")
        profile["passive_effect"] = passive_effect
    if gp_class in {"GREAT_PERSON_CLASS_WRITER", "GREAT_PERSON_CLASS_ARTIST", "GREAT_PERSON_CLASS_MUSICIAN"}:
        expected.add("GP_CREATE_NOW")
        if gp_class == "GREAT_PERSON_CLASS_WRITER" and "GP_WRITER_WORKS" in seen:
            expected.add("GP_WRITER_WORKS")
            if can_create_now is not True:
                profile.pop("writer_preview", None)
    elif any(city.city_center_reference for city in cities):
        raise ValueError("Only a cultural advisor can use a city-center reference")
    if "GP_TRANSFERS" in seen and gp_class.replace("GREAT_PERSON_CLASS_", "UNIT_GREAT_", 1) not in PERSON_UNITS:
        raise ValueError("Unexpected transfer evidence for this Great Person class")
    if seen - {"GP_PROFILE", "GP_TRANSFERS"} != expected:
        raise ValueError("Incomplete GP advisor report")
    return GPAdvisorResult(
        gp_name=gp_name, gp_class=gp_class, target_district=target_district, can_create_now=can_create_now,
        can_retire=can_retire, retirement_effect=retirement_effect,
        activation_site=site_hint, general=general, transfer_plots=transfer_plots,
        **profile,
        gp_x=gp_x, gp_y=gp_y, charges=charges, cities=cities, cities_known=cities_known, activation_plots=activation_plots,
        **admiral,
    )
