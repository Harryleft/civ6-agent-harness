import re

from civ_mcp.lua._helpers import _bail
from civ_mcp.lua._witness import W_CORE, emit, j, one_row


_LUA_PILLAGE_PLOT = W_CORE + '''
local function pillageState(location,allowEmpty,actor)
    local x,y=location:GetX(),location:GetY()
    assert(type(x)=="number" and type(y)=="number" and x>=0 and y>=0)
    local plot=Map.GetPlot(x,y)
    assert(plot)
    local owner,index=plot:GetOwner(),plot:GetIndex()
    local improvement,district=plot:GetImprovementType(),plot:GetDistrictType()
    assert(type(owner)=="number" and type(index)=="number")
    assert(type(improvement)=="number" and type(district)=="number")
    local city=Cities.GetPlotPurchaseCity(plot)
    local cityID,cityOwner=-1,-1
    local states={}
    local function addState(key,value)
        assert(type(value)=="boolean")
        states[key]=value
    end
    if city then cityID,cityOwner=city:GetID(),city:GetOwner() end
    if improvement>=0 then addState("improvement:"..improvement,plot:IsImprovementPillaged()) end
    if district>=0 then
        assert(city and cityOwner==owner)
        addState("district:"..district,city:GetDistricts():IsPillaged(district,index))
        local cityBuildings=city:GetBuildings()
        local ids=cityBuildings:GetBuildingsAtLocation(index)
        assert(type(ids)=="table")
        local function integer(value,minimum)
            return type(value)=="number" and value>=minimum and value<math.huge
                and value==math.floor(value)
        end
        local count,seen=0,{}
        for key,id in pairs(ids) do
            assert(integer(key,1),"BUILDING_LIST_KEY_INVALID")
            assert(integer(id,0) and not seen[id],"BUILDING_ID_INVALID_OR_DUPLICATE")
            seen[id]=true
            count=count+1
        end
        for i=1,count do assert(ids[i]~=nil,"BUILDING_LIST_SPARSE") end
        for i=1,count do
            local id=ids[i]
            addState("building:"..id,cityBuildings:IsPillaged(id))
        end
    end
    local keys={}
    for key in pairs(states) do
        table.insert(keys,key)
    end
    assert(allowEmpty or #keys>0)
    table.sort(keys)
    local target=table.concat({owner,index,cityOwner,cityID,improvement,district},",")
    -- Pirate treasure can belong to a player even when the land is unclaimed.
    -- Bind the improvement owner across eligibility, submission and readback.
    local treasureOwner
    local info=actor and GameInfo.Units and GameInfo.Units[actor:GetType()]
    if info and info.UnitType=="UNIT_PIRATES" and improvement>=0 and district==-1
        and improvement==GameInfo.Improvements.IMPROVEMENT_BURIED_TREASURE.Index then
        treasureOwner=wInt(plot:GetImprovementOwner(),-1,"TREASURE_OWNER_UNKNOWN")
        target=target..","..treasureOwner
    end
    local encoded={target}
    for _,key in ipairs(keys) do table.insert(encoded,key..":"..tostring(states[key])) end
    return {x=x,y=y,owner=owner,index=index,improvement=improvement,district=district,
            target=target,states=states,keys=keys,treasureOwner=treasureOwner,
            fingerprint=table.concat(encoded,";")}
end
local function pillageDamage(before,now)
    assert(now.target==before.target and #now.keys==#before.keys)
    local damaged={}
    for _,key in ipairs(before.keys) do
        assert(type(now.states[key])=="boolean")
        if before.states[key]==false and now.states[key]==true then
            table.insert(damaged,key)
        else assert(now.states[key]==before.states[key]) end
    end
    assert(#damaged==1)
    return damaged[1]
end
'''

