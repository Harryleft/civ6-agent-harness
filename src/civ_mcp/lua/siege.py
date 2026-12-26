import re

from civ_mcp.lua.air_damage import air_damage_fields
from civ_mcp.lua._query_lib import LUA_AIR_INTERCEPTOR, LUA_CITY_CENTER
from civ_mcp.lua.combat_preview import LUA_SIEGE_FACTS, bind_siege
from civ_mcp.lua.vampire import LUA_VAMPIRE_STATE, valid_vampire_state
from civ_mcp.lua._witness import SENTINEL, W_CORE, j, one_row
from civ_mcp.lua.district_target import LUA_DISTRICT_TARGET

# UnitFlagManager.Refresh excludes both dead and pending-removal units.
# A lingering object on the city tile cannot establish occupation or a casualty.
LUA_SIEGE_LIVING = '''
local function siegeLiving(u,hp)
 return hp>0 and u:IsDead()==false and u:IsDelayedDeath()==false
end
'''

_CONTEXT = W_CORE + LUA_AIR_INTERCEPTOR + LUA_SIEGE_LIVING + '''
local function siegeComponent(o,kind) local c=o:GetComponentID();assert(type(c)=="table" and c.type==kind and scopePlayer(c.player) and scopeIndex(c.id),"COMPONENT_UNKNOWN");return {type=c.type,player=c.player,id=c.id} end
local function siegeSame(a,b) return type(a)=="table" and a.type==b.type and a.player==b.player and a.id==b.id end
local function eqFields(a,b,keys,err) for _,k in ipairs(keys) do assert(a[k]==b[k],err) end end
local function siegeConquest(r)
 local ok,winner,sel=pcall(function() return Game.GetWinningTeam() end)
 local wK,tOK,team=ok and scopeInteger(winner) and winner>=-1,pcall(function() return Players[r.owner]:GetTeam() end)
 local tK,vOK,vt=tOK and scopeIndex(team),pcall(function() assert(ok and (scopeInteger(sel) or type(sel)=="string"));return GameInfo.Victories[sel].VictoryType end)
 local vK=vOK and type(vt)=="string" and vt:match("^VICTORY_[A-Z0-9_]+$")
 if r.conquest and (wK and winner~=r.conquest.winner or tK and team~=r.conquest.team or vK and (sel~=r.conquest.selector or vt~="VICTORY_CONQUEST")) then r.invalid=true end
 if wK and winner>=0 and (tK and winner~=team or vK and vt~="VICTORY_CONQUEST") then r.invalid=true end
 assert(not r.invalid,"TERMINAL_NOT_OWN_CONQUEST");if wK and winner<0 then return false end
 assert(wK and tK and vK,"TERMINAL_UNKNOWN");r.conquest={winner=winner,selector=sel,team=team};return true
end
local function siegeCity(x,y,after)
 local city=CityManager.GetCityAt(x,y)
 if not city then
  local d=combatDistrictAt(x,y,after);assert(d,"DISTRICT_UNKNOWN")
  local s={owner=d:GetOwner(),id=d:GetID(),district=GameInfo.Districts[d:GetType()].DistrictType,center=siegeComponent(d,ComponentType.DISTRICT)}
  assert(scopePlayer(s.owner) and scopeIndex(s.id) and s.center.player==s.owner,"DISTRICT_ID_UNKNOWN")
  s.pillaged=wBool(districtPillaged(d));assert(after or not s.pillaged,"DISTRICT_PILLAGED")
  s.wall,s.garrison=districtPools(d);return s
 end
 assert(city:GetX()==x and city:GetY()==y,"CITY_UNKNOWN")
 local s={owner=city:GetOwner(),id=city:GetID()};assert(scopePlayer(s.owner) and scopeIndex(s.id),"CITY_ID_UNKNOWN")
 local info=GameInfo.Districts.DISTRICT_CITY_CENTER;assert(info,"CENTER_UNKNOWN")
 for _,d in city:GetDistricts():Members() do
  if d:GetType()==info.Index then
   assert(not s.center,"AMBIGUOUS_CENTER");s.center=siegeComponent(d,ComponentType.DISTRICT)
   local function hp(k) local m,dmg=d:GetMaxDamage(k),d:GetDamage(k);assert(scopeIndex(m) and scopeIndex(dmg) and dmg<=m,"CITY_HP_UNKNOWN");return m-dmg,m end
   s.wall,s.wallMax=hp(DefenseTypes.DISTRICT_OUTER)
   s.garrison,s.garrisonMax=hp(DefenseTypes.DISTRICT_GARRISON)
  end
 end
 assert(s.center and s.center.player==s.owner,"CENTER_UNKNOWN");return s
end
local function siegeActor(u)
 local s={owner=u:GetOwner(),id=u:GetID(),unitType=u:GetType(),x=u:GetX(),y=u:GetY(),attacks=u:GetAttacksRemaining(),hp=u:GetMaxDamage()-u:GetDamage(),component=siegeComponent(u,ComponentType.UNIT)}
 assert(scopePlayer(s.owner) and scopeIndex(s.id) and scopeIndex(s.unitType) and scopeIndex(s.x) and scopeIndex(s.y) and scopeIndex(s.attacks) and scopeIndex(s.hp) and siegeLiving(u,s.hp),"ACTOR_UNKNOWN");return s
end
local function siegeActorIdentity(r,actor)
 for _,p in ipairs({{"GetOwner","owner"},{"GetID","id"},{"GetType","unitType"}}) do
  local ok,v=pcall(function() return actor[p[1]](actor) end);if ok and scopeIndex(v) and v~=r.actor[p[2]] then r.invalid=true end
 end
 local ok,c=pcall(function() return actor:GetComponentID() end)
 if ok and type(c)=="table" and scopeIndex(c.type) and scopePlayer(c.player) and scopeIndex(c.id) and not siegeSame(c,r.actor.component) then r.invalid=true end
end
local function siegeCityIdentity(r)
 if r.city.district then
  local ok,d=pcall(combatDistrictAt,r.x,r.y,true)
  if ok and d then
   local id,owner,c=d:GetID(),d:GetOwner(),d:GetComponentID()
   local known=type(c)=="table" and scopeIndex(c.id) and scopePlayer(c.player) and scopeIndex(c.type)
   if scopeIndex(id) and id~=r.city.id or scopePlayer(owner) and owner~=r.city.owner
    or known and not siegeSame(c,r.city.center) or GameInfo.Districts[d:GetType()].DistrictType~=r.city.district then r.invalid=true end
  end
  return
 end
 local ok,city=pcall(CityManager.GetCityAt,r.x,r.y);if not ok or not city then return end
 local own,owner=pcall(function() return city:GetOwner() end);local ident,id=pcall(function() return city:GetID() end)
 if own and scopePlayer(owner) then
  if owner~=r.city.owner and (owner~=r.owner or not r.melee) then r.invalid=true end
  if owner==r.city.owner then
   if ident and scopeIndex(id) and id~=r.city.id then r.invalid=true end
   pcall(function() for _,d in city:GetDistricts():Members() do if d:GetType()==GameInfo.Districts.DISTRICT_CITY_CENTER.Index then
    local c=d:GetComponentID();if type(c)=="table" and scopeIndex(c.type) and scopePlayer(c.player) and scopeIndex(c.id) and not siegeSame(c,r.city.center) then r.invalid=true end
   end end end)
  end
 end
end
'''

