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
