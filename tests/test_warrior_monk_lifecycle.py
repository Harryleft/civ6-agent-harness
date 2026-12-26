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
