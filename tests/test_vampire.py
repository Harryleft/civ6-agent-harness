"""Sanguine Pact behaviour on the public actions with a Lua 5.1 native fake."""
import asyncio

import pytest

from civ_api import GameState
from test_attack_mode_lua import AttackConn, state_for
from test_tile_actions import TileActionConn
from test_unit_attack_city import SiegeConn, terminal_capture_conn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")
CASTLE = "IMPROVEMENT_VAMPIRE_CASTLE"


def castle_conn():
    conn = TileActionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_VAMPIRE'
local castle={Hash=990,Index=7,ImprovementType='IMPROVEMENT_VAMPIRE_CASTLE'}
GameInfo.Improvements=rows({castle},{[castle.ImprovementType]=castle,[7]=castle})
buildCost.UnitType='UNIT_VAMPIRE';buildCost.ValidRepairOnly=true
buildCost.ImprovementType=castle.ImprovementType;buildCost.ConsumesCharge=false
local modifier='SECRET_SOCIETIES_SINGLE_CASTLE_REDUCE_BUILD_CHARGES'
amount={ModifierId=modifier,Name='Amount',Value='-1'}
GameInfo.ModifierArguments=rows({amount,{ModifierId=modifier,Name='UnitType',Value='UNIT_VAMPIRE'}})
plot.owner=-1;plot.GetImprovementOwner=function() return castleOwner end
u.charges=1;castleOwner=0
function applyTile(op,p)
 assert(p.improvement==990 and (op==31 or op==32))
 Events.UnitOperationStarted.Fire(0,u.id,op)
 plot.improvement=7;plot.pillaged=false
 if op==31 then u.charges=u.charges+tonumber(amount.Value) end
 if afterBuild then afterBuild() end
 Events.UnitOperationDeactivated.Fire(0,u.id,op)
end
""")
    return conn


@pytest.mark.parametrize("owner,cost", [(-1, 1), (0, 2)])
def test_castle_uses_mode_quota_and_survives_final_build(owner, cost):
    conn = castle_conn()
    conn.lua.execute(f"plot.owner={owner};amount.Value='-{cost}';u.charges={cost}")
    state = GameState(conn)
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(196608, CASTLE))
    assert asyncio.run(state.improve_tile(196608, CASTLE)) == f"IMPROVED|unit:196608|at:19,17|charges:{cost}->0"
    assert asyncio.run(state.improve_tile(196608, CASTLE)).startswith("ALREADY_IMPROVED|")
    assert conn.lua.eval("#submissions==1 and units[196608]==u and u.charges==0")
    conn.lua.execute("plot.pillaged=true")
    assert "USE_REPAIR" in asyncio.run(state.improve_tile(196608, CASTLE))
    assert asyncio.run(state.repair_improvement(196608)).endswith("charges:0->0")
    assert conn.lua.eval("#submissions==2 and not plot.pillaged")


@pytest.mark.parametrize("setup", [
    "u.allowed=false", "u.charges=0", "plot.owner=2", "amount.Value=nil",
    "GameInfo.Units[1].UnitType='UNIT_BUILDER';buildCost.UnitType='UNIT_BUILDER'",
])
def test_castle_requires_native_permission_and_known_quota(setup):
    conn = castle_conn()
    conn.lua.execute(setup)
    assert "REFUSED" in asyncio.run(GameState(conn).improve_tile(196608, CASTLE))
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "castleOwner=2", "u.charges=1", "u.id=262144", "turn=turn+1",
    "units[u.id]=nil;Events.UnitChargesChanged.Fire(0,u.id,0,1);Events.UnitRemovedFromMap.Fire(0,u.id)",
])
def test_castle_requires_same_living_vampire_and_owned_improvement(change):
    conn = castle_conn()
    conn.lua.execute(f"function afterBuild() {change} end")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(196608, CASTLE))
    asyncio.run(state.improve_tile(196608, CASTLE))
    assert conn.lua.eval("#submissions") == 1


def retreat_conn(siege=False):
    conn = SiegeConn() if siege else AttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_VAMPIRE';unitInfo.RangedCombat=0;unitInfo.UseMaxMeleeTrainedStrength=true
unit.GetCombat=function() return 65 end
GameInfo.Improvements={[7]={ImprovementType='IMPROVEMENT_VAMPIRE_CASTLE'}}
local getPlot=Map.GetPlot
Map.GetPlot=function(px,py)
 local p=getPlot(px,py)
 p.GetImprovementType=function() return 7 end
 p.GetImprovementOwner=function() return castleOwner end
 return p
end
castleOwner=0
local getCity=CityManager.GetCityAt
CityManager.GetCityAt=function(px,py)
 if capital and px==4 and py==5 then
  return {IsCapital=function() return true end,GetOwner=function() return 0 end}
 end
 return getCity(px,py)
end
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 send(...)
 if onCombat then onCombat({[0]={componentType=0,playerID=0,componentID=1245192},
                            [1]={componentType=0,playerID=2,componentID=5111813}}) end
 if not stay then x,y=4,5 end
 unit.GetDamage=function() return 99 end
 if replace then unit.GetID=function() return 1310728 end end
end
""")
    return conn


