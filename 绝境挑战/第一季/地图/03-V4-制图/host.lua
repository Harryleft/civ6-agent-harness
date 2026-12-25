GameConfiguration.SetToDefaults()
GameConfiguration.SetRuleSet("RULESET_EXPANSION_2")
MapConfiguration.SetMapSize("MAPSIZE_SMALL")
MapConfiguration.SetScript("S03Hell.lua")
MapConfiguration.SetMaxMajorPlayers(6)
GameConfiguration.SetParticipatingPlayerCount(6+GameConfiguration.GetHiddenPlayerCount())
GameConfiguration.SetHandicapType("DIFFICULTY_DEITY")
GameConfiguration.SetGameSpeedType("GAMESPEED_STANDARD")
GameConfiguration.SetStartEra("ERA_ANCIENT")
GameConfiguration.SetValue("CITY_STATE_COUNT",9)
MapConfiguration.SetValue("RANDOM_SEED",20260334)
GameConfiguration.SetValue("GAME_SYNC_RANDOM_SEED",20260434)
for i,s in ipairs({"TRAJAN","MONTEZUMA","GENGHIS_KHAN","ALEXANDER","SHAKA","HARDRADA"}) do
 PlayerConfigurations[i-1]:SetLeaderTypeName("LEADER_"..s)
end
GameConfiguration.SetValue("GAME_REALISM",2)
for i,civ in ipairs({"ROME","AZTEC","MONGOLIA","MACEDON","ZULU","NORWAY"}) do
 local p=PlayerConfigurations[i-1]
 p:SetCivilizationTypeName("CIVILIZATION_"..civ)
 if i==1 then p:SetSlotStatus(SlotStatus.SS_TAKEN); p:SetHandicapTypeID(GameInfo.Difficulties["DIFFICULTY_DEITY"].Hash) end
end
GameConfiguration.SetTurnLimitType(TurnLimitTypes.GAMESPEED)
GameConfiguration.SetMaxTurns(500)
for _,mode in ipairs({"BARBARIAN_CLANS","TREE_RANDOMIZER","APOCALYPSE","DRAMATICAGES","MONOPOLIES","SECRETSOCIETIES","HEROES","TOWERDEFENSE"}) do GameConfiguration.SetValue("GAMEMODE_"..mode,false) end
print("limit",GameConfiguration.GetTurnLimitType(),GameConfiguration.GetMaxTurns())
assert(MapConfiguration.GetScript()=="S03Hell.lua")
Automation.SetAutoStartEnabled(true)
print("host",Network.HostGame(ServerType.SERVER_TYPE_NONE))
