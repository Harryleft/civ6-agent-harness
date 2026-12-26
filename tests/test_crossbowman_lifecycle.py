"""Ranged promotion and successive shots through public GameState and Lua 5.1."""
import asyncio

import pytest

from civ_api import narrate, observation_changes, patch_runtime
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_decision_context import read, response

UID = 1245192
MARKSMAN = "PROMOTION_EXPERT_MARKSMAN"


def test_crossbow_promotion_next_turn_and_interrupted_first_shot(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    conn = CandidateAttackConn()
    conn.lua.execute("""
turn,enemyHP,promoted,requests=113,100,false,0
Game.GetCurrentGameTurn=function() return turn end
GameConfiguration.IsPaused=function() return false end
Players[0].IsTurnActive=function() return true end
UnitCommandTypes={PROMOTE=10,PARAM_PROMOTION_TYPE=11}
UnitCommandResults={PROMOTIONS=12}
local p={Index=14,UnitPromotionType='PROMOTION_EXPERT_MARKSMAN'}
GameInfo.UnitPromotions={[14]=p,PROMOTION_EXPERT_MARKSMAN=p}
unit.GetExperience=function() return {HasPromotion=function(_,i) return i==14 and promoted end} end
UnitManager.CanStartCommand=function(u,op)
 return op==10 and not promoted,{[12]={14}}
end
UnitManager.RequestCommand=function(u,op,params)
 assert(u==unit and op==10 and params[11]==14)
 requests=requests+1
end
""")
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].needs_promotion
    assert asyncio.run(state.promote_unit(UID, MARKSMAN)).outcome["status"] == "unknown"
    conn.lua.execute("promoted=true;moves=0")
    assert MARKSMAN in asyncio.run(state.promote_unit(UID, MARKSMAN))
    assert conn.lua.eval("requests") == 1
    assert not asyncio.run(state.get_units())[0].targets

    conn.lua.execute("turn=114;moves=2;attacks=2;allowed.range=true")
    before, = asyncio.run(state.get_units())
    assert before.unit_type == "UNIT_CROSSBOWMAN" and before.targets
    assert before.attacks_remaining == 2
    conn.stop_ambiguous_read = True
    assert asyncio.run(state.attack_unit(UID, 19, 16)).outcome["status"] == "unknown"
    conn.stop_ambiguous_read = False
    first = asyncio.run(state.attack_unit(UID, 19, 16))
    assert "damage dealt:5" in first and "attacks_remaining:1" in first
    assert len(conn.operations) == 1
    after, = asyncio.run(state.get_units())
    assert after.attacks_remaining == 1 and after.moves_remaining == 1 and after.targets
    assert "attacks left:1" in narrate.narrate_units([after], compact=True)
    assert "attacks_remaining:0" in asyncio.run(state.attack_unit(UID, 19, 16))
    assert asyncio.run(state.attack_unit(UID, 19, 16)).outcome["code"] == "NO_ATTACKS_REMAINING"
    assert len(conn.operations) == 2


@pytest.mark.parametrize("count,expected,reason", [
    ("1", 1, "RANGED_TARGET_UNAVAILABLE"),
    ("0", 0, "NO_ATTACKS_REMAINING"),
    ("nil", None, "ATTACK_AVAILABILITY_UNKNOWN"),
])
def test_moves_alone_do_not_prove_a_second_shot(count, expected, reason):
    conn = CandidateAttackConn()
    conn.lua.execute(f"moves=1;attacks={count};allowed.range=false")
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.attacks_remaining == expected and not unit.targets
    label = "unknown" if expected is None else str(expected)
    assert f"attacks left:{label}" in narrate.narrate_units([unit])
    assert asyncio.run(state.attack_unit(UID, 19, 16)).outcome["code"] == reason
    assert not conn.operations


def test_attack_budget_change_is_visible_even_when_movement_is_unchanged():
    conn = CandidateAttackConn()
    state = state_for(conn)

    def decision_with_attacks(count):
        conn.lua.globals().attacks = count
        asyncio.run(state.get_units())
        units = [row for row in conn.rows if row.startswith("UNITS_JSON|")]
        return read(response({"units": units}), view="structured")[0]

    before, after = decision_with_attacks(2), decision_with_attacks(1)
    delta = observation_changes(before, after)["units"]
    assert delta["changed"][str(UID)] == {"attacks_remaining": [2, 1]}


