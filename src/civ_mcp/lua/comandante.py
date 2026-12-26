"""Comandante retirement evidence within the existing great-person witness."""

LUA_COMANDANTE = r'''
-- GranColombia_Maya_GreatPeople: individual and ability IDs spell COMMANDANTE,
-- while the class and unit spell COMANDANTE. The class is outside the timeline.
local retirementAbilities={
 PIAR="UNIT_STRENGTH_BUFF", MARINO="MELEE_ANTICAV_BUFF",
 ANTONIO_PAEZ="CAVALRY_BUFF", MONTILLA="UNIT_STR_VS_DISTRICTS"
}
local function hasRetirementAbility(unit,name)
 for _,index in ipairs(unit:GetAbility():GetAbilities()) do
  if GameInfo.UnitAbilities[index].UnitAbilityType=="ABILITY_COMMANDANTE_"..name then return true end
 end
 return false
end

local function visibleEnemies(r,c)
 local enemies={}
 local visibility=PlayersVisibility[r.owner]
 local diplomacy=Players[r.owner]:GetDiplomacy()
 for dx=-c.enemyRange,c.enemyRange do
  for dy=-c.enemyRange,c.enemyRange do
   local plot=Map.GetPlotXYWithRangeCheck(r.x,r.y,dx,dy,c.enemyRange)
   if plot and visibility:IsVisible(plot:GetX(),plot:GetY())==true then
    for _,unit in ipairs(Units.GetUnitsInPlotLayerID(plot:GetX(),plot:GetY(),MapLayers.ANY)) do
     if visibility:IsUnitVisible(unit)==true then
      local owner=count(unit:GetOwner())
      if owner~=r.owner and diplomacy:IsAtWarWith(owner)==true then
       local key=owner..":"..count(unit:GetID())
       enemies[key]={kind=unit:GetType(),x=unit:GetX(),y=unit:GetY(),damage=count(unit:GetDamage())}
      end
     end
    end
   end
  end
 end
 return enemies
end

local function retirementSnapshot(r,c)
 local player=Players[r.owner]
 local s={units={}}
 for _,unit in player:GetUnits():Members() do
  local id=count(unit:GetID())
  assert(unit:GetOwner()==r.owner and not s.units[id])
  if id~=r.id then
   local t={kind=count(unit:GetType()),x=wInt(unit:GetX()),y=wInt(unit:GetY())}
   s.units[id]=t
   local row=GameInfo.Units[t.kind]
   t.trader=row.UnitType=="UNIT_TRADER"
   -- Off-map units (e.g. travelling spies) still count as existing IDs.
   local distance=t.x>=0 and t.y>=0 and count(Map.GetPlotDistance(r.x,r.y,t.x,t.y)) or math.huge
   if distance<=c.radius then
    if row.UnitType=="UNIT_COLOMBIAN_LLANERO" then t.damage=count(unit:GetDamage()) end
    if row.Domain=="DOMAIN_LAND" and row.FormationClass=="FORMATION_CLASS_LAND_COMBAT" then
     if c.ability and (c.person~="PIAR" or distance==0) then t.buff=hasRetirementAbility(unit,c.ability) end
     if c.person=="URDANETA" then
      t.moves=wNonneg(unit:GetMovesRemaining());t.max=wNonneg(unit:GetMaxMoves())
     elseif distance==0 and (c.person=="JOSE_DE_SUCRE" or c.person=="MACGREGOR") then
      local xp=unit:GetExperience()
      t.xp=wNonneg(xp:GetExperiencePoints());t.next=wNonneg(xp:GetExperienceForNextLevel())
     end
    end
   end
  end
 end
 if c.person=="NARINO" then s.capacity=count(player:GetTrade():GetOutgoingRouteCapacity())
 elseif c.person=="MACGREGOR" then s.gold=wNum(player:GetTreasury():GetGoldBalance())
 elseif c.person=="RIBAS" then s.enemies=visibleEnemies(r,c)
 elseif c.person=="PAULA_SANTANDER" then
  if c.governor then s.titles=count(player:GetGovernors():GetGovernorPoints())
  else
   s.civics={}
   local culture=player:GetCulture()
   for row in GameInfo.Civics() do s.civics[row.Index]=wBool(culture:HasCivic(row.Index)) end
  end
 end
 return s
end

local function prepareComandante(r)
 local class=GameInfo.GreatPersonClasses[r.class]
 local info=GameInfo.GreatPersonIndividuals[r.individual]
 assert(class.GreatPersonClassType=="GREAT_PERSON_CLASS_COMANDANTE_GENERAL"
  and class.UnitType=="UNIT_COMANDANTE_GENERAL" and info.GreatPersonClassType==class.GreatPersonClassType
  and r.charges==info.ActionCharges and r.charges==1,"COMANDANTE_IDENTITY_UNKNOWN")
 local person=assert(info.GreatPersonIndividualType:match("^GREAT_PERSON_INDIVIDUAL_COMMANDANTE_([A-Z_]+)$"))
 local c={person=person,ability=retirementAbilities[person]}
 -- PIAR has no highlight radius. Healing uses the actual adjacency requirement.
 for row in GameInfo.RequirementArguments() do
  if row.RequirementId=="AOE_REQUIRES_OWNER_ADJACENCY" and row.Name=="MaxDistance" then
   c.radius=count(tonumber(row.Value));break
  end
 end
 assert(c.radius,"COMANDANTE_RANGE_UNKNOWN")
 if person=="PAULA_SANTANDER" then
  -- Both expansions replace the random civic with a governor title.
  for row in GameInfo.GreatPersonIndividualActionModifiers() do
   if row.GreatPersonIndividualType==info.GreatPersonIndividualType then
    if row.ModifierId=="GREAT_PERSON_INDIVIDUAL_COMMANDANTE_GOVERNOR_TITLE" then c.governor=true
    elseif row.ModifierId=="GREAT_PERSON_INDIVIDUAL_COMMANDANTE_RANDOM_CIVIC" then c.governor=false end
   end
  end
  assert(c.governor~=nil,"SANTANDER_REWARD_UNKNOWN")
 elseif person=="RIBAS" then c.enemyRange=count(info.ActionRequiresEnemyMilitaryUnitWithinXTiles)
 else
  assert(c.ability or person=="NARINO" or person=="URDANETA" or person=="JOSE_DE_SUCRE"
   or person=="MACGREGOR","COMANDANTE_REWARD_UNKNOWN")
 end
 c.before=retirementSnapshot(r,c)
 r.comandante=c
end

-- A killed enemy can disappear before the first read. Only accept damage
-- events for a target that was already visible and at war at submission.
local function observeComandanteDamage(r)
 if not Events.UnitDamageChanged then return end
 r.handlers.UnitDamageChanged=function(owner,id,damage,prior)
  if not wOwnerEvent(r,__civmcpUnitEffect,r.owner) then return end
  local enemies=r.comandante and r.comandante.before.enemies
  local old=enemies and enemies[owner..":"..id]
  if old and old.damage==prior and scopeIndex(damage) and damage>prior then old.observed=damage end
 end
end

local function confirmComandante(r)
 local c=r.comandante
 local before,after=c.before,retirementSnapshot(r,c)
 local effects,healed={},{}
 if before.titles then
  assert(after.titles==before.titles+1)
  table.insert(effects,"titles:"..before.titles.."->"..after.titles)
 elseif before.civics then
  for id,owned in pairs(before.civics) do
   if not owned and after.civics[id]==true then table.insert(effects,"civic:"..id) end
  end
  assert(#effects==1)
 elseif before.capacity then
  assert(after.capacity==before.capacity+1)
  table.insert(effects,"capacity:"..before.capacity.."->"..after.capacity)
 elseif before.gold then
  assert(after.gold>before.gold)
  table.insert(effects,"gold:"..before.gold.."->"..after.gold)
 elseif before.enemies then
  for key,old in pairs(before.enemies) do
   local now=after.enemies[key]
   local damage=old.observed
   if now and now.kind==old.kind and now.x==old.x and now.y==old.y then damage=now.damage end
   if damage and damage>old.damage then table.insert(effects,"damage@"..key..":"..old.damage.."->"..damage) end
  end
 end
 local sawMoves,spent=false,false
 for id,old in pairs(before.units) do
  local now=after.units[id]
  local same=now and now.kind==old.kind and now.x==old.x and now.y==old.y
  if old.damage and old.damage>0 then
   assert(same and now.damage==0)
   table.insert(healed,"llanero@"..id..":"..old.damage.."->0")
  end
  if old.moves then sawMoves=true;spent=spent or old.moves<old.max end
  if same then
   if old.buff==false and now.buff==true then table.insert(effects,c.ability.."@"..id)
   elseif old.moves and now.moves>old.moves and now.moves==now.max then
    table.insert(effects,"moves@"..id..":"..old.moves.."->"..now.moves)
   elseif old.xp and now.xp>old.xp and now.xp>=old.next then
    table.insert(effects,"xp@"..id..":"..old.xp.."->"..now.xp)
   end
  end
 end
 if c.person=="NARINO" or c.person=="JOSE_DE_SUCRE" then
  local grant
  for id,unit in pairs(after.units) do
   if not before.units[id] then
    if c.person=="NARINO" and unit.trader then assert(not grant);grant="trader:"..id
    elseif c.person=="JOSE_DE_SUCRE" and unit.xp and unit.xp>0 and unit.xp>=unit.next then
     assert(not grant);grant="land_unit:"..id.." xp:"..unit.xp.." resource_upkeep:unmeasured"
    end
   end
  end
  assert(grant);table.insert(effects,grant)
 elseif c.person=="URDANETA" and sawMoves and not spent and #effects==0 then
  table.insert(effects,"moves:no_spent_moves_observed")
 end
 assert(#effects>0 and (not before.gold or #effects==2))
 for _,entry in ipairs(healed) do table.insert(effects,entry) end
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 return "charges_remaining:0 comandante_retired:"..c.person.." observed:"..table.concat(effects," "),"at:"..r.x..","..r.y
end
'''
