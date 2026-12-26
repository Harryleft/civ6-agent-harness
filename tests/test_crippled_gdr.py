"""Red Death. Native command and selection effects in an isolated Lua 5.1 world."""
import asyncio

import pytest

from civ_api import GameState, server
from test_attack_mode_lua import AttackConn, state_for
from test_crash_gameplay_effects import attack_connection, run_restarted
from test_server import app_of, make_ctx
from test_unit_tasks import TaskConn
from test_unit_transforms import PromotionConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def scenario(patch=""):
    conn = TaskConn()
    conn.lua.execute("""
Players[0].IsTurnActive=function()return true end
GameConfiguration.IsPaused=function()return false end
GameConfiguration.GetRuleSet=function()return "RULESET_SCENARIO_CIV_ROYALE" end
Players[0].GetUnits=function()return {FindID=function(_,id)return units[id] end}end
offerCommand={EventName="ScenarioCommand_UnitSacrifice",CanUse=function(unit)return unit==donor end,
 IsVisible=function()return true end,IsDisabled=function()return false end}
m_ScenarioUnitCommands={UNIT_SACRIFICE=offerCommand}
function GetSacrificeTarget(unit)
 local plots=Map.GetAdjacentPlots(unit:GetX(),unit:GetY());table.insert(plots,1,unit:GetX())
 for _,x in ipairs(plots)do
  for candidate in Map.GetUnitsAt(x):Units()do
   if candidate:GetType()==9 and candidate:GetOwner()==0 then return candidate end
  end
 end
end
local gdr = {Index=9,UnitType='UNIT_CRIPPLED_GDR',PromotionClass='PROMOTION_CLASS_CRIPPLED_GDR'}
GameInfo.Units={UNIT_CRIPPLED_GDR=gdr,[9]=gdr,[7]={UnitType='UNIT_INFANTRY'}}
local heal={Index=22,UnitPromotionType='PROMOTION_GDR_LIMITED_HEAL',PromotionClass=gdr.PromotionClass}
local move={Index=23,UnitPromotionType='PROMOTION_GDR_MOVE',PromotionClass=gdr.PromotionClass}
GameInfo.UnitPromotions=setmetatable({PROMOTION_GDR_LIMITED_HEAL=heal,[22]=heal,[23]=move},
 {__call=function() local i=0;local rows={heal,move,{PromotionClass='OTHER'}}
   return function() i=i+1;return rows[i] end end})
xp,stored,level,limited=0,0,1,false
exp={GetLevel=function() return level end,GetExperiencePoints=function() return xp end,
 GetExperienceForNextLevel=function() return 35 end,GetStoredPromotions=function() return stored end,
 CanPromote=function() return xp>=35 end,HasPromotion=function(_,idx) return idx==22 and limited end}
u.GetType=function() return 9 end
u.GetExperience=function() return exp end
donor=addUnit(196609,true,0)
donor.GetType=function() return 7 end
donor.GetX=function() return 18 end
Map={GetPlot=function(x) return x end,GetAdjacentPlots=function()return {19,17} end,
 GetUnitsAt=function(x) return {Units=function()
 local k
 return function() repeat k=next(units,k) until not k or units[k]:GetX()==x
 return units[k] end end} end}
UnitCommandTypes={EXECUTE_SCRIPT=44,PARAM_NAME=45}
Events.UnitCommandStarted=event()
Events.UnitRemovedFromMap=event()
function sacrifice()
 Events.UnitCommandStarted.Fire(0,donor.id,44)
 if xp>=35 then stored=stored+1 else xp=xp+35 end
 units[donor.id]=nil
 Events.UnitRemovedFromMap.Fire(0,donor.id)
end
UnitManager.RequestCommand=function(actor,cmd,p)
 assert(actor==donor and cmd==44 and p[45]=='ScenarioCommand_UnitSacrifice')
 table.insert(submissions,actor.id)
 if not deferred then sacrifice() end
end
""" + patch)
    return conn


def offer(conn):
    ctx = make_ctx()
    app_of(ctx).game = GameState(conn)
    return lambda: asyncio.run(server.unit_action(ctx, 196609, "sacrifice_to_gdr", 19, 17))


@pytest.mark.parametrize("patch", ["", "exp.HasPromotion=nil", """
GameInfo.UnitOperations.UNITOPERATION_REST_REPAIR={Hash=25,Index=7}
UnitManager.CanStartOperation=function(_,op) return op==25 end
"""])
def test_heal_requires_limited_healing_even_when_engine_offers_repair(patch):
    conn = scenario(patch)
    result = asyncio.run(GameState(conn).heal_unit(196608))
    assert result.outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0


def test_healing_promotion_allows_normal_task_but_does_not_prove_health_restored():
    conn = scenario("limited=true")
    assert asyncio.run(GameState(conn).heal_unit(196608)).startswith("HEALING|")
    assert conn.lua.eval("#submissions==1 and u.damage==25")


@pytest.mark.parametrize("patch,effect", [
    ("exp.GetStoredPromotions=nil;exp.CanPromote=nil", "xp_ready"),
    ("level=2", "xp_ready"),
    ("donor.GetX=u.GetX;xp=35;stored=2", "stored"),
])
def test_sacrifice_consumes_the_donor_and_credits_the_selected_gdr(patch, effect):
    conn = scenario(patch)
    result = offer(conn)()
    assert result.startswith("GDR_SACRIFICE|unit:196609|gdr:196608|" + effect), result
    assert conn.lua.eval("#submissions==1 and units[196609]==nil and units[196608]==u")
    assert conn.lua.eval("xp==35 and stored==" + ("3" if effect == "stored" else "0"))


