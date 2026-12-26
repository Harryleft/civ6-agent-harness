import json

import pytest
from civ_api import lua as lq
from civ_api import SENTINEL


def test_json_rows_skip_malformed_and_allow_unknown_markers():
    envelope = {
        "schema_version": 1,
        "rows": [
            ["OFFMAP_SPY", "Traveller", 10, 11, 2, 49, "Target|City", 3],
            ["SPY", 65537, "Spy", 1, 2, 1, 0, 2.9, "none", -1, [], "none", "idle", []],
            ["SPY", 65538, "Bad operations", 1, 2, 1, 0, 0, "none", -1, "GAIN_SOURCES", "none", "idle", []],
            ["OFFMAP_SPY", "Missing fields"],
        ],
    }
    lines = [
        "SPY_ESCAPE_QUERY_UNKNOWN",
        "SPY_JSON|" + json.dumps(envelope),
        "SPY_TRAVEL_QUERY_UNKNOWN",
        SENTINEL,
    ]
    travelling, spy = lq.parse_spies_response(lines)
    assert travelling.unit_id is travelling.unit_index is None
    assert travelling.xp is None and travelling.moves is None
    assert travelling.current_mission == "TRAVEL" and travelling.status == "in_transit"
    assert travelling.return_turn == 49 and travelling.city_name == "Target|City"
    assert spy.unit_index == 1 and spy.moves == 2
    assert spy.available_ops == [] and spy.current_mission == "none"
    assert spy.status == "idle" and not spy.is_escaping and spy.escape_routes == []


def test_json_short_roster_row_does_not_fabricate_optional_defaults():
    envelope = {
        "schema_version": 1,
        "rows": [["SPY", 65537, "Short", 1, 2, 3, 4, 2.9, "none", -1, []]],
    }
    assert lq.parse_spies_response(["SPY_JSON|" + json.dumps(envelope)]) == []


def test_hotseat_spy_city_ownership_uses_active_player():
    from civ_api import narrate_spies

    for local, owner, own in [(1, 0, False), (1, 1, True), (0, 0, True)]:
        envelope = {"schema_version": 1, "rows": [
            ["SPY_OWNER", local],
            ["SPY", 65537, "Agent", 1, 2, 1, 0, 1, "Paris", owner, [], "none", "idle", []],
        ]}
        spies = lq.parse_spies_response(["SPY_JSON|" + json.dumps(envelope)])
        assert ("[own]" in narrate_spies(spies)) is own


def test_plot_choices_require_an_owner_and_exact_operation_bindings():
    import pytest
    agent = ["SPY", 65537, "Agent", 10, 11, 1, 0, 1, "Paris", 1, ["SIPHON_FUNDS"], "none", "idle", [], []]
    for local, choices in [
        (None, {"SIPHON_FUNDS": [[12, 11]]}), (1, {"SIPHON_FUNDS": [[12, 11]]}),
        (0, {}), (0, {"TRAVEL": [[12, 11]]}), (0, {"SIPHON_FUNDS": [[12, 11], [12, 11]]}),
        (0, {"SIPHON_FUNDS": [[True, 11]]}), (0, {"SIPHON_FUNDS": []}),
    ]:
        rows = ([["SPY_OWNER", local]] if local is not None else []) + [[*agent, choices], ["CAPTIVE_COUNT", 0]]
        with pytest.raises(ValueError):
            lq.parse_spies_response(["SPY_JSON|" + json.dumps(dict(schema_version=2, row_count=len(rows), rows=rows))])


@pytest.mark.parametrize("column, value", [
    (2, None), (3, -9999), (5, 0), (6, 15.75), (8, False),
])
def test_escapes_require_an_identifiable_agent_and_no_transit_coordinates(column, value):
    from test_domain_transitions import INDONESIA

    capture = next(p for p in json.loads(INDONESIA.read_text(encoding="utf-8")) if p["source"] == "DS715")
    prefix, raw = capture["frames"]["spies"][0].split("|", 1)
    envelope = json.loads(raw)
    row = next(r for r in envelope["rows"] if r[0] == "SPY" and r[12] == "escaping")
    row[column] = value
    with pytest.raises(ValueError):
        lq.parse_spies_response([prefix + "|" + json.dumps(envelope)])


@pytest.mark.parametrize("status,op,end", [
    ("idle", "none", 42), ("on_mission", "GAIN_SOURCES", True),
    ("on_mission", "GAIN_SOURCES", -1), ("on_mission", "none", 42),
])
def test_mission_time_must_belong_to_a_known_active_assignment(status, op, end):
    rows = [["SPY_OWNER", 0], ["SPY", 65537, "Agent", 10, 11, 1, 0, 1, "Paris", 1,
                               [], op, status, [], [], {}, end], ["CAPTIVE_COUNT", 0]]
    with pytest.raises(ValueError):
        lq.parse_spies_response(["SPY_JSON|" + json.dumps({"schema_version": 2, "row_count": len(rows), "rows": rows})])


def test_counterspy_early_completion_exposes_native_promotion_without_inferring_from_xp():
    from civ_api import decision, narrate
    row = ["SPY", 1703947, "哈马迪", 14, 9, 1, 15, 1, "亚历山大", 0,
           ["COUNTERSPY"], "none", "idle", [], [], {"COUNTERSPY": [[14, 9]]}, None, True]
    def read(flag):
        rows = [["SPY_OWNER", 0], row[:-1] + [flag], ["CAPTIVE_COUNT", 0]]
        return decision.parse_spies(["SPY_JSON|" + json.dumps(dict(schema_version=2, rows=rows, row_count=3))])
    agents = read(True)
    hint = "get_unit_promotions(unit_id=1703947)"
    assert hint in narrate.narrate_spies(agents)
    decision.close_spies(agents)
    assert not agents[0].needs_promotion and hint not in narrate.narrate_spies(agents)
    for flag in (False, None):
        assert hint not in narrate.narrate_spies(read(flag))
    with pytest.raises(ValueError):
        read(1)
