import json

import pytest

from civ_api import great_people


def _frame(prefix, *rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": list(rows)})]


def test_native_rows_reject_truncation_and_stringified_booleans():
    candidate = ['GP', 'Scientist', 'Einstein', 'Modern', 100, 'Unclaimed', 0, '', 0, None,
                 False, 42, False, None, 0, None, 'GREAT_PERSON_CLASS_SCIENTIST']
    with pytest.raises(ValueError, match='malformed candidate'):
        great_people.parse_great_people_response(_frame('GP_JSON', candidate[:-1]))
    advisor = [
        ['GP_INFO', 'Scientist', 'GREAT_PERSON_CLASS_SCIENTIST', 'DISTRICT_CAMPUS', 0, 0, 0],
        ['GP_CITY', 'City', 1, 2, 3, 'false', 4, None, -1, -1], ['GP_SCAN', True],
    ]
    with pytest.raises(ValueError, match='malformed advisor city'):
        great_people.parse_gp_advisor_response(_frame('GP_ADVISOR_JSON', *advisor))


def advisor_rows():
    return [
        ["GP_INFO", "Bentz", "GREAT_PERSON_CLASS_MERCHANT", "DISTRICT_COMMERCIAL_HUB", 22, 28, 1],
        ["GP_ACTIVATION_PLOTS", [[19, 25], [21, 31]]],
        ["GP_CITY", "Taoudenni", 131073, 19, 25, True, 4, 12, -1, -1],
        ["GP_SCAN", True],
    ]


@pytest.mark.parametrize("i", [0, 1, 2, 3])
def test_advisor_cannot_merge_duplicate_evidence(i):
    rows = advisor_rows()
    with pytest.raises(ValueError):
        great_people.parse_gp_advisor_response(_frame("GP_ADVISOR_JSON", *rows, rows[i]))


@pytest.mark.parametrize("field,value", [
    (2, -1), (3, -1), (4, -1), (6, -1), (8, 4), (9, -2), (8, -2),
])
def test_advisor_rejects_impossible_city_or_slot_facts(field, value):
    rows = advisor_rows()
    rows[2][field] = value
    with pytest.raises(ValueError):
        great_people.parse_gp_advisor_response(_frame("GP_ADVISOR_JSON", *rows))


@pytest.mark.parametrize("i", [0, 1, 3])
def test_advisor_rejects_a_missing_report_section(i):
    rows = advisor_rows()
    rows.pop(i)
    with pytest.raises(ValueError):
        great_people.parse_gp_advisor_response(_frame("GP_ADVISOR_JSON", *rows))


@pytest.mark.parametrize("plots", [[[-1, 25]], [[19, 25], [19, 25]]])
def test_advisor_rejects_invalid_or_repeated_highlight_coordinates(plots):
    rows = advisor_rows()
    rows[1][1] = plots
    with pytest.raises(ValueError):
        great_people.parse_gp_advisor_response(_frame("GP_ADVISOR_JSON", *rows))


@pytest.mark.parametrize("person,missing,wrong", [
    ("WRITER", ["GP_CREATE_NOW", False], ["GP_RETIREMENT", True, "passive", "retire"]),
    ("ARTIST", ["GP_CREATE_NOW", None], ["GP_RETIREMENT", False, None, None]),
    ("MUSICIAN", ["GP_CREATE_NOW", True], ["GP_RETIREMENT", None, "a", "b"]),
    ("COMANDANTE_GENERAL", ["GP_RETIREMENT", False, "passive", "retire"], ["GP_CREATE_NOW", True]),
])
def test_retirement_and_creation_must_match_the_observed_person(person, missing, wrong):
    info = ["GP_INFO", "Individual", "GREAT_PERSON_CLASS_" + person, "NONE", 4, 5, 1]
    rows = [info, ["GP_ACTIVATION_PLOTS", None], ["GP_SCAN", True]]
    for extra in ([], [wrong], [missing, wrong]):
        with pytest.raises(ValueError):
            great_people.parse_gp_advisor_response(_frame("GP_ADVISOR_JSON", *rows, *extra))
    advisor = great_people.parse_gp_advisor_response(_frame("GP_ADVISOR_JSON", *rows, missing))
    assert advisor.can_create_now is (None if person == "COMANDANTE_GENERAL" else missing[1])
    assert advisor.can_retire is (missing[1] if person == "COMANDANTE_GENERAL" else None)


@pytest.mark.parametrize("person,extra,unexpected", [
    ("ENGINEER", [], ["GP_CITY_CENTER", "Capital", 7, 4, 5, True, 0, 3, 1, 1]),
    ("WRITER", [["GP_CREATE_NOW", False]], ["GP_TRANSFERS", [[4, 5]]]),
    ("COMANDANTE_GENERAL", [["GP_RETIREMENT", True, None, None]], ["GP_TRANSFERS", []]),
])
def test_advisor_rejects_site_evidence_from_other_classes(person, extra, unexpected):
    rows = [
        ["GP_INFO", "Person", "GREAT_PERSON_CLASS_" + person, "NONE", 4, 5, 1],
        ["GP_ACTIVATION_PLOTS", None], ["GP_SCAN", True], *extra, unexpected,
    ]
    with pytest.raises(ValueError):
        great_people.parse_gp_advisor_response(_frame("GP_ADVISOR_JSON", *rows))
