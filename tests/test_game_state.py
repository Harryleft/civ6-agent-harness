"""Unit tests for `civ_mcp.game_state.GameState`.

GameState is the high-level API layer: it wraps a GameConnection (the seam,
replaced here by a scripted `FakeConn`), drives Lua builders, and adds the
behaviours that make the tools trustworthy — position/combat follow-ups,
silent-failure verification (research, civic, production policies, governor
promotions, envoy tokens), game-identity cache invalidation, snapshot diffing,
turn reporting, and session reset after save loading.

The fake connection is scripted with (kind, lines) pairs consumed in call
order; "kind" ("read" = GameCore, "write" = InGame) is asserted on every call,
so tests also pin *which Lua state* each operation runs in. An entry whose
payload is an exception instance is raised instead of returned.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from civ_api import game_lifecycle
from action_scope_support import scope_rows, with_action_identity
from civ_api import lua as lq
from civ_api import _extract_city_defense, _extract_post_hp, _extract_pre_hp, _format_attack_followup
from civ_api import GameState, _action_result
from test_cities_json_wire import city_row as _json_city_row
from test_units_json_wire import unit_row as _json_unit_row

run = asyncio.run


def _json_frame(prefix, *rows):
    payload = json.dumps({"schema_version": 1, "rows": list(rows)}, separators=(",", ":"))
    return [f"{prefix}|{payload}"]


def _game_active():
    return _json_frame("GAME_OVER", ["GAME_ACTIVE"])


class FakeConn:
    """Scripted GameConnection stand-in.

    `script` entries are ("read"|"write", lines). The kind is asserted against
    the actual call (read = execute_read / GameCore, write = execute_write /
    InGame); a payload that is an exception instance is raised. Any call
    beyond the script raises AssertionError, so a test also proves no
    unexpected round-trip happened.
    """

    def __init__(self, script=()):
        self._script = list(script)
        self.calls: list[tuple[str, str]] = []

    async def execute_read(self, lua):
        return self._next("read", lua)

    async def execute_write(self, lua):
        return self._next("write", lua)

    def _next(self, kind, lua):
        if 'print("ACTION_SCOPE|' in lua:
            return scope_rows()
        self.calls.append((kind, lua))
        assert self._script, f"unexpected {kind} call: {lua[:100]}"
        expected, payload = self._script.pop(0)
        assert kind == expected, f"expected {expected}, got {kind}: {lua[:100]}"
        if isinstance(payload, Exception):
            raise payload
        return with_action_identity(lua, payload)

    @property
    def exhausted(self) -> bool:
        return not self._script


async def _instant_sleep(_seconds):
    """asyncio.sleep replacement: return immediately (does not yield)."""
    return None


def _gs(script=()) -> tuple[GameState, FakeConn]:
    conn = FakeConn(script)
    return GameState(conn), conn


async def _no_dismiss():
    return ""


# ---------------------------------------------------------------------------
# _action_result
# ---------------------------------------------------------------------------


class TestActionResult:
    """The OK:/ERR: scanner every action funnels through.

    LuaEvent callbacks can inject spurious output before the real result, so
    the contract is "first prefixed line wins", not "first line wins".
    """

    def test_empty_response_has_a_distinct_message(self):
        assert "OUTCOME_UNKNOWN" in _action_result([])


# ---------------------------------------------------------------------------
# Combat follow-up helpers
# ---------------------------------------------------------------------------


class TestAttackFollowupHelpers:
    """Pure helpers that turn the post-combat GameCore read into text.

    The load-bearing rule: units owned by the attacker must never be misread
    as the defender (after a melee kill the attacker stands on the target tile).
    """


    def test_format_tolerates_unit_lines_without_an_owner_field(self):
        assert _format_attack_followup(["UNIT|UNIT_WARRIOR|80/100"]) == (
            "UNIT_WARRIOR 80/100"
        )

    def test_format_includes_city_defenses(self):
        lines = ["CITY_DEF|wall:74/100|garrison:197/200"]
        out = _format_attack_followup(lines)
        assert "Walls 74/100" in out
        assert "City garrison 197/200" in out

    def test_extract_pre_hp_melee_format(self):
        assert _extract_pre_hp("MELEE_ATTACK|t|enemy HP:100 -> 80/100") == 100

    def test_extract_pre_hp_absent(self):
        assert _extract_pre_hp("MELEE_ATTACK|t|no hp info") is None

    def test_extract_post_hp_returns_none_when_only_friendlies_remain(self):
        lines = ["UNIT|UNIT_WARRIOR|90/100|owner:0"]
        assert _extract_post_hp(lines, attacker_owner=0) is None


# ---------------------------------------------------------------------------
# Game identity and cache invalidation
# ---------------------------------------------------------------------------


class TestGetGameIdentity:
    """get_game_identity re-queries every call and resets all per-game caches
    when the (civ, seed) pair changes — loading a different save must not
    leak the previous game's snapshots, pending requests or previous turn counters."""


    def test_unparseable_response_returns_unknown_without_caching(self):
        """Pins current behaviour: a response with no GAMESEED line yields
        ("unknown", 0) and leaves _game_identity unset — so the next call
        re-queries instead of caching a bogus identity."""
        gs, _ = _gs([("write", ["garbage", "lines"])])

        async def go():
            return await gs.get_game_identity()

        assert run(go()) == ("unknown", 0)
        assert gs._game_identity is None


