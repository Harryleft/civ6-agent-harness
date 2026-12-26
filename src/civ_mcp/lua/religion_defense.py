from __future__ import annotations

from dataclasses import dataclass, field

from civ_mcp.lua._helpers import _LUA_ACTION_SCOPE
from civ_mcp.lua._query_lib import end_lua
from civ_mcp.lua.remove_heresy import LUA_PURGE_FACTS
from civ_mcp.lua.guru import LUA_GURU_ELIGIBILITY

_READ = r'''
local function read(fn) local ok,v=pcall(fn); if ok then return v end; return nil end
local function number(v) if type(v)=='number' and v==v and v>=0 and v<math.huge then return v end; return nil end
local function integer(v) if number(v) and v%1==0 then return v end; return nil end
local function religionID(v) if v==-1 or integer(v) then return v end; return nil end
local function boolean(v) if type(v)=='boolean' then return v end; return nil end
local function wire(v) return v==nil and 'unknown' or tostring(v):gsub('|','/'):gsub('[%z\1-\31\127]',' ') end
local function emit(tag,...) local a={tag}; for i=1,select('#',...) do a[#a+1]=wire(select(i,...)) end; print(table.concat(a,'|')) end
local function scope(label)
 local owner=integer(read(function() return Game.GetLocalPlayer() end))
 if owner and owner>63 then owner=nil end
 local civ=read(function() return PlayerConfigurations[owner]:GetCivilizationTypeName() end)
 if type(civ)~='string' or not civ:match('^CIVILIZATION_[A-Z0-9_]+$') then civ=nil end
 local seed=read(function() return GameConfiguration.GetValue('GAME_SYNC_RANDOM_SEED') end)
 if type(seed)~='number' or seed~=seed or math.abs(seed)==math.huge or seed%1~=0 then seed=nil end
 emit('RD_SCOPE',label,owner,civ,seed,integer(read(function() return Game.GetCurrentGameTurn() end)))
 return owner
end
local function playerFacts(label,owner)
 local p=read(function() return Players[owner] end); local r=read(function() return p:GetReligion() end)
 emit('RD_PLAYER',label,religionID(read(function() return r:GetReligionTypeCreated() end)),
  number(read(function() return r:GetFaithBalance() end)),boolean(read(function() return r:HasLaunchedInquisition() end)),
  religionID(read(function() return r:GetReligionInMajorityOfCities() end)),
  integer(read(function() return p:GetStats():GetNumCitiesFollowingReligion() end)))
 return p
end
'''


