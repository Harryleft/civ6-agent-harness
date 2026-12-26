from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.lua.units import _LUA_MELEE_ELIGIBILITY

_CTX = W_CORE + _LUA_MELEE_ELIGIBILITY + '''
local relSpec={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","unitType",scopeIndex},{"GetReligionType","religion",scopeIndex}}
local function hp(u) local m,d=u:GetMaxDamage(),u:GetDamage();assert(scopeIndex(m) and m>0 and scopeIndex(d) and d<=m,"HP_UNKNOWN");return m-d end
local function snapshot(u)
 local s={id=u:GetID(),owner=u:GetOwner(),unitType=u:GetType(),religion=u:GetReligionType(),x=u:GetX(),y=u:GetY(),hp=hp(u)}
 assert(scopeIndex(s.id) and scopePlayer(s.owner) and scopeIndex(s.unitType) and scopeIndex(s.religion) and s.religion>0 and scopeIndex(s.x) and scopeIndex(s.y),"IDENTITY_UNKNOWN")
 local info=GameInfo.Units[s.unitType];assert(info and info.TrackReligion==true and type(info.ReligiousStrength)=="number" and info.ReligiousStrength>0 and info.ReligiousStrength<math.huge,"NOT_RELIGIOUS")
 local c=u:GetComponentID();assert(type(c)=="table" and c.type==ComponentType.UNIT and c.player==s.owner and scopeIndex(c.id),"COMPONENT_UNKNOWN")
 local lk=UnitManager.GetUnit(c.player,c.id);assert(lk and lk:GetID()==s.id,"COMPONENT_ID_CHANGED");s.component={type=c.type,player=c.player,id=c.id};return s
end
local function visibleTarget(owner,x,y)
 local vis=PlayersVisibility[owner];assert(vis:IsVisible(x,y)==true,"TARGET_NOT_VISIBLE");assert(scopeInteger(MapLayers.ANY),"LAYER_UNKNOWN")
 local all=Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY);assert(type(all)=="table","TARGET_UNKNOWN");local target
 for _,u in ipairs(all) do
  local other=u:GetOwner();assert(scopePlayer(other),"TARGET_OWNER_UNKNOWN")
  if other~=owner and vis:IsUnitVisible(u)==true then
   local info=GameInfo.Units[u:GetType()];assert(info and type(info.TrackReligion)=="boolean","TARGET_TYPE_UNKNOWN")
   if info.TrackReligion then
    -- Warrior Monks track religion but fight on the military layer.
    assert(type(info.ReligiousStrength)=="number" and info.ReligiousStrength>=0 and info.ReligiousStrength<math.huge,"TARGET_TYPE_UNKNOWN")
    if info.ReligiousStrength>0 then assert(not target,"AMBIGUOUS_RELIGIOUS_TARGET");target=snapshot(u);assert(target.x==x and target.y==y,"TARGET_POSITION_CHANGED") end
   end
  end
 end
 assert(target,"NO_VISIBLE_RELIGIOUS_TARGET");return target
end
local function matching(r,u,s,actor)
 local known=wEntity(r,u,s,relSpec)
 local ox,x=pcall(function() return u:GetX() end);local oy,y=pcall(function() return u:GetY() end)
 local kX,kY=ox and scopeIndex(x),oy and scopeIndex(y);if not kX or not kY then known=false end
 if actor and r.entered then
  local onX,onY,onPt=false,false,false
  for _,pt in ipairs(r.path) do if kX and pt.x==x then onX=true end;if kY and pt.y==y then onY=true end;if kX and kY and pt.x==x and pt.y==y then onPt=true end end
  if (kX and not onX) or (kY and not onY) or (kX and kY and not onPt) then r.invalid=true end
 else if kX and x~=s.x then r.invalid=true end;if kY and y~=s.y then r.invalid=true end end
 return known and not r.invalid
end
local function facts(r,s,actor)
 local okA,a=pcall(function() return UnitManager.GetUnit(s.owner,s.id%65536) end);local okB,b=pcall(function() return Players[s.owner]:GetUnits():FindID(s.id) end)
 local known=okA and okB;for _,u in pairs({a=a,b=b}) do local ok,same=pcall(matching,r,u,s,actor);if not ok or not same then known=false end end
 if not known or r.invalid then return false end;if not a and not b then return s.removed==true,0 end;if not a or not b or s.removed then return false end
 local ha,va=pcall(hp,a);local hb,vb=pcall(hp,b);if not ha or not hb or va~=vb then return false end;return true,va
end
local function observe(r) local sc=sameScope(r);pcall(facts,r,r.actor,true);pcall(facts,r,r.target,false);return sc and not r.invalid end
local function eligible(r,u)
 -- A movement preview alone cannot override a defensive-only religious ability.
 -- UnitPanel reads the active ability IDs, resolved by UnitSupport via GameInfo.
 local actorType=GameInfo.Units[r.actor.unitType].UnitType
 if actorType=="UNIT_MISSIONARY" then
  local abilities=u:GetAbility():GetAbilities()
  assert(type(abilities)=="table","RELIGIOUS_ABILITIES_UNKNOWN")
  for _,id in pairs(abilities) do
   local ability=GameInfo.UnitAbilities[id]
   assert(ability and type(ability.UnitAbilityType)=="string","RELIGIOUS_ABILITIES_UNKNOWN")
   assert(ability.UnitAbilityType~="ABILITY_RELIGIOUS_CANNOT_ATTACK","RELIGIOUS_CANNOT_ATTACK")
  end
 end
 local tgt=visibleTarget(r.owner,r.target.x,r.target.y)
 for _,k in ipairs({"owner","id","unitType","religion","x","y"}) do assert(tgt[k]==r.target[k],"TARGET_CHANGED") end
 assert(tgt.hp==r.target.hp,"TARGET_HP_CHANGED");assert(matching(r,u,r.actor,true) and hp(u)==r.actor.hp,"ACTOR_CHANGED")
 assert(type(CombatManager.IsAttackChangeWarState)=="function","WAR_STATE_UNKNOWN")
 local wOK,wars=pcall(CombatManager.IsAttackChangeWarState,r.actor.component,r.target.x,r.target.y)
 assert(wOK and (wars==nil or type(wars)=="table" and next(wars)==nil),"WAR_STATE_CHANGE_OR_UNKNOWN")
 local pv=CombatManager.SimulateAttackInto(r.actor.component,nil,r.target.x,r.target.y)
 assert(scopeInteger(CombatTypes.RELIGIOUS) and type(pv)=="table" and pv[CombatResultParameters.COMBAT_TYPE]==CombatTypes.RELIGIOUS,"NOT_RELIGIOUS_PREVIEW")
 for _,side in ipairs({{CombatResultParameters.ATTACKER,r.actor},{CombatResultParameters.DEFENDER,r.target}}) do
  local row=pv[side[1]];local c,o=type(row)=="table" and row[CombatResultParameters.ID],side[2].component
  assert(type(c)=="table" and c.type==o.type and c.player==o.player and c.id==o.id,"PREVIEW_ID_CHANGED")
 end
 local code,reason=meleeAttackEligibility(u,r.params);assert(code==nil,reason or code)
 local path=UnitManager.GetMoveToPathEx(u,Map.GetPlot(r.target.x,r.target.y):GetIndex())
 assert(type(path)=="table" and type(path.plots)=="table" and type(path.turns)=="table","PATH_UNKNOWN");local count,turns=0,0
 for k in pairs(path.plots) do assert(scopeIndex(k) and k>=1,"PATH_UNKNOWN");count=count+1 end
 for k in pairs(path.turns) do assert(scopeIndex(k) and k>=1,"PATH_UNKNOWN");turns=turns+1 end
 assert(count>=2 and turns==count,"PATH_UNKNOWN");r.path={}
 for idx=1,count do
  local id=path.plots[idx];assert(scopeIndex(id) and path.turns[idx]==1,"PATH_NOT_IMMEDIATE")
  local plot=Map.GetPlotByIndex(id);assert(plot,"PATH_UNKNOWN");local x,y=plot:GetX(),plot:GetY();assert(scopeIndex(x) and scopeIndex(y),"PATH_UNKNOWN")
  if idx==1 then assert(x==r.actor.x and y==r.actor.y,"PATH_ORIGIN_CHANGED") end;if idx==count then assert(x==r.target.x and y==r.target.y,"PATH_TARGET_CHANGED") end
  table.insert(r.path,{x=x,y=y})
 end
 local actorK,cur=matching(r,u,r.actor,false),visibleTarget(r.owner,r.target.x,r.target.y)
 for _,k in ipairs({"owner","id","unitType","religion","x","y","hp"}) do assert(cur[k]==r.target[k],"TARGET_CHANGED") end
 local aV,aHP=facts(r,r.actor,true);local tV,tHP=facts(r,r.target,false)
 assert(actorK and aV and tV and aHP==r.actor.hp and tHP==r.target.hp and sameScope(r),"FINAL_IDENTITY_CHANGED_OR_UNKNOWN")
end
'''


