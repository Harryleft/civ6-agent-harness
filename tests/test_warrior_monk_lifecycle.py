"""Warrior Monk rules and public actions with generated Lua, no game connection."""
import asyncio
import json
from pathlib import Path
import pytest
from civ_api import GameState
from test_condemn_heretic import CondemnConn
from test_religious_attack import ReligiousCombatConn


RULES = Path(__file__).resolve().parents[1] / 'civ6_knowledge' / 'rules'


def monk_facts():
    cards = json.loads((RULES / 'combat.json').read_text())['cards']
    return next(c['rule']['facts'] for c in cards if c['id'] == 'UNIT_WARRIOR_MONK')


def install_monk(conn, index=6):
    # SQLite snapshot flags are 0/1; the InGame GameInfo API exposes Booleans.
    facts = monk_facts()
    facts['TrackReligion'] = bool(facts['TrackReligion'])
    conn.lua.globals().GameInfo.Units[index] = conn.lua.table_from(facts)


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('monk_first', [True, False])
def test_monk_does_not_steal_theological_target_in_a_visible_stack(monk_first):
    conn = ReligiousCombatConn()
    install_monk(conn)
    conn.lua.globals().monkFirst = monk_first
    conn.lua.execute('''
monk={};for k,v in pairs(enemy) do monk[k]=v end
monk.id=5832706;monk.kind=6;units[monk.id]=monk
Units.GetUnitsInPlotLayerID=function() if monkFirst then return {monk,enemy} else return {enemy,monk} end end
''')
    reply = asyncio.run(GameState(conn).religious_attack(196608, 20, 17))
    assert reply.startswith('RELIGIOUS_COMBAT_CONFIRMED|'), reply
    assert 'target:1:5767169' in reply
    assert conn.lua.eval('#submissions') == 1
    assert conn.lua.eval('monk.damage') == 0


@pytest.mark.parametrize('monk_first', [True, False])
def test_monk_does_not_steal_condemnation_target_in_a_stack(monk_first):
    conn = CondemnConn()
    install_monk(conn)
    conn.lua.globals().monkFirst = monk_first
    conn.lua.execute('''
monk={};for k,v in pairs(enemy) do monk[k]=v end
monk.id=5832706;monk.kind=6;units[monk.id]=monk
Units.GetUnitsInPlotLayerID=function() if monkFirst then return {u,monk,enemy} else return {u,enemy,monk} end end
''')
    reply = asyncio.run(GameState(conn).condemn_heretic(2424845))
    assert reply.startswith('HERETIC_CONDEMNED|'), reply
    assert conn.lua.eval('#submissions') == 1
    assert conn.lua.eval('units[5832706] == monk') is True


@pytest.mark.parametrize('factory,method,args', [
    (ReligiousCombatConn, 'religious_attack', (196608, 20, 17)),
    (CondemnConn, 'condemn_heretic', (2424845,)),
])
def test_monk_alone_is_not_a_religious_or_condemnation_target(factory, method, args):
    conn = factory()
    install_monk(conn)
    conn.lua.execute('enemy.kind=6')
    game = GameState(conn)
    reply = asyncio.run(getattr(game, method)(*args))
    assert reply.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0
    assert game.pending_action_summary is None


@pytest.mark.parametrize('strength', ['nil', '0/0', 'math.huge', '-1', '"0"'])
@pytest.mark.parametrize('factory,method,args', [
    (ReligiousCombatConn, 'religious_attack', (196608, 20, 17)),
    (CondemnConn, 'condemn_heretic', (2424845,)),
])
def test_unreadable_monk_strength_cannot_be_treated_as_a_known_non_target(strength, factory, method, args):
    conn = factory()
    install_monk(conn)
    conn.lua.execute('''
monk={};for k,v in pairs(enemy) do monk[k]=v end
monk.id=5832706;monk.kind=6;units[monk.id]=monk
Units.GetUnitsInPlotLayerID=function() return {monk,enemy} end
GameInfo.Units[6].ReligiousStrength=''' + strength)
    reply = asyncio.run(getattr(GameState(conn), method)(*args))
    assert reply.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0


PURCHASE = (65537, 'UNIT', 'UNIT_WARRIOR_MONK', 'YIELD_FAITH')


PROMOTE = (196608, 'PROMOTION_MONK_SHADOW_STRIKE')