def build_query() -> str:
    return end_lua(_READ + _LUA_ACTION_SCOPE + LUA_PURGE_FACTS + LUA_GURU_ELIGIBILITY + r'''
local function observePurge(u,id,owner)
 local operation=read(purgeOperation)
 local allowed,cityID,foreign
 if operation then
  local ok,can,res=pcall(purgePermission,u,operation)
  if ok then allowed=boolean(can) end
  if allowed==true then
   local city=read(function() return cityTarget(u,operation,owner) end)
   if city then
    cityID=integer(read(function() return city:GetID() end))
    foreign=read(function() return hasForeignPressure(wPressures(city),u:GetReligionType()) end)
   end
  elseif allowed==false then
   local reasons=read(function() return res[UnitOperationResults.FAILURE_REASONS] end)
   if type(reasons)=='table' then for _,reason in ipairs(reasons) do
    if type(reason)=='string' then emit('RD_PURGE_REASON',id,reason) end
   end end
  end
 end
 emit('RD_PURGE',id,allowed,cityID,foreign)
end
local owner=scope('InGame:start'); local p=playerFacts('InGame',owner)
local cityScan=pcall(function()
 for _,c in p:GetCities():Members() do
  local id,co=integer(read(function() return c:GetID() end)),integer(read(function() return c:GetOwner() end))
  if co~=owner or id==nil then error('OWN_CITY_IDENTITY_UNKNOWN') end
  local cr=read(function() return c:GetReligion() end)
  emit('RD_CITY',id,co,read(function() return Locale.Lookup(c:GetName()) end),integer(read(function() return c:GetX() end)),
   integer(read(function() return c:GetY() end)),integer(read(function() return c:GetPopulation() end)),religionID(read(function() return cr:GetMajorityReligion() end)))
  local rows=read(function() return cr:GetReligionsInCity() end); local comp,seen=type(rows)=='table',{}
  if comp then for _,r in pairs(rows) do
   if type(r)~='table' or religionID(r.Religion)==nil or seen[r.Religion] then comp=false else
    seen[r.Religion]=true
    local flw,stk,inflow=integer(r.Followers),number(r.Pressure),number(read(function() return cr:GetTotalPressureOnCity(r.Religion) end))
    if flw==nil or stk==nil then comp=false end; emit('RD_PRESSURE',id,r.Religion,flw,stk,inflow)
   end
  end end
  emit('RD_CITY_PRESSURE',id,comp and 'complete' or 'partial')
 end
end)
emit('RD_CITY_SCAN',cityScan and 'complete' or 'partial')
local own,foreign,unitScan={},{},true
for pid=0,63 do
 local pl=read(function() return Players[pid] end)
 if pl then
  if not pcall(function()
   for _,u in pl:GetUnits():Members() do
    local x,y,vis=integer(read(function() return u:GetX() end)),integer(read(function() return u:GetY() end)),true
    if pid~=owner then
     vis=boolean(read(function() return PlayersVisibility[owner]:IsVisible(x,y) end))
     if vis==true then vis=boolean(read(function() return PlayersVisibility[owner]:IsUnitVisible(u) end)) end
    end
    if vis==nil then unitScan=false end
    if vis==true then
     local id,act,typ=integer(read(function() return u:GetID() end)),integer(read(function() return u:GetOwner() end)),integer(read(function() return u:GetType() end))
     local ent=read(function() return GameInfo.Units[typ] end); local trk=boolean(read(function() return ent.TrackReligion end))
     if id==nil or act~=pid or typ==nil or x==nil or y==nil or trk==nil then unitScan=false else
      if pid==owner then own[#own+1]={unit=u,id=id,x=x,y=y} end
      if trk then
       local strength=number(read(function() return ent.ReligiousStrength end))
       local war=false
       if pid~=owner then war=boolean(read(function() return p:GetDiplomacy():IsAtWarWith(pid) end)) end
       emit('RD_UNIT',id,pid,typ,read(function() return ent.UnitType end),x,y,religionID(read(function() return u:GetReligionType() end)),
        integer(read(function() return u:GetSpreadCharges() end)),number(read(function() return u:GetMovesRemaining() end)),
        boolean(read(function() return u:IsReadyToMove() end)),strength,war)
       if pid==owner and ent.UnitType=="UNIT_INQUISITOR" then observePurge(u,id,owner) end
       if ent.UnitType=="UNIT_GURU" then
        local eligible
        if pid==owner then eligible=boolean(read(function() return canHeal(u,guruOperation()) end)) end
        emit("RD_GURU",id,pid,integer(read(function() return u:GetReligiousHealCharges() end)),eligible)
       end
       -- Warrior Monks track religion but have no theological strength.
       if pid~=owner then
        if strength==nil then unitScan=false
        elseif strength>0 then foreign[#foreign+1]={id=id,owner=pid,x=x,y=y} end
       end
      end
     end
    end
   end
  end) then unitScan=false end
 end
end
emit('RD_UNIT_SCAN',unitScan and 'complete' or 'partial')
local cmd=read(function() return GameInfo.UnitCommands['UNITCOMMAND_CONDEMN_HERETIC'] end)
for _,a in ipairs(own) do
 local tgts={}; for _,t in ipairs(foreign) do if a.x==t.x and a.y==t.y then tgts[#tgts+1]=t end end
 if #tgts>0 then
  local ok,can,res=pcall(function() assert(cmd.CommandType=='UNITCOMMAND_CONDEMN_HERETIC' and type(cmd.Hash)=='number'); return UnitManager.CanStartCommand(a.unit,cmd.Hash,false,true) end)
  local eligible=nil; if ok then eligible=boolean(can) end
  local rsns=read(function() return res[UnitOperationResults.FAILURE_REASONS] end)
  if type(rsns)=='table' then for _,rsn in ipairs(rsns) do if type(rsn)=='string' then emit('RD_CONDEMN_REASON',a.id,rsn) end end end
  local uniq=#tgts==1 and unitScan
  emit('RD_CONDEMN',a.id,uniq and tgts[1].id or nil,eligible,uniq and 'unique_visible_target' or 'ambiguous_or_partial','unknown','unknown')
 end
end
local cong=read(function() return Game.GetWorldCongress() end)
local ress,mtg=read(function() return cong:GetResolutions(owner) end),read(function() return cong:GetMeetingStatus() end)
local turns=integer(read(function() return mtg.TurnsLeft end))
local resScan,found=type(ress)=='table',false
if resScan then for k,row in pairs(ress) do
 if type(row)=='table' then
  local typ=read(function() return GameInfo.Resolutions[row.Type].ResolutionType end)
  if type(typ)~='string' then resScan=false
  elseif typ=='WC_RES_WORLD_RELIGION' then found=true; emit('RD_CONGRESS_ROW',row.Type,row.ChosenOption,row.ChosenThing,row.ChosenLabel) end
 elseif k~='Stage' then resScan=false end
end end
emit('RD_CONGRESS',found and 'present' or resScan and 'absent' or 'unknown',resScan and 'complete' or 'partial',turns,turns~=nil and turns+1 or nil)
scope('InGame:end')''')


