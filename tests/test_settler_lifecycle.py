"""Offline founding lifecycle through the Lua/native boundary."""
import asyncio
import pytest
from civ_api import GameState
from test_action_lua_execution import MovementConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class FoundingConn(MovementConn):
    def __init__(self, effect="complete", *, existing=False):
        super().__init__()
        self.lose_observation = False
        self.lua.globals().effect = effect
        self.lua.globals().city_exists = existing
        self.lua.execute('''
present=true;city_x=x;city_y=y;city_owner=0
OperationResultsTypes={ALL=1}
UnitOperationTypes.FOUND_CITY=10
GameInfo.Units[1]={UnitType="UNIT_SETTLER",FoundCity=true}
local city={GetID=function() return 65536 end,GetX=function() return city_x end,
 GetY=function() return city_y end,GetOwner=function() return city_owner end}
Players[0].GetCities=function() return {Members=function() return ipairs(city_exists and {city} or {}) end} end
UnitManager.GetUnit=function() return present and unit or nil end
Players[0].GetUnits=function() return {FindID=function() return present and unit or nil end} end
local getPlot=Map.GetPlot
Map.GetPlot=function(px,py)
 local plot=getPlot(px,py)
 plot.IsCity=function() return city_exists end
 plot.GetOwner=function() return city_exists and city_owner or -1 end
 return plot
end
UnitManager.RequestOperation=function()
 submissions=submissions+1
 if effect=="complete" then city_exists=true;present=false
 elseif effect=="city_only" then city_exists=true
 elseif effect=="unit_only" then present=false end
end
''')

    async def execute_write(self, code):
        from civ_api import LuaError
        from lupa.lua51 import LuaError as NativeLuaError
        self.rows.clear()
        try:
            self.lua.execute(code)
        except NativeLuaError as exc:
            raise LuaError(str(exc)) from exc
        return [row for row in self.rows if row != "---END---"]

    execute_read = execute_write


def found(conn, unit_id=851974):
    state = GameState(conn)
    async def dismiss(): return ""
    state.dismiss_popup = dismiss
    return state, asyncio.run(state.found_city(unit_id))


def test_founding_request_returning_false_cannot_confirm_an_apparent_effect():
    conn = FoundingConn()
    conn.lua.execute("""
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...) request(...);return false end
""")
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.found_city(851974))
    assert conn.lua.globals().submissions == 1


def test_city_without_original_settler_absence_cannot_confirm_founding():
    conn = FoundingConn("city_only")
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert state.pending_action_summary
    assert conn.lua.globals().submissions == 1


def test_existing_city_is_not_founding_evidence_and_does_not_submit():
    conn = FoundingConn(existing=True)
    state, result = found(conn)
    assert conn.lua.globals().submissions == 0
    assert result.outcome["status"] == "not_submitted"
    assert state.pending_action_summary is None


@pytest.mark.parametrize("unit_id", [6, 851974])
def test_complete_founding_returns_both_exact_unit_and_city_identity(unit_id):
    conn = FoundingConn()
    state, result = found(conn, unit_id)
    assert result.outcome["status"] == "confirmed"
    assert result == "FOUNDED|19,17|unit:851974|city:65536|original_unit:absent"
    assert state.pending_action_summary is None
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("effect", ["none", "unit_only"])
def test_missing_city_never_turns_a_request_or_unit_disappearance_into_success(effect):
    conn = FoundingConn(effect)
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert state.pending_action_summary
    assert "FOUNDED|" not in result
    assert conn.lua.globals().submissions == 1


def test_delayed_city_creation_confirms_original_request_without_resubmitting():
    conn = FoundingConn("none")
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    conn.lua.execute("city_exists=true;present=false")
    result = asyncio.run(state.found_city(851974))
    assert result.outcome["status"] == "confirmed"
    assert state.pending_action_summary is None
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("change", ["turn=55", "seed=99"])
def test_new_turn_or_world_cannot_finish_an_old_founding_request(change):
    conn = FoundingConn("none")
    state, _ = found(conn)
    conn.lua.execute("city_exists=true;present=false;" + change)
    result = asyncio.run(state.found_city(851974))
    assert result.outcome["status"] == "unknown"
    assert state.pending_action_summary
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("change,code", [
    ("present=false", "UNIT_NOT_FOUND"),
    ("unit.GetID=function() return 917510 end", "UNIT_ID_CHANGED"),
    ("Map.GetPlot=function() return nil end", "FOUND_ELIGIBILITY_UNKNOWN"),
])
def test_missing_replaced_or_unreadable_actor_never_submits(change, code):
    conn = FoundingConn()
    conn.lua.execute(change)
    state, result = found(conn)
    assert result.outcome["status"] == "not_submitted"
    assert result.outcome["code"] == code
    assert state.pending_action_summary is None
    assert conn.lua.globals().submissions == 0


def test_native_creation_returns_false_without_effect_is_unknown_not_failed():
    conn = FoundingConn("none")
    conn.lua.execute("UnitManager.RequestOperation=function() submissions=submissions+1;return false end")
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert state.pending_action_summary
    assert conn.lua.globals().submissions == 1


