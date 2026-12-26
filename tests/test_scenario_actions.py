"""Execute the scenario command adapter under Lua 5.1 with scripted native callbacks."""
import asyncio

import pytest

from civ_api import GameState, parse_command, patch_runtime, server
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn


@pytest.fixture
def scenario(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .012)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    conn = EffectConn()
    conn.lua.execute("""
rule="RULESET_SCENARIO_BLACKDEATH"
GameConfiguration.IsPaused=function()return false end
Players[0].IsTurnActive=function()return true end
GameConfiguration.GetRuleSet=function()return rule end
Events.UnitCommandStarted=event();Events.UnitAddedToMap=event();Events.UnitActivate=event()
DB={MakeHash=function(name)return ({STUDY=1,MINISTER=2,PACIFY=3,PURGE=4,HOLY_FERVOR=5,CAREENING=6,DISEMBARK=7,SHORE_PARTY=9,SHORE_PARTY_EMBARK=10,BURY_TREASURE=8})[name]end}
Game.GetFalloutManager=function()return {HasFallout=function()return plot.Plague>0 end,GetFalloutTurnsRemaining=function()return plot.Plague end}end
UnitCommandTypes={EXECUTE_SCRIPT=-17,PARAM_NAME="name",PARAM_X="x",PARAM_Y="y"}
GameInfo.Units[6]={UnitType="UNIT_PLAGUE_DOCTOR"}
u.kind=6;u.damage=42
u.GetDamage=function(self)return self.damage end
u.GetMaxMoves=function()return 4 end
u.GetAttacksRemaining=function()return 1 end
function property(self,name)return self[name]end
u.GetProperty=property;u.Charges=0;u.MaxCharges=2
city.x=19;city.owner=0;city.GetProperty=property;city.loyalty=62
city.GetCulturalIdentity=function()return {GetLoyalty=function()return city.loyalty end,GetMaxLoyalty=function()return 100 end}end
faith=100;Players[0].GetReligion=function()return {GetFaithBalance=function()return faith end}end
Players[0].GetProperty=property;Players[0].GetTreasury=function()return {GetGoldBalance=function()return gold end}end
function makePlot(x,y)
 return {GetX=function()return x end,GetY=function()return y end,GetProperty=property,
  GetIndex=function()return x end,GetImprovementType=function(self)return self.imp or -1 end}
end
plot=makePlot(19,17);plot.Plague=7;adj=makePlot(20,17)
Map.GetPlot=function(x,y)if y==17 then return x==19 and plot or x==20 and adj or nil end end
Map.GetAdjacentPlots=function()return {adj}end
Map.GetPlotByIndex=function(i)return Map.GetPlot(i,17)end
PlayersVisibility={[0]={IsVisible=function()return not hidden end,IsUnitVisible=function()return not hidden end}}
m_ScenarioUnitCommands={}
function def(key,name,targeted)
 m_ScenarioUnitCommands[key]={EventName=name,CommandSubType=key,InterfaceMode=targeted and 55 or nil,
  IsVisible=function()return true end,CanUse=function(actor)return actor==u and actor.allowed end,
  IsDisabled=function()return disabled or false end}
end
def("MINISTER","ScenarioCommand_Minister")
def("PACIFY","ScenarioCommand_Pacify")
def("PURGE","ScenarioCommand_Purge")
def("STUDY","ScenarioCommand_Study")
def("HOLY_FERVOR","ScenarioCommand_HolyFervor")
RULES={PurgeFaithAmount=50,PurgeLoyaltyAmount=30,PacifyLoyaltyAmount=20,HolyFervorFaithCost=10}
function perform()
 local name=submissions[1].name
 if not skipEvent then
  local sub=submissions[1].CommandSubType
  Events.UnitCommandStarted.Fire(0,196608,-17,nil,wrongSubtype and 900 or sub and DB.MakeHash(sub))
  Events.UnitActivate.Fire(0,196608,19,17,({ScenarioCommand_Study=1,ScenarioCommand_Minister=2,ScenarioCommand_Pacify=3,
   ScenarioCommand_Purge=4,ScenarioCommand_HolyFervor=5,ScenarioCommand_Careening=6})[name])
 end
 if name=="ScenarioCommand_Minister" then plot.Plague=4
 elseif name=="ScenarioCommand_Study" then city.Flag_Studied=true
 elseif name=="ScenarioCommand_Pacify" then city.loyalty=82
 elseif name=="ScenarioCommand_Purge" then city.loyalty=92;faith=150
 elseif name=="ScenarioCommand_HolyFervor" then u.HolyFervor=turn;faith=90;u.moves=4;return
 else performOther(name);return end
 u.moves=0;u.Charges=u.Charges+1
 if u.Charges==u.MaxCharges then removeUnit() end
end
UnitManager.RequestCommand=function(actor,cmd,p)
 assert(actor==u and cmd==-17 and p.name~=nil)
 table.insert(submissions,p)
 if not deferred then perform() end
end
function pirates()
 rule="RULESET_SCENARIO_PIRATES";GameInfo.Units[6].UnitType="UNIT_SLOOP"
 u.Crew=2;gold=1000;BURY_TREASURE_GOLD_COST=600;SHORE_PARTY_MOVE_COST=1
 GameInfo.Units[7]={UnitType="UNIT_PIRATES"};GameInfo.Units.UNIT_PIRATES={Index=7,UnitType="UNIT_PIRATES"}
 GameInfo.Improvements={IMPROVEMENT_BURIED_TREASURE={Index=33}}
 def("CAREENING","ScenarioCommand_Careening")
 def("SHORE_PARTY",nil,true)
 def("BURY_TREASURE","ScenarioCommand_BuryTreasure")
 def("SHORE_PARTY_EMBARK",nil,true)
 g_unitCommandSubTypeNames={CAREENING="CAREENING",SHORE_PARTY="SHORE_PARTY",BURY_TREASURE="BURY_TREASURE",SHORE_PARTY_EMBARK="SHORE_PARTY_EMBARK"}
 m_GetShorePartyResults={VALID=0}
 GetShorePartyStatusForPlot=function(owner,p)return {Result=(p==adj and not blocked) and 0 or 1}end
 m_GetShorePartyEmbarkResults={VALID=0}
 GetShorePartyEmbarkStatusForPlot=function(owner,p)return {Result=0,EmbarkShip=ship}end
 function spawn()
  ship=addUnit(196609,true,0,0)
  ship.x=20;ship.y=17;ship.kind=7;ship.Crew=2;ship.damage=0
  setmetatable(ship,{__index=u})
  ship.GetX=u.GetX;ship.GetY=u.GetY;ship.GetType=u.GetType;ship.GetProperty=property
  Events.UnitAddedToMap.Fire(0,196609,20,17)
 end
 function performOther(name)
  if name=="ScenarioCommand_Careening" then u.damage=19;u.moves=0
  elseif name=="ScenarioCommand_ShoreParty" then spawn();Events.UnitActivate.Fire(0,196609,20,17,7);u.Crew=1;u.moves=2
  elseif name=="ScenarioCommand_ShorePartyEmbark" then ship.Crew=3;removeUnit()
  elseif name=="ScenarioCommand_BuryTreasure" then plot.imp=33;gold=400;u.moves=2
  else error(name) end
 end
end
""")
    state = GameState(conn)
    return conn, make_ctx(game=state), state