@pytest.mark.parametrize("observed", ["nil", "'0'", "error('counter offline')"])
def test_observed_damage_does_not_imply_an_exhausted_attack_budget(observed):
    conn = CandidateAttackConn()
    conn.lua.execute(f"""
allowed.range=true
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,p)
 request(u,op,p)
 u.GetAttacksRemaining=function() return {observed} end
end
""")
    result = asyncio.run(state_for(conn).attack_unit(UID, 19, 16))
    assert "damage dealt:5" in result and "attacks_remaining:unknown" in result
    assert len(conn.operations) == 1


def test_target_disappears_after_first_shot_without_proving_elimination():
    conn = CandidateAttackConn()
    conn.lua.execute("""
allowed.range=true;attacks=2
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,p)
 request(u,op,p)
 Players[2].GetUnits=function() return {Members=function() return function() end end} end
 Map.GetUnitsAt=function() return nil end
end
""")
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(UID, 19, 16))
    assert "attacks_remaining:1" in result and "elimination unconfirmed" in result
    unit, = asyncio.run(state.get_units())
    assert unit.attacks_remaining == 1 and not unit.targets


def test_crossbow_upgrade_to_field_cannon_with_payment():
    from test_unit_transforms import TransformConn

    conn = TransformConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_CROSSBOWMAN'
GameInfo.Units[2].UnitType='UNIT_FIELD_CANNON'
""")
    result = asyncio.run(state_for(conn).upgrade_unit(196608))
    assert result.startswith("UPGRADED|unit:196608|")
    assert conn.lua.eval("GameInfo.Units[u:GetType()].UnitType") == "UNIT_FIELD_CANNON"
    assert conn.lua.eval("balance") == 75


def test_terminal_roster_does_not_offer_another_shot():
    conn = CandidateAttackConn()
    conn.lua.execute("attacks=2;allowed.range=true;Game.GetWinningTeam=function() return 1 end")
    unit, = asyncio.run(state_for(conn).get_units())
    assert unit.game_over and not unit.targets
    assert "attacks left:" not in narrate.narrate_units([unit])


def test_reused_slot_does_not_let_old_crossbow_id_attack():
    conn = CandidateAttackConn()
    conn.lua.execute("allowed.range=true;unit.GetID=function() return 1310728 end")
    result = asyncio.run(state_for(conn).attack_unit(UID, 19, 16))
    assert result.outcome["code"] == "UNIT_ID_CHANGED"
    assert conn.operations == []


@pytest.mark.usefixtures("fast_action_confirmation")
def test_next_turn_cannot_confirm_an_unresolved_shot():
    conn = CandidateAttackConn()
    conn.lua.execute("""
allowed.range=true;attacks=2
UnitManager.RequestOperation=function(_,op,p) record_operation(op,p) end
""")
    state = state_for(conn)
    assert asyncio.run(state.attack_unit(UID, 19, 16)).outcome["status"] == "unknown"
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end;enemyHP=1;attacks=1")
    assert asyncio.run(state.attack_unit(UID, 19, 16)).outcome["status"] == "unknown"
    assert len(conn.operations) == 1


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("getter", ["unit.GetAttacksRemaining", "enemy.GetDamage"])
def test_turn_change_during_combat_readback_cannot_confirm_the_previous_turn(getter):
    conn = CandidateAttackConn()
    conn.lua.execute(f"""
turn=113;allowed.range=true
Game.GetCurrentGameTurn=function() return turn end
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 request(...)
 local read={getter}
 {getter}=function(...) turn=114;return read(...) end
end
""")
    state = state_for(conn)
    for _ in range(2):
        result = asyncio.run(state.attack_unit(UID, 19, 16))
        assert result.outcome["status"] == "unknown" and "damage dealt:" not in result
    assert len(conn.operations) == 1


@pytest.mark.usefixtures("fast_action_confirmation")
def test_target_read_that_reopens_busy_core_delays_remaining_attacks():
    conn = CandidateAttackConn()
    conn.lua.execute("""
allowed.range=true;attacks=2
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 request(...)
 local damage=enemy.GetDamage
 enemy.GetDamage=function() busy=true;return damage() end
end
UI.IsGameCoreBusy=function() return busy==true end
""")
    state = state_for(conn)
    assert asyncio.run(state.attack_unit(UID, 19, 16)).outcome["status"] == "unknown"
    conn.lua.execute("UI.IsGameCoreBusy=function() return false end")
    result = asyncio.run(state.attack_unit(UID, 19, 16))
    assert "attacks_remaining:1" in result and len(conn.operations) == 1
