from __future__ import annotations

import math

from civ_mcp.observation import Observation
from civ_mcp.lua._helpers import _int
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, valid_cells
from civ_mcp.lua._query_lib import LUA_FINITE_NN, LUA_READ_SAFE, LUA_RELIGION_NAME, LUA_RELIGION_SLOTS, end_lua
from civ_mcp.lua.models import DemographicEntry, SpaceProject, VictoryPlayerProgress, VictoryProgress


def _num(value, *, nonneg: bool = False) -> float | None:
    try: n = float(value); return n if math.isfinite(n) and (not nonneg or n >= 0) else None
    except (ValueError, TypeError): return None

def _number(value: str) -> float | None: return _num(value, nonneg=True)
def _forecast(value: str) -> float | None: return _num(value, nonneg=False)


_LUA_READ = LUA_JSON + LUA_READ_SAFE + LUA_FINITE_NN + r"""local rows,emit=rowSink()
local function number(v) if finiteNonnegative(v) then return v end end
local function numObs(fn) return number(observed(fn)) end
local function religionID(v)
    if type(v)~="number" or v~=v or math.abs(v)==math.huge or v%1~=0 or v<-1 then return nil end
    if v==-1 or observed(function() return GameInfo.Religions[v] end) then return v end
end
local function wire(v)
    if v==nil then return "unknown" end
    return (tostring(v):gsub("|","/"):gsub(".",function(c) local b=string.byte(c); return (b<32 or b==127) and " " or c end))
end
local function projectTypes()
    local t={"PROJECT_LAUNCH_EARTH_SATELLITE","PROJECT_LAUNCH_MOON_LANDING"}
    if GameInfo.Projects["PROJECT_LAUNCH_MARS_BASE"] then t[#t+1]="PROJECT_LAUNCH_MARS_BASE"
    else for _,k in ipairs({"PROJECT_LAUNCH_MARS_REACTOR","PROJECT_LAUNCH_MARS_HABITATION","PROJECT_LAUNCH_MARS_HYDROPONICS"}) do t[#t+1]=k end end
    t[#t+1]="PROJECT_LAUNCH_EXOPLANET_EXPEDITION"; return t
end
"""

_LUA_PROJECTS = r"""for _,projType in ipairs(projectTypes()) do
    local row=GameInfo.Projects[projType]
    if row then
        local techType=row.PrereqTech or ""; local tech=GameInfo.Technologies[techType]
        local hasTech=techType=="" or observed(function() return p:GetTechs():HasTech(tech.Index) end)
        local completed=numObs(function() return p:GetStats():GetNumProjectsAdvanced(row.Index) end)
        local status,pct,turns,cost,cityName,building,queuesKnown,eligibilityKnown,canProduce="unknown",nil,nil,nil,"",false,true,true,false
        local okCities=pcall(function() for _,city in p:GetCities():Members() do
            local bq=city:GetBuildQueue(); local okHash,hash=pcall(function() return bq:GetCurrentProductionTypeHash() end)
            if not okHash or (hash~=nil and (type(hash)~="number" or hash~=hash or math.abs(hash)==math.huge)) then queuesKnown=false end
            if okHash and hash==row.Hash then
                building,cityName,cost=true,Locale.Lookup(city:GetName()),numObs(function() return bq:GetProjectCost(row.Index) end)
                local prog=numObs(function() return bq:GetProjectProgress(row.Index) end)
                if cost and cost>0 and prog then pct=math.floor(prog*100/cost) end; turns=numObs(function() return bq:GetTurnsLeft(row.Hash) end)
            end
            local listed,ready=observed(function() return bq:CanProduce(row.Hash,true) end),observed(function() return bq:CanProduce(row.Hash,false,true) end)
            if type(listed)~="boolean" or type(ready)~="boolean" then eligibilityKnown=false
            elseif listed and ready then canProduce=true; if not cost then cost=numObs(function() return bq:GetProjectCost(row.Index) end) end end
        end end)
        if not okCities then queuesKnown,eligibilityKnown=false,false end
        if not canProduce and not eligibilityKnown then canProduce=nil end
        if building then status="building" elseif completed and completed>0 then status="completed"
        elseif queuesKnown and completed==0 then if hasTech==false then status="locked" elseif hasTech==true and canProduce~=nil then status=canProduce and "ready" or "blocked" end end
        if status=="blocked" then
            local missing={}
            local known=pcall(function()
                for rule in GameInfo.ProjectPrereqs() do
                    if rule.ProjectType==projType then
                        local prereq=GameInfo.Projects[rule.PrereqProjectType]
                        local count=p:GetStats():GetNumProjectsAdvanced(prereq.Index)
                        if count<rule.MinimumPlayerInstances then
                            missing[#missing+1]=rule.PrereqProjectType.." "..count.."/"..rule.MinimumPlayerInstances
                        end
                    end
                end
            end)
            if known and #missing>0 then emit("SPACEBLOCKERS",projType,table.concat(missing,", ")) end
        end
        emit("SPACEPROJ",wire(projType),wire(Locale.Lookup(row.Name)),status,pct,turns,cost,wire(techType),hasTech,wire(cityName),canProduce,completed)
    end
end
"""

