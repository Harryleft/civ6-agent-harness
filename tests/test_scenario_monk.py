"""Indonesia/Khmer scenario Monks spread religion. Warrior Monks do not."""
from civ_api import planning
from test_decision_context import read


def test_spread_review_checks_scenario_monk_but_not_warrior_monk():
    frame, _, _ = read(view="structured")
    units = frame["sections"]["units"]["data"]
    monk = units[0]
    monk.update(unit_type="UNIT_MONK", religion="RELIGION_ISLAM")
    units.append(dict(monk, unit_id=65537, unit_index=1, unit_type="UNIT_WARRIOR_MONK"))
    prefs = {"intended_religion": "RELIGION_TAOISM"}
    for religion, expected in [("RELIGION_ISLAM", "mismatch"), ("", "unknown"),
                               ("RELIGION_TAOISM", "match")]:
        monk["religion"] = religion
        context = planning.optimize(frame, preferences=prefs)["context"]
        assert context["recheck"]["spread_units"] == [
            dict(unit_id=monk["unit_id"], actual=religion, intended="RELIGION_TAOISM", alignment=expected)
        ]
        assert any(expected in warning for warning in context["warnings"]) == (expected != "match")