@pytest.mark.parametrize("siege", [False, True])
@pytest.mark.parametrize("site", ["capital", "castle"])
def test_retreat_reports_live_full_id_site_and_health(siege, site):
    conn = retreat_conn(siege)
    conn.lua.globals().capital = site == "capital"
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert f"vampire:1245192@{site}:4,5" in result and "attacker_hp:100->1" in result
    if not siege:
        assert "your HP:100 CS:65" in result
    assert len(conn.operations) == 1


@pytest.mark.parametrize("setup", ["replace=true", "castleOwner=1", "stay=true", "onCombat=nil;Events.CombatVisEnd.Add=function() end"])
def test_low_health_or_replacement_is_not_a_confirmed_return(setup):
    conn = retreat_conn()
    conn.lua.execute(setup)
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "@castle:" not in result and "@capital:" not in result
    if setup.startswith("replace"):
        assert "vampire:unknown" in result and "attacker_hp:unknown" in result


def test_missing_vampire_during_siege_is_not_reported_dead():
    conn = retreat_conn(True)
    conn.lua.execute("""
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 send(...);Events.UnitRemovedFromMap.Fire(0,unit:GetID())
 UnitManager.GetUnit=function() return nil end
end
""")
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "OUTCOME_UNKNOWN" in result and "attacker_hp:100->0" not in result


def test_siege_reacquires_only_the_original_vampire_after_temporary_removal():
    conn = retreat_conn(True)
    conn.lua.execute("""
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 send(...);Events.UnitRemovedFromMap.Fire(0,unit:GetID())
 UnitManager.GetUnit=function() if restored then return unit end end
end
""")
    state = state_for(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    conn.lua.execute("restored=true")
    assert "vampire:1245192@castle:4,5" in asyncio.run(state.attack_unit(8, 19, 16))
    assert len(conn.operations) == 1


def test_return_out_of_sight_does_not_assume_enemy_death():
    conn = retreat_conn()
    conn.lua.execute("PlayersVisibility[0].IsVisible=function() return x~=4 end")
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "vampire:1245192@castle:4,5" in result
    assert "elimination unconfirmed" in result and "damage dealt:" not in result


def test_new_turn_refreshes_vampire_identity_strength_and_castle_eligibility():
    from test_improvement_candidates_lua import builder_conn

    conn = builder_conn("UNIT_VAMPIRE")
    conn.lua.execute("""
turn=118;Game.GetCurrentGameTurn=function() return turn end
unit.GetBuildCharges=function() return quota end
unit.GetCombat=function() return strength end
unit.GetDamage=function() return damage end
GameInfo.Improvements=setmetatable({}, {__call=function()
 local sent=false
 return function() if not sent then sent=true;return {ImprovementType='IMPROVEMENT_VAMPIRE_CASTLE',Hash=990} end end
end})
UnitManager.CanStartOperation=function(_,op,_,p) return op=='improvement' and p.improvement_type==990 end
quota,strength,damage=0,38,99
""")
    state = state_for(conn)
    first, = asyncio.run(state.get_units())
    assert first.health == 1 and not first.valid_improvements
    conn.lua.execute("turn=turn+1;quota,strength,damage=2,63,44")
    second, = asyncio.run(state.get_units())
    assert second.unit_id == first.unit_id and second.combat_strength == 63 and second.health == 56
    assert second.valid_improvements == [CASTLE] and second.build_charges == 2
    conn.lua.execute("quota=nil")
    with pytest.raises(ValueError):
        asyncio.run(state.get_units())
    assert not conn.operations


def test_advanced_pillage_uses_native_movement_permission():
    from test_pillage import PillageConn

    conn = PillageConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType='UNIT_VAMPIRE'}}
units[196608].moves=1
UnitManager.CanStartOperation=function(u,op) return op==13 and u.moves>0 end
""")
    assert "damaged:improvement:4" in asyncio.run(GameState(conn).pillage_unit(196608))
    assert conn.lua.eval("#submissions") == 1


def test_terminal_capture_reports_the_surviving_vampire_and_victory():
    conn = terminal_capture_conn()
    conn.lua.execute("""
unitInfo.Domain="DOMAIN_LAND";unitInfo.UnitType="UNIT_VAMPIRE"
unitInfo.UseMaxMeleeTrainedStrength=true;unit.GetCombat=function() return 65 end
""")
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "vampire:1245192@field:" in result and result.endswith("|completion:terminal_conquest"), result
    assert len(conn.operations) == 1
