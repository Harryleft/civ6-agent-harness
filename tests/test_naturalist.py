"""Naturalist lifecycle against real Lua with isolated native APIs, never a game."""
import asyncio
import pytest
from civ_api import GameState, narrate
from test_unit_upgrade_hint import UpgradeHintConn


def test_naturalist_native_park_charges_are_visible_separate_from_builder_charges():
    conn = UpgradeHintConn('''
GameInfo.Units[21]={UnitType='UNIT_NATURALIST',ParkCharges=1}
remaining=1;unit.GetParkCharges=function() return remaining end
''')
    state = GameState(conn)
    unit = asyncio.run(state.get_units())[0]
    assert unit.action_charges == 1 and unit.build_charges == 0
    assert 'park charges:1' in narrate.narrate_units([unit])
    conn.lua.execute('remaining=0')
    assert asyncio.run(state.get_units())[0].action_charges == 0
    conn.lua.execute('unit.GetParkCharges=function() error("unknown") end')
    assert asyncio.run(state.get_units())[0].action_charges is None


def test_actor_appearance_and_next_turn_charge_readback_are_fresh():
    conn = UpgradeHintConn('''
GameInfo.Units[21]={UnitType='UNIT_NATURALIST',ParkCharges=1}
turn=41;remaining=1;unit.GetParkCharges=function() return remaining end
''')
    state = GameState(conn)
    assert asyncio.run(state.get_units())[0].action_charges == 1
    conn.lua.execute('turn=42;remaining=0')
    assert asyncio.run(state.get_units())[0].action_charges == 0
    conn.lua.execute('Players[0].GetUnits=function()return {Members=function()return pairs({})end}end')
    assert asyncio.run(state.get_units()) == []
