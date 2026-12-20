"""GN295–311. A city shot can hold the turn without a native blocking enum."""
import asyncio

import pytest

from civ_api import lua, observe_end_turn_blocking
from test_notification_details import NotificationConn


@pytest.mark.parametrize("preference,allowed,dismissed,expected", [
    ("true", "true", "false", True), ("true", "true", "true", False),
    ("true", "false", "false", False), ("false", "true", "false", False),
    ("nil", "true", "false", None), ("true", "1", "false", None),
    ("false", "nil", "false", False),
])
def test_city_attack_notice_uses_the_same_tactical_gate_as_end_turn(preference, allowed, dismissed, expected):
    conn = NotificationConn()
    conn.lua.execute(f"""
NotificationTypes={{CITY_RANGE_ATTACK=15}}
EndTurnBlockingTypes={{NO_ENDTURN_BLOCKING=0}}
entry.GetTypeName=function() return "NOTIFICATION_CITY_RANGE_ATTACK" end
entry.GetEndTurnBlocking=function() return 0 end
entry.GetMessage=function() return "City attack" end
entry.IsDismissed=function() return {dismissed} end
NotificationManager.FindType=function(kind,owner) assert(kind==15 and owner==0);return entry end
UserConfiguration={{IsCityRangeAttackTurnBlocking=function() return {preference} end}}
Game.IsAllowTacticalCommands=function(owner) assert(owner==0);return {allowed} end
""")
    lines = asyncio.run(conn.execute_write(lua.build_end_turn_blocking_query()))
    blockers = observe_end_turn_blocking(lines[:-1])
    notices = lua.observe_notifications_response(asyncio.run(conn.execute_write(lua.build_notifications_query())))
    if expected is None:
        assert not blockers.complete and not notices.complete
        return
    assert blockers.require_complete() == ([("CITY_RANGE_ATTACK", "City attack")] if expected else [])
    if dismissed == "true":
        assert notices.require_complete() == []
    else:
        entry, = notices.require_complete()
        assert entry.is_action_required is expected
        assert entry.resolution_hint == ("city list" if expected else None)
