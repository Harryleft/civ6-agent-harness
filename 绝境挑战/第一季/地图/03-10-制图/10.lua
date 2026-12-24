GameConfiguration.SetToDefaults()
GameConfiguration.SetRuleSet("RULESET_EXPANSION_2")
MapConfiguration.SetMapSize("MAPSIZE_SMALL")
MapConfiguration.SetScript("S1Cast.lua")
MapConfiguration.SetMaxMajorPlayers(6)
GameConfiguration.SetParticipatingPlayerCount(6+GameConfiguration.GetHiddenPlayerCount())
GameConfiguration.SetHandicapType("DIFFICULTY_DEITY")
GameConfiguration.SetGameSpeedType("GAMESPEED_STANDARD")
GameConfiguration.SetStartEra("ERA_INDUSTRIAL")
GameConfiguration.SetValue("CITY_STATE_COUNT",9)
MapConfiguration.SetValue("RANDOM_SEED",20260310)
GameConfiguration.SetValue("GAME_SYNC_RANDOM_SEED",20260410)
for i,s in ipairs({"TRAJAN","SULEIMAN","SHAKA","ELEANOR_FRANCE","WILHELMINA","SEONDEOK"}) do
 PlayerConfigurations[i-1]:SetLeaderTypeName("LEADER_"..s)
end
GameConfiguration.SetValue("GAME_REALISM",2)
for i,civ in ipairs({"ROME","OTTOMAN","ZULU","FRANCE","NETHERLANDS","KOREA"}) do
 local p=PlayerConfigurations[i-1]
 p:SetCivilizationTypeName("CIVILIZATION_"..civ)
 if i==1 then p:SetSlotStatus(SlotStatus.SS_TAKEN); p:SetHandicapTypeID(GameInfo.Difficulties["DIFFICULTY_DEITY"].Hash) end
end
GameConfiguration.SetTurnLimitType(TurnLimitTypes.GAMESPEED)
GameConfiguration.SetMaxTurns(500)
for _,mode in ipairs({"BARBARIAN_CLANS","TREE_RANDOMIZER","APOCALYPSE","DRAMATICAGES","MONOPOLIES","SECRETSOCIETIES","HEROES","TOWERDEFENSE"}) do GameConfiguration.SetValue("GAMEMODE_"..mode,false) end
print("limit",GameConfiguration.GetTurnLimitType(),GameConfiguration.GetMaxTurns())
assert(MapConfiguration.GetScript()=="S1Cast.lua")
Automation.SetAutoStartEnabled(true)
print("host",Network.HostGame(ServerType.SERVER_TYPE_NONE))
