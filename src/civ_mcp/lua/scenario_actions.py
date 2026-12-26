"""Scenario-specific script commands, using the installed unit panel's predicates."""
from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.results import query_result
from civ_mcp.scenario import COMMANDS


def _registry() -> str:
    rows = []
    for name, cmd in COMMANDS.items():
        rows.append(f'{name}={{rule="RULESET_SCENARIO_{cmd.scenario}",event="ScenarioCommand_{cmd.event}",'
                    f'targeted={j(cmd.targeted)},key="{name.upper()}",activation={j(cmd.activation) if cmd.activation else "nil"}}}')
    return "local registry={" + ",\n".join(rows) + "}\n"


_CORE = W_CORE + _registry() + '''
local modules={RULESET_SCENARIO_PIRATES="PiratesScenario_UnitCommandDefs",
 RULESET_SCENARIO_BLACKDEATH="BlackDeathScenario_UnitCommandDefs",
 RULESET_SCENARIO_CIV_ROYALE="CivRoyaleScenario_UnitCommandDefs"}
local unitFields={{"GetID","id",scopeIndex},{"GetOwner","owner",scopePlayer},{"GetType","unitType",scopeIndex},
 {"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function actor(r,removed)
 local native=UnitManager.GetUnit(r.owner,r.id%65536)
 local owned=Players[r.owner]:GetUnits():FindID(r.id)
 if removed then assert(native==nil and owned==nil and r.removed,"CONSUMPTION_UNCONFIRMED")
 else
  assert(not r.removed and native and owned and wEntity(r,native,r,unitFields)
   and wEntity(r,owned,r,unitFields),"ACTOR_CHANGED")
 end
 if GameConfiguration.GetRuleSet()~=r.rule then r.invalid=true end
 assert(sameScope(r),"SCOPE_CHANGED")
 return native,owned
end
local function inspect(id)
 local r=wScope(nil,{id=id,rule=GameConfiguration.GetRuleSet(),handlers={}})
 assert(modules[r.rule],"NO_SCENARIO_COMMANDS")
 local u=wUnit(r.owner,id,"ORIGINAL_UNIT_REQUIRED",true)
 r.unitType,r.x,r.y=u:GetType(),u:GetX(),u:GetY()
 r.typeName=GameInfo.Units[r.unitType].UnitType
 assert(type(r.typeName)=="string","UNKNOWN_ACTOR")
 -- InGame and the scenario unit panel may use different Lua contexts.
 if not m_ScenarioUnitCommands then include(modules[r.rule]) end
 assert(type(m_ScenarioUnitCommands)=="table","COMMAND_DEFINITIONS_UNAVAILABLE")
 actor(r)
 return r,u
end
local function permit(r,u,s)
 if not s or r.rule~=s.rule then return false end
 if wBool(GameConfiguration.IsPaused()) or not wBool(Players[r.owner]:IsTurnActive()) then return false end
 local c=m_ScenarioUnitCommands[s.key]
 assert(c,"COMMAND_UNAVAILABLE")
 if s.targeted then assert(c.InterfaceMode~=nil and c.EventName==nil,"INVALID_TARGET_MODE")
 else assert(c.EventName==s.event,"UNEXPECTED_EVENT") end
 if s.rule=="RULESET_SCENARIO_PIRATES" then
  assert(g_unitCommandSubTypeNames[s.key]==s.key and (s.targeted or c.CommandSubType==s.key),"UNEXPECTED_SUBTYPE")
 end
 if not wBool(c.IsVisible(u)) then return false end
 if not wBool(c.CanUse(u)) then return false end
 return not wBool(c.IsDisabled(u))
end
local function target(r,u,name,p)
 if not PlayersVisibility[r.owner]:IsVisible(p:GetX(),p:GetY()) then return end
 if name=="shore_party" then
  if GetShorePartyStatusForPlot(r.owner,p).Result==wInt(m_GetShorePartyResults.VALID) then return true end
 elseif name=="shore_party_embark" then
  local info=GetShorePartyEmbarkStatusForPlot(r.owner,p)
  if info.Result==wInt(m_GetShorePartyEmbarkResults.VALID) then return info.EmbarkShip end
 elseif name=="hoarder_active" then
  return GetTargetChainShotUnitForPlot(u,p)
 else
  local info=GetCaptureBoat(r.owner,p)
  if info.Result==wInt(m_GetCaptureBoatResults.CAPTURABLE) then return info.CaptureUnit end
 end
end
local function targets(r,u,name)
 local list={}
 if name=="hoarder_active" then
  for _,idx in ipairs(GetChainShotTargetPlots(u)) do list[#list+1]=Map.GetPlotByIndex(idx) end
 else list=Map.GetAdjacentPlots(r.x,r.y) end
 local options={}
 for _,p in pairs(list) do
  local obj=target(r,u,name,p)
  if obj then options[#options+1]={x=wInt(p:GetX(),0),y=wInt(p:GetY(),0),obj=obj} end
 end
 return options
end
local function charges(unit)
 local used,cap=wInt(unit:GetProperty("Charges"),0),wInt(unit:GetProperty("MaxCharges"),1)
 assert(used<=cap,"INVALID_CHARGES")
 return cap-used,cap
end
local function crew(unit)
 local v=unit:GetProperty("Crew")
 return v==nil and 0 or wInt(v,0)
end
'''


