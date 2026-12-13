"""Real FH172 station layout, plus FT106's competing counterspy pattern."""
import json

import pytest

from test_decision_domains import Egypt


def add_spy(conn, row):
    index = next(i for i, r in enumerate(conn.rows) if r.startswith("SPY_JSON|"))
    data = json.loads(conn.rows[index].split("|", 1)[1])
    data["rows"].insert(-1, row)
    data["row_count"] += 1
    conn.rows[index] = "SPY_JSON|" + json.dumps(data)


def with_second_spy(op, point):
    conn = Egypt()
    # Replace one existing unit. The city/empire census must stay unchanged.
    for column, value in [(3, "丹德拉"), (4, "UNIT_SPY"), (5, 14), (6, 13), (7, 1)]:
        conn.edit("UNITS_JSON", "UNIT", column, value)
    add_spy(conn, ["SPY", 1179649, "丹德拉", 14, 13, 1, 0, 1, "底比斯", 0,
                   [op], "none", "idle", [], [], {op: [point]}, None])
    return conn


@pytest.mark.parametrize("op,point", [
    ("COUNTERSPY", [14, 14]),  # existing counterspy
    ("COUNTERSPY", [15, 10]),  # another city's holy site
    ("TRAVEL", [14, 13]),      # current station
    ("TRAVEL", [16, 9]),       # district, not the capital's center
])
def test_target_conflicts_only_in_spy_section(op, point):
    report = with_second_spy(op, point).read()
    assert report["sections"]["spies"]["status"] == "unknown"
    assert report["sections"]["units"]["status"] == report["sections"]["cities"]["status"] == "ready"


@pytest.mark.parametrize("op,point", [("COUNTERSPY", [14, 13]), ("COUNTERSPY", [15, 14]),
                                       ("TRAVEL", [14, 9]), ("TRAVEL", [17, 32])])
def test_same_city_different_district_and_travel_to_city_state_are_allowed(op, point):
    assert with_second_spy(op, point).read()["status"] == "ready"


@pytest.mark.parametrize("column,value", [(2, "另一名间谍"), (8, "亚历山大")])
def test_off_center_station_and_agent_are_bound_to_independent_rosters(column, value):
    conn = Egypt()
    conn.edit("SPY_JSON", "SPY", column, value)
    assert "data" not in conn.read()["sections"]["spies"]


@pytest.mark.parametrize("x,y,city,owner", [(14, 9, "底比斯", 0), (14, 9, "亚历山大", 3),
                                             (-2, 9, "none", -1), (14, 9, "  ", 0)])
def test_offmap_transit_cannot_contradict_a_known_destination(x, y, city, owner):
    conn = Egypt()
    add_spy(conn, ["OFFMAP_SPY", "巴希蒂", x, y, 1, 218, city, owner])
    assert "data" not in conn.read()["sections"]["spies"]


def test_two_travellers_remain_distinct_without_unit_ids():
    conn = Egypt()
    add_spy(conn, ["OFFMAP_SPY", "巴希蒂", 14, 9, 1, 218, "亚历山大", 0])
    add_spy(conn, ["OFFMAP_SPY", "丹德拉", 17, 32, 1, 219, "库马西", 4])
    spies = conn.read()["sections"]["spies"]["data"]
    assert {s["name"]: s["return_turn"] for s in spies if s["unit_id"] is None} == {"巴希蒂": 218, "丹德拉": 219}


def test_two_active_counterspies_cannot_claim_the_same_plot():
    conn = with_second_spy("COUNTERSPY", [14, 13])
    for column, value in [(4, 14), (10, []), (11, "COUNTERSPY"), (12, "on_mission"), (15, {}), (16, 221)]:
        conn.edit("SPY_JSON", "SPY", column, value, index=1)
    conn.edit("UNITS_JSON", "UNIT", 6, 14)
    assert "data" not in conn.read()["sections"]["spies"]
