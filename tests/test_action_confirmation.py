"""Delayed engine observations at the GameState / FireTuner boundary."""
import asyncio
import re

import pytest

from civ_api import GameState
from civ_api import TurnSnapshot
from action_scope_support import DEFAULT_SCOPE, scope_rows, with_action_identity


pytestmark = pytest.mark.usefixtures('fast_action_confirmation')


class Engine:
    def __init__(self, writes=(), reads=()):
        self.writes = list(writes)
        self.reads = list(reads)
        self.submissions = []
        self.scope = DEFAULT_SCOPE
        self.fill_identity = True

    async def execute_write(self, code):
        if 'print("ACTION_SCOPE|' in code:
            return scope_rows(self.scope)
        if 'print("PRODUCTION|"' in code:
            return await self.execute_read(code)
        if 'local placement={token=' in code:
            self.production_token = re.search(r'local placement=\{token="([0-9a-f]+)"', code)[1]
        if 'print("POS|' in code:
            return await self.execute_read(code)
        self.submissions.append(code)
        value = self.writes.pop(0)
        if isinstance(value, Exception):
            raise value
        return with_action_identity(code, value, self.scope, fill_missing=self.fill_identity)

    async def execute_read(self, code):
        value = self.reads.pop(0)
        if value == ["PRODUCTION|$token"]:
            value = [f"PRODUCTION|{self.production_token}|3"]
        if isinstance(value, Exception):
            raise value
        return with_action_identity(code, value, self.scope, fill_missing=self.fill_identity)


async def no_dismiss():
    return ""


def test_found_city_waits_for_owned_city_without_resending():
    engine = Engine(writes=[["OK:FOUND_REQUESTED|19,17|unit:851968"]], reads=[["OK:NO_CITY", "FOUND_UNIT|851968|present"], ["CITY_EXISTS|owner:0|city:65536", "FOUND_UNIT|851968|absent"]])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    result = asyncio.run(state.found_city(0))
    assert result == "FOUNDED|19,17|unit:851968|city:65536|original_unit:absent"
    assert len(engine.submissions) == 1


def test_matching_hp_of_different_enemy_does_not_confirm_attack():
    engine = Engine(writes=[[], ["OK:RANGE_ATTACK|pre_hp:80/100|target_owner:63|target_id:123"], ["UNIT|UNIT_SCOUT|30/100|owner:63|id:456"], ConnectionError("lost")])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(2, 12, 20))
    assert state.pending_action_summary


@pytest.mark.parametrize("change", [None, "military", "same_origin", "no_movement", "wrong_tile", "busy", "missing_position", "ranged"])
def test_civilian_entry_requires_original_ack_and_actual_completed_movement(change):
    ack = "OK:MELEE_ATTACK|pre_hp:100/100|target_owner:2|target_id:123|attacks_before:1|civilian_entry:1|origin_x:11|origin_y:20|moves_before:4"
    observed = "ATTACKER|hp:100|moves:3|attacks:1|busy:false|x:12|y:20"
    if change == "military":
        ack = ack.replace("civilian_entry:1", "civilian_entry:0")
    elif change == "same_origin":
        ack = ack.replace("origin_x:11", "origin_x:12")
    elif change == "no_movement":
        observed = observed.replace("moves:3", "moves:4")
    elif change == "wrong_tile":
        observed = observed.replace("x:12", "x:11")
    elif change == "busy":
        observed = observed.replace("busy:false", "busy:true")
    elif change == "missing_position":
        observed = observed.replace("|x:12|y:20", "")
    elif change == "ranged":
        ack = ack.replace("MELEE_ATTACK", "RANGE_ATTACK")
    engine = Engine(writes=[[], [ack], [observed, "CORE_BUSY|false"], ConnectionError("lost")])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    result = asyncio.run(state.attack_unit(2, 12, 20))
    if change is None:
        assert "CIVILIAN_TILE_ENTERED" in result
        assert "Target fate unknown" in result
        assert state.pending_action_summary is None
    else:
        assert "OUTCOME_UNKNOWN" in result
        assert state.pending_action_summary
    assert sum("RequestOperation" in source for source in engine.submissions) == 1


def test_confirmation_in_another_world_does_not_clear_unknown():
    engine = Engine(writes=[["OK:PRODUCING|UNIT_SCOUT"]], reads=[["ACTION_IDENTITY|CIVILIZATION_ROME|11|1", "CONFIRMED|queue verified"], ConnectionError("lost")])
    state = GameState(engine)
    state._game_identity = ("sumeria", 719665280)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_city_production(65536, "UNIT", "UNIT_SCOUT"))
    assert state.pending_action_summary


def test_identity_refresh_does_not_clear_unknown_lifecycle_or_action():
    engine = Engine(writes=[["OK:PRODUCING|UNIT_SCOUT"], ["GAMESEED|CIVILIZATION_ROME|11"]], reads=[ConnectionError("lost")])
    state = GameState(engine)
    state._game_identity = ("sumeria", 719665280)
    asyncio.run(state.set_city_production(65536, "UNIT", "UNIT_SCOUT"))
    state._pending_load = True
    state._pending_save = True
    assert asyncio.run(state.get_game_identity()) == ("rome", 11)
    assert state.pending_action_summary
    assert state._pending_load and state._pending_save


def test_wrong_owner_city_does_not_confirm_founding():
    engine = Engine(writes=[["OK:FOUND_REQUESTED|19,17|unit:851968"]], reads=[["CITY_EXISTS|owner:1"], ConnectionError("lost")])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.found_city(0))
    assert state.pending_action_summary