@pytest.mark.parametrize("patch", [
    "GameConfiguration.GetRuleSet=function()return 'RULESET_EXPANSION_2' end",
    "offerCommand.IsDisabled=function()return true end", "offerCommand.CanUse=nil",
    "offerCommand.EventName='other'", "GetSacrificeTarget=function()return nil end",
    "donor.GetType=u.GetType", "u.GetOwner=function()return 2 end", "level=3",
    "GameInfo.Units.UNIT_CRIPPLED_GDR=nil", "Map.GetAdjacentPlots=function()return {} end",
    "xp=35;exp.GetStoredPromotions=nil", "donor.id=262145",
    "Players[0].IsTurnActive=function()return false end", "GameConfiguration.IsPaused=function()return true end",
    "other=addUnit(196610,true,0);other.GetType=u.GetType;other.GetX=donor.GetX",
    "local add=Events.UnitRemovedFromMap.Add;Events.UnitRemovedFromMap.Add=function(f)add(f);u.id=262144 end",
])
def test_rejects_wrong_or_unverifiable_sacrifice_before_consuming_unit(patch):
    conn = scenario(patch)
    result = offer(conn)()
    assert result.outcome["status"] == "not_submitted" and "GDR_SACRIFICE_REFUSED" in result
    assert conn.lua.eval("#submissions==0 and units[196609]==donor")


def test_lost_reply_and_delayed_result_never_resubmit():
    conn = scenario("deferred=true")
    conn.lose_reply = True
    run = offer(conn)
    assert "OUTCOME_UNKNOWN" in run()
    conn.lua.execute("sacrifice();xp=0")
    assert "OUTCOME_UNKNOWN" in run()
    conn.lua.execute("xp=35")
    assert run().startswith("GDR_SACRIFICE|")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("patch", [
    "turn=turn+1", "u.id=262144", "units[196609]=donor", "xp=nil",
    "xp=1", "units[196608]=nil",
])
def test_incomplete_or_changed_readback_remains_unknown(patch):
    conn = scenario("local send=UnitManager.RequestCommand;UnitManager.RequestCommand=function(...) send(...);" + patch + " end")
    run = offer(conn)
    assert "OUTCOME_UNKNOWN" in run()
    assert "OUTCOME_UNKNOWN" in run()
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("patch", [
    "Events.UnitCommandStarted.Fire=function()end", "Events.UnitRemovedFromMap.Fire=function()end",
    "xp=35;local send=UnitManager.RequestCommand;UnitManager.RequestCommand=function(...)send(...);stored=0 end",
])
def test_donor_absence_alone_never_proves_a_sacrifice(patch):
    conn = scenario(patch)
    run = offer(conn)
    assert "OUTCOME_UNKNOWN" in run()
    assert "OUTCOME_UNKNOWN" in run()
    assert conn.lua.eval("#submissions==1 and units[196609]==nil")


def test_gdr_promotion_uses_native_choices():
    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_CRIPPLED_GDR'
local p=GameInfo.UnitPromotions[14]
p.UnitPromotionType='PROMOTION_GDR_LIMITED_HEAL'
GameInfo.UnitPromotions[p.UnitPromotionType]=p
""")
    result = asyncio.run(GameState(conn).promote_unit(196608, "PROMOTION_GDR_LIMITED_HEAL"))
    assert result.startswith("PROMOTED|") and conn.lua.eval("promotions[14] and #submissions==1")


def test_range_promotion_uses_live_range():
    conn = AttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_CRIPPLED_GDR';distance=unitInfo.Range+1;allowed.range=true
unit.GetRange=function()return distance end
""")
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "RANGE_ATTACK|" in result and "damage dealt:5" in result


@pytest.mark.parametrize("patch,expected", [
    ("", "MELEE_ATTACK|"),
    ("allowed.move=false", "ATTACK_BLOCKED"),
    ("unitInfo.UnitType='UNIT_CROSSBOWMAN'", "ATTACK_CAPABILITY_UNKNOWN"),
    ("UnitManager.GetMoveToPathEx=nil", "ATTACK_PATH_UNKNOWN"),
    ("attacks=0", "NO_ATTACKS_REMAINING"),
])
def test_explicit_gdr_melee_does_not_fall_back_to_ranged(patch, expected):
    conn = AttackConn()
    conn.lua.execute("unitInfo.UnitType='UNIT_CRIPPLED_GDR';allowed.range=true;" + patch)
    ctx = make_ctx()
    app_of(ctx).game = state_for(conn)
    result = asyncio.run(server.unit_action(ctx, 1245192, "crippled_gdr_melee", 19, 16))
    assert expected in result
    if not patch:
        assert "damage dealt:5" in result and conn.previews == ["Melee"]
        assert conn.operations == [("move", {"x": 19, "y": 16, "modifiers": 7})]
    else:
        assert not conn.operations


@pytest.mark.parametrize("change", [None, "xp=0", "u.id=262144"])
def test_sacrifice_after_runtime_restart_requires_both_effects(tmp_path, change):
    conn = scenario()
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 196609, "sacrifice_to_gdr", 19, 17),
                           lambda: conn.lua.eval("#submissions"), change, expected="unknown" if change else "confirmed")
    if not change:
        assert "gdr:196608|xp_ready" in result


def test_melee_recovery_binds_original_damage(tmp_path):
    conn = attack_connection()
    conn.lua.execute("unitInfo.UnitType='UNIT_CRIPPLED_GDR'")
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 1245192, "crippled_gdr_melee", 19, 16),
                           lambda: len(conn.operations))
    assert result.outcome["data"]["damage"] == 5
