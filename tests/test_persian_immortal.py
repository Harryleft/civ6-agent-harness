"""Both orders for the same Immortal, with real generated Lua and fake natives."""
import asyncio
import json

import pytest

from civ_api import GameState, parse_command, server
from test_combat_preview import PreviewConn
from test_crash_gameplay_effects import attack_connection, run_restarted
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_server import make_ctx
from test_unit_attack_city import city_roster_conn
from test_upgrade_replacement import ReplacementConn


def immortal(conn, setup=""):
    conn.lua.execute("""
unitInfo.UnitType='UNIT_PERSIAN_IMMORTAL'
unitInfo.PromotionClass='PROMOTION_CLASS_MELEE'
unitInfo.Combat=36;unitInfo.RangedCombat=27;unitInfo.Bombard=0
""" + setup)
    return state_for(conn)


@pytest.mark.parametrize("action,op,mode", [
    ("attack", "range", "Ranged"), ("immortal_melee", "move", "Melee"),
])
def test_immortal_explicit_order_selects_preview_and_operation(action, op, mode):
    conn = CandidateAttackConn()
    state = immortal(conn, "allowed.range=true")
    unit, = asyncio.run(state.get_units())
    assert unit.unit_type == "UNIT_PERSIAN_IMMORTAL"
    assert len(unit.targets) == 1 and "immortal_melee" in unit.targets[0]
    result = asyncio.run(server.unit_action(make_ctx(game=state), 1245192, action, 19, 16))
    assert "damage dealt:5" in result, result
    assert conn.previews == [mode]
    params = {"x": 19, "y": 16}
    if op == "move":
        params["modifiers"] = 7
    assert conn.operations == [(op, params)]
    assert asyncio.run(state.get_units())[0].targets == []


def test_immortal_melee_capture_requires_city_transfer_and_entry():
    conn = city_roster_conn()
    state = immortal(conn, """
wallHP=0;cityHP=0
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 send(...);wallHP=0;cityOwner=0;cityID=262144;x=19
end
""")
    target, = asyncio.run(state.get_units())[0].targets
    assert "DISTRICT_CITY_CENTER" in target and "immortal_melee" in target
    result = asyncio.run(state.immortal_melee(8, 19, 16))
    assert "UNIT_CITY_ATTACK_CONFIRMED" in result and "owner:2->0" in result
    assert conn.operations == [(1, {"x": 19, "y": 16, "modifiers": 7})]


@pytest.mark.parametrize("setup", [
    "unitInfo.UnitType='UNIT_CROSSBOWMAN'", "arrivalTurn=2", "allowed.move=false",
    "movedIntoZOC=true", "attacks=0", "atPeace=true",
])
def test_immortal_melee_refusal_never_substitutes_a_shot(setup):
    conn = CandidateAttackConn()
    state = immortal(conn, "allowed.range=true;" + setup)
    assert "immortal_melee" not in str(asyncio.run(state.get_units())[0].targets)
    result = asyncio.run(state.immortal_melee(8, 19, 16))
    assert result.outcome["status"] == "not_submitted"
    assert conn.operations == [] and state.pending_action_summary is None


@pytest.mark.usefixtures("fast_action_confirmation")
def test_immortal_unknown_shot_range_and_interrupted_melee():
    conn = CandidateAttackConn()
    state = immortal(conn, "unit.GetRange=nil;allowed.range=true")
    target, = asyncio.run(state.get_units())[0].targets
    assert "immortal_melee" in target
    assert "ATTACK_CAPABILITY_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.immortal_melee(8, 19, 16))
    # The same actor and coordinates are not the same order.
    assert "MELEE_ATTACK" not in asyncio.run(state.attack_unit(8, 19, 16))
    assert state.pending_action_summary and len(conn.operations) == 1
    conn.stop_ambiguous_read = False
    assert "damage dealt:5" in asyncio.run(state.immortal_melee(8, 19, 16))
    assert len(conn.operations) == 1 and state.pending_action_summary is None


def test_immortal_upgrade_replaces_the_actor():
    conn = ReplacementConn()
    conn.lua.execute("""
GameInfo.Units[28].UnitType='UNIT_PERSIAN_IMMORTAL'
GameInfo.Units[47].UnitType='UNIT_MAN_AT_ARMS'
""")
    assert asyncio.run(GameState(conn).upgrade_unit(655363)).startswith("UPGRADED|unit:1245193")


def test_immortal_cli_preview_and_melee_request():
    conn = PreviewConn()
    state = immortal(conn, "allowed.range=true")
    intent = parse_command("unit combat-preview 1245192 19 16 --immortal-melee")
    before = conn.facts()
    result = json.loads(asyncio.run(server.get_combat_preview(make_ctx(game=state), **intent.arguments)))
    assert result["status"] == "estimated" and result["mode"] == "MELEE"
    assert conn.facts() == before and conn.operations == []
    order = parse_command("unit immortal-melee 1245192 19 16 --dry-run")
    assert order.tool == "unit_action" and order.dry_run
    assert order.arguments == dict(unit_id=1245192, action="immortal_melee", target_x=19, target_y=16)


@pytest.mark.parametrize("city", [False, True])
def test_immortal_melee_recovered_only_from_original_native_evidence(tmp_path, city):
    conn = city_roster_conn() if city else attack_connection()
    immortal(conn)
    result = run_restarted(tmp_path, conn, lambda ctx: server.unit_action(ctx, 1245192, "immortal_melee", 19, 16),
                           lambda: len(conn.operations))
    assert result.outcome["data"]["action"] == "immortal_melee"
    assert ("wall:100->70" if city else "damage:5") in result


def test_immortal_cannot_fire_again_until_budget_is_restored():
    conn = CandidateAttackConn()
    state = immortal(conn, "allowed.range=true;arrivalTurn=2")
    assert "ATTACK_DEFERRED" in asyncio.run(state.immortal_melee(8, 19, 16))
    assert "RANGE_ATTACK" in asyncio.run(state.attack_unit(8, 19, 16))
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.immortal_melee(8, 19, 16))
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end;attacks=1;moves=2;arrivalTurn=1;enemyHP=10")
    assert "MELEE_ATTACK" in asyncio.run(state.immortal_melee(8, 19, 16))
    assert [op for op, _ in conn.operations] == ["range", "move"]


@pytest.mark.usefixtures("fast_action_confirmation")
def test_immortal_death_during_siege_needs_original_removal_event():
    conn = city_roster_conn()
    state = immortal(conn, """
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 send(...);wallHP=100
 UnitManager.GetUnit=function() return nil end
 Events.UnitRemovedFromMap.Fire(0,unit:GetID()+65536)
end
""")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.immortal_melee(8, 19, 16))
    conn.lua.execute("Events.UnitRemovedFromMap.Fire(0,unit:GetID())")
    result = asyncio.run(state.immortal_melee(8, 19, 16))
    assert "attacker_hp:100->0" in result and "owner:2->2" in result
    assert len(conn.operations) == 1


def test_immortal_default_order_does_not_charge_if_ranged_strength_is_absent():
    conn = CandidateAttackConn()
    state = immortal(conn, "unitInfo.RangedCombat=0")
    assert "ATTACK_CAPABILITY_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    assert not conn.previews and not conn.operations
