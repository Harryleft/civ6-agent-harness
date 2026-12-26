"""Native unit observations across turns, using the public Lua 5.1 boundary."""
import asyncio

import pytest

from civ_api import GameState, narrate, observation_changes, observe_units_response
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_decision_context import read, response
from test_unit_attack_city import city_roster_conn
from test_unit_tasks import TaskConn
from test_unit_upgrade_hint import UpgradeHintConn
from test_units_json_wire import frame, unit_row


@pytest.fixture(params=["UNIT_MUSKETMAN", "UNIT_SPEARMAN", "UNIT_MODERN_AT"])
def infantry(request):
    conn = TaskConn()
    conn.lua.execute("""
GameInfo.Units={[1]={UnitType="UNIT_MUSKETMAN",Domain="DOMAIN_LAND",Combat=55,RangedCombat=0,Bombard=0}}
u.GetType=function()return 1 end
u.GetName=function()return "Musketman" end
u.GetBuildCharges=function()return 0 end
u.GetGreatPerson=function()end
u.GetMaxMoves=function()return 2 end
u.GetCombat=function()return GameInfo.Units[1].Combat end
u.GetRangedCombat=function()return 0 end
Locale={Lookup=function(s)return s end}
u.moves=2
ActivityTypes.ACTIVITY_HEAL=-75
""")
    conn.lua.globals().GameInfo.Units[1].UnitType = request.param
    return conn, GameState(conn)


def test_wounded_infantryman_reports_native_activity_separately_from_recovery(infantry):
    conn, game = infantry
    result = asyncio.run(game.heal_unit(196608))
    assert result.startswith("HEALING|") and "completion not measured" in result
    unit, = asyncio.run(game.get_units())
    assert (unit.activity, unit.fortify_turns, unit.health) == ("OPERATION", 0, 75)
    conn.lua.execute("turn=turn+1;u.activity=ActivityTypes.ACTIVITY_HEAL;u.damage=14")
    unit, = asyncio.run(game.get_units())
    assert (unit.activity, unit.health, unit.ready_to_move) == ("HEAL", 86, False)
    assert asyncio.run(game.heal_unit(196608)).startswith("ALREADY_HEALING|")
    assert conn.lua.eval("#submissions") == 1
    for compact in (True, False):
        line = narrate.narrate_units([unit], compact=compact)
        assert "activity:HEAL" in line and "HP: 86/100" in line
    conn.lua.execute("turn=turn+1;u.activity=ActivityTypes.ACTIVITY_AWAKE;u.ready=true;u.damage=0")
    unit, = asyncio.run(game.get_units())
    assert (unit.activity, unit.health, unit.ready_to_move) == ("AWAKE", 100, True)
    assert asyncio.run(game.heal_unit(196608)).startswith("ALREADY_HEALTHY|")
    assert conn.lua.eval("#submissions") == 1


def test_fortify_start_is_distinct_from_accumulated_turns_and_a_wake(infantry):
    conn, game = infantry
    conn.lua.execute("""
function applyTask(op)
 u.ready=false;u.activity=ActivityTypes.ACTIVITY_SLEEP
 Events.UnitOperationStarted.Fire(0,u.id,op)
end
""")
    assert asyncio.run(game.fortify_unit(196608)).startswith("FORTIFIED|")
    unit, = asyncio.run(game.get_units())
    assert (unit.activity, unit.fortify_turns, unit.health) == ("SLEEP", 0, 75)
    assert "fortify turns:0" in narrate.narrate_units([unit], compact=True)
    conn.lua.execute("turn=turn+1;u.fortify=1")
    unit, = asyncio.run(game.get_units())
    assert unit.fortify_turns == 1
    assert "fortify turns:1" in narrate.narrate_units([unit])
    assert asyncio.run(game.fortify_unit(196608)).startswith("ALREADY_WAITING|")
    conn.lua.execute("u.fortify=0;u.activity=ActivityTypes.ACTIVITY_AWAKE;u.moves=0")
    unit, = asyncio.run(game.get_units())
    assert (unit.activity, unit.fortify_turns, unit.ready_to_move) == ("AWAKE", 0, False)
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "u.activity=999;u.fortify=-1",
    "UnitManager.GetActivityType=nil;u.GetFortifyTurns=nil",
    "u.activity='4';u.fortify=0.5",
])
def test_unavailable_activity_never_implies_a_heal_or_zero_fortification(infantry, change):
    conn, game = infantry
    conn.lua.execute("u.ready=false;" + change)
    unit, = asyncio.run(game.get_units())
    assert (unit.activity, unit.fortify_turns, unit.health) == (None, None, 75)
    assert "fortify turns:" not in narrate.narrate_units([unit], compact=True)
    assert conn.lua.eval("#submissions") == 0


