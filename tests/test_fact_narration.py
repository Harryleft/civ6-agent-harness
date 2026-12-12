"""Facts exposed by public GameState queries and confirmed-turn reports."""

import asyncio

import pytest

from civ_api import GameState
from test_game_state import FakeConn, _json_frame


def test_unknown_research_duration_is_not_an_urgent_recommendation():
    from civ_api import TechOption, TechCivicStatus
    from civ_api import narrate_tech_civics
    options = [TechOption("Unknown", "TECH_A", 10, 0, -1, False, "", ""),
               TechOption("Known", "TECH_B", 10, 0, 2, False, "", "")]
    text = narrate_tech_civics(TechCivicStatus("None", -1, "None", None, options, []))
    assert "turns unknown" in text and "-1 turns" not in text
    assert "GRAB THIS" not in text and text.index("Known") < text.index("Unknown")
    text = narrate_tech_civics(TechCivicStatus("Mining", -1, "None", None, options, []))
    assert "Researching: Mining (turns unknown)" in text


def test_trade_destinations_assign_domestic_food_and_production_to_origin():
    from civ_api import narrate_trade_destinations

    conn = FakeConn([("write", _json_frame(
        "TRADE_DESTINATIONS_JSON",
        ["TDEST_STATUS", "AVAILABLE", "", 1, 5],
        ["TDEST", "Kish", "Sumeria", "23,16", True, False, False, False,
         0, "", 0, "", "F1P1G2", ""],
    ))])
    destinations = asyncio.run(GameState(conn).get_trade_destinations(5))
    text = narrate_trade_destinations(destinations)
    assert "Domestic (food + production to origin):" in text
    assert "Kish" in text and "Food:1" in text and "Prod:1" in text
    assert "to destination" not in text
    assert conn.exhausted


@pytest.mark.parametrize("heroic,golden,dark,expected", [
    ("false", "false", "false", "Normal"),
    ("false", "true", "false", "Golden"),
    ("true", "true", "false", "Heroic"),
    ("false", "false", "true", "Dark"),
    ("nil", "false", "false", None),
    ('error("read failed")', "false", "false", None),
    ("false", '"false"', "false", None),
    ("false", "true", "true", None),
])
def test_overview_uses_only_complete_native_age_flags(heroic, golden, dark, expected):
    from test_civilization_identity import IdentityConn
    from civ_api import narrate_overview

    conn = IdentityConn()
    conn.lua.execute(f'''
eras=Game.GetEras()
Game.GetEras=function() return eras end
eras.GetPlayerCurrentScore=function() return 999 end
eras.GetPlayerDarkAgeThreshold=function() return 43 end
eras.GetPlayerGoldenAgeThreshold=function() return 56 end
eras.HasHeroicGoldenAge=function() return {heroic} end
eras.HasGoldenAge=function() return {golden} end
eras.HasDarkAge=function() return {dark} end
''')
    overview = asyncio.run(GameState(conn).get_game_overview())
    assert overview.current_age == expected
    text = narrate_overview(overview)
    assert f"Current age: {expected or 'unknown'}" in text
    assert "Next-era thresholds" in text and "Era score: 999" in text
    assert "-> GOLDEN AGE" not in text