def test_missing_readback_does_not_report_creation_failure_or_resend():
    conn = FoundingConn()
    async def lost_read(code): raise ConnectionError("readback lost")
    conn.execute_read = lost_read
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert "FOUNDED|" not in result
    assert asyncio.run(state.found_city(851974)).outcome["status"] == "unknown"
    assert conn.lua.globals().submissions == 1


def test_lost_submission_ack_does_not_invent_a_city_or_repeat_the_request():
    class LostAck(FoundingConn):
        async def execute_write(self, code):
            result = await super().execute_write(code)
            if "UnitManager.RequestOperation(unit,UnitOperationTypes.FOUND_CITY)" in code:
                raise ConnectionError("lost request acknowledgement")
            return result
    conn = LostAck()
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert asyncio.run(state.found_city(851974)).outcome["status"] == "unknown"
    assert conn.lua.globals().submissions == 1


def test_reused_unit_slot_does_not_confuse_the_replacement_with_original_settler():
    conn = FoundingConn("city_only")
    conn.lua.execute('''local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 request(...);unit.GetID=function() return 917510 end
end''')
    state, result = found(conn)
    assert result.outcome["status"] == "confirmed"
    assert "unit:851974" in result and "original_unit:absent" in result
    assert state.pending_action_summary is None


@pytest.mark.parametrize("rows", [
    ["CITY_EXISTS|owner:0|city:65536"],
    ["CITY_EXISTS|owner:0|city:65536", "FOUND_UNIT|851974|present"],
    ["CITY_EXISTS|owner:0|city:65536", "FOUND_UNIT|917510|absent"],
    ["CITY_EXISTS|owner:0|city:65536", "FOUND_UNIT|851974|absent", "FOUND_UNIT|851974|present"],
    ["CITY_EXISTS|owner:1|city:65536", "FOUND_UNIT|851974|absent"],
    ["CITY_EXISTS|owner:0", "FOUND_UNIT|851974|absent"],
    ["NO_CITY", "FOUND_UNIT|851974|absent"],
    ["CITY_EXISTS|owner:0|city:65536", "NO_CITY", "FOUND_UNIT|851974|absent"],
])
def test_incomplete_or_conflicting_dual_readback_stays_unknown(rows):
    from action_scope_support import with_action_identity
    conn = FoundingConn()
    async def read(code):
        return with_action_identity(code, rows, ("CIVILIZATION_SUMERIA", 719665280, 54, 0))
    conn.execute_read = read
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert state.pending_action_summary
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("change", ["city_x=20", "city_owner=1"])
def test_city_must_be_ours_and_at_the_original_foundation_tile(change):
    conn = FoundingConn()
    conn.lua.execute(change)
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert state.pending_action_summary
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("value", ["nil", "0/0", "-1", "\"851974\""])
def test_unreadable_original_unit_identity_cannot_masquerade_as_absence(value):
    conn = FoundingConn("city_only")
    conn.lua.execute('''local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 request(...);unit.GetID=function() return ''' + value + ''' end
end''')
    state, result = found(conn)
    assert result.outcome["status"] == "unknown"
    assert state.pending_action_summary
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("requested,other", [(851974, 917510), (6, 851975)])
def test_founding_cannot_accept_another_units_receipt(requested, other):
    conn = FoundingConn()
    write = conn.execute_write

    async def swapped(code):
        return [r.replace("|unit:851974", f"|unit:{other}") for r in await write(code)]

    conn.execute_write = swapped
    state, result = found(conn, requested)
    assert result.outcome["status"] == "unknown"
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.found_city(requested))
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("cause", ["captured", "absent", "conflict", "replaced", "present"])
def test_interturn_settler_loss_requires_a_matching_capture(cause):
    from test_game_state import _snap, _unit

    settler = _unit(851974, name="Settler", x=19, y=17)
    settler.unit_type = "UNIT_SETTLER"
    before = _snap(turn=54, units={settler.unit_id: settler})
    if cause != "absent":
        before.captured_after = {917510 if cause == "replaced" else settler.unit_id: 63}
    if cause == "conflict":
        before.combat_deaths_after = [settler.unit_id]
    after = _snap(turn=55, units=before.units if cause == "present" else {})
    events = GameState._diff_snapshots(before, after)
    if cause == "present":
        assert not events
    else:
        event, = events
        assert "UNIT_SETTLER, id:851974" in event.message
        assert ("Barbarians captured" if cause == "captured" else "cause unknown") in event.message


@pytest.mark.parametrize("delayed,off_map,owner,confirmed", [
    (True, True, 0, True), (False, True, 0, False), (True, False, 0, False), (True, True, 1, False)
])
def test_founder_retained_by_gamecore_requires_delayed_death_and_both_off_map_coordinates(delayed, off_map, owner, confirmed):
    conn = FoundingConn("city_only")
    conn.lua.globals().delayed = delayed
    conn.lua.globals().offMap = off_map
    conn.lua.globals().owner = owner
    conn.lua.execute("""
unit.IsDelayedDeath=function()return delayed end
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 request(...)
 unit.GetX=function()return -9999 end
 unit.GetY=function()return offMap and -9999 or 17 end
 unit.GetOwner=function()return owner end
end
""")
    state, result = found(conn)
    assert ("original_unit:delayed_death_off_map" in result) == confirmed
    assert (result.outcome["status"] == "confirmed") == confirmed
    assert bool(state.pending_action_summary) != confirmed
    assert conn.lua.globals().submissions == 1