def act(ctx, action, x=None, y=None):
    return asyncio.run(server.unit_action(ctx, 196608, action, target_x=x, target_y=y))


def menu(ctx):
    return asyncio.run(server.get_scenario_unit_actions(ctx, 196608)).outcome["data"]


@pytest.mark.parametrize("kind,action,suffix", [
    ("UNIT_SCHOLAR", "study", "Study"), ("UNIT_PLAGUE_DOCTOR", "minister", "Minister"),
    ("UNIT_PLAGUE_DOCTOR", "pacify", "Pacify"), ("UNIT_FLAGELLANT", "purge", "Purge"),
    ("UNIT_TEUTONIC_KNIGHT", "holy_fervor", "HolyFervor"),
])
def test_black_death_uses_native_script_and_exact_effect(scenario, kind, action, suffix):
    conn, ctx, _ = scenario
    conn.lua.globals().GameInfo.Units[6].UnitType = kind
    if action == "purge":
        conn.lua.execute("u.MaxCharges=1")
    before = menu(ctx)
    assert before["actions"][action]["available"] is True
    assert conn.lua.eval("#submissions==0")
    result = act(ctx, action)
    assert result.startswith(f"SCENARIO_CONFIRMED|unit:196608|action:{action}|")
    assert conn.lua.eval("submissions[1].name") == f"ScenarioCommand_{suffix}"
    assert conn.lua.eval("#submissions==1 and Events.UnitCommandStarted.Count()==0")