_SUBMIT = _CONTEXT + LUA_CITY_CENTER + LUA_SIEGE_FACTS + '''
local function siegeTargetReady(r,actor,a)
 if not r.melee then
  local reach=nativeAttackRange(actor)
  assert(reach and reach>0,"ATTACK_RANGE_UNKNOWN")
  assert(Map.GetPlotDistance(a.x,a.y,r.x,r.y)<=reach,"OUT_OF_RANGE")
 end
 local known,allowed=pcall(function() return UnitManager.CanStartOperation(actor,r.operation,nil,r.params) end)
 assert(known and type(allowed)=="boolean","ATTACK_ELIGIBILITY_UNKNOWN")
 assert(allowed,"NATIVE_TARGET_REFUSED")
end
local function ramAtCity(r)
 if not r.melee or r.city.district or r.city.wall==0 then return end
 local ok,facts,relevant=pcall(function()
  return siegeFacts(r.owner,r.actor.id,r.actor.unitType,CityManager.GetCityAt(r.x,r.y))
 end)
 if ok and relevant then return facts end
end
local function siegeEligible(r,actor,final)
 assert(sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_UNKNOWN");assert(PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true,"TARGET_NOT_VISIBLE")
 local a=siegeActor(actor);eqFields(a,r.actor,{"owner","id","unitType","x","y","attacks","hp"},"ACTOR_CHANGED");assert(siegeSame(a.component,r.actor.component),"ACTOR_COMPONENT_CHANGED")
 local s=siegeCity(r.x,r.y);eqFields(s,r.city,{"owner","id","district","wall","garrison"},"CITY_CHANGED");assert(siegeSame(s.center,r.city.center),"CENTER_CHANGED")
 assert(s.owner~=r.owner and Players[r.owner]:GetDiplomacy():IsAtWarWith(s.owner)==true,"NOT_AT_WAR")
 assert(actor:GetAttacksRemaining()>0 and (r.operation==UnitOperationTypes.AIR_ATTACK or actor:GetMovesRemaining()>0),"NO_ATTACKS_OR_MOVES")
 local war=CombatManager.IsAttackChangeWarState(a.component,r.x,r.y);assert(war==nil or type(war)=="table" and next(war)==nil,"WAR_STATE_CHANGE")
 if r.melee then local code,reason=meleeAttackEligibility(actor,r.params);assert(code==nil,reason or code) end
 siegeTargetReady(r,actor,a)
 local facts=ramAtCity(r)
 local pv=CombatManager.SimulateAttackInto(a.component,r.combatType,r.x,r.y);assert(type(pv)=="table","PREVIEW_UNKNOWN")
 local atk,def=pv[CombatResultParameters.ATTACKER],pv[CombatResultParameters.DEFENDER]
 assert(type(atk)=="table" and siegeSame(atk[CombatResultParameters.ID],a.component) and type(def)=="table" and siegeSame(def[CombatResultParameters.ID],s.center),"PREVIEW_TARGET_CHANGED")
 -- Support or permission can change during observer installation or the last preview.
 if not final then r.watchWall=facts~=nil
 elseif facts and facts==ramAtCity(r) then
  local damage=def[CombatResultParameters.DEFENSE_DAMAGE_TO]
  r.ramFacts=facts:gsub("|",":")..":"..(type(damage)=="number" and damage>=0 and damage<math.huge and damage or "-")
 end
 if final and not r.melee then siegeTargetReady(r,actor,a) end
 local after=siegeCity(r.x,r.y);eqFields(after,s,{"owner","id","district","wall","garrison"},"CITY_CHANGED")
 assert(siegeSame(after.center,s.center) and sameScope(r),"FINAL_IDENTITY_CHANGED")
 eqFields(siegeActor(actor),a,{"owner","id","unitType","x","y","attacks","hp"},"ACTOR_CHANGED")
end
'''