_LUA_VICTORY_FACTS = r"""do
local me=Game.GetLocalPlayer(); local diplo=Players[me]:GetDiplomacy(); emit("VICTORY_CONTEXT",Game.GetCurrentGameTurn(),me)
local enabledKnown,enabled=true,{}
local okV=pcall(function() for row in GameInfo.Victories() do local v=observed(function() return Game.IsVictoryEnabled(row.Index) end); if type(v)~="boolean" then enabledKnown=false elseif v then enabled[#enabled+1]=row.VictoryType end end end)
if not okV then enabledKnown=false end; emit("VICTORY_ENABLED_KNOWN",enabledKnown)
for _,key in ipairs(enabled) do emit("VENABLED",wire(key)) end
emit("DIPLO_REQUIRED",(numObs(function() return GlobalParameters.DIPLOMATIC_VICTORY_POINTS_REQUIRED end)))
local majors,religionCount,religionKnown={},{},true
for id=0,62 do local p=Players[id]; if p and p:IsMajor() and p:IsAlive() then
    majors[#majors+1]=id; local rel=religionID(observed(function() return p:GetReligion():GetReligionInMajorityOfCities() end))
    if rel==nil then religionKnown=false elseif rel>=0 then religionCount[rel]=(religionCount[rel] or 0)+1 end
end end
local contactsKnown=true
for _,id in ipairs(majors) do
    local p,met=Players[id],id==me
    if not met then local v=observed(function() return diplo:HasMet(id) end); if type(v)=="boolean" then met=v else contactsKnown=false end end
    if met then
        local name=observed(function() return Locale.Lookup(PlayerConfigurations[id]:GetCivilizationShortDescription()) end); local st=p:GetStats()
        local sci,need,rate,dip=numObs(function() return st:GetScienceVictoryPoints() end),numObs(function() return st:GetScienceVictoryPointsTotalNeeded() end),numObs(function() return st:GetScienceVictoryPointsPerTurn() end),numObs(function() return st:GetDiplomaticVictoryPoints() end)
        local spaceports,portsKnown=0,true
        local okPorts=pcall(function() for _,city in p:GetCities():Members() do for _,d in city:GetDistricts():Members() do
            local row=GameInfo.Districts[d:GetType()]
            if row and row.DistrictType=="DISTRICT_SPACEPORT" then local c=observed(function() return d:IsComplete() end); if type(c)~="boolean" then portsKnown=false elseif c then spaceports=spaceports+1 end end
        end end end)
        local portsVerified=spaceports; if not okPorts or not portsKnown then spaceports=nil end
        local adv,advKnown=0,true
        for _,key in ipairs(projectTypes()) do local row=GameInfo.Projects[key]; if row then local cnt=numObs(function() return st:GetNumProjectsAdvanced(row.Index) end); if cnt then adv=adv+cnt else advKnown=false end end end
        if not advKnown then adv=nil end
        local visiting,required,cultureKnown,team=numObs(function() return p:GetCulture():GetTouristsTo() end),0,true,observed(function() return p:GetTeam() end)
        if type(team)~="number" then cultureKnown=false end
        for _,other in ipairs(majors) do if other~=id then
            local ot=observed(function() return Players[other]:GetTeam() end)
            if type(ot)~="number" then cultureKnown=false elseif ot~=team then local dom=numObs(function() return Players[other]:GetCulture():GetStaycationers() end); if dom then required=math.max(required,dom) else cultureKnown=false end end
        end end
        required=cultureKnown and (required+1) or nil
        local founded=religionID(observed(function() return p:GetReligion():GetReligionTypeCreated() end))
        local converted=nil; if religionKnown and founded~=nil then converted=founded>=0 and (religionCount[founded] or 0) or 0 end
        emit("VFACT",id,wire(name),sci,need,spaceports,rate,dip,visiting,required,adv,converted,religionKnown and #majors or nil,portsVerified)
    end
end
emit("VICTORY_CONTACTS_KNOWN",contactsKnown); emit("VICTORY_COMPLETE")
end
"""