def build_core_query() -> str:
    return end_lua(_READ + "\nlocal owner=scope('GameCore:start'); playerFacts('GameCore',owner); scope('GameCore:end')")


def build_final_scope_query() -> str:
    return end_lua(_READ + "\nscope('InGame:final')")


@dataclass
class ReligionDefense:
    records: list[list[str]] = field(default_factory=list)
    unavailable: list[str] = field(default_factory=list)

    def add(self, rows: list[str]) -> None:
        self.records.extend(row.split('|') for row in rows if row.startswith('RD_'))


def narrate(report: ReligionDefense) -> str:
    recs = lambda tag: [r[1:] for r in report.records if r[0] == tag]
    scopes, conflicts, unknown = recs('RD_SCOPE'), [], bool(report.unavailable)
    required = {'InGame:start', 'InGame:end', 'GameCore:start', 'GameCore:end', 'InGame:final'}
    if {r[0] for r in scopes if len(r) == 5} != required or len(scopes) != 5:
        unknown = True
    for col, name in enumerate(('owner', 'civilization', 'seed', 'turn'), 1):
        if len({r[col] for r in scopes if len(r) == 5 and r[col] != 'unknown'}) > 1:
            conflicts.append(f'scope {name} mismatch')
        if any(len(r) != 5 or r[col] == 'unknown' for r in scopes):
            unknown = True
    lines = [f"Religion defense observation: context_scope={'conflicting' if conflicts else 'partial' if unknown else 'consistent'}"]
    lines.extend(f'  {s[0]} owner={s[1]} civilization={s[2]} seed={s[3]} turn={s[4]}' for s in scopes if len(s) == 5)
    players = {r[0]: r[1:] for r in recs('RD_PLAYER') if len(r) == 6}
    ig, core = players.get('InGame', ['unknown'] * 5), players.get('GameCore', ['unknown'] * 5)
    for idx, label in enumerate(('founded_religion', 'faith', 'inquisition', 'native_majority', 'native_religion_city_stat')):
        flag = ' conflict' if ig[idx] != 'unknown' and core[idx] != 'unknown' and ig[idx] != core[idx] else ''
        if flag:
            conflicts.append(f'{label} context disagreement')
        lines.append(f'{label}: InGame={ig[idx]} GameCore={core[idx]}{flag}')
    lines.append(f'native_religion_city_stat={ig[4]} (engine statistic; not owned-city count)')
    cities, counts, city_complete = recs('RD_CITY'), {}, recs('RD_CITY_SCAN') == [['complete']]
    maj_complete = city_complete
    for c in cities:
        if len(c) != 7:
            maj_complete = False; continue
        if c[6] == 'unknown': maj_complete = False
        else: counts[c[6]] = counts.get(c[6], 0) + 1
        lines.append(f'city={c[0]} owner={c[1]} name={c[2]} plot={c[3]},{c[4]} population={c[5]} majority={c[6]}')
    total = len(cities) if city_complete else 'unknown'
    lines.append(f'owned_cities_scan={"complete" if city_complete else "partial"}; owned_cities={total}')
    lines.extend(f'owned_city_majorities: religion={r} count={n} / owned_cities={total}' + ('' if maj_complete else ' (partial)') for r, n in sorted(counts.items()))
    if maj_complete:
        maj = next((r for r, n in counts.items() if r != '-1' and n > len(cities) / 2), None)
        if maj is None: lines.append('owned_city_majority_consistency=unknown (native boundary rule not inferred)')
        elif ig[3] != 'unknown' and ig[3] != maj: conflicts.append(f'owned-city majority={maj} disagrees with native_majority={ig[3]}')
    pressures = [p for p in recs('RD_PRESSURE') if len(p) == 5]
    lines.extend(f'  city={p[0]} religion={p[1]} followers={p[2]} accumulated_pressure={p[3]} incoming_pressure={p[4]}' for p in pressures)
    pcomp = {r[0]: r[1] == 'complete' for r in recs('RD_CITY_PRESSURE') if len(r) == 2}
    for c in cities:
        if len(c) != 7 or not pcomp.get(c[0]) or not c[5].isdigit() or c[6] == 'unknown': continue
        stocks = [r for r in pressures if r[0] == c[0]]
        if any(not r[2].isdigit() for r in stocks): continue
        fmaj = next((r[1] for r in stocks if r[1] != '-1' and int(r[2]) > int(c[5]) / 2), None)
        if fmaj is None: lines.append(f'city={c[0]} follower_majority_consistency=unknown (native boundary rule not inferred)')
        elif fmaj != c[6]: conflicts.append(f'city={c[0]} native majority={c[6]} disagrees with follower majority={fmaj}')
    lines.extend(f'  city={c[0]} pressure_records={c[1]}' for c in recs('RD_CITY_PRESSURE') if len(c) == 2)
    lines.append(f'visible_religious_units_scan={"complete" if recs("RD_UNIT_SCAN") == [["complete"]] else "partial"}; hidden units not inspected')
    heals = {(r[0], r[1]): r[2:] for r in recs("RD_GURU") if len(r) in (3, 4)}
    for u in recs('RD_UNIT'):
        if len(u) != 12:
            continue
        line = (f'unit={u[0]} owner={u[1]} type={u[3]} type_id={u[2]} plot={u[4]},{u[5]} religion={u[6]} '
                f'spread_charges={u[7]} moves={u[8]} ready={u[9]} base_religious_strength={u[10]} at_war={u[11]}')
        if u[3] == "UNIT_GURU":
            facts = heals.get((u[0], u[1]), ["unknown"])
            line += f" religious_heal_charges={facts[0]} native_can_religious_heal={facts[1] if len(facts) == 2 else 'unknown'}"
        lines.append(line)
    lines.extend(f'remove_heresy: actor={r[0]} native_can_remove_heresy={r[1]} owned_city={r[2]} foreign_pressure_present={r[3]}'
                 for r in recs('RD_PURGE') if len(r) == 4)
    lines.extend(f'remove_heresy: actor={r[0]} failure_reason={r[1]} (raw native reason)'
                 for r in recs('RD_PURGE_REASON') if len(r) == 2)
    condemns = [c for c in recs('RD_CONDEMN') if len(c) == 6]
    lines.extend(f'condemn: actor={c[0]} target={c[1]} native_can_condemn={c[2]} binding={c[3]} permission_source={c[4]} expiry={c[5]}' for c in condemns)
    lines.extend(f'condemn: actor={r[0]} failure_reason={r[1]} (raw native reason)' for r in recs('RD_CONDEMN_REASON') if len(r) == 2)
    if not condemns: lines.append('condemn: no bound visible same-plot candidate observed; other targets/permissions unknown')
    lines.extend(f'active_world_religion={r[0]} active_resolution_scan={r[1]} meeting_turns_left_raw={r[2]} ui_turns_remaining={r[3]}; target_religion=unknown effect=unknown' for r in recs('RD_CONGRESS') if len(r) == 4)
    lines.extend(f'  current_resolution_type={r[0]} ChosenOption={r[1]} ChosenThing={r[2]} ChosenLabel={r[3]} (raw native fields)' for r in recs('RD_CONGRESS_ROW') if len(r) == 4)
    lines.extend(f'unavailable: {ctx}' for ctx in report.unavailable)
    lines.extend(f'conflict: {item}' for item in conflicts)
    lines.append('Observation only; no defense outcome or remaining safe turns inferred.')
    return '\n'.join(lines)