def build_menu(unit_id: int) -> str:
    return emit('''
local ok,data=pcall(function()
 local r,u=inspect(UNIT_ID)
 local info={unit_id=r.id,unit_type=r.typeName,turn=r.turn,x=r.x,y=r.y,ruleset=r.rule,actions={},status="observed"}
 if r.rule=="RULESET_SCENARIO_PIRATES" and r.typeName~="UNIT_PIRATES" then
  local known,count=pcall(function()return wInt(u:GetProperty("Crew"),0)end)
  if known then info.crew=count else info.crew=NULL;info.status="partial" end
  local seen,flags=pcall(function()return wInt(u:GetAbility():GetAbilityCount("ABILITY_FLAGSHIP"),0)end)
  if seen then info.flagship=flags>0 else info.flagship=NULL;info.status="partial" end
 end
 if r.typeName=="UNIT_SCHOLAR" or r.typeName=="UNIT_PLAGUE_DOCTOR" or r.typeName=="UNIT_FLAGELLANT" then
  info.charges=charges(u)
  info.plague_turns=Map.GetPlot(r.x,r.y):GetProperty("Plague") or 0
 end
 for name,s in pairs(registry) do
  if r.rule==s.rule then
   local entry={available=NULL,targeted=s.targeted}
   local known=pcall(function()
    assert(UI.IsGameCoreBusy()==false)
    local allowed=permit(r,u,s)
    if allowed and s.targeted then
     local options=A()
     for _,v in ipairs(targets(r,u,name)) do options[#options+1]=A({v.x,v.y}) end
     entry.targets=options
     allowed=#options>0
    end
    entry.available=allowed
   end)
   if not known then info.status="partial" end
   info.actions[name]=entry
  end
 end
 actor(r)
 return info
end)
print("SCENARIO_MENU|"..encode(ok and data or {status="unknown",error="Scenario commands unavailable"}))'''.replace("UNIT_ID",str(unit_id)), LUA_JSON, _CORE)


def parse_menu(lines: list[str], unit_id: int) -> str:
    try:
        data = decode_frame(lines, "SCENARIO_MENU")
        if not isinstance(data, dict) or data.get("unit_id") != unit_id or not isinstance(data.get("actions"), dict):
            raise ValueError
    except ValueError:
        return query_result({"status": "unknown", "unit_id": unit_id, "error": "Scenario, actor or command data unavailable."})
    return query_result(data)