# ---------------------------------------------------------------------------
# get_game_overview snapshot bootstrap
# ---------------------------------------------------------------------------


def _overview_response(turn=12, player_id=0, num_cities=1, *extra_rows):
    return _json_frame(
        "OVERVIEW_JSON",
        ["OVERVIEW", turn, player_id, "Rome", "Trajan", 100.0, 5.0, 3.0, 2.0,
         10.0, "Pottery", "Code of Laws", num_cities, 1, 45, 0, 0, 0, 0.0, 0.0],
        *extra_rows,
    )


def _unit_row():
    row = _json_unit_row()
    row[1:22] = [
        65536, 0, "Warrior", "UNIT_WARRIOR", 10, 20, 2.0, 2.0, 100, 100,
        0, 0, 0, [], False, False, "", 0, [], "", None,
    ]
    return row


def _city_row():
    row = _json_city_row(123, "Capital")
    row[3:17] = [
        10, 20, 2, 4.0, 3.0, 2.0, 1.0, 1.0, 0.5, 6.0, 1, 5,
        "BUILDING_MONUMENT", 3,
    ]
    row[24] = ["DISTRICT_CAMPUS@11,20"]  # Match this capital's completion evidence.
    row[32] = []  # The shared fixture assumes a damaged granary, absent from this capital.
    return row


def _cities_response(*extra_rows):
    return _json_frame("CITY_JSON", _city_row(), *extra_rows, ["CITY_COUNT", 1])


_OVERVIEW_LINE = _overview_response()
_UNIT_LINE = _json_frame("UNITS_JSON", _unit_row())
_CITY_LINE = _cities_response()
_STOCKPILE_LINE = _json_frame("STOCKPILE_JSON", ["STOCKPILE", "IRON", 10, 50, 2, 0, 0, 0])


class TestGetGameOverviewBootstrap:
    """The first overview call captures the baseline TurnSnapshot that the
    next end_turn diffs against. A failed bootstrap must never lose the
    overview itself."""


    @pytest.mark.parametrize(("lines", "message"), [
        ([], "Expected one OVERVIEW_JSON JSON frame"),
        (_json_frame("OVERVIEW_JSON"), "Empty overview"),
    ])
    def test_missing_or_empty_overview_cannot_confirm_a_loaded_game(self, lines, message):
        gs, _ = _gs([("write", lines)])
        with pytest.raises(ValueError, match=message):
            run(gs.get_game_overview())

    @pytest.mark.parametrize("failed_query", ["units", "cities", "stockpiles"])
    def test_required_snapshot_never_uses_cached_or_partial_load_evidence(self, failed_query):
        script = [("write", _OVERVIEW_LINE)]
        for query, lines in [("units", _UNIT_LINE), ("cities", _CITY_LINE),
                             ("stockpiles", _STOCKPILE_LINE)]:
            script.append(("write", ValueError(f"{query} unavailable") if query == failed_query else lines))
            if query == failed_query:
                break
        gs, conn = _gs(script)
        gs._last_snapshot = object()

        with pytest.raises(ValueError, match=f"{failed_query} unavailable"):
            run(gs.get_game_overview(require_snapshot=True))
        assert conn.exhausted


class TestReadOnlyCityFacts:
    @pytest.mark.parametrize("city_rows", [
        _json_frame("CITY_JSON", _city_row()[:-1], ["CITY_COUNT", 1]),
        [],
        _json_frame("CITY_JSON", ["CITY_COUNT", 0]),
        _json_frame("CITY_JSON", _city_row(), _city_row(), ["CITY_COUNT", 2]),
    ])
    def test_turn_snapshot_rejects_incomplete_or_duplicate_city_census(self, city_rows):
        gs, _ = _gs([("write", _UNIT_LINE), ("write", city_rows), ("write", [])])
        overview = lq.parse_overview_response(_OVERVIEW_LINE)
        overview.num_cities = 1

        with pytest.raises(ValueError, match="City"):
            run(gs._take_snapshot(overview))

    def test_snapshot_preserves_observed_city_completion_facts(self):
        gs, _ = _gs([
            ("write", _OVERVIEW_LINE), ("write", _UNIT_LINE),
            ("write", _cities_response(
                ["CITYBLDG", 123, ["PALACE", "MONUMENT"]],
                ["CITYFACTS", 123, 0, "CIVILIZATION_ROME", 42, ["DISTRICT_CAMPUS@11,20"]],
            )),
            ("write", []),
        ])
        run(gs.get_game_overview())
        city = gs._last_snapshot.cities[123]
        assert (city.x, city.y) == (10, 20)
        assert city.owner_id == 0
        assert city.game_identity == ("rome", 42)
        assert city.buildings == ["BUILDING_PALACE", "BUILDING_MONUMENT"]
        assert city.completed_districts == ["DISTRICT_CAMPUS@11,20"]

    def test_partial_city_facts_do_not_turn_into_completion_evidence(self):
        gs, _ = _gs([
            ("write", _OVERVIEW_LINE), ("write", _UNIT_LINE),
            ("write", _cities_response(
                ["CITYFACTS", 123, 0, "CIVILIZATION_ROME", None, []],
                ["CITYFACTS", 123, 0, "CIVILIZATION_ROME"],
            )),
            ("write", []),
        ])
        run(gs.get_game_overview())
        city = gs._last_snapshot.cities[123]
        assert city.game_identity is None
        assert city.buildings is None
        assert city.completed_districts is None