@pytest.mark.parametrize("patch", [
    "u.allowed=false", "disabled=true", "u.id=262144", "u.owner=1", "rule='RULESET_EXPANSION_2'",
    "m_ScenarioUnitCommands.MINISTER.EventName='ScenarioCommand_Study'", "m_ScenarioUnitCommands.MINISTER.CanUse=nil",
    "u.MaxCharges=nil", "u.Charges=2", "plot.Plague=0", "Events.UnitActivate=nil",
    "m_ScenarioUnitCommands.MINISTER.IsDisabled=function()u.x=20;return false end",
])
def test_no_arbitrary_script_or_wrong_scenario(scenario, patch):
    conn, ctx, _ = scenario
    conn.lua.execute(patch)
    assert act(ctx, "minister").startswith("Error:")
    assert act(ctx, "ScenarioCommand_Minister").startswith("Error:")
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("patch", [
    "u.Charges=0", "u.moves=3", "plot.Plague=1", "u.x=20", "u.id=262144", "turn=42",
    "rule='RULESET_SCENARIO_PIRATES'", "seed=99", "busy=true",
])
def test_ambiguous_scenario_effect_never_replays(scenario, patch):
    conn, ctx, _ = scenario
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in act(ctx, "minister")
    conn.lua.execute("perform();" + patch)
    assert "OUTCOME_UNKNOWN" in act(ctx, "minister")
    assert conn.lua.eval("#submissions") == 1


def test_event_and_consumption_required_after_lost_reply(scenario):
    conn, ctx, state = scenario
    conn.lose_reply = True
    conn.lua.execute("deferred=true;u.Charges=1;skipEvent=true")
    assert "OUTCOME_UNKNOWN" in act(ctx, "minister")
    assert state.pending_recovery_facts["action"]["next_command"] == "unit minister 196608"
    conn.lua.execute("perform();Events.UnitCommandStarted.Fire(0,0,-17)")
    assert "OUTCOME_UNKNOWN" in act(ctx, "minister")
    conn.lua.execute("Events.UnitCommandStarted.Fire(0,196608,-17);Events.UnitActivate.Fire(0,196608,19,17,2)")
    assert "SCENARIO_CONFIRMED" in act(ctx, "minister")
    assert conn.lua.eval("#submissions") == 1


