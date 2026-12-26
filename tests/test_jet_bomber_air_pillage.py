"""Jet bomber strikes through the public action and generated Lua 5.1."""
import asyncio
import json

import pytest

from civ_api import narrate_units, server
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_server import app_of, make_ctx
from test_unit_attack_city import city_roster_conn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")

JET = """
unitInfo.UnitType='UNIT_JET_BOMBER';unitInfo.Domain='DOMAIN_AIR'
unitInfo.RangedCombat=0;unitInfo.Bombard=120;unitInfo.Range=15
unitInfo.IgnoreMoves=true;unitInfo.WMDCapable=true;moves=0
"""


class AirConn(CandidateAttackConn):
    def __init__(self):
        super().__init__()
        self.lua.execute(JET + """
allowed.air=true; owner=2; improvement=4; district=-1; damaged=false; building=false
Map.GetUnitsAt=function() return nil end
local getPlot=Map.GetPlot
Map.GetPlot=function(x,y)
 local p=getPlot(x,y)
 p.GetOwner=function() return owner end
 p.GetImprovementType=function() return improvement end
 p.GetDistrictType=function() return district end
 p.IsImprovementPillaged=function() return damaged end
 return p
end
Map.GetPlotByIndex=function(i) return Map.GetPlot(i%1000,math.floor(i/1000)) end
Cities={GetPlotPurchaseCity=function() return {
 GetOwner=function() return owner end,GetID=function() return 65539 end,
 GetDistricts=function() return {IsPillaged=function() return damaged end} end,
 GetBuildings=function() return {GetBuildingsAtLocation=function() return {8} end,
  IsPillaged=function() return building end} end} end}
CombatManager.IsAttackChangeWarState=function() return warChange end
UnitOperationResults={PLOTS='plots',MODIFIERS='mods',MODIFIER_IS_TARGET=1}
targets={plots={16019},mods={1}}
UnitManager.GetOperationTargets=function(u,op)
 assert(u==unit and op=='air');return targets
end
function apply() attacks=0;if district>=0 then building=true else damaged=true end end
UnitManager.RequestOperation=function(u,op,p)
 record_operation(op,p); if not deferred then apply() end
 if fail then return false end
end
""")
        self.state = state_for(self)
        self.ctx = make_ctx()
        app_of(self.ctx).game = self.state

    def request(self, x=19):
        return asyncio.run(server.unit_action(self.ctx, 1245192, "air_pillage", x, 16))

    def roster(self):
        return asyncio.run(self.state.get_units())


@pytest.mark.parametrize("setup,layer", [
    ("", "improvement:4"), ("improvement=-1;district=3", "building:8"),
])
def test_native_plot_candidate_and_exact_new_damage(setup, layer):
    c = AirConn()
    c.lua.execute(setup)
    roster = c.roster()
    assert roster[0].unit_type == "UNIT_JET_BOMBER" and roster[0].unit_id == 1245192
    assert "air_pillage@19,16" in narrate_units(roster)
    assert c.operations == []
    result = c.request()
    assert result.outcome["status"] == "confirmed", result
    assert f"damaged:{layer}" in result and "at:19,16" in result
    assert c.operations == [("air", {"x": 19, "y": 16})]
    assert c.roster()[0].targets == []


@pytest.mark.parametrize("change", [
    "targets.mods={0}", "targets.mods={}", "targets.plots={16018}",
    "targets.plots={16019,16019};targets.mods={1,1}", "warChange={3}",
    "allowed.air=false", "atPeace=true", "owner=0", "attacks=0", "damaged=true",
    "unitInfo.Domain='DOMAIN_LAND'", "unit.GetRange=function() return 0 end",
    "PlayersVisibility[0].IsVisible=function() return false end",
    "Map.GetUnitsAt=function()return {Units=function() local e=enemy;return function()local u=e;e=nil;return u end end} end;"
    "PlayersVisibility[0].IsUnitVisible=function() return false end",
    "CityManager.GetCityAt=function() return {} end",
    "UnitManager.CanStartOperation=function()return nil end",
])
def test_no_permission_or_ambiguous_target_never_submits(change):
    c = AirConn()
    c.lua.execute(change)
    assert not any("air_pillage" in t for t in c.roster()[0].targets)
    result = c.request()
    assert result.outcome["status"] == "not_submitted", result
    assert c.operations == [] and c.state.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "owner=3", "improvement=9", "unit.GetID=function()return 1310728 end",
    "Game.GetCurrentGameTurn=function()return 114 end", "UI.IsGameCoreBusy=function()return true end",
    "PlayersVisibility[0].IsVisible=function()return false end", "attacks=1", "damaged=false",
])
def test_mismatched_or_incomplete_evidence_never_replays(change):
    c = AirConn()
    c.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in c.request()
    c.lua.execute("apply();" + change)
    assert "OUTCOME_UNKNOWN" in c.request()
    assert c.state.pending_action_summary is not None and len(c.operations) == 1


