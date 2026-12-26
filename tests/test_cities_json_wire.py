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
    return decode_rows([file.read_text(encoding="utf-8")], "CITY_JSON")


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


@pytest.mark.parametrize("result", ["0", "nil", "'false'", "error('unknown')", "false", "true"])
def test_native_building_inventory_requires_actual_boolean_membership(result):
    conn = MajorityConn("""
GameInfo.Buildings=rows({{Index=1,Hash=7,BuildingType='BUILDING_BANK'}})
owned[1].GetBuildings=function() return {
 HasBuilding=function()return RESULT end,IsPillaged=function()return false end} end
""".replace("RESULT", result))
    values, _ = asyncio.run(GameState(conn).get_cities())
    city = values[0]
    if result in ("true", "false"):
        assert city.buildings == (["BANK"] if result == "true" else [])
        assert city.building_damage_known
    else:
        assert city.buildings is None and not city.building_damage_known
    assert values[1].buildings == []


def test_absent_building_cannot_be_certified_as_pillaged():
    rows = live_city_rows()
    detail = next(row for row in rows if row[:2] == ["CITYBLDG", 131073])
    detail[2] = [b for b in detail[2] if b != "RESEARCH_LAB"]
    snapshot, _ = cities.parse_cities_response(frame(rows))
    city = next(c for c in snapshot if c.city_id == 131073)
    assert not city.building_damage_known and city.buildings is None


def test_conversion_and_inventory_share_one_building_observation():
    conn = MajorityConn("""
GameInfo.Buildings=rows({{Index=1,Hash=7,BuildingType='BUILDING_COAL_POWER_PLANT'}})
GameInfo.Buildings.BUILDING_COAL_POWER_PLANT=GameInfo.Buildings[1]
GameInfo.Projects=rows({{Index=2,Hash=17,ProjectType='PROJECT_CONVERT'}})
GameInfo.Projects_XP2={PROJECT_CONVERT={CreateBuilding='BUILDING_OIL_POWER_PLANT'}}
GameInfo.Project_BuildingCosts=rows({{ProjectType='PROJECT_CONVERT',ConsumedBuildingType='BUILDING_COAL_POWER_PLANT'}})
owned[1].GetBuildQueue=function()return {GetSize=function()return 1 end,
 GetCurrentProductionTypeHash=function()return 17 end,GetTurnsLeft=function()return 2 end} end
calls=0
owned[1].GetBuildings=function()return {HasBuilding=function()calls=calls+1;return calls==1 end,
 IsPillaged=function()return false end} end
""")
    values, _ = asyncio.run(GameState(conn).get_cities())
    assert values[0].buildings == ["COAL_POWER_PLANT"]
    assert values[0].project_conversion == ("BUILDING_COAL_POWER_PLANT", "BUILDING_OIL_POWER_PLANT")
    assert conn.lua.eval("calls") == 1


def test_industrial_project_power_is_observed_independently_of_the_queue():
    from civ_api import narrate_cities

    conn = MajorityConn("""
    for i,c in ipairs(owned) do
      local n=i
      c.GetPower=function()return {
        GetFreePower=function() return 0 end, GetTemporaryPower=function() return 0 end,
        GetRequiredPower=function() return n==3 and 0 or 2 end,
        IsFullyPowered=function() return n~=1 end,
        IsFullyPoweredByActiveProject=function() return n==2 end
      } end
    end""")
    values, _ = asyncio.run(GameState(conn).get_cities())
    assert len(conn.calls) == 1
    assert [(c.power.required, c.power.fully_powered, c.power.by_project) for c in values] == [
        (2, False, False), (2, True, True), (0, True, False)]
    for compact in (False, True):
        body = narrate_cities(values, compact=compact)
        assert "Power: insufficient" in body and "Power: supplied by project" in body
        assert "Power: no demand" in body


@pytest.mark.parametrize("bad", [None, 0, "false"])
def test_power_unavailable_never_claims_a_blackout_or_supply(bad):
    from civ_api import narrate_cities

    data, _ = cities.parse_cities_response(frame([
        city_row(), ["CITYPOWER", 65536, 0, 0, 2, bad, False]]))
    assert data[0].power is None
    assert "Power: " not in narrate_cities(data)