_STATE = '''
local function faith(r) return wNonneg(Players[r.owner]:GetReligion():GetFaithBalance()) end
local function gold(r) return wNonneg(Players[r.owner]:GetTreasury():GetGoldBalance()) end
local function location(x,y)
 local plot=Map.GetPlot(x,y)
 assert(plot and plot:GetX()==x and plot:GetY()==y,"PLOT_CHANGED")
 return plot
end
local function unitAt(owner,id,x,y)
 local u=wUnit(owner,id,"TARGET_CHANGED",true)
 assert(u:GetX()==x and u:GetY()==y,"TARGET_MOVED")
 return u
end
local function identity(obj,r)
 assert(obj and scopePlayer(obj:GetOwner()) and scopeIndex(obj:GetID()),"TARGET_MISSING")
 if r.tid then
  if obj:GetID()~=r.tid or obj:GetOwner()~=r.to or obj:GetX()~=r.tx or obj:GetY()~=r.ty then
   r.invalid=true;error("TARGET_CHANGED")
  end
 end
end
local function loyalty(c)
 local id=c:GetCulturalIdentity()
 local n,max=wNonneg(id:GetLoyalty()),wNonneg(id:GetMaxLoyalty())
 assert(max>0 and n<=max,"LOYALTY_UNKNOWN")
 return n,max
end
local function optionalProgress(r)
 local player=Players[r.owner]
 local ok,index,progress=pcall(function()
  if r.name=="study" then
   local tech=player:GetTechs()
   local i=wInt(tech:GetResearchingTech(),0)
   return i,wNonneg(tech:GetResearchProgress(i))
  else
   local culture=player:GetCulture()
   local i=wInt(culture:GetProgressingCivic(),0)
   return i,wNonneg(culture:GetCulturalProgress(i))
  end
 end)
 if ok then return index,progress end
end
local cooldown={swashbuckler_active="LastSwashbuckerActive",hoarder_active="LastHoarderActive",
 privateer_active="LastPrivateerActive",dread_pirate_active="LastDreadPirateActive",
 unit_shield="ShieldTime",unit_cloak="CloakTime",holy_fervor="HolyFervor"}
local abilities={unit_shield="ABILITY_MAD_SCIENTISTS_UNIT_SHIELD",unit_cloak="ABILITY_ALIENS_CLOAK",
 hoarder_active="ABILITY_CHAINSHOT_MOVE_LOCKED",swashbuckler_active="ABILITY_SWASHBUCKLER_UNIT_ACTIVE",
 dread_pirate_active="ABILITY_DREAD_PIRATE_UNIT_ACTIVE"}
local function ability(u,n)
 return wInt(u:GetAbility():GetAbilityCount(abilities[n]),0)
end
local function baseline(r,u)
 local n,s=r.name,registry[r.name]
 assert(permit(r,u,s),"SCENARIO_PERMISSION_REQUIRED")
 local p=location(r.x,r.y)
 local b={moves=wNonneg(u:GetMovesRemaining())}
 local obj
 if s.targeted then
  for _,v in ipairs(targets(r,u,n)) do
   if v.x==r.tx and v.y==r.ty then assert(not obj,"AMBIGUOUS_TARGET");obj=v.obj end
  end
  assert(obj,"INVALID_SCENARIO_TARGET")
  if obj==true then obj=nil
  else
   assert(obj:GetX()==r.tx and obj:GetY()==r.ty,"WRONG_TILE")
   b.targetType=wInt(obj:GetType(),0)
   if n=="shore_party_embark" then
    assert(obj:GetOwner()==r.owner,"FOREIGN_SHIP")
    b.crew=crew(obj)
   else
    assert(obj:GetOwner()~=r.owner and PlayersVisibility[r.owner]:IsUnitVisible(obj)==true,"UNSEEN_SHIP")
    b.damage=wInt(obj:GetDamage(),0)
    assert(unitAt(obj:GetOwner(),obj:GetID(),r.tx,r.ty):GetType()==b.targetType,"TARGET_CHANGED")
   end
  end
 end
 if n=="holy_fervor" then
  b.used,b.cap=u:GetProperty("Charges"),u:GetProperty("MaxCharges")
  b.faith=faith(r)
  b.cost=wInt(RULES.HolyFervorFaithCost,1)
  b.max=wNonneg(u:GetMaxMoves())
  b.attacks=wInt(u:GetAttacksRemaining(),0)
  assert(b.faith>=b.cost and (b.moves<b.max or b.attacks==0),"CANNOT_RESTORE")
 elseif s.rule=="RULESET_SCENARIO_BLACKDEATH" then
  local types={study="UNIT_SCHOLAR",minister="UNIT_PLAGUE_DOCTOR",pacify="UNIT_PLAGUE_DOCTOR",purge="UNIT_FLAGELLANT"}
  assert(r.typeName==types[n] and b.moves>0,"WRONG_ACTOR_OR_NO_MOVES")
  b.remaining,b.cap=charges(u)
  assert(b.remaining>0,"NO_CHARGES")
  if n~="pacify" then b.plague=wInt(p:GetProperty("Plague"),1,"PLAGUE_REQUIRED") end
  if n~="minister" then
   obj=CityManager.GetCityAt(r.x,r.y)
   assert(obj and obj:GetX()==r.x and obj:GetY()==r.y,"CITY_REQUIRED")
   if n=="study" then
    local studied=obj:GetProperty("Flag_Studied")
    assert(studied==nil or studied==false,"ALREADY_STUDIED")
   else
    b.loyalty,b.max=loyalty(obj)
    b.gain=wInt(n=="purge" and RULES.PurgeLoyaltyAmount or RULES.PacifyLoyaltyAmount,1)
    if n=="purge" then b.faith=faith(r);b.faithGain=wInt(RULES.PurgeFaithAmount,1) end
   end
   if n=="study" or n=="purge" then b.index,b.progress=optionalProgress(r) end
  end
 elseif n=="privateer_active" then
  b.patron=wInt(Players[r.owner]:GetProperty("PrivateerPatron"),0)
  assert(b.patron~=r.owner and Players[b.patron],"PATRON_UNKNOWN")
  b.gold=gold(r);b.bonus=wInt(PRIVATEER_ACTIVE_GOLD_BONUS,1)
 elseif n=="visit_tavern" then
  obj=assert(FindAdjacentCity(u),"TAVERN_UNAVAILABLE")
  b.tavern=GetPlayerSpecificPropKey(g_cityPlayerSpecificKeys.LastTavernTurn,r.owner)
  assert(type(b.tavern)=="string" and obj:GetProperty(b.tavern)~=r.turn,"TAVERN_UNAVAILABLE")
  b.crew=crew(u)
 elseif n=="careening" then
  b.damage=wInt(u:GetDamage(),1)
  assert(b.moves>0,"NO_MOVES")
 elseif n=="shore_party" or n=="capture_boat" then
  b.crew=crew(u)
  assert(b.crew>0,"NO_CREW")
  b.spawnType=n=="shore_party" and wInt(GameInfo.Units.UNIT_PIRATES.Index,0) or b.targetType
  if n=="shore_party" then b.cost=wInt(SHORE_PARTY_MOVE_COST,1);assert(b.moves>=b.cost,"NO_MOVES") end
 elseif n=="bury_treasure" or n=="place_trap" then
  local bury=n=="bury_treasure"
  b.improvement=wInt(GameInfo.Improvements[bury and "IMPROVEMENT_BURIED_TREASURE" or PREPPER_TRAP_IMPROVEMENT].Index,0)
  assert(p:GetImprovementType()==-1 and b.moves>=1,"INVALID_PLACEMENT")
  if bury then
   b.gold=gold(r);b.cost=wInt(BURY_TREASURE_GOLD_COST,1);assert(b.gold>=b.cost,"INSUFFICIENT_GOLD")
  else b.traps=wInt(Players[r.owner]:GetProperty("ImprovisedTrapCount"),1) end
 elseif n=="unit_rad_spread" then
  local toggle=u:GetProperty("RadiationSpread")
  assert(toggle==nil or toggle==1 or toggle==0,"TOGGLE_UNKNOWN")
  b.toggle=toggle==0 and 0 or 1
 end
 if obj then
  identity(obj,r)
  b.tid,b.to,b.tx,b.ty=obj:GetID(),obj:GetOwner(),wInt(obj:GetX(),0),wInt(obj:GetY(),0)
 end
 if abilities[n] then b.ability=ability(n=="hoarder_active" and obj or u,n) end
 if cooldown[n] then
  b.key=cooldown[n]
  local last=u:GetProperty(b.key)
  assert(last==nil or wInt(last)<r.turn,"COOLDOWN")
  b.last=last
 end
 return b
end
'''