def test_deferred_effect_is_bound_to_original_target():
    c = AirConn()
    c.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in c.request()
    assert "OUTCOME_UNKNOWN" in c.request(18)
    c.lua.execute("apply()")
    assert "damaged:improvement:4" in c.request()
    assert len(c.operations) == 1 and c.state.pending_action_summary is None


def test_jet_city_strike_confirms_defense_damage_and_never_claims_capture():
    conn = city_roster_conn()
    conn.lua.execute(JET)
    state = state_for(conn)
    assert "DISTRICT_CITY_CENTER@19,16" in asyncio.run(state.get_units())[0].targets[0]
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert "wall:100->70" in result and "owner:2->2" in result
    assert conn.operations == [(3, {"x": 19, "y": 16})]



def test_lost_reply_can_recover_without_replaying():
    c = AirConn()
    execute = c.execute_write

    async def lose_reply(code):
        before = len(c.operations)
        rows = await execute(code)
        if len(c.operations) > before:
            raise OSError("lost after dispatch")
        return rows

    c.execute_write = lose_reply
    assert "OUTCOME_UNKNOWN" in c.request()
    assert "damaged:improvement:4" in c.request()
    assert len(c.operations) == 1


def test_post_entry_false_cannot_be_reinterpreted_as_success():
    c = AirConn()
    c.lua.execute("fail=true")
    assert "OUTCOME_UNKNOWN" in c.request()
    assert "OUTCOME_UNKNOWN" in c.request()
    assert len(c.operations) == 1 and c.state.pending_action_summary is not None


@pytest.mark.parametrize("change", [
    "improvement=7", "atPeace=true", "owner=3",
    "unit.GetID=function()return 1310728 end",
    "Game.GetCurrentGameTurn=function()return 114 end",
])
def test_actor_or_site_change_during_eligibility_prevents_air_strike(change):
    c = AirConn()
    c.lua.execute("UnitManager.CanStartOperation=function() " + change + ";return true end")
    assert c.request().outcome["status"] == "not_submitted"
    assert c.operations == [] and c.state.pending_action_summary is None


def test_jet_unit_strike_tracks_damage_exhaustion_and_next_turn_renewal():
    conn = CandidateAttackConn()
    conn.lua.execute(JET + """
allowed.air=true
UnitManager.RequestOperation=function(_,op,p)
 record_operation(op,p);attacks=0;enemyHP=1
end
""")
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert "AIR_ATTACK|" in result and "damage dealt:5" in result
    assert "attacker_hp:100->100" in result
    assert asyncio.run(state.get_units())[0].targets == []
    conn.lua.execute("Game.GetCurrentGameTurn=function()return 114 end;attacks=1")
    assert asyncio.run(state.get_units())[0].targets == ["UNIT_SWEDEN_CAROLEAN@19,16(1hp)"]
    assert conn.operations == [("air", {"x": 19, "y": 16})]


def test_aircraft_disappearance_does_not_prove_damage_or_a_kill():
    c = AirConn()
    c.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in c.request()
    c.lua.execute("apply();UnitManager.GetUnit=function()return nil end")
    result = c.request()
    assert "OUTCOME_UNKNOWN" in result and "damaged:" not in result
    assert len(c.operations) == 1