# ---------------------------------------------------------------------------
# _diff_snapshots
# ---------------------------------------------------------------------------


def _unit(uid, hp=100, name="Warrior", x=1, y=2):
    return lq.UnitInfo(
        unit_id=uid,
        unit_index=uid % 65536,
        name=name,
        unit_type="UNIT_WARRIOR",
        x=x,
        y=y,
        moves_remaining=2.0,
        max_moves=2.0,
        health=hp,
        max_health=100,
    )


def _city(cid, pop=2, building="NONE", name="Capital", **facts):
    return lq.CitySnapshot(
        city_id=cid, name=name, population=pop, currently_building=building, **facts
    )


def _snap(turn=1, units=None, cities=None, research="None", civic="None", stock=None):
    return lq.TurnSnapshot(
        turn=turn,
        units=units or {},
        cities=cities or {},
        current_research=research,
        current_civic=civic,
        stockpiles=stock or [],
    )


class TestDiffSnapshots:
    """The end_turn event stream is only as good as this diff: missing units and
    city losses are critical (1), damage/finished builds/research important
    (2), heals/growth/new units informational (3), and the report is sorted
    by that priority."""

    diff = staticmethod(GameState._diff_snapshots)


    def test_damaged_and_healed_units(self):
        before = _snap(units={1: _unit(1, hp=100), 2: _unit(2, hp=50)})
        after = _snap(units={1: _unit(1, hp=70), 2: _unit(2, hp=80)})
        events = self.diff(before, after)
        by_priority = {e.priority: e.message for e in events}
        assert "took 30 damage" in by_priority[2]
        assert "healed 30 HP" in by_priority[3]

    def test_spy_returning_from_transit_only_establishes_presence(self):
        spy = _unit(1507339, name="Ahmose", x=59, y=11)
        spy.unit_type = "UNIT_SPY"
        event, = self.diff(_snap(turn=210), _snap(turn=211, units={spy.unit_id: spy}))
        assert "New unit" not in event.message
        assert "Ahmose (UNIT_SPY, id:1507339) at (59,11)" in event.message

    def test_trader_plunder_needs_a_missing_unit_and_consistent_cause(self):
        trader = _unit(983040, name="Trader", x=13, y=8)
        trader.unit_type = "UNIT_TRADER"
        before = _snap(units={trader.unit_id: trader})
        before.plundered_after = [trader.unit_id]
        assert self.diff(before, before) == []
        event, = self.diff(before, _snap(turn=2))
        assert "plundered" in event.message and "983040" in event.message
        before.captured_after = {trader.unit_id: 63}
        event, = self.diff(before, _snap(turn=2))
        assert "cause unknown" in event.message

    def test_combat_death_requires_absence_and_uncontested_evidence(self):
        ranger = _unit(393221, name="Ranger", x=24, y=29)
        ranger.unit_type = "UNIT_RANGER"
        before = _snap(units={ranger.unit_id: ranger})
        before.combat_deaths_after = [ranger.unit_id]
        assert self.diff(before, before) == []
        event, = self.diff(before, _snap(turn=2))
        assert "UNIT_RANGER, id:393221) was killed in combat" in event.message
        before.captured_after = {ranger.unit_id: 63}
        event, = self.diff(before, _snap(turn=2))
        assert "cause unknown" in event.message

    def test_unknown_loss_identifies_the_missing_unit_among_identical_units(self):
        missing = _unit(851968, name="Pike and Shot", x=43, y=6)
        other = _unit(1048577, name="Pike and Shot", x=36, y=11)
        missing.unit_type = other.unit_type = "UNIT_PIKE_AND_SHOT"
        before = _snap(units={u.unit_id: u for u in (missing, other)})
        event, = self.diff(before, _snap(turn=2, units={other.unit_id: other}))
        assert "UNIT_PIKE_AND_SHOT, id:851968" in event.message
        assert "cause unknown" in event.message

    def test_lost_city_is_critical(self):
        events = self.diff(_snap(cities={5: _city(5)}), _snap())
        assert events[0].priority == 1
        assert "City Capital was lost!" in events[0].message

    def test_city_growth_and_new_city(self):
        facts = dict(x=10, y=20, owner_id=0, game_identity=("rome", 42))
        before = _snap(cities={5: _city(5, pop=2, **facts)})
        after = _snap(cities={5: _city(5, pop=4, **facts), 6: _city(6, name="Colony")})
        events = self.diff(before, after)
        messages = [e.message for e in events]
        assert any("grew to population 4" in m for m in messages)
        assert any("Newly in your city list: Colony (id:6)." in m for m in messages)

    def test_population_decrease_is_reported_for_the_same_city_without_assuming_a_cause(self):
        facts = dict(x=26, y=15, owner_id=0, game_identity=("germany", 91))
        before = _snap(cities={5: _city(5, pop=7, **facts)})
        after = _snap(cities={5: _city(5, pop=6, **facts)})
        events = self.diff(before, after)
        assert any("population fell from 7 to 6" in e.message for e in events)
        other = _snap(cities={5: _city(5, pop=6, **(facts | {"owner_id": 2}))})
        assert not any("population fell" in e.message for e in self.diff(before, other))

    def test_new_building_reports_finished_while_old_building_does_not(self):
        facts = dict(
            x=10, y=20, owner_id=0, game_identity=("rome", 42), completed_districts=[]
        )
        after = _snap(cities={5: _city(5, buildings=["BUILDING_MONUMENT"], **facts)})
        for existing, expected in (([], True), (["BUILDING_MONUMENT"], False), (None, False)):
            before = _snap(cities={5: _city(
                5, building="BUILDING_MONUMENT", buildings=existing, **facts
            )})
            (event,) = self.diff(before, after)
            assert ("finished building" in event.message) is expected

    def test_repair_requires_known_damage_transition_and_retained_building_in_same_city(self):
        item = "BUILDING_SHIPYARD"
        facts = dict(x=29, y=13, owner_id=0, game_identity=("germany", 91), buildings=[item])
        before = _snap(cities={5: _city(5, building=item, pillaged_buildings=[item], **facts)})
        for changed, expected in [({}, True), ({"pillaged_buildings": None}, False),
                                  ({"pillaged_buildings": [item]}, False), ({"buildings": []}, False),
                                  ({"owner_id": 1}, False), ({"game_identity": ("germany", 92)}, False)]:
            after = _snap(cities={5: _city(5, **(facts | {"pillaged_buildings": []} | changed))})
            event, = self.diff(before, after)
            assert ("repaired BUILDING_SHIPYARD" in event.message) is expected
            assert ("completion unconfirmed" in event.message) is not expected

    def test_market_repair_with_missing_queue_head_rechecks_damage_in_the_same_city(self):
        item = "BUILDING_MARKET"
        facts = dict(x=10, y=8, owner_id=0, game_identity=("egypt", 54122368),
                     buildings=[item], pillaged_buildings=[item])
        before = _snap(turn=243, cities={131073: _city(131073, building=item, **facts)})
        for change in ({}, {"owner_id": 1}, {"pillaged_buildings": None}):
            city = _city(131073, building="QUEUE_CURRENT_ITEM_UNKNOWN", **(facts | change))
            event, = self.diff(before, _snap(turn=244, cities={131073: city}))
            assert "completion unconfirmed" in event.message
            assert ("city production 131073 --item-type BUILDING --item BUILDING_MARKET" in event.message) == (not change)

    def test_repaired_district_requires_the_same_completed_site_and_observed_damage(self):
        item, site = "DISTRICT_HARBOR", "DISTRICT_HARBOR@38,6"
        facts = dict(x=37, y=7, owner_id=0, game_identity=("indonesia", 2064122368),
                     completed_districts=[site], damaged_district_sites=[site])
        before = _snap(cities={5: _city(5, building=item, **facts)})
        for change, expected in [
            ({}, True), ({"damaged_district_sites": None}, False), ({"damaged_district_sites": [site]}, False),
            ({"completed_districts": []}, False), ({"completed_districts": ["DISTRICT_HARBOR@39,6"]}, False),
            ({"owner_id": 1}, False), ({"game_identity": ("indonesia", 1)}, False),
        ]:
            after = _snap(cities={5: _city(5, **(facts | {"damaged_district_sites": []} | change))})
            event, = self.diff(before, after)
            assert ("repaired DISTRICT_HARBOR" in event.message) is expected

    def test_native_project_completion_survives_a_repeated_queue_item(self):
        project = "PROJECT_TRAIN_ATHLETES"
        facts = dict(x=29, y=13, owner_id=0, game_identity=("germany", 91))
        before = _snap(cities={5: _city(5, building=project, **facts)})
        after = _snap(cities={5: _city(5, building=project, **facts)})
        assert not self.diff(before, after)
        before.completed_after[5] = project
        event, = self.diff(before, after)
        assert f"finished building {project}" in event.message
        after.cities[5].owner_id = 1
        assert not self.diff(before, after)

    def test_project_conversion_requires_both_building_changes_in_same_city(self):
        coal, oil = "BUILDING_COAL_POWER_PLANT", "BUILDING_FOSSIL_FUEL_POWER_PLANT"
        facts = dict(x=29, y=13, owner_id=0, game_identity=("germany", 91))
        project = "PROJECT_CONVERT_REACTOR_TO_OIL"
        for before_buildings, after_buildings, owner, expected in [
            ([coal], [oil], 0, True), ([coal], [oil, coal], 0, False),
            ([coal, oil], [oil], 0, False), ([], [oil], 0, False),
            ([coal], None, 0, False), ([coal], [oil], 1, False),
        ]:
            before = _snap(cities={5: _city(5, building=project, buildings=before_buildings,
                                           project_conversion=(coal, oil), **facts)})
            after = _snap(cities={5: _city(5, buildings=after_buildings, **(facts | {"owner_id": owner}))})
            event, = self.diff(before, after)
            assert (f"converted {coal} to {oil}" in event.message) is expected
            assert ("completion unconfirmed" in event.message) is not expected

    def test_stock_depletion_reports_supply_and_demand_without_predicting_unit_loss(self):
        before = _snap(stock=[lq.ResourceStockpile("OIL", 1, 25, 3, 4, 0)])
        after = _snap(stock=[lq.ResourceStockpile("OIL", 0, 25, 3, 4, 0)])
        event, = self.diff(before, after)
        assert "OIL stockpile hit 0" in event.message and "income 3, demand 4" in event.message
        assert "disbanded" not in event.message

    def test_unit_completion_requires_new_matching_unit_in_this_city(self):
        facts = dict(x=10, y=20, owner_id=0, game_identity=("rome", 42))
        old = _unit(1, x=10, y=20)
        before = _snap(
            units={1: old}, cities={5: _city(5, building="UNIT_WARRIOR", **facts)}
        )
        cases = (
            (_unit(2, x=10, y=20), True),
            (_unit(2, x=30, y=40), False),
            (old, False),
        )
        for unit, expected in cases:
            after = _snap(units={unit.unit_id: unit}, cities={5: _city(5, **facts)})
            events = self.diff(before, after)
            messages = [e.message for e in events if e.category == "city"]
            assert any("finished building UNIT_WARRIOR" in m for m in messages) is expected

    def test_district_completion_rejects_old_products_and_mismatched_identity(self):
        from dataclasses import replace

        city = _city(5, building="DISTRICT_CAMPUS", x=10, y=20, owner_id=0,
                     game_identity=("rome", 42), completed_districts=[])
        completed = replace(
            city, currently_building="NONE", completed_districts=["DISTRICT_CAMPUS@11,20"]
        )
        cases = [
            (replace(city, completed_districts=["DISTRICT_CAMPUS@11,20"]), completed),
            (replace(city, completed_districts=None), completed),
            (city, replace(completed, completed_districts=[])),
            (city, replace(completed, completed_districts=["DISTRICT_HOLY_SITE@11,20"])),
            (city, replace(completed, game_identity=("rome", 43))),
            (city, replace(completed, game_identity=None)),
            (city, replace(completed, owner_id=1)),
            (city, replace(completed, owner_id=None)),
            (city, replace(completed, x=30)),
        ]
        for before, after in cases:
            (event,) = self.diff(_snap(cities={5: before}), _snap(cities={5: after}))
            assert "completion unconfirmed" in event.message
            assert "finished building" not in event.message