def build_religious_attack(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();local actor=wUnit(owner,{unit_id},"ACTOR_ID_CHANGED",true);local r=wScope(owner,{{token={j(token)},handlers={{}}}})
 r.actor=snapshot(actor);r.target=visibleTarget(owner,{x},{y});assert(r.actor.religion~=r.target.religion,"SAME_RELIGION")
 assert(scopeInteger(UnitOperationTypes.MOVE_TO) and scopeInteger(UnitOperationMoveModifiers.ATTACK),"OPERATION_UNKNOWN")
 r.operation,r.params=UnitOperationTypes.MOVE_TO,{{[UnitOperationTypes.PARAM_X]={x},[UnitOperationTypes.PARAM_Y]={y},[UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.ATTACK}}
 wCheckEv({{"UnitOperationStarted","CombatVisEnd","UnitRemovedFromMap"}},"OBSERVER_UNKNOWN")
 assert(type(UnitManager.RequestOperation)=="function","OPERATION_UNKNOWN");eligible(r,actor);return r
end)
if not ok then print("ERR:RELIGIOUS_ATTACK_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpReligiousCombat);__civmcpReligiousCombat=r
r.handlers.UnitOperationStarted=function(owner,id,op)
 if __civmcpReligiousCombat~=r or not r.entered then return end
 local sc=observe(r);if sc and owner==r.owner and id==r.actor.id then if op==r.operation then r.started=true else r.invalid=true end end
end
r.handlers.CombatVisEnd=function(data)
 if __civmcpReligiousCombat~=r or not r.entered then return end;local sc=observe(r)
 local function side(k,o) local s=type(data)=="table" and data[k];return type(s)=="table" and s.componentType==ComponentType.UNIT and s.playerID==o.owner and s.componentID==o.component.id end
 if sc and side(CombatVisType.ATTACKER,r.actor) and side(CombatVisType.DEFENDER,r.target) then r.combat=true end
end
r.handlers.UnitRemovedFromMap=function(owner,id)
 if __civmcpReligiousCombat~=r or not r.entered then return end;local sc=observe(r)
 for _,s in ipairs({{r.actor,r.target}}) do if sc and owner==s.owner and id==s.id then s.removed=true end end
end
if not wArm(r) then wRetire(r);print("ERR:RELIGIOUS_ATTACK_REFUSED|OBSERVER_UNKNOWN");print("{SENTINEL}");return end
local final,actor=pcall(function() local a=UnitManager.GetUnit(r.owner,r.actor.id%65536);assert(a,"ACTOR_MISSING");eligible(r,a);return a end)
if not final then wRetire(r);print("ERR:RELIGIOUS_ATTACK_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
r.entered=true;local req,err=pcall(function() UnitManager.RequestOperation(actor,r.operation,r.params) end);r.returned=req
if req then print("RELIGIOUS_ATTACK_REQUESTED|"..r.token) else print("RELIGIOUS_ATTACK_ENTERED_UNKNOWN|"..tostring(err)) end''', _CTX)


def build_religious_attack_query(unit_id: int, token: str) -> str:
    return emit(f'''
local r=__civmcpReligiousCombat
local ok,detail=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.actor.id=={unit_id},"RECEIPT_UNKNOWN")
 local sc=sameScope(r);local aK,aHP=facts(r,r.actor,true);local tK,tHP=facts(r,r.target,false);local fs=sameScope(r)
 assert(not r.invalid,"IDENTITY_CHANGED");assert(sc and fs and aK and tK,"IDENTITY_OR_HP_UNKNOWN")
 assert(r.entered and r.returned and r.combat,"COMBAT_WITNESS_INCOMPLETE");assert(aHP<r.actor.hp or tHP<r.target.hp,"COMBAT_EFFECT_UNCONFIRMED")
 return "target:"..r.target.owner..":"..r.target.id.."|attacker_hp:"..r.actor.hp.."->"..aHP.."|defender_hp:"..r.target.hp.."->"..tHP
end)
if ok then print("RELIGIOUS_COMBAT_CONFIRMED|"..r.token.."|{unit_id}|"..detail)
else print("RELIGIOUS_COMBAT_OBSERVED|{token}|"..tostring(detail)) end''', _CTX)


def parse_religious_attack(lines: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(lines, 'RELIGIOUS_COMBAT_CONFIRMED|', 6, forbidden=("RELIGIOUS_COMBAT_OBSERVED|",))
    return f"RELIGIOUS_COMBAT_CONFIRMED|unit:{unit_id}|" + '|'.join(row[3:]) if row and row[1:3] == [token, str(unit_id)] else None
