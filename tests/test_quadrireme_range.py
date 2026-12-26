"""A naval ranged unit's effective reach is observable before firing."""
import asyncio

import pytest

from civ_api import GameState, narrate, observation_changes
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_decision_context import read, response
from test_unit_attack_city import city_roster_conn
from test_unit_transforms import PromotionConn
from test_upgrade_replacement import ReplacementConn


def ship(conn):
    conn.lua.execute("""
unitInfo.UnitType='UNIT_QUADRIREME';unitInfo.Domain='DOMAIN_SEA'
unitInfo.Combat=20;unitInfo.RangedCombat=25;unitInfo.Bombard=0;unitInfo.Range=1
unit.GetName=function() return 'Quadrireme' end
unit.GetMaxMoves=function() return 3 end
moves=3;allowed.range=true
""")
    return state_for(conn)


def test_no_target_does_not_hide_range_or_a_change_in_reach():
    conn = CandidateAttackConn()
    game = ship(conn)
    conn.lua.execute("Map.GetUnitsAt=function() return nil end")

    def observe():
        unit, = asyncio.run(game.get_units())
        wire = [line for line in conn.rows if line.startswith("UNITS_JSON|")]
        frame, _, _ = read(response({"units": wire}), view="structured")
        turn = conn.lua.eval("Game.GetCurrentGameTurn()")
        frame["identity"]["turn"] = turn
        for section in ("overview", "victory"):
            frame["sections"][section]["data"]["turn"] = turn
        return unit, frame

    before, a = observe()
    conn.lua.execute("unit.GetRange=function() return 2 end;Game.GetCurrentGameTurn=function() return 114 end")
    after, b = observe()
    assert before.targets == after.targets == []
    for compact in (False, True):
        assert "range:1" in narrate.narrate_units([before], compact=compact)
        assert "range:2" in narrate.narrate_units([after], compact=compact)
    delta = observation_changes(a, b)
    assert delta["elapsed"] == 1
    assert delta["units"]["changed"][str(before.unit_id)]["ranged_attack"]
    assert [x["range"] for x in delta["units"]["changed"][str(before.unit_id)]["ranged_attack"]] == [1, 2]
    assert conn.operations == []


@pytest.mark.parametrize("setup,expected", [
    ("unit.GetRange=nil", "ATTACK_RANGE_UNKNOWN"),
    ("unit.GetRange=function() error('unavailable') end", "ATTACK_RANGE_UNKNOWN"),
    ("unit.GetRange=function() return 1.5 end", "ATTACK_RANGE_UNKNOWN"),
    ("attacks=0", "NO_ATTACKS_OR_MOVES"),
    ("allowed[2]=false", "NATIVE_TARGET_REFUSED"),
    ("cityHP=0;wallHP=0", "CITY_ALREADY_DEFEATED"),
])
def test_coastal_city_requires_current_permission_and_range(setup, expected):
    conn = city_roster_conn()
    game = ship(conn)
    conn.lua.execute(setup)
    unit, = asyncio.run(game.get_units())
    assert unit.targets == []
    if expected == "ATTACK_RANGE_UNKNOWN":
        assert "range:unknown" in narrate.narrate_units([unit])
    assert expected in asyncio.run(game.attack_unit(unit.unit_id, 19, 16))
    assert conn.operations == [] and game.pending_action_summary is None


def test_coastal_city_reach_uses_live_value_and_never_becomes_a_capture():
    conn = city_roster_conn()
    game = ship(conn)
    conn.lua.execute("""
x=21
Map.GetPlotDistance=function(sx,sy,tx,ty) if tx==19 and ty==16 then return 2 end return 99 end
""")
    unit, = asyncio.run(game.get_units())
    assert unit.targets == []
    assert 'OUT_OF_RANGE' in asyncio.run(game.attack_unit(unit.unit_id, 19, 16))
    assert conn.operations == []
    conn.lua.execute("unit.GetRange=function() return 2 end")
    unit, = asyncio.run(game.get_units())
    assert unit.targets == ["DISTRICT_CITY_CENTER@19,16(wall:100,garrison:200,owner:2,id:65536)"]
    result = asyncio.run(game.attack_unit(unit.unit_id, 19, 16))
    assert "wall:100->70" in result and "owner:2->2" in result
    assert conn.operations == [(2, {"x": 19, "y": 16})]
    spent, = asyncio.run(game.get_units())
    assert spent.targets == [] and spent.ranged_attack["range"] == 2
    conn.lua.execute("moves=3;attacks=1;Game.GetCurrentGameTurn=function() return 114 end")
    refreshed, = asyncio.run(game.get_units())
    assert refreshed.unit_id == unit.unit_id and "wall:70" in refreshed.targets[0]


@pytest.mark.usefixtures("fast_action_confirmation")
def test_interrupted_shot_only_confirms_once_and_does_not_claim_a_kill():
    conn = CandidateAttackConn()
    game = ship(conn)
    unit, = asyncio.run(game.get_units())
    assert len(unit.targets) == 1 and "@19,16" in unit.targets[0]
    conn.stop_ambiguous_read = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.attack_unit(unit.unit_id, 19, 16))
    conn.stop_ambiguous_read = False
    conn.lua.execute("PlayersVisibility[0].IsUnitVisible=function() return false end")
    result = asyncio.run(game.attack_unit(unit.unit_id, 19, 16))
    assert "elimination unconfirmed" in result and "damage dealt:" not in result
    assert conn.operations == [("range", {"x": 19, "y": 16})]


@pytest.mark.usefixtures("fast_action_confirmation")
def test_frigate_replacement_needs_upgrade_evidence_after_lost_reply():
    conn = ReplacementConn()
    conn.lua.execute("""
GameInfo.Units[28].UnitType='UNIT_QUADRIREME'
GameInfo.Units[47].UnitType='UNIT_FRIGATE'
deferred=true
""")
    game = GameState(conn)
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.upgrade_unit(655363))
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.upgrade_unit(655363))
    conn.lua.execute("applyReplacement()")
    result = asyncio.run(game.upgrade_unit(655363))
    assert "UPGRADED|unit:1245193" in result and "old_unit:655363" in result
    assert conn.lua.eval("#submissions") == 1 and game.pending_action_summary is None


def test_naval_rangefinding_promotion_rechecks_the_ships_native_reach():
    conn = PromotionConn()
    conn.lua.execute("""
local promo=GameInfo.UnitPromotions[14]
promo.UnitPromotionType='PROMOTION_COINCIDENCE_RANGEFINDING'
GameInfo.UnitPromotions[promo.UnitPromotionType]=promo
GameInfo.Units[1]={UnitType='UNIT_QUADRIREME',Domain='DOMAIN_SEA',Combat=20,RangedCombat=25,Bombard=0,Range=1}
u.GetRange=function() if promotions[14] then return 2 end return 1 end
u.GetRangedCombat=function() return 25 end
u.GetMaxMoves=function() return 3 end
u.GetBuildCharges=function() return 0 end
u.GetMaxDamage=function() return 100 end
u.GetGreatPerson=function() return nil end
u.GetName=function() return 'Quadrireme' end
""")
    game = GameState(conn)
    before, = asyncio.run(game.get_units())
    assert before.ranged_attack["range"] == 1
    result = asyncio.run(game.promote_unit(before.unit_id, "PROMOTION_COINCIDENCE_RANGEFINDING"))
    assert "PROMOTED|" in result, result
    after, = asyncio.run(game.get_units())
    assert after.unit_id == before.unit_id and after.ranged_attack["range"] == 2
    assert after.moves_remaining == 0 and conn.lua.eval("#submissions") == 1