# ---------------------------------------------------------------------------
# move_unit position follow-up
# ---------------------------------------------------------------------------


class TestMoveUnit:
    """RequestOperation is async: the OK line only says the move was
    requested. The GameCore position readback is what tells the agent whether
    the unit actually moved, stopped mid-path, or never left — and why."""


    def test_terrain_hint_does_not_finalize_a_move_before_position_changes(self):
        gs, _ = _gs(
            [
                ("write", ["OK:MOVING_TO|12,20|from:10,20"]),
                ("write", ["POS|10|20|moves:2|busy:false", "DIAG|MOUNTAIN|impassable mountain"]),
                ("write", ["POS|12|20|moves:1|busy:false"]),
            ]
        )
        gs.dismiss_popup = _no_dismiss

        async def go():
            return await gs.move_unit(1, 12, 20)

        result = run(go())
        assert "now_at:12,20" in result and "BLOCKED" not in result
        assert gs.pending_action_summary is None

    def test_popup_dismiss_failure_does_not_block_the_move(self):
        gs, _ = _gs(
            [
                ("write", ["OK:MOVING_TO|12,20|from:10,20"]),
                ("write", ["POS|12|20|busy:false"]),
            ]
        )

        async def boom():
            raise ConnectionError("popup dismiss failed")

        gs.dismiss_popup = boom

        async def go():
            return await gs.move_unit(1, 12, 20)

        assert "MOVING_TO" in run(go())
