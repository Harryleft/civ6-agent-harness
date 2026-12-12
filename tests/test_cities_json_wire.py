import asyncio
import copy
import json

import pytest

from civ_api import cities
from civ_api import GameState, SENTINEL
from civ_api import CityInfo, decode_rows
from test_city_religion_majority import MajorityConn
from city_fixtures import city_row, frame


@pytest.mark.parametrize("lines", [
    [],
    ["CITY_JSON|{broken"],
    ["CITY_JSON|" + json.dumps({"schema_version": 2, "rows": []})],
    ["CITY_JSON|" + json.dumps({"schema_version": 1, "rows": [["CITY"]]})],
])
def test_missing_or_malformed_json_is_not_an_observed_empty_roster(lines):
    observed = cities.observe_cities_response(lines)
    assert observed.value == ([], []) and not observed.complete


def test_json_count_zero_is_complete_but_missing_required_count_is_not():
    assert cities.observe_cities_response(frame([["CITY_COUNT", 0]]), require_count=True).complete
    observed = cities.observe_cities_response(frame([]), require_count=True)
    assert observed.value == ([], []) and not observed.complete


def native_rows():
    conn = MajorityConn()
    asyncio.run(GameState(conn).get_cities())
    return decode_rows(conn.rows, "CITY_JSON")


def religion(rows, city_id=65536):
    return next(row for row in rows if row[0] == "CITYRELIGION" and row[1] == city_id)


@pytest.mark.parametrize("tamper", [
    lambda rows: rows.append(copy.deepcopy(religion(rows))),
    lambda rows: rows.append(religion(rows)[:6] + [8] + religion(rows)[7:]),
    lambda rows: rows.remove(religion(rows)),
    lambda rows: religion(rows).__setitem__(2, 1),
    lambda rows: religion(rows).__setitem__(5, 7),
    lambda rows: rows.append(["CITYRELIGION", 999, 0, 0, "CIVILIZATION_SUMERIA", -1896272000, 11, "Taoism"]),
    lambda rows: rows.append(["ERR:CITY_ID_CHANGED"]),
])
def test_json_majority_ambiguity_or_identity_mismatch_stays_unknown(tamper):
    rows = native_rows()
    tamper(rows)
    values, _ = cities.parse_cities_response(frame(rows))
    assert values[0].population == 3
    assert values[0].religion_majority_id is None
    assert values[0].religion_majority_name is None


def live_city_rows():
    from pathlib import Path
    file = Path(__file__).resolve().parents[1] / "docs/acceptance/2026-12-12-advanced-seven/CV78.txt"
    return decode_rows([file.read_text()], "CITY_JSON")


def test_late_game_city_details_do_not_depend_on_parent_order():
    rows = live_city_rows()
    original = cities.observe_cities_response(frame(rows), require_count=True).require_complete()
    rows.sort(key=lambda row: row[0] == "CITY")
    assert cities.observe_cities_response(frame(rows), require_count=True).require_complete() == original


@pytest.mark.parametrize("change", [
    ["CITYFACTS", 131073, 2, "CIVILIZATION_SCOTLAND", 55, []],
    ["CITYBLDG", 131073, ["GRANARY"], True],
    ["CITYRESOURCES", 131073, False],
    ["CITYATTACKS", 131073, False],
    ["CITYTILES", 999, ["HORSES@0,1"], []],
])
def test_conflicting_or_orphaned_city_evidence_never_certifies_inventory(change):
    rows = live_city_rows() + [change]
    result = cities.observe_cities_response(frame(rows), require_count=True)
    assert not result.complete
    city = next(c for c in result.value[0] if c.city_id == 131073)
    if change[0] == "CITYFACTS":
        assert city.game_identity is None
    if change[0] == "CITYBLDG":
        assert not city.building_damage_known


@pytest.mark.parametrize("i,value", [
    (1, -1), (3, -1), (4, -1), (5, -1), (18, 210), (20, -3), (21, 399),
])
def test_city_census_rejects_impossible_identity_population_and_defense(i, value):
    rows = live_city_rows()
    city = next(row for row in rows if row[:2] == ["CITY", 131073])
    city[i] = value
    assert not cities.observe_cities_response(frame(rows), require_count=True).complete


def test_repair_in_progress_is_not_listed_as_waiting_for_repair():
    from civ_api import narrate_cities
    snapshot, _ = cities.parse_cities_response(frame(live_city_rows()))
    city = next(c for c in snapshot if c.city_id == 131073)
    for compact in (False, True):
        report = narrate_cities([city], compact=compact)
        assert "Repair in progress: RESEARCH_LAB" in report
        assert "repair via set_city_production" not in report
    city.pillaged_buildings.append("BUILDING_BANK")
    report = narrate_cities([city])
    assert "PILLAGED: BANK" in report and "city production 131073" in report
    assert "repair via set_city_production" not in report
    city.currently_building = "DISTRICT_CAMPUS"
    city.pillaged_districts = ["DISTRICT_CAMPUS"]
    report = narrate_cities([city])
    assert "Repair in progress: CAMPUS" in report and "PILLAGED: CAMPUS" not in report


@pytest.mark.parametrize("damage, completed", [("0", "true"), ("nil", "true"), ("false", "0"), ("true", "true")])
def test_native_district_damage_requires_boolean_evidence_at_a_complete_site(damage, completed):
    conn = MajorityConn("""
GameInfo.Districts[7]={DistrictType="DISTRICT_HARBOR"}
local district={GetType=function()return 7 end,GetX=function()return 38 end,GetY=function()return 6 end,
 IsPillaged=function()return DAMAGE end,IsComplete=function()return COMPLETE end}
owned[1].GetDistricts=function()return {Members=function()return ipairs({district}) end} end
""".replace("DAMAGE", damage).replace("COMPLETE", completed))
    values, _ = asyncio.run(GameState(conn).get_cities())
    city = values[0]
    assert city.pillaged_districts == (["DISTRICT_HARBOR"] if damage == "true" else [])
    if completed == "0":
        assert city.completed_districts is None
    expected = ["DISTRICT_HARBOR@38,6"] if damage == "true" else None
    assert city.damaged_district_sites == expected