def build_city_attack_branch(unit_id: int, x: int, y: int, token: str) -> str:
    return LUA_DISTRICT_TARGET + ('''
local siegeKnown,siegeTarget=pcall(function()
 if CityManager and CityManager.GetCityAt then return CityManager.GetCityAt(__X__,__Y__) or combatDistrictAt(__X__,__Y__) end
end)
if not siegeKnown then print("ERR:UNIT_CITY_ATTACK_REFUSED|CITY_TARGET_UNKNOWN");print("__END__");return end
if siegeTarget then
__CONTEXT__
 local ok,r=pcall(function()
  local prior=__civmcpSiege;assert(not prior or prior.closed,"PRIOR_SIEGE_UNRESOLVED")
  local r=wScope(me,{token=__TOKEN__,x=__X__,y=__Y__,handlers={},melee=not isRanged and not isAir})
  r.actor=siegeActor(unit);assert(r.actor.id%65536==__UNIT__%65536 and (__UNIT__<65536 or r.actor.id==__UNIT__),"ACTOR_CHANGED");r.city=siegeCity(r.x,r.y)
  local hulls={UNIT_SLOOP=true,UNIT_BRIGANTINE=true,UNIT_GALLEON=true}
  if hulls[unitInfo.UnitType] and r.civ:match("^CIVILIZATION_PIRATES_SCENARIO_") then
   r.hull=unitInfo.UnitType
   r.sackKnown,r.lastSack=pcall(function() return siegeTarget:GetProperty("LastSackedTurn") end)
  end
  if unitInfo.UnitType=="UNIT_VAMPIRE" then r.vampire=r.actor end
  if gdrCityCapture(unitInfo.UnitType,r.city.wall,r.city.garrison,dist) then r.melee=true end
  assert((r.melee and not r.city.district) or r.city.wall>0 or r.city.garrison>0,r.city.district and "DISTRICT_ALREADY_DEFEATED" or "CITY_ALREADY_DEFEATED")
  if r.melee then r.operation=UnitOperationTypes.MOVE_TO
  elseif isAir then r.operation=UnitOperationTypes.AIR_ATTACK;r.air=true
  else r.operation=UnitOperationTypes.RANGE_ATTACK end
  assert(r.operation~=nil,"OPERATION_UNKNOWN")
  r.params={[UnitOperationTypes.PARAM_X]=r.x,[UnitOperationTypes.PARAM_Y]=r.y}
  if r.melee then r.params[UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.ATTACK end
  if not r.melee and (mode=="RANGED" or mode=="BOMBARD") then r.combatType=CombatTypes[mode];assert(r.combatType~=nil,"COMBAT_TYPE_UNKNOWN") end
  wCheckEv({"CombatVisEnd","UnitRemovedFromMap"},"OBSERVER_UNKNOWN")
  assert(CombatVisType and scopeIndex(CombatVisType.ATTACKER) and scopeIndex(CombatVisType.DEFENDER),"COMBAT_OBSERVER_UNKNOWN")
  siegeEligible(r,unit);return r
 end)
 if not ok then print("ERR:UNIT_CITY_ATTACK_REFUSED|"..tostring(r));print("__END__");return end
 wRetire(__civmcpSiege);__civmcpSiege=r
 r.handlers.CombatVisEnd=function(data)
  if __civmcpSiege~=r or not r.entered or not sameScope(r) then return end
  local function m(k,c) local s=type(data)=="table" and data[k];return type(s)=="table" and s.componentType==c.type and s.playerID==c.player and s.componentID==c.id end
  if m(CombatVisType.ATTACKER,r.actor.component) then
   if not m(CombatVisType.DEFENDER,r.city.center) then r.invalid=true;return end
   r.combat=true
   if isAir then observeInterceptor(r,data);finishAirDamage(r,data) end
  end
 end
 r.handlers.UnitRemovedFromMap=function(owner,id)
  if id==r.actor.id and wOwnerEvent(r,__civmcpSiege,owner) then r.removed=true end
 end
 local armed=wArm(r)
 if armed and r.air then pcall(watchAirDamage,r,unit,function() return __civmcpSiege==r and sameScope(r) end) end
 if armed and r.watchWall then
  pcall(function()
   wCheckEv({"Combat"})
   local k=CombatResultParameters
   local function observe(data)
    if __civmcpSiege~=r or not r.entered or r.closed or not sameScope(r) or type(data)~="table" then return end
    local a,d=data[k.ATTACKER],data[k.DEFENDER]
    if type(a)~="table" or type(d)~="table" or not siegeSame(a[k.ID],r.actor.component) or not siegeSame(d[k.ID],r.city.center) then return end
    local damage=d[k.DEFENSE_DAMAGE_TO]
    if r.combatWall~=nil or not scopeIndex(damage) or damage>r.city.wall or d[k.MAX_DEFENSE_HIT_POINTS]~=r.city.wallMax
      or d[k.FINAL_DEFENSE_DAMAGE_TO]~=r.city.wallMax-r.city.wall+damage then r.combatWall=false
    else r.combatWall=damage end
   end
   r.handlers.Combat=observe
   r.combatObserver=Events.Combat.Add(observe)~=false
  end)
  pcall(function()
   wCheckEv({"DistrictDamageChanged"})
   local center=_cityCenter(siegeTarget)
   local districtID=center:GetID()
   assert(scopeIndex(districtID) and siegeSame(center:GetComponentID(),r.city.center))
   local function observe(owner,id,kind,new,old)
    if __civmcpSiege~=r or not r.entered or r.closed or not sameScope(r) then return end
    if owner~=r.city.owner or id~=districtID or kind~=DefenseTypes.DISTRICT_OUTER then return end
    if r.wallEvent~=nil or not scopeIndex(old) or not scopeIndex(new) or old~=r.city.wallMax-r.city.wall
      or new<=old or new>r.city.wallMax then r.wallEvent=false
    else r.wallEvent=new-old end
   end
   r.handlers.DistrictDamageChanged=observe
   r.wallObserver=Events.DistrictDamageChanged.Add(observe)~=false
  end)
 end
 local final,reason=pcall(function() assert(armed,"OBSERVER_UNKNOWN");local known,w=pcall(function() return Game.GetWinningTeam() end);r.activeBefore=known and scopeInteger(w) and w==-1;siegeEligible(r,unit,true) end)
 if not final then r.closed=true;wRetire(r);print("ERR:UNIT_CITY_ATTACK_REFUSED|"..tostring(reason));print("__END__");return end
 r.entered=true;local requested,reason=pcall(function() return UnitManager.RequestOperation(unit,r.operation,r.params) end);r.returned=requested and reason~=false
 if r.returned then print("OK:UNIT_CITY_ATTACK_REQUESTED|"..r.token) else print("ERR:OUTCOME_UNKNOWN|CITY_ATTACK_ENTERED|"..tostring(reason)) end
 print("__END__");return
end
'''.replace('__CONTEXT__', _SUBMIT).replace('__TOKEN__', j(token)).replace('__UNIT__', str(unit_id)).replace('__X__', str(x)).replace('__Y__', str(y)).replace('__END__', SENTINEL))