def test_shore_party_requires_exact_native_target_and_new_unit(scenario):
    conn, ctx, state = scenario
    conn.lua.execute("pirates();deferred=true")
    assert menu(ctx)["actions"]["shore_party"]["targets"] == [[20, 17]]
    for target in [(20, 16), (20, None), (None, None)]:
        assert act(ctx, "shore_party", *target).startswith("Error:")
    conn.lua.execute("blocked=true")
    assert act(ctx, "shore_party", 20, 17).startswith("Error:")
    conn.lua.execute("blocked=false")
    assert "OUTCOME_UNKNOWN" in act(ctx, "shore_party", 20, 17)
    assert state.pending_recovery_facts["action"]["next_command"] == "unit shore-party 196608 20 17"
    conn.lua.execute("perform();u.Crew=2")
    assert "OUTCOME_UNKNOWN" in act(ctx, "shore_party", 20, 17)
    conn.lua.execute("u.Crew=1")
    assert "196609" in act(ctx, "shore_party", 20, 17)
    assert conn.lua.eval("#submissions==1 and submissions[1].CommandSubType=='SHORE_PARTY' and submissions[1].x==20 and submissions[1].y==17")


@pytest.mark.parametrize("action,patch", [
    ("careening",""), ("bury_treasure",'u.kind=7'),
    ("shore_party_embark",'u.kind=7;spawn();ship.kind=6'),
])
def test_pirate_ship_and_shore_party(scenario, action, patch):
    conn, ctx, _ = scenario
    conn.lua.execute("pirates();" + patch)
    target = (20, 17) if "embark" in action else ()
    assert act(ctx, action, *target).startswith("SCENARIO_CONFIRMED|")
    assert conn.lua.eval("#submissions") == 1
    cmd = f"unit {action.replace('_','-')} 196608" + (" 20 17" if target else "")
    assert parse_command(cmd).arguments["action"] == action


def fleet(conn):
    conn.lua.execute("""
pirates();deferred=true
GameInfo.Units[6].UnitType="UNIT_BRIGANTINE"
u.GetAbility=function(self)return {GetAbilityCount=function(_,k)return self[k] or 0 end}end
u.ABILITY_FLAGSHIP=1
city.x=20
g_cityPlayerSpecificKeys={LastTavernTurn="last"}
GetPlayerSpecificPropKey=function(key,o)return key..o end
FindAdjacentCity=function()return city end
Players[0].PrivateerPatron=2
PRIVATEER_ACTIVE_GOLD_BONUS=100
local native=UnitManager.GetUnit
enemy=setmetatable({id=131077,x=20,y=17,owner=1,damage=70,kind=8,moves=4},{__index=u})
GameInfo.Units[8]={UnitType="UNIT_GALLEON"}
function playerWith(find)return {GetUnits=function()return {FindID=find}end}end
Players[1]=playerWith(function(_,id)if id==131077 then return enemy end end)
Players[2]=playerWith(function(_,id)if id==131078 then return prize end end)
UnitManager.GetUnit=function(o,id)
 if o==1 and id==5 then return enemy end
 if o==2 and id==6 then return prize end
 if o==0 then return native(o,id) end
end
m_GetCaptureBoatResults={CAPTURABLE=1}
GetCaptureBoat=function()return {Result=1,CaptureUnit=enemy}end
GetChainShotTargetPlots=function()return {20}end
GetTargetChainShotUnitForPlot=function()return enemy end
local h={CAPTURE_BOAT=77,DREAD_PIRATE_ACTIVE=78,PRIVATEER_ACTIVE=80,SWASHBUCKLER_ACTIVE=81,HOARDER_ACTIVE=82,VISIT_TAVERN=11,CAPTURED=12,WALK_THE_PLANK=13,BRING_HER_HOME=14,TACK_INTO_WIND=15,CHAIN_SHOT=16}
DB.MakeHash=function(k)return h[k]end
def("VISIT_TAVERN","ScenarioCommand_VisitTavern")
def("SWASHBUCKLER_ACTIVE","ScenarioCommand_SwashbucklerActive")
for _,k in ipairs({"CAPTURE_BOAT","DREAD_PIRATE_ACTIVE","PRIVATEER_ACTIVE","HOARDER_ACTIVE"}) do def(k,nil,true) end
for k in pairs(m_ScenarioUnitCommands)do g_unitCommandSubTypeNames[k]=k end
function performOther(name)
 local activate=function(i)Events.UnitActivate.Fire(0,196608,19,17,i)end
 if name=="ScenarioCommand_VisitTavern" then u.Crew=3;city.last0=turn;activate(11)
 elseif name=="ScenarioCommand_SwashbucklerActive" then
  u.LastSwashbuckerActive=turn;u.moves=7;u.ABILITY_SWASHBUCKLER_UNIT_ACTIVE=1;activate(15)
 elseif name=="ScenarioCommand_HoarderActive" then
  u.LastHoarderActive=turn;enemy.LastChainShotHit=turn;enemy.moves=0;enemy.ABILITY_CHAINSHOT_MOVE_LOCKED=1;activate(16)
 else
  enemy=nil;Events.UnitRemovedFromMap.Fire(1,131077)
  if name=="ScenarioCommand_CaptureBoat" then
   spawn();ship.kind=8;ship.damage=70;ship.moves=0;u.Crew=1;u.moves=0
   Events.UnitActivate.Fire(0,196609,20,17,12)
  elseif name=="ScenarioCommand_DreadPirateActive" then
   u.ABILITY_DREAD_PIRATE_UNIT_ACTIVE=1;u.LastDreadPirateActive=turn;activate(13)
  elseif name=="ScenarioCommand_PrivateerActive" then
   prize=setmetatable({id=131078,x=20,y=17,owner=2,damage=70,kind=8,moves=0},{__index=u})
   Events.UnitAddedToMap.Fire(2,131078,20,17)
   u.LastPrivateerActive=turn;gold=1100;u.moves=0;activate(14)
  else error(name) end
 end
end
""")


