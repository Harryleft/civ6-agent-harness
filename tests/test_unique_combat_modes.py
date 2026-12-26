"""Check the same unique unit through native target discovery, preview and execution."""
import asyncio
import json

import pytest

from civ_api import GameState
from test_attack_mode_lua import CandidateAttackConn, state_for


# Base and expansion rules from the committed snapshot and DLC Units rows.
# The Domrey is the siege control: bombard and ranged use the same operation,
# but must request different native simulations. A one-tile shot is still ranged.
@pytest.mark.parametrize("kind,domain,combat,ranged,bombard,reach,movement,mode", [
    ("UNIT_GREEK_HOPLITE", "LAND", 28, 0, 0, 0, 2, "MELEE"),
    ("UNIT_KONGO_SHIELD_BEARER", "LAND", 38, 0, 0, 0, 2, "MELEE"),
    ("UNIT_JAPANESE_SAMURAI", "LAND", 48, 0, 0, 0, 2, "MELEE"),
    ("UNIT_INDIAN_VARU", "LAND", 40, 0, 0, 0, 2, "MELEE"),
    ("UNIT_ARABIAN_MAMLUK", "LAND", 50, 0, 0, 0, 4, "MELEE"),
    ("UNIT_SPANISH_CONQUISTADOR", "LAND", 58, 0, 0, 0, 2, "MELEE"),
    ("UNIT_ENGLISH_REDCOAT", "LAND", 70, 0, 0, 0, 2, "MELEE"),
    ("UNIT_FRENCH_GARDE_IMPERIALE", "LAND", 70, 0, 0, 0, 2, "MELEE"),
    ("UNIT_AMERICAN_ROUGH_RIDER", "LAND", 67, 0, 0, 0, 5, "MELEE"),
    ("UNIT_DIGGER", "LAND", 78, 0, 0, 0, 2, "MELEE"),
    ("UNIT_BABYLONIAN_SABUM_KIBITTUM", "LAND", 17, 0, 0, 0, 3, "MELEE"),
    ("UNIT_BYZANTINE_TAGMA", "LAND", 50, 0, 0, 0, 4, "MELEE"),
    ("UNIT_ETHIOPIAN_OROMO_CAVALRY", "LAND", 48, 0, 0, 0, 5, "MELEE"),
    ("UNIT_ZULU_IMPI", "LAND", 45, 0, 0, 0, 2, "MELEE"),
    ("UNIT_GEORGIAN_KHEVSURETI", "LAND", 48, 0, 0, 0, 2, "MELEE"),
    ("UNIT_MALI_MANDEKALU_CAVALRY", "LAND", 55, 0, 0, 0, 4, "MELEE"),
    ("UNIT_PHOENICIA_BIREME", "SEA", 35, 0, 0, 0, 4, "MELEE"),
    ("UNIT_CHINESE_CROUCHING_TIGER", "LAND", 30, 50, 0, 1, 2, "RANGED"),
    ("UNIT_SCOTTISH_HIGHLANDER", "LAND", 50, 65, 0, 1, 3, "RANGED"),
    ("UNIT_EGYPTIAN_CHARIOT_ARCHER", "LAND", 25, 35, 0, 2, 2, "RANGED"),
    ("UNIT_MAYAN_HULCHE", "LAND", 15, 28, 0, 2, 2, "RANGED"),
    ("UNIT_NUBIAN_PITATI", "LAND", 17, 30, 0, 2, 3, "RANGED"),
    ("UNIT_BYZANTINE_DROMON", "SEA", 20, 25, 0, 2, 3, "RANGED"),
    ("UNIT_BRAZILIAN_MINAS_GERAES", "SEA", 70, 80, 0, 3, 5, "RANGED"),
    ("UNIT_KHMER_DOMREY", "LAND", 40, 0, 50, 2, 2, "BOMBARD"),
    ("UNIT_AMERICAN_P51", "AIR", 105, 105, 0, 5, 10, "AIR"),
])
def test_unique_mode_permission_and_spent_attack(kind, domain, combat, ranged, bombard, reach, movement, mode):
    conn = CandidateAttackConn()
    env = conn.lua.globals()
    row = env.unitInfo
    row.UnitType, row.Domain = kind, "DOMAIN_" + domain
    row.Combat, row.RangedCombat, row.Bombard, row.Range = combat, ranged, bombard, reach
    row.IgnoreMoves = row.CanTargetAir = domain == "AIR"
    env.x, env.baseMoves = 19 + max(1, reach), movement
    conn.lua.execute("""
moves=unitInfo.IgnoreMoves and 0 or baseMoves
unit.GetMaxMoves=function()return baseMoves end
Map.GetPlotDistance=function(sx,sy,tx,ty)return math.abs(sx-tx)+math.abs(sy-ty) end
allowed.range=true;allowed.air=true
CombatTypes.AIR=4;CombatResultParameters.COMBAT_TYPE='kind'
CombatManager.IsAttackChangeWarState=function()return nil end
CombatManager.SimulateAttackInto=function(actor,mode,tx,ty)
 assert(mode==nil and tx==19 and ty==16)
 record_preview('Air')
 return {kind=4,attacker={id=actor,strength=105,modifier=0,damage=0},
  defender={id=enemy:GetComponentID(),strength=55,modifier=0,damage=5}}
end
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(actor,op,params)
 send(actor,op,params)
 if op=='air' then moves=0 end
end
""")
    state: GameState = state_for(conn)

    def roster():
        actor, = asyncio.run(state.get_units())
        assert actor.unit_type == kind
        return actor

    actor = roster()
    assert actor.targets and actor.moves_remaining == (0 if mode == "AIR" else movement)
    uid = actor.unit_id
    report = json.loads(asyncio.run(state.get_combat_preview(uid, 19, 16)))
    assert report["status"] == "estimated" and report["mode"] == mode, report
    assert report["attacker"]["type"] == kind and report["target"]["id"] == 5111813
    assert conn.previews == [mode.title()] and not conn.operations

    # Revoke just the reviewed mode. The other operations stay available.
    operation = {"MELEE": "move", "RANGED": "range", "BOMBARD": "range", "AIR": "air"}[mode]
    env.allowed[operation] = False
    assert not roster().targets
    refused = asyncio.run(state.attack_unit(uid, 19, 16))
    assert refused.outcome["status"] == "not_submitted" and not conn.operations

    env.allowed[operation] = True
    result = asyncio.run(state.attack_unit(uid, 19, 16))
    assert result.outcome["status"] == "confirmed" and "damage dealt:5" in result, result
    params = {"x": 19, "y": 16}
    if mode == "MELEE":
        params["modifiers"] = 7
    assert conn.operations == [(operation, params)]
    assert env.attacks == 0 and env.enemyHP == 1 and not roster().targets