_RANGE_HIT = "OK:RANGE_ATTACK|target:Warrior at (12,20)|pre_hp:80/100|your HP:100|range:2 dist:2"


class TestAttackUnit:
    """Combat HP is not readable same-frame, so the contract is: follow-up
    read confirms actual changes; estimates never replace actual damage
    and absence from a tile is never proof of elimination."""


    @pytest.mark.parametrize("line", [
        "NATIVE_ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|25|20|invalid|100|80|0|30",
        "NATIVE_ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|25|20|1|100|80|0|-30",
        "NATIVE_ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|25|20|1|100|0|0|30",
        "NATIVE_ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|NaN|20|1|100|80|0|30",
        "NATIVE_ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|25|20|1|100|80|0",
        "ESTIMATE_UNKNOWN|core busy or state unavailable",
        "ESTIMATE_UNKNOWN|native preview target mismatch or malformed",
        "ESTIMATE_UNKNOWN|air preview mode unverified",
    ])
    def test_unreliable_native_preview_is_unknown_without_blocking_real_attack(self, line):
        gs, conn = _gs([
            ("write", [line]), ("write", [_RANGE_HIT]),
            ("write", ["UNIT|UNIT_WARRIOR|50/100|owner:1", "CORE_BUSY|false"]),
        ])
        gs.dismiss_popup = _no_dismiss
        result = run(gs.attack_unit(1, 12, 20))
        assert "Combat estimate unknown" in result
        assert "Est damage" not in result
        assert "damage dealt:30" in result
        assert conn.exhausted

    @pytest.mark.parametrize("preview_mode, operation", [("0", "RANGE_ATTACK"), ("1", "MELEE_ATTACK")])
    def test_mismatched_preview_mode_is_discarded_after_real_attack(self, preview_mode, operation):
        gs, conn = _gs([
            ("write", [f"NATIVE_ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|25|20|{preview_mode}|100|80|0|33"]),
            ("write", [f"OK:{operation}|pre_hp:80/100"]),
            ("write", ["UNIT|UNIT_WARRIOR|50/100|owner:63", "CORE_BUSY|false"]),
        ])
        gs.dismiss_popup = _no_dismiss
        result = run(gs.attack_unit(1, 12, 20))
        assert "Combat estimate unknown" in result
        assert "Est damage" not in result
        assert "damage dealt:30" in result
        assert conn.exhausted

    def test_failed_estimate_does_not_block_the_attack(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", _instant_sleep)
        gs, _ = _gs(
            [
                ("write", ConnectionError("estimate query died")),
                ("write", [_RANGE_HIT]),
                ("write", ["UNIT|UNIT_WARRIOR|50/100|owner:1", "CORE_BUSY|false"]),
            ]
        )

        gs.dismiss_popup = _no_dismiss

        async def go():
            return await gs.attack_unit(1, 12, 20)

        result = run(go())
        assert "Combat estimate unknown" in result
        assert "|damage dealt:30" in result


class TestSkipRemainingUnits:
    """Batch candidate queries are read-only InGame calls; failures cannot
    trigger an alternative mutation or hide behind a successful second phase.
    Native per-unit behavior is exercised in test_unit_readiness.py.
    """

    def test_empty_ready_list_does_not_submit(self):
        gs, conn = _gs([("write", ["OK:READY_UNITS|"])])
        assert run(gs.skip_remaining_units()) == "SKIPPED|0 candidates checked"
        assert conn.exhausted

    def test_candidate_query_disconnect_does_not_submit(self):
        gs, conn = _gs([("write", ConnectionError("InGame dead"))])
        assert "no units submitted" in run(gs.skip_remaining_units())
        assert conn.exhausted


# ---------------------------------------------------------------------------
# found_city verification
# ---------------------------------------------------------------------------


class TestFoundCity:
    """Settling is fire-and-forget: the FOUNDED line only means the request
    was accepted. The GameCore readback proves the city exists; a failed
    readback gets exactly one popup-dismiss retry, and every failure path
    appends the settle advisor so the agent has alternatives."""


    def test_cannot_found_appends_settle_advisor(self):
        gs, _ = _gs(
            [
                ("write", ["ERR:CANNOT_FOUND|too close to another city"]),
                ("write", ["SETTLE|11,21|42.5|4|2|fresh|1||?|true|-1|true|1|1|1|1|1|4|2",
                           "SETTLE_TOTAL|1"]),
            ]
        )
        gs.dismiss_popup = _no_dismiss

        async def go():
            return await gs.found_city(1)

        result = run(go())
        assert result.startswith("Error: CANNOT_FOUND|too close to another city")
        assert "(11,21)" in result

    def test_advisor_failure_leaves_the_plain_error(self):
        gs, conn = _gs(
            [
                ("write", ["ERR:CANNOT_FOUND|blocked"]),
                ("write", ConnectionError("advisor died")),
            ]
        )
        gs.dismiss_popup = _no_dismiss

        async def go():
            return await gs.found_city(1)

        assert run(go()) == "Error: CANNOT_FOUND|blocked"
        assert conn.exhausted





# ---------------------------------------------------------------------------
# Great Person raw passthrough
# ---------------------------------------------------------------------------


# Great Person result handling is exercised through the real Lua/native seam in
# test_great_person_pool_confirmation.py; an OK acknowledgement alone is not completion.


# ---------------------------------------------------------------------------
# Save-load bookkeeping
# ---------------------------------------------------------------------------




class TestSaveCheckpoint:
    def prepare(self, monkeypatch, tmp_path, *, turns=(12, 12), identities=None):
        from types import SimpleNamespace
        from civ_api import checkpoints, game_launcher
        monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
        monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "metadata")
        monkeypatch.setitem(checkpoints._BASELINES, "test_babylon", ("0" * 64, ("babylon", 42, 1)))
        assert checkpoints.begin_baseline_run("test_babylon") is None
        gs, conn = _gs([("write", _game_active())])
        snapshots = iter(turns)
        game_ids = iter(identities or [("babylon", 42), ("babylon", 42)])
        saves = []
        async def identity():
            value = next(game_ids)
            if isinstance(value, Exception):
                raise value
            return value
        async def overview():
            return SimpleNamespace(turn=next(snapshots), score=0, score_categories=None)
        async def save(connection, name):
            assert connection is conn
            saves.append(name)
            (tmp_path / (name + ".Civ6Save")).write_bytes(b"completed-save")
            checkpoints.mark_complete(name)
            return game_lifecycle.NativeTransition("confirmed", "Saved: checkpoint; file confirmed (100 bytes).")
        monkeypatch.setattr(gs, "get_game_identity", identity)
        monkeypatch.setattr(gs, "get_game_overview", overview)
        monkeypatch.setattr(game_lifecycle, "save_game_result", save)
        return gs, conn, saves

    def test_foreign_world_refuses_before_native_save(self, monkeypatch, tmp_path):
        gs, _, saves = self.prepare(monkeypatch, tmp_path, identities=[("sumeria", 719665280)])
        result = run(gs.save_game("checkpoint"))
        assert result.outcome["status"] == "not_submitted"
        assert result.outcome["code"] == "CHECKPOINT_RUN_MISMATCH"
        assert result.outcome["data"]["submitted"] is False
        assert saves == [] and not gs.save_pending

    def test_changed_world_is_not_a_confirmed_checkpoint(self, monkeypatch, tmp_path):
        gs, _, _ = self.prepare(monkeypatch, tmp_path, identities=[("babylon", 42), ("rome", 42)])
        assert run(gs.save_game("checkpoint")).startswith("ERR:OUTCOME_UNKNOWN")

    def test_lost_verification_does_not_replay_or_hide_the_saved_file(self, monkeypatch, tmp_path):
        gs, _, saves = self.prepare(monkeypatch, tmp_path, identities=[("babylon", 42), ConnectionError("lost")])
        result = run(gs.save_game("checkpoint"))
        assert result.startswith("ERR:OUTCOME_UNKNOWN|Saved: checkpoint;")
        assert "verification failed" in result
        assert saves == ["checkpoint"]

    def test_unknown_identity_refuses_save(self, monkeypatch, tmp_path):
        gs, _, saves = self.prepare(monkeypatch, tmp_path, identities=[("unknown", 0)])
        assert run(gs.save_game("checkpoint")).startswith("Error:")
        assert saves == []