def test_jet_rebase_with_zero_moves_needs_native_permission_and_position():
    from test_unit_rebase import RebaseConn, action

    c = RebaseConn()
    c.lua.execute("GameInfo.Units[1].UnitType='UNIT_JET_BOMBER';GameInfo.Units[1].IgnoreMoves=true;moves=0")
    assert "REBASED|unit:851974|at:18,18" in action(state_for(c))
    assert c.lua.eval("submissions") == 1


def jet_preview(change="", city=False):
    conn = city_roster_conn() if city else CandidateAttackConn()
    conn.lua.execute(JET + """
allowed.air=true;CombatTypes.AIR=4;CombatResultParameters.COMBAT_TYPE="kind"
CombatManager.IsAttackChangeWarState=function()return nil end
CombatManager.SimulateAttackInto=function(actor,mode,tx,ty)
 assert(mode==nil and tx==19 and ty==16)
 record_preview('plot')
 local defender=center or enemy
 return {kind=kind or 4,attacker={id=actor,strength=95,modifier=4,damage=11},
  defender={id=defender:GetComponentID(),strength=70,modifier=0,damage=5}}
end
""" + change)
    state = state_for(conn)
    result = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert conn.operations == [] and state.pending_action_summary is None
    return result, conn.previews


@pytest.mark.parametrize("city", [False, True])
def test_air_preview_binds_native_plot_without_spending_an_attack(city):
    result, simulations = jet_preview(city=city)
    assert result["status"] == "estimated" and result["mode"] == "AIR", result
    assert result["target"]["kind"] == ("city" if city else "unit")
    assert result["target"]["id"] == (65536 if city else 5111813)
    assert result["damage_to_attacker"] == 11 and result["damage_to_target"] == 5
    assert simulations == ["plot"]


@pytest.mark.parametrize("change,eligibility", [
    ("attacks=0", "current_turn_preflight_refused"),
    ("allowed.air=false", "current_turn_preflight_refused"),
    ("CombatManager.IsAttackChangeWarState=function()return {3} end", "current_turn_preflight_refused"),
    ("UnitManager.CanStartOperation=function()return nil end", "unknown"),
    ("CombatTypes.AIR=nil", "unknown"),
    ("unit.GetRange=function()return nil end", "unknown"),
])
def test_air_preview_does_not_substitute_melee_or_range(change, eligibility):
    result, simulations = jet_preview(change)
    assert result["status"] == "unknown" and result["eligibility"] == eligibility, result
    assert simulations == []


@pytest.mark.parametrize("change", [
    "kind=1",
    "local sim=CombatManager.SimulateAttackInto;CombatManager.SimulateAttackInto=function(...) "
    "local r=sim(...);r.defender.id.id=999;return r end",
])
def test_air_preview_rejects_wrong_combat_or_defender(change):
    result, simulations = jet_preview(change)
    assert simulations == ["plot"]
    assert result["status"] == "unknown" and "damage_to_target" not in result


@pytest.mark.parametrize("permitted", [False, True])
def test_wounded_jet_uses_modified_range_and_native_pillage_permission(permitted):
    c = AirConn()
    c.lua.execute("""
unit.GetDamage=function() return 95 end
Map.GetPlotDistance=function(_,_,tx,ty) if tx==19 and ty==16 then return 16 end return 99 end
unit.GetRange=function() return unitInfo.Range+2 end
""")
    c.lua.globals().allowed.air = permitted
    assert bool(c.roster()[0].targets) == permitted
    result = c.request()
    assert result.outcome["status"] == ("confirmed" if permitted else "not_submitted")
    assert len(c.operations) == int(permitted)


@pytest.mark.parametrize("answer,reason", [
    ("false", "AIR_TARGET_REFUSED"),
    ("nil", "AIR_ELIGIBILITY_UNKNOWN"),
    ("error('getter unavailable')", "AIR_ELIGIBILITY_UNKNOWN"),
])
def test_eligibility_refusal_is_distinct_from_unknown(answer, reason):
    c = AirConn()
    c.lua.execute("UnitManager.CanStartOperation=function() return " + answer + " end")
    result = c.request()
    assert reason in result and result.outcome["status"] == "not_submitted"
    assert not c.operations