def build_victory_proximity_query() -> str:
    return end_lua(_LUA_READ + _LUA_VICTORY_FACTS + '\nprint("VICTORY_JSON|"..encode({schema_version=1,rows=rows}))')


def build_victory_progress_query() -> str:
    return end_lua(f"""{_LUA_READ}
{LUA_RELIGION_NAME}
local me=Game.GetLocalPlayer(); local pDiplo,pCul=Players[me]:GetDiplomacy(),Players[me]:GetCulture()
local culturePlayers,dPop,dMil,dFood,dGold,dLand,dProd={{}},{{}},{{}},{{}},{{}},{{}},{{}}
for i=0,62 do local p=Players[i]; if p and p:IsMajor() and p:IsAlive() then
    if i==me or observed(function() return pDiplo:HasMet(i) end)==true then
        culturePlayers[#culturePlayers+1]=i; local name=wire(Locale.Lookup(PlayerConfigurations[i]:GetCivilizationShortDescription())); local st=p:GetStats()
        local sciVP,sciNeed=numObs(function() return st:GetScienceVictoryPoints() end),numObs(function() return st:GetScienceVictoryPointsTotalNeeded() end)
        local diploVP,stay=numObs(function() return st:GetDiplomaticVictoryPoints() end),numObs(function() return p:GetCulture():GetStaycationers() end)
        local createdRel=religionID(observed(function() return p:GetReligion():GetReligionTypeCreated() end)); local hasRel=nil; if createdRel~=nil then hasRel=createdRel>=0 end
        local nCities=0; for _ in p:GetCities():Members() do nCities=nCities+1 end
        local pSci,pCulY,pGold2=p:GetTechs():GetScienceYield(),p:GetCulture():GetCultureYield(),p:GetTreasury():GetGoldYield()-p:GetTreasury():GetTotalMaintenance()
        emit("PLAYER",i,name,p:GetScore(),sciVP,sciNeed,diploVP,st:GetTourism(),st:GetMilitaryStrength(),st:GetNumTechsResearched(),st:GetNumCivicsCompleted(),st:GetNumCitiesFollowingReligion(),stay,hasRel,nCities,tonumber(string.format("%.1f",pSci)),tonumber(string.format("%.1f",pCulY)),tonumber(string.format("%.1f",pGold2)))
        if i==me then {_LUA_PROJECTS} end
        if i~=me then
            local dom=observed(function() return pCul:IsDominantOver(i) end); if type(dom)~="boolean" then dom=nil end
            emit("CULTURE",i,numObs(function() return pCul:GetTouristsFrom(i) end),numObs(function() return p:GetCulture():GetStaycationers() end),dom)
        end
        local holdsOriginal=observed(function()
            local known=true
            for _,city in p:GetCities():Members() do
                local original=observed(function()return city:IsOriginalCapital()end)
                if original==true then
                    local founder=observed(function()return city:GetOriginalOwner()end)
                    if founder==i then return true end
                    if type(founder)~="number" then known=false end
                elseif original~=false then known=false end
            end
            if known then return false end
        end)
        emit("CAPITAL",i,holdsOriginal)
        local majRel=religionID(observed(function() return p:GetReligion():GetReligionInMajorityOfCities() end)); local relName="unknown"
        if majRel==-1 then relName="none" elseif majRel~=nil then local r=GameInfo.Religions[majRel]; if r then relName=r.ReligionType end end; emit("RELMAJ",i,relName)
        if createdRel~=nil and createdRel>=0 then emit("RELFOUNDED",i,foundedReligionName(createdRel)) end
    end
    local totalPop,totalFood,totalProd,ownedPlots=0,0,0,0
    local landKnown,seenPlots=true,{{}}
    for _,c in p:GetCities():Members() do
        totalPop,totalFood,totalProd=totalPop+c:GetPopulation(),totalFood+c:GetYield(0),totalProd+c:GetYield(1)
        local pp=observed(function()return Map.GetCityPlots():GetPurchasedPlots(c)end)
        if type(pp)~="table" then landKnown=false else
            for _,index in pairs(pp) do
                if type(index)~="number" or index<0 or index%1~=0 then landKnown=false
                elseif not seenPlots[index] then seenPlots[index]=true; ownedPlots=ownedPlots+1 end
            end
        end
    end
    local mine=(i==me)
    dPop[#dPop+1]={{v=totalPop,mine=mine}}; dMil[#dMil+1]={{v=p:GetStats():GetMilitaryStrength(),mine=mine}}; dFood[#dFood+1]={{v=totalFood,mine=mine}}
    dGold[#dGold+1]={{v=p:GetTreasury():GetGoldYield()-p:GetTreasury():GetTotalMaintenance(),mine=mine}}; dLand[#dLand+1]={{v=landKnown and ownedPlots or nil,mine=mine}}; dProd[#dProd+1]={{v=totalProd,mine=mine}}
end end
for _,sid in ipairs(culturePlayers) do
    local src=Players[sid]; local cul=observed(function() return src:GetCulture() end); local fc=observed(function() return cul:GetTurnsUntilVictory() end)
    if type(fc)~="number" or fc~=fc or math.abs(fc)==math.huge then fc=nil end
    emit("CULTURE_NATIVE",sid,fc); local sTeam=observed(function() return src:GetTeam() end)
    for _,tid in ipairs(culturePlayers) do if sid~=tid then
        local tTeam=observed(function() return Players[tid]:GetTeam() end); local known=number(sTeam)~=nil and number(tTeam)~=nil and sTeam%1==0 and tTeam%1==0
        if not known or sTeam~=tTeam then
            local dom
            if known then dom=observed(function() return cul:IsDominantOver(tid) end) end
            if type(dom)~="boolean" then dom=nil end
            emit("CULTURE_DOMINANCE",sid,tid,dom)
        end
    end end
end
local function emitDemo(label,arr)
    local best,worst,total,myRank,myVal=-math.huge,math.huge,0,1,nil
    for _,e in ipairs(arr) do
        if e.v==nil then return end
        total=total+e.v; best=math.max(best,e.v); worst=math.min(worst,e.v)
        if e.mine then myVal=e.v end
    end
    if myVal==nil then return end
    for _,e in ipairs(arr) do if e.v>myVal then myRank=myRank+1 end end
    emit("DEMO",label,myRank,tonumber(string.format("%.1f",myVal)),tonumber(string.format("%.1f",best)),tonumber(string.format("%.1f",total/#arr)),tonumber(string.format("%.1f",worst)))
end
emitDemo("Population",dPop); emitDemo("Soldiers",dMil); emitDemo("CropYield",dFood); emitDemo("GNP",dGold); emitDemo("Land",dLand); emitDemo("Goods",dProd)
{LUA_RELIGION_SLOTS}
emit("RELSLOTS",religionSlots())
{_LUA_VICTORY_FACTS}
print("VICTORY_JSON|"..encode({{schema_version=1,rows=rows}}))""")