@pytest.mark.parametrize('stack, expected', [
    ('foreignUnits[1].typ=6', 'no bound visible same-plot candidate'),
    ('foreignUnits[3]=makeUnit(393219,1,6,34,26)', 'target=262145 native_can_condemn=false binding=unique_visible_target'),
    ('foreignUnits[3]=makeUnit(393219,1,6,34,26);GameInfo.Units[6].ReligiousStrength=nil',
     'target=unknown native_can_condemn=false binding=ambiguous_or_partial'),
])
def test_defense_distinguishes_monk_affiliation_from_condemnation_target(stack, expected):
    from test_religion_defense import DefenseConn, query

    conn = DefenseConn()
    install_monk(conn)
    conn.lua.execute("""
ownUnits[1].typ=2
UnitManager.CanStartCommand=function() return false end
""" + stack)
    report = query(conn)
    assert 'type=UNIT_WARRIOR_MONK' in report
    assert expected in report
    if 'target=unknown' in expected:
        assert 'visible_religious_units_scan=partial' in report
    assert conn.lua.eval('mutations') == 0


def test_faith_debit_needs_a_new_monk_in_the_purchasing_city():
    from test_item_purchase_confirmation import PurchaseConn

    conn = PurchaseConn()
    install_monk(conn, 11)
    conn.lua.execute("""
local m=GameInfo.Units[11];m.Index=11;m.Hash=1001
GameInfo.Units.UNIT_WARRIOR_MONK=m
deferred=true
""")
    game = GameState(conn)
    assert asyncio.run(game.purchase_item(*PURCHASE)).outcome['status'] == 'unknown'
    assert conn.lua.eval('submissions[1].yield==GameInfo.Yields.YIELD_FAITH.Index')
    conn.lua.execute('faith=faith-cost')
    assert asyncio.run(game.purchase_item(*PURCHASE)).outcome['status'] == 'unknown'
    conn.lua.execute('newUnit(262144,11,10,10)')
    assert 'unit:262144' in asyncio.run(game.purchase_item(*PURCHASE))
    assert conn.lua.eval('#submissions') == 1


def test_monk_promotion_needs_current_choice_and_ownership_readback():
    from test_unit_transforms import PromotionConn

    conn = PromotionConn()
    install_monk(conn, 1)
    conn.lua.execute("""
local p=GameInfo.UnitPromotions[14]
p.UnitPromotionType='PROMOTION_MONK_SHADOW_STRIKE'
GameInfo.UnitPromotions.PROMOTION_MONK_SHADOW_STRIKE=p
GameInfo.UnitPromotions[15].UnitPromotionType='PROMOTION_MONK_TWILIGHT_VEIL'
options={15};deferred=true
""")
    game = GameState(conn)
    assert asyncio.run(game.promote_unit(*PROMOTE)).outcome['status'] == 'not_submitted'
    conn.lua.execute('options={14,15}')
    assert asyncio.run(game.promote_unit(*PROMOTE)).outcome['status'] == 'unknown'
    conn.lua.execute('applyPromotion()')
    assert 'PROMOTED|unit:196608|PROMOTION_MONK_SHADOW_STRIKE' in asyncio.run(game.promote_unit(*PROMOTE))
    assert conn.lua.eval('#submissions') == 1


def test_sweeping_wind_uses_native_extra_attack_and_recovers_without_replay():
    from test_attack_mode_lua import CandidateAttackConn, state_for

    conn = CandidateAttackConn()
    install_monk(conn, 1)
    conn.lua.execute("""
unitInfo=GameInfo.Units[1];attacks=2;moves=3;enemyHP=60;turn=113
Game.GetCurrentGameTurn=function() return turn end
unit.GetMaxMoves=function() return unitInfo.BaseMoves end
""")
    game = state_for(conn)
    request = (1245192, 19, 16)
    conn.stop_ambiguous_read = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.attack_unit(*request))
    conn.stop_ambiguous_read = False
    assert 'damage dealt:5' in asyncio.run(game.attack_unit(*request))
    assert len(conn.operations) == 1
    assert asyncio.run(game.get_units())[0].targets
    assert 'MELEE_ATTACK|' in asyncio.run(game.attack_unit(*request))
    assert not asyncio.run(game.get_units())[0].targets
    assert 'NO_ATTACKS_REMAINING' in asyncio.run(game.attack_unit(*request))
    assert [op for op, _ in conn.operations] == ['move', 'move']
    conn.lua.execute('turn=114;attacks=2;moves=3')
    monk, = asyncio.run(game.get_units())
    assert monk.unit_id == request[0] and monk.targets


def test_monk_cannot_spend_religion_affiliation_as_spread_charges():
    from test_unit_effect_confirmation import EffectConn

    conn = EffectConn('spread')
    install_monk(conn, 3)
    conn.lua.execute('u.spreads=GameInfo.Units[3].SpreadCharges')
    assert asyncio.run(GameState(conn).spread_religion(196608)).outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0