_EFFECT = '''
local function confirm(r)
 local b,n=r.before,r.name
 local removed=b.remaining==1 or n=="shore_party_embark"
 local u,owned=actor(r,removed)
 assert(r.entered and r.returned and r.activated and r.started,"EVENT_UNCONFIRMED")
 local detail={}
 local function field(k,v) detail[#detail+1]=k..":"..tostring(v) end
 local function delta(k,before,after) field(k,before.."->"..after) end
 if removed then field("consumed",true) end
 if b.key then
  assert(u:GetProperty(b.key)==r.turn and b.last~=r.turn,"TIMER_UNCONFIRMED")
  field(b.key,r.turn)
 end
 if abilities[n] then
  local holder=u
  if n=="hoarder_active" then
   holder=unitAt(r.to,r.tid,r.tx,r.ty)
   assert(PlayersVisibility[r.owner]:IsUnitVisible(holder)==true,"UNSEEN_TARGET")
  end
  assert(ability(holder,n)==b.ability+1,"ABILITY_UNCONFIRMED")
  delta(abilities[n],b.ability,b.ability+1)
 end
 if b.remaining then
  if not removed then
   for _,actor in ipairs({u,owned}) do
    local left,cap=charges(actor)
    assert(cap==b.cap and left==b.remaining-1 and actor:GetMovesRemaining()==0,"CONSUMPTION_UNCONFIRMED")
   end
  end
  field("charges_remaining",b.remaining-1)
  if n=="minister" then
   local after=location(r.x,r.y):GetProperty("Plague")
   assert(after==(b.plague==1 and 0 or math.ceil(b.plague/2)),"PLAGUE_UNCONFIRMED")
   local fallout=Game.GetFalloutManager()
   local index=location(r.x,r.y):GetIndex()
   assert(fallout:HasFallout(index)==(after>0) and (after==0 or fallout:GetFalloutTurnsRemaining(index)==after),"FALLOUT_UNCONFIRMED")
   delta("plague",b.plague,after)
  else
   local c=CityManager.GetCityAt(r.x,r.y)
   identity(c,r);field("city",r.to..":"..r.tid)
   if n=="study" then assert(c:GetProperty("Flag_Studied")==true,"STUDY_UNCONFIRMED");field("studied",true)
   else
    local current,max=loyalty(c)
    assert(max==b.max and current==math.min(max,b.loyalty+b.gain),"LOYALTY_UNCONFIRMED")
    delta("loyalty",b.loyalty,current)
    if n=="purge" then
     local after=faith(r)
     assert(after==b.faith+b.faithGain,"FAITH_UNCONFIRMED");delta("faith",b.faith,after)
    end
   end
   if n=="study" or n=="purge" then
    local idx,after=optionalProgress(r)
    local label=n=="study" and "science_progress" or "culture_progress"
    if idx and idx==b.index then
     assert(after>b.progress,"YIELD_UNCONFIRMED")
     delta(label,b.progress,after)
    else field(label,"unknown") end
   end
  end
 elseif n=="holy_fervor" then
  local after=faith(r)
  assert(u:GetProperty("Charges")==b.used and u:GetProperty("MaxCharges")==b.cap,"CHARGES_CHANGED")
  assert(after==b.faith-b.cost and u:GetMovesRemaining()==b.max,"RESTORATION_UNCONFIRMED")
  if b.moves==b.max then assert(u:GetAttacksRemaining()>b.attacks,"ATTACKS_UNCONFIRMED") end
  delta("moves",b.moves,b.max);delta("faith",b.faith,after)
 elseif n=="careening" then
  local after=wInt(u:GetDamage(),0)
  assert(after<b.damage and u:GetMovesRemaining()==0,"HEAL_UNCONFIRMED")
  delta("damage",b.damage,after)
 elseif n=="visit_tavern" then
  local c=CityManager.GetCityAt(r.tx,r.ty)
  identity(c,r)
  assert(c:GetProperty(b.tavern)==r.turn and crew(u)==b.crew+1,"VISIT_UNCONFIRMED")
  delta("crew",b.crew,b.crew+1)
 elseif n=="shore_party_embark" then
  local ship=unitAt(r.to,r.tid,r.tx,r.ty)
  assert(ship:GetType()==b.targetType and crew(ship)==b.crew+1,"EMBARK_UNCONFIRMED")
  field("ship",r.tid);delta("crew",b.crew,b.crew+1)
 elseif b.improvement then
  assert(location(r.x,r.y):GetImprovementType()==b.improvement and u:GetMovesRemaining()==b.moves-1,"PLACEMENT_UNCONFIRMED")
  field("improvement",b.improvement)
  if n=="bury_treasure" then
   local after=gold(r)
   assert(after==b.gold-b.cost,"GOLD_UNCONFIRMED");delta("gold",b.gold,after)
  else
   assert(Players[r.owner]:GetProperty("ImprovisedTrapCount")==b.traps-1,"TRAP_UNCONFIRMED")
   delta("traps",b.traps,b.traps-1)
  end
 elseif n=="unit_rad_spread" then
  assert(u:GetProperty("RadiationSpread")==1-b.toggle,"TOGGLE_UNCONFIRMED");field("enabled",b.toggle==0)
 elseif n=="privateer_active" then
  local after=gold(r)
  assert(after>=b.gold+b.bonus and u:GetMovesRemaining()==0,"PRIVATEER_UNCONFIRMED")
  delta("gold",b.gold,after)
  local delivered
  for id,atTarget in pairs(r.prizes) do
   local v=UnitManager.GetUnit(b.patron,id%65536)
   if v and PlayersVisibility[r.owner]:IsUnitVisible(v)==true and v:GetID()==id and v:GetOwner()==b.patron
     and v:GetType()==b.targetType and v:GetDamage()==b.damage and v:GetMovesRemaining()==0 then
    assert(not delivered,"AMBIGUOUS_DELIVERY")
    if atTarget then
     assert(v:GetX()==r.tx and v:GetY()==r.ty,"DELIVERY_MOVED")
    else
     local a=r.alternate
     assert(a and a.stage=="complete" and id==a.id and (a.x~=r.tx or a.y~=r.ty),"ALTERNATE_DELIVERY_UNCONFIRMED")
     assert(Players[r.owner]:GetProperty("PrivateerPatron")==b.patron and b.patron~=r.to,"PATRON_CHANGED")
     assert(PlayersVisibility[r.owner]:IsVisible(a.x,a.y)==true,"UNSEEN_DELIVERY")
     local p=location(a.x,a.y)
     assert(p:IsWater()==true and p:IsImpassable()==false,"INVALID_BERTH")
     if wBool(p:IsOwned()) then
      local owner=wInt(p:GetOwner(),0)
      assert(owner==b.patron or Players[b.patron]:GetDiplomacy():IsAtWarWith(owner)==true,"INVALID_TERRITORY")
     end
     local listed=Players[b.patron]:GetUnits():FindID(id)
     assert(listed and wEntity(r,v,a,unitFields) and wEntity(r,listed,a,unitFields)
      and listed:GetDamage()==b.damage and listed:GetMovesRemaining()==0,"PATRON_SHIP_CHANGED")
     field("alternate_spawn",a.x..","..a.y)
    end
    delivered=id
   end
  end
  assert(delivered,"DELIVERY_UNCONFIRMED")
  field("patron",b.patron);field("patron_ship",delivered)
 elseif n=="swashbuckler_active" then
  local after=wNonneg(u:GetMovesRemaining())
  assert(after==b.moves+wNonneg(u:GetMaxMoves()) and after>b.moves,"MOVES_UNCONFIRMED");delta("moves",b.moves,after)
 elseif n=="hoarder_active" then
  local ship=unitAt(r.to,r.tid,r.tx,r.ty)
  assert(ship:GetType()==b.targetType and ship:GetProperty("LastChainShotHit")==r.turn and ship:GetMovesRemaining()==0,"CHAIN_SHOT_UNCONFIRMED")
  field("immobilized",r.tid)
 end
 if n=="capture_boat" or n=="dread_pirate_active" or n=="privateer_active" then
  assert(r.targetRemoved and Players[r.to]:GetUnits():FindID(r.tid)==nil and UnitManager.GetUnit(r.to,r.tid%65536)==nil,"TARGET_REMOVAL_UNCONFIRMED")
  field("removed",r.to..":"..r.tid)
 end
 if b.spawnType then
  local v=unitAt(r.owner,r.spawn,r.tx,r.ty)
  assert(r.added[r.spawn] and r.spawn~=r.id and not r.old[r.spawn] and v:GetType()==b.spawnType and crew(u)==b.crew-1,"NEW_UNIT_UNCONFIRMED")
  if n=="capture_boat" then assert(v:GetDamage()==b.damage and v:GetMovesRemaining()==0 and u:GetMovesRemaining()==0,"CAPTURE_UNCONFIRMED")
  else assert(u:GetMovesRemaining()==b.moves-b.cost,"MOVES_UNCONFIRMED") end
  delta("crew",b.crew,b.crew-1);field("created",r.spawn)
 end
 actor(r,removed)
 assert(#detail>0,"EFFECT_UNCONFIRMED")
 return table.concat(detail,"|")
end
'''