_LUA_PILLAGE_STATE = _LUA_PILLAGE_PLOT + '''
local function pillageEligibility(unit,me)
    local scope=wScope(me)
    scope.id,scope.unitType=unit:GetID(),wInt(unit:GetType(),0)
    assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
    assert(unit:GetOwner()==me,"UNIT_OWNER_CHANGED")
    local state=pillageState(unit,false,unit)
    if state.treasureOwner~=nil then
        assert(state.treasureOwner~=me and state.states[state.keys[1]]==false,"TREASURE_NOT_AVAILABLE")
    end
    local unclaimedTreasure=state.treasureOwner~=nil and state.owner==-1
    if not unclaimedTreasure then
        assert(state.owner>=0 and state.owner~=me,"NOT_ENEMY_TARGET")
        assert(Players[me]:GetDiplomacy():IsAtWarWith(state.owner)==true,"NOT_AT_WAR")
    end
    local operation=GameInfo.UnitOperations["UNITOPERATION_PILLAGE"]
    assert(operation and type(operation.Hash)=="number" and UnitOperationTypes
        and operation.Hash==UnitOperationTypes.PILLAGE,"OPERATION_UNAVAILABLE")
    assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNAVAILABLE")
    local allowed=UnitManager.CanStartOperation(unit,operation.Hash,nil,false,true)
    assert(type(allowed)=="boolean","ELIGIBILITY_UNKNOWN")
    assert(allowed,"CANNOT_PILLAGE")
    -- Do not carry the pre-query actor and target snapshot across the native
    -- eligibility boundary without checking that the same facts still hold.
    local current=wUnit(me,scope.id,"UNIT_ID_CHANGED",true)
    local now=pillageState(current,false,current)
    current=wUnit(me,scope.id,"UNIT_ID_CHANGED",true)
    assert(current:GetType()==scope.unitType and current:GetX()==state.x and current:GetY()==state.y,"PILLAGE_ACTOR_CHANGED")
    assert(now.x==state.x and now.y==state.y and now.fingerprint==state.fingerprint,"PILLAGE_TARGET_CHANGED")
    assert(unclaimedTreasure or Players[me]:GetDiplomacy():IsAtWarWith(now.owner)==true,"NOT_AT_WAR")
    assert(sameScope(scope) and UI.IsGameCoreBusy()==false,"PILLAGE_CONTEXT_CHANGED")
    return state,operation,scope
end
'''


def build_pillage_preflight(unit_id: int) -> str:
    return emit(f'''
local me=Game.GetLocalPlayer()
local unit
local known,state=pcall(function()
    unit=wUnit(me,{unit_id},"UNIT_ID_CHANGED")
    return pillageEligibility(unit,me)
end)
if not known then print("ERR:PILLAGE_REFUSED|"..tostring(state))
else print("PILLAGE_PREPARED|"..unit:GetID().."|"..state.x.."|"..state.y.."|"..state.fingerprint) end
''', _LUA_PILLAGE_STATE)


def build_pillage_unit(unit_id: int, x: int, y: int, fingerprint: str, token: str) -> str:
    return emit(f'''
local me=Game.GetLocalPlayer()
local unit
local known,state,operation,request=pcall(function()
    unit=wUnit(me,{unit_id},"PILLAGE_TARGET_CHANGED",true)
    assert(unit:GetX()=={x} and unit:GetY()=={y},"PILLAGE_TARGET_CHANGED")
    return pillageEligibility(unit,me)
end)
if not known then {_bail('ERR:PILLAGE_REFUSED|Atomic eligibility or target unavailable; no action submitted')} end
if state.fingerprint ~= {j(fingerprint)} then
    {_bail("ERR:PILLAGE_TARGET_CHANGED|Original target changed; no action submitted")}
end
request.token,request.before,request.entered={j(token)},state,true
__civmcpPillageRequest=request
UnitManager.RequestOperation(unit,operation.Hash)
print("OK:PILLAGE_REQUESTED|unit:"..unit:GetID())
''', _LUA_PILLAGE_STATE)


def build_pillage_query(unit_id: int, token: str) -> str:
    return emit(f'''
local me=Game.GetLocalPlayer()
local record=__civmcpPillageRequest
local known,state=pcall(function()
    assert(record and record.token=={j(token)} and record.id=={unit_id} and record.entered==true)
    assert(sameScope(record),"SCOPE_CHANGED_OR_UNKNOWN")
    local unit=wUnit(me,{unit_id},"UNIT_ID_CHANGED",true)
    assert(unit:GetType()==record.unitType,"UNIT_TYPE_CHANGED")
    assert(UI.IsGameCoreBusy()==false)
    local now=pillageState(unit,false,unit)
    assert(now.x==record.before.x and now.y==record.before.y)
    local damage=pillageDamage(record.before,now)
    -- Target getters can re-enter the engine; the snapshot must still bind the same actor and scope.
    unit=wUnit(me,record.id,"UNIT_ID_CHANGED",true)
    assert(unit:GetType()==record.unitType and unit:GetX()==record.before.x and unit:GetY()==record.before.y)
    assert(UI.IsGameCoreBusy()==false and sameScope(record),"SCOPE_CHANGED_OR_UNKNOWN")
    return damage
end)
if known then
    print("PILLAGE_DAMAGE|"..record.token.."|"..record.owner.."|"..record.id
        .."|"..record.before.x.."|"..record.before.y.."|"..record.before.fingerprint.."|"..state)
end
''', _LUA_PILLAGE_STATE)


def confirm_pillage(rows: list[str], owner: int, unit_id: int, token: str, target: tuple[int, int], fingerprint: str) -> str | None:
    row = one_row(rows, "PILLAGE_DAMAGE|", 8)
    if row is None:
        return None
    x, y = target
    if (row[1:7] == [token, str(owner),
                    str(unit_id), str(x), str(y),
                    fingerprint]
            and re.fullmatch(r"(?:improvement|district|building):\d+", row[7])):
        return (f"PILLAGED|unit:{row[3]}|at:{x},{y}|damaged:{row[7]}"
                "|Native damage confirmed; yields not measured.")
    return None
