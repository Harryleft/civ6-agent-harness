"""Real FH172 station layout, plus FT106's competing counterspy pattern."""
import asyncio
import json

import pytest

from civ_api import lua
from test_decision_domains import Egypt
from test_spy_assignments import AssignmentConn, _prepare_roster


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


ROCKET = dict(name="哈马迪", city_name="邯郸", x=20, y=29, turn=214,
              mission="DISRUPT_ROCKETRY", initial="FAIL_MUST_ESCAPE", escape="FAIL_MUST_ESCAPE")


def test_local_history_and_city_sources_are_separate_from_the_current_roster():
    conn = Egypt()
    previous = conn.read()["sections"]["spies"]
    assert "recent_missions" not in previous and "source_turns" not in previous
    add_spy(conn, ["SPY_REPORTS", [ROCKET]])
    add_spy(conn, ["SPY_SOURCE", 1572875, 196610, 0])
    observed = conn.read()["sections"]["spies"]
    assert observed["data"] == previous["data"]
    assert observed["recent_missions"] == [ROCKET]
    assert observed["source_turns"] == [dict(unit_id=1572875, city_id=196610, turns=0)]


@pytest.mark.parametrize("invalid", [
    dict(initial="SUCCESS_MUST_ESCAPE", escape="NO_RESULT"), dict(escape="NO_RESULT"),
    dict(initial="NO_RESULT"), dict(escape="SUCCESS_UNDETECTED"), dict(mission="TRAVEL"),
    dict(x=True), dict(turn=216), dict(name=""), dict(escape=2),
])
def test_unresolved_or_inconsistent_reports_do_not_disclose_results(invalid):
    conn = Egypt()
    add_spy(conn, ["SPY_REPORTS", [ROCKET, ROCKET | invalid]])
    section = conn.read()["sections"]["spies"]
    assert section["status"] == "ready" and "recent_missions" not in section


@pytest.mark.parametrize("source", [
    [1572875, 196610, -1], [1572875, 196610, True], [1572875 + 65536, 196610, 12],
    [1572875, 65536, 12], [1572875, 196610], [1572875, None, 12],
])
def test_source_turns_require_an_observed_spy_and_its_station(source):
    conn = Egypt()
    add_spy(conn, ["SPY_SOURCE", *source])
    add_spy(conn, ["SPY_REPORTS", []])
    section = conn.read()["sections"]["spies"]
    assert "source_turns" not in section and section["recent_missions"] == []


def test_native_query_hides_unresolved_escapes_even_from_the_raw_wire():
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("""
local d=Players[0]:GetDiplomacy()
Players[0].GetDiplomacy=function() return d end
EspionageResultTypes={NO_RESULT=-1,KILLED=0,CAPTURED=1,FAIL_MUST_ESCAPE=2,
                      FAIL_UNDETECTED=3,SUCCESS_MUST_ESCAPE=4,SUCCESS_UNDETECTED=5}
d.GetSourceTurnsRemaining=function(_,station) assert(station==city) return 12 end
d.GetRecentMissions=function(_,me,count,offset)
 assert(me==0 and count==10 and offset==0)
 return {
  {Operation=40,PlotIndex=1110,Name="Hidden",CityName="A",CompletionTurn=41,InitialResult=4,EscapeResult=-1},
  {Operation=40,PlotIndex=1110,Name="Agent",CityName="A",CompletionTurn=40,InitialResult=4,EscapeResult=1},
 }
end
""")
    raw, = asyncio.run(conn.execute_write(lua.build_get_spies_query()))
    assert "Hidden" not in raw
    rows = json.loads(raw.split("|", 1)[1])["rows"]
    assert ["SPY_REPORTS", [dict(mission="DISRUPT_ROCKETRY", name="Agent", city_name="A",
                                 x=11, y=10, turn=40, initial="SUCCESS_MUST_ESCAPE", escape="CAPTURED")]] in rows
    assert ["SPY_SOURCE", 196608, 65537, 12] in rows