def test_power_binds_to_full_city_id_with_temporary_supply():
    rows = [["CITYPOWER", 65536, 1.5, 0.5, 2, True, False], city_row()]
    values, _ = cities.observe_cities_response(frame(rows)).require_complete()
    power = values[0].power
    assert (power.free, power.temporary, power.required) == (1.5, 0.5, 2)
    for bad in (rows[0], ["CITYPOWER", 131072, 0, 0, 0, True, False]):
        assert not cities.observe_cities_response(frame(rows + [bad])).complete


@pytest.mark.parametrize("column,value", [
    (2, "  "), (5, 0), (15, ""), (15, "nothing"), (17, -1), (25, 101), (26, -1),
    (24, ["DISTRICT_HARBOR@33,3", "DISTRICT_CAMPUS@33,3"]),
])
def test_impossible_urban_facts_never_publish_a_complete_city_board(column, value):
    rows = live_city_rows()
    next(r for r in rows if r[:2] == ["CITY", 131073])[column] = value
    assert not cities.observe_cities_response(frame(rows), require_count=True).complete


@pytest.mark.parametrize("issue", ["duplicate_center", "reused_slot", "moved_center", "phantom_site",
                                  "overlapping_district", "mixed_world", "mixed_owner"])
def test_owned_city_roster_must_describe_one_possible_map(issue):
    rows = live_city_rows()
    first, second, _ = [r for r in rows if r[0] == "CITY"]
    facts = next(r for r in rows if r[:2] == ["CITYFACTS", second[1]])
    if issue == "duplicate_center":
        second[3:5] = first[3:5]
        facts[5][0] = "DISTRICT_CITY_CENTER@34,6"
    elif issue == "reused_slot":
        for r in rows:
            if r[1] == 131073:
                r[1] = 131072
    elif issue == "moved_center":
        facts[5][0] = "DISTRICT_CITY_CENTER@32,2"
    elif issue == "phantom_site":
        facts[5].append("DISTRICT_CAMPUS@25,1")
    elif issue == "overlapping_district":
        second[24].append("DISTRICT_THEATER@34,7")
    elif issue == "mixed_world":
        facts[4] += 1
    else:
        facts[2] = 1
    assert not cities.observe_cities_response(frame(rows), require_count=True).complete


@pytest.mark.parametrize("bad", [
    ["DIST", "波哥大", "马拉开波", -1], ["DIST", "波哥大", "马拉开波", True],
    ["DIST", "波哥大", "马拉开波", 2.5], ["DIST", "波哥大", "不存在", 4],
    ["DIST", "基多", "马拉开波", 4],
])
def test_city_distance_requires_a_real_pair_and_a_positive_integer(bad):
    rows=live_city_rows()
    rows[rows.index(["DIST", "波哥大", "马拉开波", 4])] = bad
    assert not cities.observe_cities_response(frame(rows)).complete


def test_renamed_cities_can_share_a_label_but_not_a_tile():
    rows = live_city_rows()
    for r in rows:
        if r[0] == "CITY":
            r[2] = "Shared"
        elif r[0] == "DIST":
            r[1:3] = ["Shared", "Shared"]
    board, distances = cities.observe_cities_response(frame(rows)).require_complete()
    assert len(board) == len(distances) == 3


@pytest.mark.parametrize("values,expected", [
    (None, (None, None, None, None)),
    ("nil,100,nil,nil", (None, 100, None, None)),
    ("27,nil,nil,nil", (27, None, None, None)),
    ("0,100,0,0", (0, 100, 0, 0)),
    ("27,100,-4,7", (27, 100, -4, 7)),
    ("27,100,4,7", (27, 100, 4, 7)),
])
def test_missing_loyalty_components_preserve_known_values_and_zero(values, expected):
    from civ_api import narrate_cities

    conn = MajorityConn()
    if values is not None:
        conn.lua.execute("""
local value,maximum,rate,eta=""" + values + """
owned[1].GetCulturalIdentity=function()return {
 GetLoyalty=function()return value end, GetMaxLoyalty=function()return maximum end,
 GetLoyaltyPerTurn=function()return rate end, GetTurnsToConversion=function()return eta end}end
""")
    cities, _ = asyncio.run(GameState(conn).get_cities())
    row = cities[0]
    assert (row.loyalty, row.loyalty_max, row.loyalty_per_turn, row.turns_to_loyalty_flip) == expected
    for compact in (False, True):
        text = narrate_cities([row], compact=compact).split("Loyalty: ")[1]
        assert text.startswith("unknown/" if expected[0] is None else f"{expected[0]}/")
        assert ("unknown/turn" in text) == (expected[2] is None)
        assert ("flips in 7 turns" in text) == (expected[2] == -4)
