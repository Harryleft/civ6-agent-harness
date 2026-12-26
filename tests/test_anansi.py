"""Run the public unit_action path against the InGame Lua 5.1 fake."""
import asyncio

import pytest

from civ_api import GameState, server, patch_runtime, parse_command
from test_attack_mode_lua import AttackConn, state_for
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)


class HeroConn(EffectConn):
    def __init__(self, hero="ANANSI", command="RESOURCE_INSPIRE"):
        super().__init__()
        self.lua.globals().hero = hero
        self.lua.globals().cmd = command
        self.lua.execute("""
GameConfiguration.IsPaused=function()return false end
Players[0].IsTurnActive=function()return true end
Events.UnitCommandStarted=event()
UnitPropertyKeys={LifespanRemaining=22}
u.life=17
u.GetProperty=function(self,key)assert(key==22);return self.life end
u.GetHeroClassType=function()return 8 end
u.GetActionCharges=function(self)return self.charges end
GameInfo.Units[1].UnitType="UNIT_HERO_"..hero
GameInfo.Units[4]={UnitType="UNIT_QUESTING_KNIGHT"}
GameInfo.HeroClasses={[8]={UnitType="UNIT_HERO_"..hero,HeroClassType="HEROCLASS_"..hero}}
GameInfo.HeroClassUnitCommands=function()
 local link={HeroClassType="HEROCLASS_"..hero,UnitCommandType="UNITCOMMAND_"..cmd}
 return function()local value=link;link=nil;return value end
end
GameInfo.UnitCommands["UNITCOMMAND_"..cmd]={Hash=-734}
UnitCommandTypes={PARAM_X="x",PARAM_Y="y"}
CityCommandResults={PLOTS="plots"}
GameInfo.Resources={[4]={ResourceClassType="RESOURCECLASS_LUXURY"},[5]={ResourceClassType="RESOURCECLASS_BONUS"}}
res,imp,science,culture,gold,envoys,levy=4,6,12,71,52,3,-1
Players[0].GetResources=function()return {IsResourceVisible=function()return true end}end
Players[0].GetTechs=function()return {GetResearchingTech=function()return 7 end,
 GetResearchProgress=function(_,id)assert(id==7);return science end}end
Players[0].GetCulture=function()return {GetProgressingCivic=function()return 9 end,
 GetCulturalProgress=function(_,id)assert(id==9);return culture end}end
PlayersVisibility={[0]={IsVisible=function()return true end,IsUnitVisible=function()return true end}}
Map.GetPlot=function(x,y)return {GetX=function()return x end,GetY=function()return y end,
 GetIndex=function()return 100*y+x end,GetOwner=function()return plotOwner end,
 GetResourceType=function()return res end,GetImprovementType=function()return imp end}end
UnitManager.CanStartCommand=function(unit,hash,args,results)
 assert(unit==u and hash==-734)
 assert(args==false and results==true)
 return unit.allowed
end
function applyHero()
 Events.UnitCommandStarted.Fire(0,196608,-734)
 if u.charges then u.charges=u.charges-(cmd=="COMPLETE_DISTRICT" and 2 or 1) end
 if noEffect then return end
 u.moves=0
 res=-1;imp=-1;science=science+89;culture=culture+74
end
UnitManager.RequestCommand=function(unit,hash,...)
 assert(unit==u and hash==-734 and select("#",...)==0)
 table.insert(submissions,{hash=hash,args=(...)})
 if not deferred then applyHero() end
end
""")
        self.ctx = make_ctx(game=GameState(self))

    def use(self, action="resource_inspire", *args):
        return asyncio.run(server.unit_action(self.ctx, 196608, action, *args))


def test_anansi_consumes_resource_and_improvement_even_on_last_charge():
    conn = HeroConn()
    conn.lua.execute("u.charges=1")
    parse_command("unit action 196608 resource_inspire --dry-run")
    result = conn.use()
    assert result.startswith("HERO_COMMAND|unit:196608|resource_inspire|at:19,17|charges:1->0|moves:0|lifespan:17|"), result
    assert "consumed=4,improvement_before=6,science_progress=89,culture_progress=74" in result
    assert conn.lua.eval("#submissions==1 and submissions[1].args==nil and units[196608]==u and Events.UnitCommandStarted.Count()==0")


def test_unknown_progress_does_not_fabricate_yield():
    conn = HeroConn()
    conn.lua.execute("Players[0].GetTechs=nil;Players[0].GetCulture=nil;res=5;imp=-1")
    assert "consumed=5,improvement_before=-1,science_progress=?,culture_progress=?" in conn.use()


@pytest.mark.parametrize("change", [
    "res=-1", "res=nil", "GameInfo.Resources[4].ResourceClassType='RESOURCECLASS_STRATEGIC'",
    "u.owner=1", "u.id=262144", "u.allowed=false", "u.allowed=nil", "u.charges=0", "u.life=0",
    "u.life=nil", "GameInfo.HeroClasses=nil", "GameInfo.Units[1].UnitType='UNIT_WARRIOR'",
    "GameInfo.HeroClassUnitCommands=function()return function()end end", "Events.UnitCommandStarted=nil",
])
def test_no_command_for_ineligible_hero_or_plot(change):
    conn = HeroConn()
    conn.lua.execute(change)
    result = conn.use()
    assert result.outcome["status"] == "not_submitted", result
    assert conn.lua.eval("#submissions")==0


@pytest.mark.parametrize("change", [
    "u.moves=1", "u.charges=2", "imp=6", "res=4", "u.x=21", "u.owner=1", "turn=42", "seed=812",
    "u.id=262144", "units[196608]=nil", "u.life=0", "busy=true",
])
def test_stale_or_incomplete_effect_stays_pending(change):
    conn = HeroConn()
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in conn.use()
    conn.lua.execute("applyHero();"+change)
    assert "OUTCOME_UNKNOWN" in conn.use()
    assert conn.lua.eval("#submissions")==1


def test_lost_reply_requires_matching_start_and_effect_and_never_replays():
    conn = HeroConn()
    conn.lose_reply = True
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in conn.use()
    conn.lua.execute("Events.UnitCommandStarted.Fire(0,65536,-734);res=-1;imp=-1;u.charges=1;u.moves=0")
    assert "OUTCOME_UNKNOWN" in conn.use()
    conn.lua.execute("Events.UnitCommandStarted.Fire(0,196608,-734)")
    assert "consumed=4" in conn.use()
    assert conn.lua.eval("#submissions")==1


def test_spent_anansi_remains_a_ranged_combatant():
    conn = AttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_HERO_ANANSI';unitInfo.Range=1;allowed.range=true
unit.GetActionCharges=function()return 0 end
""")
    result = asyncio.run(state_for(conn).attack_unit(1245192,19,16))
    assert "RANGE_ATTACK|" in result and "damage dealt:5" in result
    assert conn.operations == [("range", {"x":19,"y":16})]


def test_later_turn_needs_a_new_eligible_resource():
    conn = HeroConn()
    assert "charges:2->1" in conn.use()
    conn.lua.execute("turn=turn+1;u.life=16;u.moves=3")
    assert conn.use().outcome["status"] == "not_submitted"
    conn.lua.execute("u.x=20;res=5")
    assert "charges:1->0|moves:0|lifespan:16|consumed=5" in conn.use()
    assert conn.lua.eval("#submissions")==2