def _bool(value): return value if type(value) is bool else None
def _same(value): return value
def _fields(row, converters): return [convert(row[i]) for i, convert in enumerate(converters, 1)]


_PLAYER_FIELDS = (int, _same, _int, _number, _number, _number, _int, _int, _int, _int, _int, _number, _bool, _int, float, float, float)
_PROJECT_FIELDS = (_same, _same, _same, _number, _number, _number, _same, _bool, _same, _bool, _number)
_SCHEMA = {
    "PLAYER": "isnNNNnnnnnNBnnnn", "CULTURE": "sNNB", "CULTURE_NATIVE": "iN", "CULTURE_DOMINANCE": "iiB",
    "CAPITAL": "sB", "RELMAJ": "ss", "RELFOUNDED": "ss", "RELSLOTS": "NN", "SPACEPROJ": "sssNNNsBsBN", "SPACEBLOCKERS": "ss",
    "DEMO": "snnnnn", "VICTORY_CONTEXT": "nn", "VICTORY_ENABLED_KNOWN": "b", "VICTORY_CONTACTS_KNOWN": "b",
    "DIPLO_REQUIRED": "N", "VFACT": "isNNNNNNNNNNN", "VICTORY_COMPLETE": "", "VENABLED": "s",
}
_SINGLETONS = {"VICTORY_CONTEXT", "VICTORY_ENABLED_KNOWN", "VICTORY_CONTACTS_KNOWN", "VICTORY_COMPLETE", "DIPLO_REQUIRED", "RELSLOTS"}


