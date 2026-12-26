"""Questing Knight lifespan in the live roster, using the offline Lua engine."""
import asyncio

from civ_api import narrate
from test_attack_mode_lua import CandidateAttackConn, state_for


def test_questing_knight_reports_current_lifespan_even_with_no_moves():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_QUESTING_KNIGHT'
unitInfo.RangedCombat=0; unitInfo.Range=0
UnitPropertyKeys={LifespanRemaining=42}
unit.GetProperty=function(self,key)
 if self==unit and key==UnitPropertyKeys.LifespanRemaining then return remaining end
end
moves=0
""")
    game = state_for(conn)
    for value, expected in ((3, 3), (2, 2), (0, 0), (None, None), (-1, None), (1.5, None), ('2', None)):
        conn.lua.globals().remaining = value
        unit, = asyncio.run(game.get_units())
        assert unit.lifespan_remaining == expected
        assert unit.action_charges is None and unit.build_charges == 0
        for compact in (False, True):
            report = narrate.narrate_units([unit], compact=compact)
            assert f"lifespan:{expected if expected is not None else 'unknown'}" in report
    conn.lua.execute("unit.GetProperty=function() error('unavailable') end")
    unit, = asyncio.run(game.get_units())
    assert unit.lifespan_remaining is None
    conn.lua.execute("UnitPropertyKeys=nil; unitInfo.UnitType='UNIT_KNIGHT'")
    assert 'lifespan' not in narrate.narrate_units(asyncio.run(game.get_units()))
    assert not conn.operations