def test_previous_roster_preserves_unknown_activity():
    from civ_api import parse_units_response

    unit, = parse_units_response(frame([unit_row(False) + [None, "", None, 0]]))
    assert unit.activity is None and unit.fortify_turns is None


def test_deployed_upkeep_is_independent_of_upgrade_eligibility_and_quote():
    conn = UpgradeHintConn("""
GameInfo.Units[21].UnitType='UNIT_MECHANIZED_INFANTRY'
unit.GetName=function()return 'Mechanized Infantry' end
local row={UnitType='UNIT_MECHANIZED_INFANTRY',ResourceMaintenanceType='RESOURCE_OIL',ResourceMaintenanceAmount=1}
GameInfo.Units_XP2={[row.UnitType]=row}
allowed=false
""")
    state = GameState(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.can_upgrade is False and unit.upgrade_resource is None
    # A disabled command may still advertise a price. Its optional quote is separate from upkeep.
    assert conn.lua.eval('costReads') == 1 and conn.lua.eval('requests') == 0
    for compact in (False, True):
        assert 'base upkeep:1 RESOURCE_OIL/turn' in narrate.narrate_units([unit], compact=compact)
    assert unit.base_resource_upkeep == dict(resource='RESOURCE_OIL', amount=1, available=None)

    # The active rules can differ from the stock XML. Never infer upkeep
    # from a command's one-time material cost or from the unit type.
    conn.lua.execute("""
GameInfo.Units_XP2.UNIT_MECHANIZED_INFANTRY.ResourceMaintenanceAmount=3
allowed=nil
""")
    current, = asyncio.run(state.get_units())
    assert current.can_upgrade is None
    assert current.base_resource_upkeep == dict(resource='RESOURCE_OIL', amount=3, available=None)
    assert conn.lua.eval('requests') == 0


@pytest.mark.parametrize('source', [
    'nil', '{}', "{UNIT_MECHANIZED_INFANTRY={UnitType='UNIT_MECHANIZED_INFANTRY',ResourceMaintenanceType='RESOURCE_OIL'}}",
    "setmetatable({},{__index=function()error('rules unavailable')end})",
])
def test_missing_upkeep_does_not_invent_consumption_or_hide_actor(source):
    conn = UpgradeHintConn(f"""
allowed=false
GameInfo.Units[21].UnitType='UNIT_MECHANIZED_INFANTRY'
GameInfo.Units_XP2={source}
""")
    unit, = asyncio.run(GameState(conn).get_units())
    assert unit.unit_id == 131073 and unit.base_resource_upkeep is None
    assert 'base upkeep' not in narrate.narrate_units([unit])


def test_infantry_upgrade_quote_and_current_upkeep_have_separate_amounts():
    conn = UpgradeHintConn("""
GameInfo.Units[21].UnitType='UNIT_INFANTRY'
GameInfo.Units[94].UnitType='UNIT_MECHANIZED_INFANTRY'
GameInfo.Units_XP2={UNIT_INFANTRY={UnitType='UNIT_INFANTRY',ResourceMaintenanceType='RESOURCE_OIL',ResourceMaintenanceAmount=1}}
GameInfo.Resources={[7]={Index=7,ResourceType='RESOURCE_OIL'}}
unit.GetUpgradeResourceCost=function()return 7,5 end
Players[0].GetResources=function()return {GetResourceAmount=function()return 12 end}end
""")
    unit, = asyncio.run(GameState(conn).get_units())
    assert unit.can_upgrade and unit.upgrade_target == 'UNIT_MECHANIZED_INFANTRY'
    assert unit.upgrade_resource == dict(resource='RESOURCE_OIL', amount=5, available=12)
    assert unit.base_resource_upkeep == dict(resource='RESOURCE_OIL', amount=1, available=None)
    assert conn.lua.eval('requests') == 0


TANK = 1245192
TANK_RULES = """
unitInfo.UnitType='UNIT_TANK';unitInfo.Domain='DOMAIN_LAND'
unitInfo.Combat=85;unitInfo.RangedCombat=0;unitInfo.Bombard=0;unitInfo.Range=0
unit.GetName=function() return 'Tank' end
unit.GetMaxMoves=function() return 4 end
moves,attacks,turn=4,2,113
Game.GetCurrentGameTurn=function() return turn end
"""


def tank_city():
    conn = city_roster_conn()
    conn.lua.execute(TANK_RULES + """
oil=0
GameInfo.Units_XP2={UNIT_TANK={UnitType='UNIT_TANK',ResourceMaintenanceType='RESOURCE_OIL',ResourceMaintenanceAmount=1}}
GameInfo.Resources={RESOURCE_OIL={Index=7,ResourceType='RESOURCE_OIL'}}
supplies={IsResourceVisible=function(_,i) return i==7 end,
 GetResourceAmount=function(_,i) assert(i==7);return oil end}
Players[0].GetResources=function() return supplies end
local attack=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 local before=moves
 attack(...)
 moves=before-1
end
""")
    return conn


def test_breakthrough_count_and_targets_refresh_independently_of_moves():
    conn = tank_city()
    state = state_for(conn)
    for remaining in (2, 1, 0):
        tank, = asyncio.run(state.get_units())
        assert (tank.unit_id, tank.unit_type) == (TANK, 'UNIT_TANK')
        assert tank.moves_remaining > 0
        assert tank.attacks_remaining == remaining
        assert bool(tank.targets) == (remaining > 0)
        for compact in (False, True):
            assert f'attacks left:{remaining}' in narrate.narrate_units([tank], compact=compact)
        result = asyncio.run(state.attack_unit(TANK, 19, 16))
        if remaining:
            assert 'UNIT_CITY_ATTACK_CONFIRMED' in result and 'owner:2->2' in result
        else:
            assert 'NO_ATTACKS_OR_MOVES' in result
    assert len(conn.operations) == 2
    conn.lua.execute('turn=114;moves=4;attacks=2')
    fresh, = asyncio.run(state.get_units())
    assert fresh.attacks_remaining == 2 and fresh.targets


def test_tank_fuel_is_an_upkeep_rule_and_visible_stock_not_an_attack_fee():
    conn = tank_city()
    state = state_for(conn)
    for stock in (0, 12):
        conn.lua.globals().oil = stock
        tank, = asyncio.run(state.get_units())
        assert tank.base_resource_upkeep == dict(resource='RESOURCE_OIL', amount=1, available=stock)
        assert tank.targets and tank.upgrade_resource is None
        for compact in (False, True):
            assert f'base upkeep:1 RESOURCE_OIL/turn, stock:{stock}' in narrate.narrate_units([tank], compact=compact)
    conn.lua.execute('GameInfo.Units_XP2.UNIT_TANK.ResourceMaintenanceAmount=3;supplies.IsResourceVisible=function() return false end')
    tank, = asyncio.run(state.get_units())
    assert tank.base_resource_upkeep == dict(resource='RESOURCE_OIL', amount=3, available=None)
    assert 'base upkeep:3 RESOURCE_OIL/turn, stock:unknown' in narrate.narrate_units([tank])
    assert not conn.operations


def test_unreadable_attacks_and_absent_xp2_do_not_imply_zero():
    conn = tank_city()
    conn.lua.execute('unit.GetAttacksRemaining=nil;GameInfo.Units_XP2=nil')
    tank, = asyncio.run(state_for(conn).get_units())
    assert tank.attacks_remaining is None and not tank.targets
    assert tank.base_resource_upkeep is None
    assert 'attacks left:unknown' in narrate.narrate_units([tank])


def chariot():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_HEAVY_CHARIOT'
unitInfo.Combat=28;unitInfo.RangedCombat=0;unitInfo.Range=0;unitInfo.BaseMoves=2
unit.GetName=function()return 'Chariot' end
GameInfo.UnitAbilities={
 [0]={Index=0,UnitAbilityType='ABILITY_HEAVY_CHARIOT'},
 [4]={Index=4,UnitAbilityType='ABILITY_IGNORE_ZOC'}}
abilities={4,0}
unit.GetAbility=function()return {GetAbilities=function()return abilities end} end
moves=3
unit.IsReadyToMove=function()return moves>0 end
""")
    return conn


def test_native_passives_survive_move_exhaustion_without_granting_extra_moves_or_attacks():
    conn = chariot()
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    assert (unit.unit_id, unit.unit_index, unit.unit_type) == (1245192, 8, "UNIT_HEAVY_CHARIOT")
    assert unit.targets and unit.moves_remaining == 3
    for compact in (False, True):
        text = narrate.narrate_units([unit], compact=compact)
        assert "clear-terrain start" in text and "ignore ZOC" in text and "3/2" in text
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert "MELEE_ATTACK|" in result and "damage dealt:5" in result
    assert result.outcome["status"] == "confirmed"
    spent, = asyncio.run(state.get_units())
    assert spent.moves_remaining == 2 and not spent.targets
    conn.lua.execute("moves=0")
    exhausted, = asyncio.run(state.get_units())
    assert exhausted.ready_to_move is False and exhausted.moves_remaining == 0
    assert exhausted.movement_passives == dict(clear_terrain_start=True, ignore_zoc=True)
    conn.lua.execute("Game.GetCurrentGameTurn=function()return 114 end;moves=2;attacks=1;abilities={4}")
    refreshed, = asyncio.run(state.get_units())
    assert refreshed.movement_passives == dict(clear_terrain_start=False, ignore_zoc=True)
    assert refreshed.moves_remaining == 2 and refreshed.targets
    assert "clear-terrain start" not in narrate.narrate_units([refreshed])
    assert len(conn.operations) == 1


@pytest.mark.parametrize("patch", [
    "unit.GetAbility=nil", "abilities=nil", "abilities={0,42}", "abilities={[2]=0}",
    "abilities={false}", "unit.GetAbility=function()error('unavailable')end",
])
def test_unknown_ability_list_preserves_movement_and_never_infers_the_bonus(patch):
    conn = chariot()
    conn.lua.execute(patch)
    unit, = asyncio.run(state_for(conn).get_units())
    assert unit.moves_remaining == 3 and unit.movement_passives is None
    assert "clear-terrain start" not in narrate.narrate_units([unit])
    assert not conn.operations


@pytest.mark.parametrize("kind", ["UNIT_ARCHER", "UNIT_CROSSBOWMAN", "UNIT_MACHINE_GUN", "UNIT_MODERN_ARMOR", "UNIT_BOMBARD"])
def test_spend_and_refresh_attacks_even_with_unchanged_move_permission(kind):
    conn = CandidateAttackConn()
    conn.lua.globals().unitInfo.UnitType = kind
    conn.lua.execute("""
unitInfo.Combat=30;unitInfo.RangedCombat=30;unitInfo.Range=2;unitInfo.BaseSightRange=3
if unitInfo.UnitType=="UNIT_MODERN_ARMOR" then unitInfo.RangedCombat=0;unitInfo.Range=0 end
if unitInfo.UnitType=="UNIT_BOMBARD" then unitInfo.Bombard=50 end
allowed.range=true;allowed.bombard=true;attacks=2;enemyHP=100;moves=4;turn=113
Game.GetCurrentGameTurn=function() return turn end
""")
    state = state_for(conn)
    for remaining in (2, 1, 0):
        unit, = asyncio.run(state.get_units())
        assert unit.attacks_remaining == remaining
        assert bool(unit.targets) == (remaining > 0)
        assert unit.moves_remaining > 0
        if kind != "UNIT_MODERN_ARMOR":
            assert unit.ranged_attack == {"range": 2, "base_sight_range": 3}
        for compact in (True, False):
            report = narrate.narrate_units([unit], compact=compact)
            assert f"attacks left:{remaining}" in report
            if kind != "UNIT_MODERN_ARMOR":
                assert "range:2 base sight:3" in report
        if remaining:
            assert "damage dealt:5" in asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    conn.lua.execute("turn=114;moves=2;attacks=1;unit.GetRange=function() return 1 end")
    current, = asyncio.run(state.get_units())
    assert current.attacks_remaining == 1 and current.targets and len(conn.operations) == 2
    if kind != "UNIT_MODERN_ARMOR":
        assert current.ranged_attack["range"] == 1
    conn.lua.execute("Game.GetWinningTeam=function()return 0 end")
    closed, = asyncio.run(state.get_units())
    assert closed.game_over and not closed.targets and closed.ranged_attack is closed.attacks_remaining is None
    assert "attacks left:" not in narrate.narrate_units([closed])


@pytest.mark.parametrize("count,expected", [("0", 0), ("1", 1), ("-1", None), ("'2'", None), ("nil", None)])
def test_empty_target_list_keeps_unknown_distinct_from_zero(count, expected):
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType="UNIT_ARCHER";unitInfo.RangedCombat=25;unitInfo.Range=2;unitInfo.BaseSightRange=-1
unit.GetRange=nil;Map.GetUnitsAt=function()return nil end
attacks=""" + count)
    unit, = asyncio.run(state_for(conn).get_units())
    assert not unit.targets and unit.attacks_remaining == expected
    assert unit.ranged_attack == dict(range=None, base_sight_range=None)
    assert "range:unknown base sight:unknown" in narrate.narrate_units([unit])