def _records(lines):
    records = decode_rows(lines, "VICTORY_JSON")
    names = {row[1]: row[2] for row in records
             if row[0] in {"PLAYER", "VFACT"} and len(row) >= 3 and type(row[1]) is int and isinstance(row[2], str)}
    duplicate_names = len(set(names.values())) != len(names)
    labels = {pid: f"[{pid}] {name}" if duplicate_names else name for pid, name in names.items()}
    for row in records:
        if row[0] in {"PLAYER", "VFACT"} and len(row) >= 3 and type(row[1]) is int and row[1] in labels:
            row[2] = labels[row[1]]
        elif row[0] in {"CULTURE", "CAPITAL", "RELMAJ", "RELFOUNDED"} and len(row) >= 2 and type(row[1]) is int and row[1] in labels:
            row[1] = labels[row[1]]
    accepted, ambiguous, problems = {}, set(), []
    for row in records:
        tag = row[0]
        if not _valid_victory_row(row):
            problems.append(f"Victory response incomplete: malformed {tag} row")
            continue
        key_size = 1 if tag in _SINGLETONS else (3 if tag == "CULTURE_DOMINANCE" else 2)
        key = tuple(row[:key_size])
        if key in accepted:
            ambiguous.add(key)
            problems.append(f"Victory response incomplete: duplicate {key!r}")
        accepted[key] = row
    return [row for key, row in accepted.items() if key not in ambiguous], problems