@pytest.mark.parametrize("action,broken,fixed", [
    ("visit_tavern","city.last0=nil","city.last0=turn"),
    ("capture_boat","ship.moves=1","ship.moves=0"),
    ("dread_pirate_active","u.ABILITY_DREAD_PIRATE_UNIT_ACTIVE=0","u.ABILITY_DREAD_PIRATE_UNIT_ACTIVE=1"),
    ("privateer_active","gold=1000","gold=1100"),
    ("swashbuckler_active","u.moves=4","u.moves=7"),
    ("hoarder_active","enemy.ABILITY_CHAINSHOT_MOVE_LOCKED=0","enemy.ABILITY_CHAINSHOT_MOVE_LOCKED=1"),
])
def test_pirate_effect_requires_more_than_the_timer(scenario, action, broken, fixed):
    conn, ctx, _ = scenario
    fleet(conn)
    info = menu(ctx)
    assert info["crew"] == 2 and info["flagship"] is True
    target = () if action in ("visit_tavern", "swashbuckler_active") else (20,17)
    if target:
        conn.lua.execute("hidden=true")
        assert act(ctx, action, *target).startswith("Error:")
        conn.lua.execute("hidden=false")
    assert "OUTCOME_UNKNOWN" in act(ctx, action, *target)
    conn.lua.execute("perform();" + broken)
    assert "OUTCOME_UNKNOWN" in act(ctx, action, *target)
    conn.lua.execute(fixed)
    result = act(ctx, action, *target)
    assert result.startswith("SCENARIO_CONFIRMED|"), result
    if action == "privateer_active":
        assert "patron_ship:131078" in result
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("action,suffix,effect", [
    ("unit_shield", "UnitShield", "u.ShieldTime=turn;u.ABILITY_MAD_SCIENTISTS_UNIT_SHIELD=1"),
    ("unit_cloak", "UnitCloak", "u.CloakTime=turn;u.ABILITY_ALIENS_CLOAK=1"),
    ("unit_rad_spread", "UnitRadSpread", "u.RadiationSpread=0"),
    ("place_trap", "PlaceTrap", "plot.imp=34;u.moves=2;Players[0].ImprovisedTrapCount=1"),
])
def test_red_death_native_ability(scenario, action, suffix, effect):
    conn, ctx, _ = scenario
    conn.lua.execute(f"""
rule='RULESET_SCENARIO_CIV_ROYALE';GameInfo.Units[6].UnitType='UNIT_CRIPPLED_GDR'
def('{action.upper()}','ScenarioCommand_{suffix}')
u.GetAbility=function(self)return {{GetAbilityCount=function(_,k)return self[k] or 0 end}}end
GameInfo.Improvements={{TRAP={{Index=34}}}};PREPPER_TRAP_IMPROVEMENT="TRAP"
Players[0].ImprovisedTrapCount=2
deferred=true
""")
    assert menu(ctx)["actions"][action]["available"] is True
    assert "OUTCOME_UNKNOWN" in act(ctx, action)
    conn.lua.execute("Events.UnitCommandStarted.Fire(0,196608,-17)")
    assert "OUTCOME_UNKNOWN" in act(ctx, action)
    conn.lua.execute(effect)
    assert act(ctx, action).startswith("SCENARIO_CONFIRMED")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", ["", "turn=42", "u.Charges=0", "seed=12"])
