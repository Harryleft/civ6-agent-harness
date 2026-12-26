"""Frigate target discovery and fire across the map seam, using real Lua 5.1."""
import asyncio
import json
from pathlib import Path

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_attack_city import city_roster_conn

ACTOR = 1245192
pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.fixture(scope="module")
def frigate():
    cards = json.loads((Path(__file__).parents[1] / "civ6_knowledge/rules/combat.json").read_text())["cards"]
    return next(card["rule"]["facts"] for card in cards if card["id"] == "UNIT_FRIGATE")


def coast(frigate, target):
    conn = city_roster_conn() if target == "city" else CandidateAttackConn()
    for field in ("UnitType", "Domain", "Combat", "RangedCombat", "Bombard", "Range", "BaseMoves"):
        conn.lua.globals().unitInfo[field] = frigate[field]
    if target != "city":
        conn.lua.globals().enemyInfo.UnitType = target
        conn.lua.globals().enemyInfo.Domain = "DOMAIN_SEA" if target == "UNIT_CARAVEL" else "DOMAIN_LAND"
    conn.lua.execute("""
x=1; moves=unitInfo.BaseMoves; allowed.range=true; enemyHP=80
unit.GetName=function() return 'Frigate' end
unit.GetMaxMoves=function() return unitInfo.BaseMoves end
width=20
local plot=Map.GetPlot
Map.GetPlotXYWithRangeCheck=function(cx,cy,dq,dr,r)
 if math.max(math.abs(dq),math.abs(dr),math.abs(dq+dr))>r then return nil end
 return plot((cx+dq+math.floor((cy+dr)/2)-math.floor(cy/2))%width,cy+dr)
end
Map.GetPlotDistance=function(cx,cy,tx,ty)
 local dx=math.abs(cx-tx)
 return math.min(dx,width-dx)+math.abs(cy-ty)
end
""")
    return conn


@pytest.mark.parametrize("target", ["UNIT_CARAVEL", "UNIT_MUSKETMAN", "city"])
def test_frigate_advertises_the_same_wrapped_target_it_can_fire_on(frigate, target):
    conn = coast(frigate, target)
    state = state_for(conn)
    actor, = asyncio.run(state.get_units())
    assert (actor.unit_id, actor.unit_type) == (ACTOR, "UNIT_FRIGATE")
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    if target == "city":
        assert "UNIT_CITY_ATTACK_CONFIRMED" in result and "wall:100->70" in result and "owner:2->2" in result
        assert conn.operations == [(2, {"x": 19, "y": 16})]
        assert actor.targets == ["DISTRICT_CITY_CENTER@19,16(wall:100,garrison:200,owner:2,id:65536)"]
    else:
        assert "RANGE_ATTACK|" in result and "damage dealt:5" in result
        assert conn.operations == [("range", {"x": 19, "y": 16})]
        assert actor.targets == [f"{target}@19,16(80hp)"]


def test_frigate_rechecks_current_range_permission_and_budget_across_the_seam(frigate):
    conn = coast(frigate, "UNIT_CARAVEL")
    state = state_for(conn)
    conn.lua.execute("x=2")
    assert asyncio.run(state.get_units())[0].targets == []
    assert "OUT_OF_RANGE" in asyncio.run(state.attack_unit(ACTOR, 19, 16))
    conn.lua.execute("unit.GetRange=function() return 3 end; allowed.range=false")
    assert asyncio.run(state.get_units())[0].targets == []
    assert conn.operations == []
    conn.lua.execute("allowed.range=true")
    assert asyncio.run(state.get_units())[0].targets == ["UNIT_CARAVEL@19,16(80hp)"]
    preview = json.loads(asyncio.run(state.get_combat_preview(ACTOR, 19, 16)))
    assert preview["mode"] == "RANGED" and preview["target"]["id"] == 5111813
    assert conn.operations == []
    assert "range:3 dist:3" in asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert asyncio.run(state.get_units())[0].targets == []
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(ACTOR, 19, 16))
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end; attacks=1; moves=unitInfo.BaseMoves")
    assert asyncio.run(state.get_units())[0].targets == ["UNIT_CARAVEL@19,16(75hp)"]
    assert conn.operations == [("range", {"x": 19, "y": 16})]


@pytest.mark.parametrize("change", [
    "PlayersVisibility[0].IsVisible=function() return false end",
    "UnitManager.CanStartOperation=function() return 0 end",
    "atPeace=true",
])
def test_wrapping_does_not_expose_hidden_or_ineligible_shore_targets(frigate, change):
    conn = coast(frigate, "UNIT_MUSKETMAN")
    conn.lua.execute(change)
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].targets == []
    assert asyncio.run(state.attack_unit(ACTOR, 19, 16)).outcome["status"] == "not_submitted"
    assert conn.operations == [] and state.pending_action_summary is None


@pytest.mark.parametrize("changed_turn", [False, True])
def test_interrupted_fire_only_observes_original_turn_without_resending(frigate, changed_turn):
    conn = coast(frigate, "UNIT_CARAVEL")
    state = state_for(conn)
    conn.stop_ambiguous_read = True
    assert asyncio.run(state.attack_unit(ACTOR, 19, 16)).outcome["status"] == "unknown"
    conn.stop_ambiguous_read = False
    if changed_turn:
        conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end")
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    if changed_turn:
        assert result.outcome["status"] == "unknown" and state.pending_action_summary
    else:
        assert "damage dealt:5" in result and state.pending_action_summary is None
    assert len(conn.operations) == 1


def test_shot_consumed_without_visible_ship_does_not_prove_a_sinking(frigate):
    conn = coast(frigate, "UNIT_CARAVEL")
    conn.lua.execute("""
local shoot=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 shoot(...)
 PlayersVisibility[0].IsUnitVisible=function() return false end
end
""")
    result = asyncio.run(state_for(conn).attack_unit(ACTOR, 19, 16))
    assert "elimination unconfirmed" in result and "damage dealt:" not in result
    assert len(conn.operations) == 1


def test_one_ship_reachable_by_two_wrapped_offsets_is_listed_once(frigate):
    conn = coast(frigate, "UNIT_CARAVEL")
    conn.lua.execute("""
width=4
enemy.GetX=function() return 3 end
local occupants=Map.GetUnitsAt
Map.GetUnitsAt=function(tx,ty) if tx==3 then return occupants(19,ty) end end
""")
    actor, = asyncio.run(state_for(conn).get_units())
    assert actor.targets == ["UNIT_CARAVEL@3,16(80hp)"]
    assert conn.operations == []


def test_coastal_wall_loss_without_matching_combat_event_stays_unknown(frigate):
    conn = coast(frigate, "city")
    conn.lua.execute("Events.CombatVisEnd.Fire=function() end")
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert conn.lua.eval("wallHP") == 70
    assert result.outcome["status"] == "unknown" and state.pending_action_summary
    assert len(conn.operations) == 1