@pytest.mark.parametrize("kind,field,old,new", [
    ("UNIT_CROSSBOWMAN", "attacks_remaining", 2, 1),
    ("UNIT_SPEARMAN", "fortify_turns", 0, 2),
    ("UNIT_MUSKETMAN", "activity", "HEAL", "AWAKE"),
    ("UNIT_MACHINE_GUN", "ranged_attack", {"range": 1}, {"range": 2}),
    ("UNIT_TANK", "base_resource_upkeep", {"available": 1}, {"available": 0}),
    ("UNIT_HEAVY_CHARIOT", "movement_passives", {"ignore_zoc": False}, {"ignore_zoc": True}),
])
def test_turn_diff_only_compares_same_native_id(kind, field, old, new):
    a, b = (read(view="structured")[0] for _ in range(2))
    before, after = (frame["sections"]["units"]["data"][0] for frame in (a, b))
    for unit, value in ((before, old), (after, new)):
        unit["unit_type"], unit[field] = kind, value
    uid = before["unit_id"]
    assert observation_changes(a, b)["units"]["changed"][str(uid)][field] == [old, new]
    after["unit_id"] = uid + 65536
    delta = observation_changes(a, b)["units"]
    assert delta == {"removed": {str(uid): kind}, "added": {str(uid + 65536): kind}}