def build_city_attack_observation(unit_id: int, token: str) -> str:
    return LUA_DISTRICT_TARGET + ('''
if __civmcpSiege and __civmcpSiege.token==__TOKEN__ then
__CONTEXT__
 local r=__civmcpSiege
 local ok,detail=pcall(function()
  assert(r.actor.id%65536==__UNIT__%65536 and (__UNIT__<65536 or r.actor.id==__UNIT__) and sameScope(r) and UI.IsGameCoreBusy()==false,"SCOPE_OR_CORE_UNKNOWN")
  assert(r.entered and r.returned and r.combat,"COMBAT_WITNESS_INCOMPLETE");assert(PlayersVisibility[r.owner]:IsVisible(r.x,r.y)==true,"TARGET_NOT_VISIBLE")
  local actor=UnitManager.GetUnit(r.owner,r.actor.id%65536)
  if actor then siegeActorIdentity(r,actor) end;siegeCityIdentity(r);if r.conquest then pcall(siegeConquest,r) end;assert(not r.invalid,"COMBAT_ID_CHANGED")
  local s,a=siegeCity(r.x,r.y,true),actor and siegeActor(actor)
  local vampire,returned=vampireState(r,actor)
  if s.district~=r.city.district then r.invalid=true;error("DISTRICT_TYPE_CHANGED") end
  if a then assert(a.owner==r.owner and a.id==r.actor.id and a.unitType==r.actor.unitType and siegeSame(a.component,r.actor.component) and (not r.removed or returned),"ACTOR_CHANGED")
  else assert(r.removed and not r.vampire,"ACTOR_UNKNOWN") end
  local captured,terminalCaptured=not s.district and r.melee and a and s.owner==r.owner and a.x==r.x and a.y==r.y,false
  if not s.district and not captured and r.activeBefore and r.melee and a and s.owner==r.owner and Map.GetPlotDistance(a.x,a.y,r.x,r.y)==1 then
   local known,conquest=pcall(siegeConquest,r);siegeActorIdentity(r,actor);siegeCityIdentity(r);assert(not r.invalid,"CAPTURE_ID_CHANGED")
   if known and conquest then
    known,conquest=pcall(siegeConquest,r);siegeActorIdentity(r,actor);siegeCityIdentity(r);assert(not r.invalid,"CAPTURE_ID_CHANGED")
    local fc=siegeCity(r.x,r.y);if fc.owner~=s.owner or fc.id~=s.id or not siegeSame(fc.center,s.center) then r.invalid=true end;assert(not r.invalid,"CAPTURE_ID_CHANGED")
    local fa=siegeActor(actor);if fa.owner~=r.actor.owner or fa.id~=r.actor.id or fa.unitType~=r.actor.unitType or not siegeSame(fa.component,r.actor.component) then r.invalid=true end;assert(not r.invalid,"CAPTURE_ID_CHANGED")
    terminalCaptured=known and conquest and not r.removed and Map.GetPlotDistance(fa.x,fa.y,r.x,r.y)==1;a,s=fa,fc
   end
  end
  if not captured and not terminalCaptured then
   assert(not (r.melee and s.owner==r.owner),"CAPTURE_POSITION_UNCONFIRMED")
   if s.owner~=r.city.owner or s.id~=r.city.id or not siegeSame(s.center,r.city.center) then r.invalid=true end;assert(not r.invalid,"CITY_ID_CHANGED")
  end
  -- PiratesScenario CheckCitySacked restores both defenses even during the
  -- reward cooldown. A reset alone says nothing about gold or ownership.
  local completion=terminalCaptured and "|completion:terminal_conquest" or ""
  if r.sackKnown and not captured and not terminalCaptured and a and a.attacks<r.actor.attacks and GameInfo.Units[a.unitType].UnitType==r.hull
    and s.wall==s.wallMax and s.garrison==s.garrisonMax
    and s.wallMax==r.city.wallMax and s.garrisonMax==r.city.garrisonMax then
   local last=CityManager.GetCityAt(r.x,r.y):GetProperty("LastSackedTurn")
   if last==r.turn and (r.lastSack==nil or scopeIndex(r.lastSack) and r.lastSack<r.turn) then
    completion="|completion:city_sacked"
   elseif scopeIndex(last) and last==r.lastSack and last<=r.turn and s.wall>r.city.wall then
    completion="|completion:city_defenses_reset"
   end
  end
  assert(captured or completion~="" or s.pillaged or s.wall<r.city.wall or s.garrison<r.city.garrison or a and a.hp<r.actor.hp or r.removed,"CITY_EFFECT_UNCONFIRMED")
  assert(sameScope(r),"FINAL_SCOPE_CHANGED")
  local ram=""
  if (r.watchWall or r.ramFacts) and not captured and completion=="" and s.wallMax==r.city.wallMax then
   local event=r.wallObserver and r.wallEvent==r.city.wall-s.wall and r.wallEvent
   local combat=r.combatObserver and r.combatWall==r.city.wall-s.wall and r.combatWall
   ram="|ram_context:"..r.actor.id..":"..(r.ramFacts or "unknown")..":"..(event or "-")..":"..(combat or "-")
  end
  return "target:"..r.city.owner..":"..r.city.id.."|wall:"..r.city.wall.."->"..s.wall.."|garrison:"..r.city.garrison.."->"..s.garrison.."|owner:"..r.city.owner.."->"..s.owner.."|attacker_hp:"..r.actor.hp.."->"..(a and a.hp or 0)..vampire..(s.district and "|district:"..s.district.."|pillaged:"..tostring(s.pillaged) or completion)..ram
 end)
 if ok then
  if r.airDamage and not r.invalid then print(r.airDamage) end
  if r.air then detail=detail..(r.interceptor and "|interceptor:observed" or "|interceptor:unknown") end
  r.closed=true;wRetire(r);print("UNIT_CITY_ATTACK_CONFIRMED|"..r.token.."|__UNIT__|"..detail)
 else print("UNIT_CITY_ATTACK_OBSERVED|"..r.token.."|"..tostring(detail)) end
 print("__END__");return
end
'''.replace('__CONTEXT__', _CONTEXT + LUA_VAMPIRE_STATE).replace('__TOKEN__', j(token)).replace('__UNIT__', str(unit_id)).replace('__END__', SENTINEL))