def test_changed_combat_hp_does_not_bypass_busy_engine():
    engine = Engine(writes=[[], ["OK:RANGE_ATTACK|pre_hp:80/100|target_owner:63|target_id:123|attacks_before:1"], ["UNIT|UNIT_SCOUT|55/100|owner:63|id:123", "CORE_BUSY|true"], ["UNIT|UNIT_SCOUT|55/100|owner:63|id:123", "CORE_BUSY|false"]])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    assert "damage dealt:25" in asyncio.run(state.attack_unit(2, 12, 20))
    assert engine.writes == []


class SegmentEngine(Engine):
    """Native request record returned by the FireTuner boundary."""
    def __init__(self, observations=None):
        super().__init__(writes=[["OK:MOVING_TO|18,18|from:19,17"]])
        self.observations = observations or [{}]
        self.read_codes = []
        self.scope = ("CIVILIZATION_SUMERIA", 719665280, 54, 0)

    async def execute_read(self, code):
        import re
        self.read_codes.append(code)
        if not self.observations:
            raise ConnectionError("no further native observation")
        observation = self.observations.pop(0)
        if isinstance(observation, BaseException):
            raise observation
        token = re.search(r'token="([a-f0-9]+)"', self.submissions[0])
        token = token[1] if token else "missing-current-token"
        values = dict(token=token, owner="0", unit="851974", civ="CIVILIZATION_SUMERIA",
                      seed="719665280", turn="54", origin="19|17", target="18|18",
                      done="true", pos="19|18", busy="false", queued="18|18", step="2",
                      pos_id="851974", moves="1")
        values.update(observation)
        return [
            "ACTION_IDENTITY|CIVILIZATION_SUMERIA|719665280|54|0",
            f"POS|{values['pos']}|moves:{values['moves']}|movement_moves:1|zoc:false|busy:{values['busy']}|owner:0|id:{values['pos_id']}",
            f"MOVE_WITNESS|{values['token']}|{values['owner']}|{values['unit']}|{values['civ']}|{values['seed']}|{values['turn']}|{values['origin']}|{values['target']}|{values['done']}|rawCommand:177|rawData:9",
            f"QUEUED_TARGET|{values['queued']}",
            f"PATH_STEP|18|18|turn:{values['step']}",
        ]


def segment_state(engine):
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    state._game_identity = ("sumeria", 719665280)
    state._last_snapshot = TurnSnapshot(turn=54, units={}, cities={}, current_research="", current_civic="")
    return state


@pytest.mark.parametrize("change", [
    {"token": "old-token"}, {"owner": "1"}, {"unit": "917510"},
    {"pos_id": "917510"}, {"civ": "CIVILIZATION_ROME"}, {"seed": "11"},
    {"turn": "55"}, {"origin": "19|16"}, {"target": "17|18"},
    {"done": "false"}, {"busy": "true"}, {"busy": "unknown"},
    {"pos": "19|17"}, {"queued": "17|18"},
])
def test_segment_event_without_all_current_request_facts_keeps_movement_unknown(change):
    engine = SegmentEngine([change])
    state = segment_state(engine)
    result = asyncio.run(state.move_unit(6, 18, 18))
    assert "OUTCOME_UNKNOWN" in result
    assert "STOPPED_MID_PATH" not in result
    assert state.pending_action_summary
    assert sum("RequestOperation" in code for code in engine.submissions) == 1


def test_truncated_position_response_with_segment_witness_stays_unknown():
    class TruncatedEngine(SegmentEngine):
        async def execute_read(self, code):
            rows = await super().execute_read(code)
            return ["POS|19" if row.startswith("POS|") else row for row in rows]

    engine = TruncatedEngine()
    state = segment_state(engine)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.move_unit(6, 18, 18))
    assert state.pending_action_summary


def test_move_across_map_seam_reports_endpoints_without_cartesian_travel():
    engine = Engine(writes=[['OK:MOVING_TO|59,11|from:0,11']],
                    reads=[['POS|59|11|moves:0|movement_moves:0|zoc:false|busy:false']])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    result = asyncio.run(state.move_unit(0, 59, 11))
    assert 'from:0,11|now_at:59,11' in result
    assert 'dx:+59' not in result


@pytest.mark.parametrize('native,marker', [
    ('moves:0|movement_moves:0|zoc:false', 'moves exhausted'),
    ('moves:1|movement_moves:0|zoc:false', 'native movement exhausted'),
    ('moves:1|movement_moves:1|zoc:true', 'entered zone of control'),
])
def test_stopped_receipt_keeps_all_native_facts_once(native, marker):
    engine = Engine(writes=[['OK:MOVING_TO|22,9|from:22,11']],
                    reads=[[f'POS|22|10|{native}|busy:false']])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    result = asyncio.run(state.move_unit(0, 22, 9))
    assert f'STOPPED_MID_PATH ({marker})' in result
    for key in ('moves_remaining', 'movement_moves_remaining', 'zoc'):
        assert result.count(f'|{key}:') == 1
    assert len(engine.submissions) == 1 and not engine.reads


@pytest.mark.parametrize("rows", [
    ["OK:NO_CITY", "OK:CITY_EXISTS|owner:0"],
    ["OK:CITY_EXISTS|owner:0", "OK:CITY_EXISTS|owner:1"],
    ["diagnostic: expected CITY_EXISTS|owner:0 but lookup failed"],
])
def test_founding_observation_must_unambiguously_identify_our_city(rows):
    engine = Engine(writes=[["OK:FOUND_REQUESTED|19,17|unit:851968"]], reads=[rows, ConnectionError("no further observation")])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss
    result = asyncio.run(state.found_city(0))
    assert result.outcome["status"] == "unknown"
    assert len(engine.submissions) == 1