def test_runtime_restart_only_probes_the_original_scenario_action(tmp_path, scenario, change):
    from test_crash_gameplay_effects import run_restarted
    conn, _, _ = scenario
    run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 196608, "minister"),
                  lambda: conn.lua.eval("#submissions"), change, expected="unknown" if change else "confirmed")


@pytest.mark.parametrize("patch", [
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "m_ScenarioUnitCommands.MINISTER.IsDisabled=nil",
    "m_ScenarioUnitCommands.MINISTER.IsVisible=nil",
])
def test_unconfirmed_turn_or_disabled_state_is_not_safe_to_submit(scenario, patch):
    conn, ctx, _ = scenario
    conn.lua.execute(patch)
    assert act(ctx, "minister").startswith("Error:")
    assert conn.lua.eval("#submissions==0")


def test_pirate_activation_alone_does_not_prove_the_script_subtype(scenario):
    conn, ctx, _ = scenario
    conn.lua.execute("pirates();wrongSubtype=true")
    assert "OUTCOME_UNKNOWN" in act(ctx, "careening")
    assert "OUTCOME_UNKNOWN" in act(ctx, "careening")
    assert conn.lua.eval("#submissions==1")


def test_unattributed_patron_ship_does_not_confirm_delivery(scenario):
    conn, ctx, _ = scenario
    fleet(conn)
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    conn.lua.execute("perform();prize.x=22")
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    assert conn.lua.eval("#submissions==1")


def test_targeted_restart_reuses_the_exact_disembarkation_tile(tmp_path, scenario):
    from test_crash_gameplay_effects import run_restarted
    conn, _, _ = scenario
    conn.lua.execute("pirates()")
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 196608, "shore_party", 20, 17),
                           lambda: conn.lua.eval("#submissions"))
    assert "created:196609" in result


@pytest.mark.parametrize("origin", ["22,17", "20,18", "nil,nil", "nil,17"])
def test_patron_ship_now_at_target_requires_matching_birth_plot(scenario, origin):
    conn, ctx, _ = scenario
    fleet(conn)
    # A different new ship can share the prize's final coordinates and stats.
    # Its addition event must also place that very ID at the original target.
    conn.lua.execute(f"""
local added=Events.UnitAddedToMap.Fire
Events.UnitAddedToMap.Fire=function(owner,id)
 added(owner,id,{origin})
 added(owner,id,20,17)  -- later replay cannot erase conflicting evidence
end
""")
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    conn.lua.execute("perform()")
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    assert conn.lua.eval("#submissions==1")