_PATRON = '''
local function watchAlternate(r)
 local b=r.before
 local ok,reason,text,existing=pcall(function()
  wCheckEv({"UnitDamageChanged","UnitMovementPointsCleared","WorldTextMessage","UnitMoved","UnitTeleported"})
  wInt(RevealedState.VISIBLE);wInt(PlayerTypes.NONE)
  local reason=wInt(DB.MakeHash("BRING_HER_HOME_TARGET"))
  local label=Locale.Lookup("LOC_PRIVATEER_ACTIVE_ACTIVATED_WORLDTEXT")
  assert(type(label)=="string" and label~="" and label~="LOC_PRIVATEER_ACTIVE_ACTIVATED_WORLDTEXT")
  local ids={}
  for _,v in Players[b.patron]:GetUnits():Members() do ids[wInt(v:GetID(),0)]=true end
  return reason,label,ids
 end)
 if not ok then return end
 local a={stage="waiting",owner=b.patron,unitType=b.targetType}
 r.alternate=a
 local function active()
  return __civmcpScenario==r and r.entered and sameScope(r)
 end
 local function advance(from,to)
  a.stage=a.stage==from and to or "conflict"
 end
 local activate,added,removed=r.handlers.UnitActivate,r.handlers.UnitAddedToMap,r.handlers.UnitRemovedFromMap
 r.handlers.UnitActivate=function(o,id,x,y,why)
  if active() then
   if why==reason and o==r.to and id==r.tid and x==r.tx and y==r.ty and r.started then advance("waiting","target") end
   if why==r.reason and o==r.owner and id==r.id and x==r.x and y==r.y then advance("message","complete") end
  end
  activate(o,id,x,y,why)
 end
 r.handlers.UnitRemovedFromMap=function(o,id)
  if active() then
   if o==r.to and id==r.tid then advance("target","removed") end
   if o==b.patron and id==a.id then a.stage="conflict" end
  end
  removed(o,id)
 end
 r.handlers.UnitAddedToMap=function(o,id,x,y)
  if o~=b.patron or not active() then return end
  if not scopeIndex(id) then a.stage="conflict";return end
  if not r.targetRemoved then existing[id]=true;return end
  if r.activated and id~=a.id then return end
  if existing[id] or not scopeIndex(x) or not scopeIndex(y) then a.stage="conflict";return end
  if a.id and a.id~=id then r.invalid=true;return end
  added(o,id,x,y)
  advance("removed","created")
  a.id,a.x,a.y=id,x,y
 end
 r.handlers.UnitDamageChanged=function(o,id,damage,prior)
  if o~=b.patron or id~=a.id or not active() then return end
  advance("created",prior==0 and damage==b.damage and damage>0 and "damaged" or "conflict")
 end
 r.handlers.UnitMovementPointsCleared=function(o,id)
  if not active() then return end
  if o==b.patron and id==a.id then advance("damaged","stopped")
  elseif o==r.owner and id==r.id then advance("stopped","spent") end
 end
 r.handlers.WorldTextMessage=function(_,_,x,y,label,visibility,target)
  if label==text and x==r.x and y==r.y and active() and visibility==RevealedState.VISIBLE
   and (target==PlayerTypes.NONE or target==r.owner) then advance("spent","message") end
 end
 local function moved(o,id)
  if not active() then return end
  if o==b.patron and id==a.id or o==r.to and id==r.tid or o==r.owner and id==r.id then a.stage="conflict" end
 end
 r.handlers.UnitMoved=moved
 r.handlers.UnitTeleported=moved
end
'''