def test_newly_owned_city_does_not_establish_founding_or_population_growth_in_another_city():
    facts = dict(owner_id=0, x=34, y=6, game_identity=("gran_colombia", -435812224))
    before = _snap(cities={5: _city(5, pop=2, **facts)})
    after = _snap(cities={5: _city(5, pop=8, **(facts | {"x": 36})), 6: _city(6, name="Transferred", pop=15)})
    events = GameState._diff_snapshots(before, after)
    assert any("Transferred" in e.message for e in events)
    assert all("grew" not in e.message and "founded" not in e.message for e in events)


@pytest.mark.parametrize("inventory", [
    None, ["CITYBLDG", 123, None], ["CITYBLDG", 123, [""]], ["CITYBLDG", 123, ["BANK", "BANK"]],
    ["CITYBLDG", 123, [], True, "extra"], ["CITYBLDG", 123, ["PALACE"], 1],
    ["CITYBLDG", 123, [], True],
])
def test_missing_or_corrupt_inventory_cannot_turn_a_queue_change_into_completion(inventory):
    details = [] if inventory is None else [inventory]
    gs, _ = _gs([
        ("write", _OVERVIEW_LINE), ("write", _UNIT_LINE),
        ("write", _cities_response(["CITYFACTS", 123, 0, "CIVILIZATION_ROME", 42, []], *details)),
        ("write", []),
    ])
    run(gs.get_game_overview())
    before = gs._last_snapshot.cities[123]
    after = _city(123, x=10, y=20, owner_id=0, game_identity=("rome", 42), buildings=["BUILDING_MONUMENT"])
    event, = GameState._diff_snapshots(_snap(cities={123: before}), _snap(cities={123: after}))
    if inventory == ["CITYBLDG", 123, [], True]:
        assert "finished building BUILDING_MONUMENT" in event.message
    else:
        assert before.buildings is None and "completion unconfirmed" in event.message


