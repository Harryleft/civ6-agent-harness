"""Embarkation is a native observation, independent of terrain and movement advice."""
import asyncio

import pytest

from civ_api import GameState, narrate
from test_unit_upgrade_hint import UpgradeHintConn


@pytest.mark.parametrize("kind", ["UNIT_HELICOPTER", "UNIT_WARRIOR"])
def test_embarkation_is_current_and_unreadable_is_not_false(kind):
    conn = UpgradeHintConn("""
GameInfo.Units[21].Domain='DOMAIN_LAND'
allowed=false
unit.IsEmbarked=function() return aboard end
""")
    conn.lua.globals().GameInfo.Units[21].UnitType = kind
    game = GameState(conn)
    for value, expected in ((False, False), (True, True), (1, None), (None, None)):
        conn.lua.globals().aboard = value
        unit, = asyncio.run(game.get_units())
        assert unit.embarked is expected and unit.unit_type == kind
        for compact in (True, False):
            text = narrate.narrate_units([unit], compact=compact)
            if kind == "UNIT_HELICOPTER" or value is True:
                label = "unknown" if expected is None else str(expected).lower()
                assert "embarked:" + label in text
            else:
                assert "embarked:" not in text
    assert conn.lua.eval("requests") == 0