@pytest.mark.parametrize("extra", [
    {"condition": dict(activity="READY", fortify_turns=0, attacks_remaining=1)},
    {"condition": dict(activity="AWAKE", fortify_turns=-1, attacks_remaining=1)},
    {"condition": dict(activity=None, fortify_turns=0, attacks_remaining=True)},
    {"upkeep": "RESOURCE_OIL:0:8"}, {"ranged": dict(range=1, base_sight_range=-1)},
    {"movement": {"ignore_zoc": "true", "clear_terrain_start": False}},
])
def test_malformed_unit_extension_rejects_whole_roster(extra):
    bad = unit_row() + [None, "", None, 0, None, None, extra]
    assert not observe_units_response(frame([bad])).complete


def test_same_unit_across_turns_compares_actual_decision_frames():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType="UNIT_CROSSBOWMAN";unitInfo.RangedCombat=40;unitInfo.BaseSightRange=2
unit.GetFortifyTurns=function() return fort end
unit.GetRange=function() return reach end
unit.GetActionCharges=function() return charges end
Map.GetUnitsAt=function() return nil end
Game.GetCurrentGameTurn=function() return turn end
""")
    state = state_for(conn)
    samples = []
    for turn, attacks, fort, reach, charges in [(113, 0, 0, 2, 1), (114, 2, 1, 3, 0)]:
        conn.lua.execute(f"turn,attacks,fort,reach,charges={turn},{attacks},{fort},{reach},{charges}")
        actor, = asyncio.run(state.get_units())
        sample, _, _ = read(response({"units": conn.rows[:1]}), view="structured")
        samples.append(sample)
        assert sample["sections"]["units"]["data"][0]["attacks_remaining"] == attacks
    delta = observation_changes(*samples)["units"]["changed"][str(actor.unit_id)]
    assert delta["attacks_remaining"] == [0, 2] and delta["fortify_turns"] == [0, 1]
    assert [r["range"] for r in delta["ranged_attack"]] == [2, 3]
    assert delta["action_charges"] == [1, 0] and not conn.operations