def alternate_delivery(conn, birth=(22, 18)):
    fleet(conn)
    conn.lua.globals().birthX, conn.lua.globals().birthY = birth
    conn.lua.execute("""
local baseHash=DB.MakeHash
DB.MakeHash=function(name)if name=="BRING_HER_HOME_TARGET" then return 15 end;return baseHash(name)end
local label="LOC_PRIVATEER_ACTIVE_ACTIVATED_WORLDTEXT"
Locale.Lookup=function(key)if key==label then return "Patron received ship" end;return key end
PlayerTypes={NONE=-1};RevealedState={VISIBLE=1}
for _,name in ipairs({"UnitDamageChanged","UnitMovementPointsCleared","UnitMoved","UnitTeleported","WorldTextMessage"}) do
 Events[name]=event()
end
local roster=Players[2]:GetUnits()
roster.Members=function()return ipairs(existing and {existing} or {})end
Players[2].GetUnits=function()return roster end
local nativePlot=Map.GetPlot
berth=makePlot(22,18)
berth.IsWater=function()return true end
berth.IsImpassable=function()return false end
berth.IsOwned=function()return false end
Map.GetPlot=function(x,y) if x==22 and y==18 then return berth end;return nativePlot(x,y)end
function performOther(name)
 assert(name=="ScenarioCommand_PrivateerActive")
 Events.UnitAddedToMap.Fire(2,131079,24,18)
 Events.UnitActivate.Fire(1,marked or 131077,20,17,15,true)
 if displaced then Events.UnitMoved.Fire(1,131077,21,17) end
 if early then Events.UnitAddedToMap.Fire(2,131078,birthX,birthY) end
 enemy=nil;Events.UnitRemovedFromMap.Fire(1,131077)
 prize=setmetatable({id=131078,x=birthX,y=birthY,owner=2,damage=70,kind=8,moves=0},{__index=u})
 if not early and not late then Events.UnitAddedToMap.Fire(2,131078,birthX,birthY) end
 if another then Events.UnitAddedToMap.Fire(2,131080,23,18) end
 Events.UnitDamageChanged.Fire(2,hurt or 131078,70,oldDamage or 0)
 Events.UnitMovementPointsCleared.Fire(2,131078)
 u.moves=0;Events.UnitMovementPointsCleared.Fire(0,196608)
 Events.WorldTextMessage.Fire(0,0,atX or 19,17,message or Locale.Lookup(label),1,-1)
 u.LastPrivateerActive=turn;gold=1100
 Events.UnitActivate.Fire(0,196608,19,17,14,true)
 if late then Events.UnitAddedToMap.Fire(2,131078,birthX,birthY) end
 Events.UnitAddedToMap.Fire(2,131080,25,18)
end
""")


@pytest.mark.parametrize("birth", [(20, 17), (22, 18)])
@pytest.mark.parametrize("after", [
    "Events.UnitRemovedFromMap.Fire(2,131078)",
    "Events.UnitMoved.Fire(2,131078,23,18)",
    "Events.UnitTeleported.Fire(2,131078,23,18)",
    "Players[0].PrivateerPatron=3",
    "Players[2]:GetUnits().FindID=function()return nil end",
    "Players[2]:GetUnits().FindID=function()return setmetatable({id=196614},{__index=prize})end",
])
def test_privateer_rejects_stale_cached_prize(scenario, birth, after):
    conn, ctx, _ = scenario
    alternate_delivery(conn, birth)
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    conn.lua.execute("perform();" + after)
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("setup", ["", "Events.WorldTextMessage.Fire=function()end"])
def test_privateer_original_delivery_uses_the_birth_plot_without_requiring_a_message(scenario, setup):
    conn, ctx, _ = scenario
    alternate_delivery(conn, (20, 17))
    conn.lua.execute(setup)
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    conn.lua.execute("perform()")
    result = act(ctx, "privateer_active", 20, 17)
    assert result.startswith("SCENARIO_CONFIRMED|") and "patron:2|patron_ship:131078" in result
    assert "alternate_spawn" not in result and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("setup,after", [
    ("Players[2]:GetUnits().Members=nil", "Events.UnitRemovedFromMap.Fire(2,131078)"),
    ("Players[2]:GetUnits().Members=nil", "Players[0].PrivateerPatron=3"),
    ("", "Events.UnitDamageChanged.Fire(2,131078,80,70)"),
    ("marked=196613", ""),
    ("Locale.Lookup=function(k)return k end", "Events.UnitDamageChanged.Fire(2,131078,80,70)"),
    ("Players[2]:GetUnits().Members=nil;marked=196613", ""),
])
def test_original_delivery_conflicts_survive_repeated_readback(scenario, setup, after):
    conn, ctx, _ = scenario
    alternate_delivery(conn, (20, 17))
    conn.lua.execute(setup)
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    conn.lua.execute("perform();" + after)
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    conn.lua.execute("Players[0].PrivateerPatron=2")
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    assert conn.lua.eval("#submissions") == 1


