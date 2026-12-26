"""Submission scope is fresh native evidence, independent of report snapshots."""
import asyncio
import re

import pytest

from civ_api import GameState
from civ_api import TurnSnapshot


class ScopeEngine:
    def __init__(self):
        self.scope = ("CIVILIZATION_SUMERIA", 719665280, 68, 0)
        self.before_dispatch = None
        self.scope_rows = None
        self.ack_error = None
        self.ack_rows = None
        self.confirm_error = None
        self.operations = []
        self.probes = 0
        self.wires = []

    async def execute_write(self, code):
        self.wires.append(code)
        if 'print("ACTION_SCOPE|' in code:
            self.probes += 1
            if isinstance(self.scope_rows, BaseException):
                raise self.scope_rows
            return self.scope_rows if self.scope_rows is not None else ["ACTION_SCOPE|" + "|".join(map(str, self.scope))]
        if "ACTION_IDENTITY|" in code:
            return await self.execute_read(code)
        if "RequestOperation" not in code and "RequestCommand" not in code:
            return []  # Native combat preview, if requested.
        if self.before_dispatch:
            self.scope = self.before_dispatch
        # Model the native guard contract, rather than reusing Python internals.
        guard = re.search(r'-- ACTION_SUBMIT_SCOPE\|([^\n]+)', code)
        if guard and guard[1] != "|".join(map(str, self.scope)):
            return ["ERR:ACTION_SCOPE_NO_SUBMIT|Native action scope changed or unavailable"]
        self.operations.append(code)
        if self.ack_error:
            raise self.ack_error
        if self.ack_rows is not None:
            return self.ack_rows
        if "CityManager.RequestOperation" in code and "UnitOperationTypes" not in code:
            return ["OK:PRODUCING|UNIT_TRADER"]
        if "UnitOperationTypes.FOUND_CITY" in code:
            return ["OK:FOUND_REQUESTED|19,17|unit:851974"]
        if "OK:MOVING_TO|" in code:
            return ["OK:MOVING_TO|18,18|from:19,17"]
        attack = "CITY_RANGE_ATTACK" if "CityManager.RequestCommand" in code else "RANGE_ATTACK"
        return [f"OK:{attack}|pre_hp:80/100|target_owner:63|target_id:123|attacks_before:1"]

    async def execute_read(self, code):
        if self.confirm_error:
            raise self.confirm_error
        identity = "ACTION_IDENTITY|" + "|".join(map(str, self.scope))
        return [identity, "CONFIRMED|queue verified", f"CITY_EXISTS|owner:{self.scope[3]}|city:65536",
                "FOUND_UNIT|851974|absent", "POS|18|18|moves:1|busy:false", "UNIT|UNIT_SCOUT|55/100|owner:63|id:123", "CORE_BUSY|false"]


def current_state(engine):
    state = GameState(engine)
    state._game_identity = ("sumeria", 719665280)
    state._last_snapshot = TurnSnapshot(67, {}, {}, "", "")
    async def no_dismiss():
        return ""
    state.dismiss_popup = no_dismiss
    return state


def invoke(state, action):
    return {"production": lambda: state.set_city_production(65536, "UNIT", "UNIT_TRADER"),
            "move": lambda: state.move_unit(6, 18, 18),
            "found": lambda: state.found_city(6),
            "unit_attack": lambda: state.attack_unit(6, 18, 18),
            "city_attack": lambda: state.city_attack(65536, 18, 18)}[action]()


@pytest.mark.parametrize("rows", [[], ["ACTION_SCOPE|truncated"],
    ["ACTION_SCOPE|CIVILIZATION_SUMERIA|719665280|68|0"] * 2,
    ["ACTION_SCOPE|CIVILIZATION_SUMERIA|719665280|nan|0"],
    ["ACTION_SCOPE|CIVILIZATION_SUMERIA|719665280|68|-1"],
    ["ACTION_SCOPE|CIVILIZATION_ROME|11|68|0"], ConnectionError("scope lost")])
def test_unknown_or_changed_submission_source_does_not_execute(rows):
    engine = ScopeEngine()
    engine.scope_rows = rows
    state = current_state(engine)
    assert "ACTION_SCOPE_UNAVAILABLE" in asyncio.run(invoke(state, "production"))
    assert not engine.operations
    assert state.pending_action_summary is None