@pytest.mark.parametrize("case", ["match", "same_tile", "old", "ambiguous", "different_plot",
                                  "duplicate", "wrong_type", "incomplete"])
def test_spy_loss_notice_is_evidence_not_unit_id_proof(case):
    # EW510, EW595 and EW605. The game supplied no valid notification target.
    lost = _unit(2293766, name="阿迪亚拉图", x=16, y=19)
    present = _unit(2359296, name="莫科塔尔", x=16, y=19)
    lost.unit_type = present.unit_type = "UNIT_SPY"
    if case == "ambiguous":
        present.name = lost.name
    before = _snap(turn=245, units={u.unit_id: u for u in (lost, present)})
    after = _snap(turn=246, units={present.unit_id: present})
    row = ["NOTIF", "NOTIFICATION_SPY_KILLED", "间谍已被杀", 246, 16, 19,
           "您的探员阿迪亚拉图在日内瓦执行捏造丑闻任务时被杀！", False]
    if case == "same_tile":
        row[6] = row[6].replace(lost.name, present.name)
    elif case == "old":
        row[3] -= 1
    elif case == "different_plot":
        row[4] += 1
    elif case == "wrong_type":
        row[1] = "NOTIFICATION_SPY_PROMOTION_AVAILABLE"
    rows = [row, row] if case == "duplicate" else [row]

    class Conn:
        async def execute_write(self, query):
            if "NOTIF|" in query:
                return _json_frame("NOTIF", *rows, ["TOTAL", len(rows), len(rows) - int(case == "incomplete")])
            raise ConnectionError("no victory report")

    game = GameState(Conn())
    async def current():
        return after

    game.capture_turn_snapshot = current
    report = run(game.report_turn_advance(245, 246, before))
    event, = [line for line in report.splitlines() if "id:2293766" in line]
    assert "killed in combat" not in event
    if case == "match":
        assert "NOTIFICATION_SPY_KILLED" in event and "unit ID unverified" in event
        assert "日内瓦" in event and "cause unknown" not in event
    else:
        assert "cause unknown" in event and "SPY_KILLED" not in event