def build_action(uid: int, name: str, x: int | None, y: int | None, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r,u=inspect({uid})
 r.token,r.name={j(token)},{j(name)}
 r.tx,r.ty={x if x is not None else "nil"},{y if y is not None else "nil"}
 local s=registry[r.name]
 r.before=baseline(r,u)
 local b=r.before
 if b.tid then r.tid,r.to,r.tx,r.ty=b.tid,b.to,b.tx,b.ty end
 r.command=wInt(UnitCommandTypes.EXECUTE_SCRIPT)
 r.params={{[UnitCommandTypes.PARAM_NAME]=s.event}}
 if s.targeted then
  local kx,ky=UnitCommandTypes.PARAM_X,UnitCommandTypes.PARAM_Y
  assert(kx~=ky and kx~=UnitCommandTypes.PARAM_NAME and ky~=UnitCommandTypes.PARAM_NAME,"TARGET_KEYS_UNKNOWN")
  r.params[kx],r.params[ky]=r.tx,r.ty
 end
 if s.rule=="RULESET_SCENARIO_PIRATES" then
  r.params.CommandSubType=s.key
  r.subtype=wInt(DB.MakeHash(s.key))
 end
 r.handlers.UnitCommandStarted=function(o,id,cmd,_,subtype)
  if not wEvent(r,__civmcpScenario,o,id) then return end
  if cmd~=r.command or r.subtype and subtype~=r.subtype then r.invalid=true;return end
  r.started=true
  if not s.activation then r.activated=true end
 end
 if s.activation then
  r.reason=wInt(DB.MakeHash(s.activation))
  r.handlers.UnitActivate=function(o,id,x,y,reason)
   if reason~=r.reason or not wOwnerEvent(r,__civmcpScenario,o) then return end
   if b.spawnType then
    if x==r.tx and y==r.ty and scopeIndex(id) then
     if r.spawn and r.spawn~=id then r.invalid=true end
     r.spawn=id;r.activated=true
    end
   elseif id==r.id and x==r.x and y==r.y then r.activated=true end
  end
 end
 if b.patron then
  r.prizes={{}}
  r.handlers.UnitAddedToMap=function(o,id,x,y)
   if __civmcpScenario==r and r.entered and o==b.patron and scopeIndex(id) and sameScope(r) then
    -- A later move onto the tile cannot repair missing or contradictory spawn evidence.
    r.prizes[id]=r.prizes[id]~=false and x==r.tx and y==r.ty
   end
  end
 elseif b.spawnType then
  r.old={{}};r.added={{}}
  for _,unit in Players[r.owner]:GetUnits():Members() do r.old[wInt(unit:GetID(),0)]=true end
  r.handlers.UnitAddedToMap=function(o,id)
   if scopeIndex(id) and wOwnerEvent(r,__civmcpScenario,o) then r.added[id]=true end
  end
 end
 r.handlers.UnitRemovedFromMap=function(o,id)
  if __civmcpScenario~=r or not r.entered or not sameScope(r) then return end
  if o==r.owner and id==r.id then r.removed=true end
  if o==r.to and id==r.tid then r.targetRemoved=true end
 end
 if b.patron then watchAlternate(r) end
 for event in pairs(r.handlers) do wCheckEv({{event}}) end
 assert(type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 return r
end)
if not ok then print("ERR:SCENARIO_REFUSED|"..tostring(r));print("{SENTINEL}");return end
local ready,u=pcall(function()
 wRetire(__civmcpScenario);__civmcpScenario=r
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 local current=actor(r)
 local check=baseline(r,current)
 for k,v in pairs(check) do assert(v==r.before[k],"BASELINE_CHANGED") end
 for k,v in pairs(r.before) do assert(v==check[k],"BASELINE_CHANGED") end
 assert(UI.IsGameCoreBusy()==false and r.command==UnitCommandTypes.EXECUTE_SCRIPT and __civmcpScenario==r,"SCOPE_CHANGED")
 return actor(r)
end)
if not ready then wRetire(r);print("ERR:SCENARIO_REFUSED|"..tostring(u));print("{SENTINEL}");return end
r.entered=true
r.returned=UnitManager.RequestCommand(u,r.command,r.params)~=false
if r.returned then print("OK:SCENARIO_REQUESTED|"..r.token) else print("MAYBE:SCENARIO_REQUEST") end''', _CORE, _STATE, _PATRON if name == "privateer_active" else "")


def build_query(uid: int, name: str, token: str, x: int | None = None, y: int | None = None) -> str:
    return emit(f'''
local r=__civmcpScenario
local ok,detail=pcall(function()
 assert(r and r.token=={j(token)} and r.id=={uid} and r.name=={j(name)},"RECEIPT_UNKNOWN")
 if registry[r.name].targeted then
  assert(r.tx=={x if x is not None else "nil"} and r.ty=={y if y is not None else "nil"},"TARGET_CHANGED")
 end
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY")
 return confirm(r)
end)
if ok then
 wRetire(r)
 print("SCENARIO_EFFECT|"..r.token.."|"..r.id.."|"..r.name.."|"..detail)
else print("SCENARIO_OBSERVED|{token}|"..tostring(detail)) end''', _CORE, _STATE, _EFFECT)


def parse_confirmation(lines: list[str], uid: int, name: str, token: str) -> str | None:
    row = one_row(lines, "SCENARIO_EFFECT|", forbidden=("SCENARIO_OBSERVED|",))
    if row and len(row) >= 5 and row[1:4] == [token, str(uid), name] and all(":" in field for field in row[4:]):
        return f"SCENARIO_CONFIRMED|unit:{uid}|action:{name}|" + "|".join(row[4:])
    return None