def test_privateer_alternate_delivery_requires_the_original_order(scenario):
    conn, ctx, _ = scenario
    alternate_delivery(conn)
    assert [20, 17] in menu(ctx)["actions"]["privateer_active"]["targets"]
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    conn.lua.execute("perform()")
    result = act(ctx, "privateer_active", 20, 17)
    assert result.startswith("SCENARIO_CONFIRMED|"), result
    assert "removed:1:131077" in result and "patron:2|patron_ship:131078" in result
    assert "alternate_spawn:22,18" in result and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("setup,after", [
    ("Events.UnitMovementPointsCleared.Fire=function()end", ""), ("Events.WorldTextMessage.Fire=function()end", ""),
    ("berth.IsOwned=function()return true end;berth.GetOwner=function()return 1 end;Players[2].GetDiplomacy=function()return {IsAtWarWith=function()return false end}end", ""),
    ("berth.IsWater=function()return false end", ""), ("berth.IsImpassable=function()return true end", ""),
    ("displaced=true", ""), ("marked=196613", ""), ("early=true", ""), ("late=true", ""), ("another=true", ""),
    ("hurt=196614", ""), ("oldDamage=10", ""), ("atX=22", ""), ("message='unrelated'", ""),
    ("existing={GetID=function()return 131078 end}", ""),
    ("", "Events.UnitMoved.Fire(2,131078,23,18);Events.UnitMoved.Fire(2,131078,22,18)"),
    ("", "Events.UnitTeleported.Fire(2,131078,22,18)"),
    ("", "Events.UnitRemovedFromMap.Fire(2,131078)"),
    ("", "prize.x=20;prize.y=17"), ("", "prize.id=196614"), ("", "prize.damage=60"),
    ("", "Players[0].PrivateerPatron=3"), ("", "hidden=true"), ("", "turn=turn+1"),
])
def test_privateer_alternate_delivery_does_not_guess_from_another_ship(scenario, setup, after):
    conn, ctx, _ = scenario
    alternate_delivery(conn)
    conn.lua.execute(setup)
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    conn.lua.execute("perform();" + after)
    assert "OUTCOME_UNKNOWN" in act(ctx, "privateer_active", 20, 17)
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("birth", [(20, 17), (22, 18)])
@pytest.mark.parametrize("change,expected", [
    (None, "confirmed"),
    ("Events.UnitMoved.Fire(2,131078,21,18)", "unknown"),
    ("Events.UnitRemovedFromMap.Fire(2,131078)", "unknown"),
    ("Players[0].PrivateerPatron=3", "unknown"),
])
def test_privateer_delivery_recovery_does_not_resend(tmp_path, scenario, birth, change, expected):
    from test_crash_gameplay_effects import run_restarted

    conn, _, _ = scenario
    alternate_delivery(conn, birth)
    conn.lua.execute("deferred=false")
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 196608, "privateer_active", 20, 17),
                           lambda: conn.lua.eval("#submissions"), change, expected=expected)
    if expected == "confirmed":
        assert "patron_ship:131078" in result
        if birth == (20, 17):
            assert "alternate_spawn" not in result
        else:
            assert "alternate_spawn:22,18" in result
