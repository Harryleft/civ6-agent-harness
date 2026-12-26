"""Guru observations and effects execute production Lua against an offline engine."""
import asyncio
import pytest
from civ_api import GameState, server
from test_server import make_ctx
from test_unit_upgrade_hint import UpgradeHintConn


def test_guru_roster_keeps_current_heal_charges_separate_and_visible_at_zero():
    conn = UpgradeHintConn("""
GameInfo.Units[21].UnitType='UNIT_GURU'
remaining=3
unit.GetReligiousHealCharges=function() return remaining end
""")
    state = GameState(conn)
    for count in (3, 2, 0):
        conn.lua.globals().remaining = count
        unit, = asyncio.run(state.get_units())
        assert unit.religious_heal_charges == count
        assert unit.build_charges == 0 and unit.action_charges is None
        assert f'religious heal charges:{count}' in asyncio.run(server.get_units(make_ctx(game=state)))
    conn.lua.execute('unit.GetReligiousHealCharges=function() error("unavailable") end')
    assert asyncio.run(state.get_units())[0].religious_heal_charges is None
    assert 'religious heal charges:unknown' in asyncio.run(server.get_units(make_ctx(game=state)))


@pytest.mark.parametrize('remaining', [2, 0, None])
def test_defense_report_distinguishes_guru_healing_and_spreading_counts(remaining):
    from test_religion_defense import DefenseConn, query
    conn = DefenseConn()
    conn.lua.execute('''
GameInfo.Units[3]={UnitType='UNIT_GURU',TrackReligion=true,ReligiousStrength=90}
guru=makeUnit(196609,0,3,35,26);guru.charges=0
ownUnits[#ownUnits+1]=guru
heals=2;guru.GetReligiousHealCharges=function()return heals end
''')
    conn.lua.globals().heals = remaining
    result = query(conn)
    guru_line, = [line for line in result.splitlines() if 'type=UNIT_GURU' in line]
    assert 'spread_charges=0' in guru_line
    assert f'religious_heal_charges={remaining if remaining is not None else "unknown"}' in guru_line
    assert conn.lua.eval('mutations') == 0