def _parse_records(records) -> VictoryProgress:
    players, facts, space_projects = [], [], []
    blockers = {row[1]: row[2] for row in records if row[0] == "SPACEBLOCKERS"}
    our_tourists, their_stay, culture_forecasts, culture_dominance = {}, {}, {}, {}
    capitals, rel_majority, rel_founded_names, demographics, enabled_victories = {}, {}, {}, {}, set()
    religions_founded = religions_max = None; turn = local_player_id = diplomatic_vp_needed = None
    enabled_known = complete = contacts_known = False; contexts = completions = enabled_markers = 0
    for p in records:
        t = p[0]
        if t == "PLAYER": players.append(VictoryPlayerProgress(*_fields(p, _PLAYER_FIELDS)))
        elif t == "CULTURE": our_tourists[p[1]], their_stay[p[1]] = _number(p[2]), _number(p[3])
        elif t == "CULTURE_NATIVE": culture_forecasts[int(p[1])] = _forecast(p[2])
        elif t == "CULTURE_DOMINANCE": culture_dominance.setdefault(int(p[1]), {})[int(p[2])] = _bool(p[3])
        elif t == "CAPITAL": capitals[p[1]] = _bool(p[2])
        elif t == "RELMAJ": rel_majority[p[1]] = p[2]
        elif t == "RELFOUNDED": rel_founded_names[p[1]] = p[2]
        elif t == "RELSLOTS": religions_founded, religions_max = _number(p[1]), int(p[2]) if p[2] is not None else None
        elif t == "SPACEPROJ":
            space_projects.append(SpaceProject(*_fields(p, _PROJECT_FIELDS), missing_projects=blockers.get(p[1], "")))
        elif t == "DEMO": demographics[p[1]] = DemographicEntry(*_fields(p, (_same, int, float, float, float, float))[1:])
        elif t == "VICTORY_CONTEXT":
            contexts += 1
            if len(p) == 3: turn, local_player_id = _number(p[1]), _number(p[2])
        elif t == "VICTORY_ENABLED_KNOWN": enabled_markers += 1; enabled_known = p[1] is True
        elif t == "VICTORY_CONTACTS_KNOWN": contacts_known = p[1] is True
        elif t == "DIPLO_REQUIRED": diplomatic_vp_needed = _number(p[1])
        elif t == "VFACT": facts.append(p)
        elif t == "VICTORY_COMPLETE": completions += 1; complete = True
        elif t == "VENABLED": enabled_victories.add(p[1])
    seen = set()
    for fact in facts:
        ident = _number(fact[1]) if len(fact) > 1 else None
        if len(fact) != 14 or ident is None or not ident.is_integer() or ident > 62 or ident in seen: complete = False; continue
        pid = int(ident); seen.add(pid)
        player = next((x for x in players if x.player_id == pid), None)
        if player is None: player = VictoryPlayerProgress(pid, fact[2], 0, None, None, None, 0, 0, 0, 0, 0); players.append(player)
        (player.science_vp, player.science_vp_needed, player.spaceports, player.science_rate, player.diplomatic_vp,
         player.culture_visiting, player.culture_required, player.completed_space_projects,
         player.religion_civilizations, player.religion_civilizations_required) = map(_number, fact[3:13])
        player.spaceports_verified = _number(fact[13]) or 0
    complete = (complete and contexts == completions == enabled_markers == 1 and turn is not None and turn.is_integer()
                and local_player_id is not None and local_player_id.is_integer() and local_player_id in seen)
    return VictoryProgress(players=players, turn=turn, local_player_id=local_player_id, complete=complete, enabled_known=enabled_known,
        diplomatic_vp_needed=diplomatic_vp_needed, contacts_known=contacts_known, culture_turns_until_victory=culture_forecasts,
        culture_dominance=culture_dominance, our_tourists_from=our_tourists, their_staycationers=their_stay,
        capitals_held=capitals, religion_majority=rel_majority, religion_founded_names=rel_founded_names,
        religions_founded=religions_founded, religions_max=religions_max, demographics=demographics,
        space_projects=space_projects, enabled_victories=enabled_victories)


def parse_victory_progress_response(lines: list[str]) -> VictoryProgress:
    rows, problems = _records(lines)
    if problems: raise ValueError(problems[0])
    return _parse_records(rows)


def _valid_victory_row(row) -> bool:
    if not row or not isinstance(row[0], str) or row[0] not in _SCHEMA: return False
    tag, values = row[0], row[1:]
    if len(values) != len(_SCHEMA[tag]) or not valid_cells(values, _SCHEMA[tag]): return False
    try:
        if tag == "VICTORY_CONTEXT": return int(values[0]) >= 0 and 0 <= int(values[1]) <= 63
        if tag in {"PLAYER", "VFACT", "CULTURE_NATIVE"}: return 0 <= int(values[0]) <= 62
        if tag == "CULTURE_DOMINANCE": return all(0 <= int(values[i]) <= 62 for i in (0, 1)) and int(values[0]) != int(values[1])
    except (ValueError, TypeError, OverflowError): return False
    return True


def observe_victory_progress_response(lines: list[str]) -> Observation[VictoryProgress]:
    try: valid, problems = _records(lines)
    except (ValueError, TypeError, IndexError, OverflowError) as exc: return Observation(_parse_records([]), (f"Victory response incomplete: {exc}",))
    try: value = _parse_records(valid)
    except (ValueError, TypeError, IndexError, OverflowError) as exc: value = _parse_records([]); problems.append(f"Victory response incomplete: {exc}")
    if problems: value.complete = False
    if not value.complete: problems.append("Victory response incomplete")
    return Observation(value, tuple(problems))