def _ram_report(binding: dict, events: str) -> str:
    def roster(ids):
        return "unknown" if ids is None else ",".join(map(str, ids)) or "none"

    def flag(value):
        return str(value).lower() if value is not None else "unknown"

    support = binding["battering_ram"]
    value = binding["damage_to_walls"]
    estimate = f"{value:g}" if value is not None else "unknown"
    report = (f"|adjacent_rams_at_submit:{roster(support['adjacent_unit_ids'])}"
              f"|adjacent_siege_towers_at_submit:{roster(support['adjacent_siege_tower_ids'])}"
              f"|akkad_suzerain_at_submit:{flag(support['akkad_suzerain'])}")
    if support["akkad_suzerain"]:
        report += f"|akkad_unique_bonus_disabled_at_submit:{flag(support['akkad_unique_bonus_disabled'])}"
    report += f"|ram_context_at_submit:{support['candidate_context']}|wall_damage_estimate:{estimate}" + events
    if support["candidate_unit_ids"]:
        report += (f"|ram_candidates_at_submit:{roster(support['candidate_unit_ids'])}"
                   "|ram_bonus:unknown|ram_contribution:unknown")
    return report


def parse_city_attack(lines: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(lines, 'UNIT_CITY_ATTACK_CONFIRMED|', (8, 9, 10, 11), forbidden=("UNIT_CITY_ATTACK_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)]:
        return None
    if not (re.fullmatch(r'target:\d+:\d+', row[3]) and all(re.fullmatch(l + r':\d+->\d+', v) for l, v in zip(('wall', 'garrison', 'owner', 'attacker_hp'), row[4:8]))):
        return None
    ram = ""
    if row[-1].startswith("ram_context:"):
        if len(row) not in (9, 10) or len(row) == 10 and not valid_vampire_state(row[8], unit_id):
            return None
        fields = row.pop().split(":")
        if len(fields) not in (5, 13) or not fields[1].isdecimal():
            return None
        actor = int(fields[1])
        if (actor if unit_id >= 65536 else actor % 65536) != unit_id:
            return None
        before, after = map(int, row[4][5:].split("->"))
        event, combat = fields[-2:]
        if (event != "-" and (before <= after or event != str(before - after))
                or combat != "-" and (before < after or combat != str(before - after))):
            return None
        events = (f"|wall_damage_event:{event if event != '-' else 'unknown'}"
                  f"|combat_wall_damage:{combat if combat != '-' else 'unknown'}")
        if fields[2:-2] == ["unknown"]:
            ram = "|ram_context_at_submit:unknown" + events
        else:
            binding = {"attacker": {"id": actor}, "target": {}, "mode": "MELEE"}
            if (len(fields) != 13 or not bind_siege(binding, *fields[2:-2])
                    or binding["target"]["wall_hp"] not in (None, before)):
                return None
            ram = _ram_report(binding, events)
    air = ""
    if row[-1] in {"interceptor:observed", "interceptor:unknown"}:
        before, after = map(int, row[7].removeprefix("attacker_hp:").split("->"))
        air = air_damage_fields(lines, token, before, after)
    extra = row[8:]
    if len(row) == 10 + bool(air) and row[8].startswith("district:"):
        if not re.fullmatch(r"district:DISTRICT_[A-Z0-9_]+", row[8]) or row[9] not in {"pillaged:true", "pillaged:false"}:
            return None
        owner = row[3].split(":")[1]
        if row[6] != f"owner:{owner}->{owner}" or row[8] == "district:DISTRICT_CITY_CENTER":
            return None
        return f"UNIT_DISTRICT_ATTACK_CONFIRMED|unit:{unit_id}|" + '|'.join(row[3:]) + air
    if extra and extra[-1] in {"completion:terminal_conquest", "completion:city_sacked", "completion:city_defenses_reset"}:
        extra.pop()
    elif extra in (["interceptor:observed"], ["interceptor:unknown"]):
        extra.clear()
    if extra and (len(extra) != 1 or not valid_vampire_state(extra[0], unit_id)):
        return None
    return f"UNIT_CITY_ATTACK_CONFIRMED|unit:{unit_id}|" + '|'.join(row[3:]) + ram + air
