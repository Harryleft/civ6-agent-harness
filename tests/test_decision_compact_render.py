"""Compact reports preserve decision facts, unknowns and legacy narration."""
import json

from civ_api import narrate as nr
from civ_api import CityInfo, UnitInfo, VictoryPlayerProgress, VictoryProgress


def rows(text):
    return [json.loads(line) for line in text.splitlines() if line.startswith("[")]


def test_unit_compact_distinguishes_readiness_and_keeps_qualification_details():
    units = [UnitInfo(1, 0, 'A|"\nB', "UNIT_TEST", 2, 3, 0, 2, 42, 100,
                      combat_strength=40, ranged_strength=55, ready_to_move=None,
                      can_upgrade=True, upgrade_target="", upgrade_cost=0,
                      needs_promotion=True, targets=["native target"],
                      valid_improvements=["IMPROVEMENT_FARM"]),
             UnitInfo(2, 1, "B", "UNIT_TEST", 3, 4, 1.5, 2, 100, 100,
                      ready_to_move=False)]
    result = nr.narrate_units(units, compact=True)
    assert rows(result)[0][2] == 'A|"\nB'
    assert "unknown" in result and "false" in result
    for fact in ("42/100", "1.5/2", "NEEDS PROMOTION", "target unknown; 0g",
                 "ATTACKABLE TILE (visible hostile occupants): native target", "IMPROVEMENT_FARM", "no moves"):
        assert fact in result
    assert nr.narrate_units(units) == nr.narrate_units(units, compact=False)


def test_unit_reports_preserve_fractional_movement_and_distinguish_zero():
    for compact in (False, True):
        scout = UnitInfo(65537, 1, "Scout", "UNIT_SCOUT", 2, 3, 0.25, 3.5, 100, 100)
        report = nr.narrate_units([scout], compact=compact)
        assert "0.25/3.5" in report and "no moves" not in report
        scout.moves_remaining = 0.005
        assert "no moves" not in nr.narrate_units([scout], compact=compact)
        scout.moves_remaining = 0
        report = nr.narrate_units([scout], compact=compact)
        assert "0/3.5" in report and "no moves" in report


def test_victory_compact_preserves_zero_unknown_and_statistic_scope():
    player = VictoryPlayerProgress(0, 'Player|"\nName', 80, 0, None, None, 12, 33,
                                   20, 15, 7, science_yield=123.5,
                                   science_rate=0, spaceports=None, has_religion=None)
    report = VictoryProgress([player], religions_founded=None, religions_max=3,
                             diplomatic_vp_needed=20)
    result = nr.narrate_victory_progress(report, compact=True)
    assert "native progress/turn" in result
    assert "science yield" in result and "123.5" in result
    assert "unknown" in result and "0/unknown" in result
    assert "engine statistic; not owned-city count" in result
    assert rows(result)[0][0] == 'Player|"\nName'
    report.enabled_known = True
    report.enabled_victories = {"VICTORY_SCORE"}
    disabled = nr.narrate_victory_progress(report, compact=True)
    assert "SCIENCE" not in disabled and "RELIGION" not in disabled
    assert "SCORE AND CIVILIZATION DATA" in disabled
    assert nr.narrate_victory_progress(report) == nr.narrate_victory_progress(report, compact=False)


def test_compact_city_preserves_nonfinite_display_without_new_format_errors():
    city = CityInfo(7, "City", 1, 2, 5, float("nan"), float("inf"), float("-inf"),
                    -0.01, 0, 0, float("nan"), 2, -1)
    result = rows(nr.narrate_cities([city], compact=True))[0]
    assert result[4] == ["nan", "inf", "-inf", -0.01, 0, 0]
    assert result[5] == "nan"


def test_capital_ownership_does_not_imply_a_prior_loss():
    player = VictoryPlayerProgress(0, "Ottomans", 267, 0, None, None, 0, 0, 60, 48, 0)
    report = VictoryProgress([player], capitals_held={"Ottomans": False})
    assert "original capital not held" in nr.narrate_victory_progress(report)
    assert ["Ottomans", "not held"] in rows(nr.narrate_victory_progress(report, compact=True))