@pytest.mark.parametrize("case", ["captured", "other_name", "still_present", "ambiguous", "old", "wrong_tile"])
def test_spy_captured_is_correlated_without_inventing_a_native_target(case):
    # HH126, 131 and 137. The captor roster has no live unit id.
    lost = _unit(1900555, name="哈马迪", x=20, y=29)
    lost.unit_type = "UNIT_SPY"
    before = _snap(turn=230, units={lost.unit_id: lost})
    after = _snap(turn=231, units={})
    if case == "still_present":
        other = _unit(1966091, name=lost.name, x=23, y=29)
        other.unit_type = "UNIT_SPY"
        after.units[other.unit_id] = other
    title = "您的探员哈马迪在邯郸执行破坏火箭研究任务时被捕！"
    row = ["NOTIF", "NOTIFICATION_SPY_CAPTURED", "间谍被俘", 231, 20, 29, title, False]
    if case == "other_name":
        row[6] = title.replace(lost.name, "费米")
    if case == "old":
        row[3] = 230
    if case == "wrong_tile":
        row[4] = 23
    rows = [row]
    if case == "ambiguous":
        rows.append(["NOTIF", "NOTIFICATION_SPY_KILLED", "间谍已被杀", 231, 20, 29, "哈马迪被杀", False])

    class Conn:
        async def execute_write(self, query):
            if "NOTIF|" in query:
                return _json_frame("NOTIF", *rows, ["TOTAL", len(rows), len(rows)])
            raise ConnectionError("no victory report")

    async def current():
        return after

    game = GameState(Conn())
    game.capture_turn_snapshot = current
    report = run(game.report_turn_advance(230, 231, before))
    event, = [line for line in report.splitlines() if "id:1900555" in line]
    if case == "captured":
        assert "NOTIFICATION_SPY_CAPTURED (unit ID unverified)" in event and title in event
    else:
        assert "cause unknown" in event and "NOTIFICATION_SPY" not in event
