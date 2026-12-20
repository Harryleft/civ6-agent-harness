import asyncio
import json

import pytest

from civ_api import lua as lq
from civ_api import narrate_overview
from civ_api import decode_rows
from test_terminal_boundary_lua import TerminalConn


JSON_ROWS = [
    ["OVERVIEW", 50, 0, "Sumeria", "Gilgamesh", 136, 4, 5.5, 5.5, 13,
     "Wheel", "None", 1, 7, 72, 10, 2, 27, 119, 47],
    ["IDENTITY", 0, "CIVILIZATION_SUMERIA", "LEADER_GILGAMESH"],
    ["SCORECATEGORY", "CATEGORY_CIVICS", "Civics", 3, 21],
    ["SCORECATEGORY", "CATEGORY_EMPIRE", "Empire", 1, 18],
    ["SCORECATEGORIES", 2, 50, 0],
    ["RANK", 1, "Sweden", 70],
    ["EXPLORE", 200, 1000],
    ["REL", 0, "Sumeria", "Enlil"],
    ["REL", 1, "Sweden", "Freya"],
    ["RELSLOTS", 2, 3],
    ["ERA", "Classical", 15, 12, 24, "Golden"],
    ["MAXTURNS", 250],
    ["DIFFICULTY", "Deity"],
    ["UNITBREAKDOWN", ["Warrior:2", "Builder:1"], 4],
    ["SPEED", "GAMESPEED_STANDARD", "Standard", 100],
    ["VENABLED", ["VICTORY_TECHNOLOGY", "VICTORY_CONQUEST"]],
]


def frame(prefix, rows):
    payload = json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))
    return [f"{prefix}|{payload}", lq.SENTINEL]


def test_json_overview_preserves_every_dto_value_and_narration():
    native = lq.parse_overview_response(frame("OVERVIEW_JSON", JSON_ROWS))
    expected = lq.GameOverview(
        turn=50, player_id=0, civ_name="Sumeria", leader_name="Gilgamesh",
        gold=136, gold_per_turn=4, science_yield=5.5, culture_yield=5.5, faith=13,
        current_research="Wheel", current_civic="None", num_cities=1, num_units=7,
        score=72, diplomatic_favor=10, favor_per_turn=2, total_population=27,
        gold_income=119, total_maintenance=47,
        civilization_type="CIVILIZATION_SUMERIA", leader_type="LEADER_GILGAMESH",
        score_categories=[
            lq.ScoreCategory("CATEGORY_CIVICS", "Civics", 3, 21),
            lq.ScoreCategory("CATEGORY_EMPIRE", "Empire", 1, 18),
        ],
        rankings=[lq.ScoreEntry(1, "Sweden", 70)], explored_land=200, total_land=1000,
        founded_religions=[lq.ReligionInfo(0, "Sumeria", "Enlil"),
                           lq.ReligionInfo(1, "Sweden", "Freya")],
        our_religion="Enlil", religions_founded=2, religions_max=3,
        era_name="Classical", era_score=15, era_dark_threshold=12,
        era_golden_threshold=24, current_age="Golden", max_turns=250,
        difficulty="Deity", unit_breakdown={"Warrior": 2, "Builder": 1},
        unit_maintenance=4, game_speed="GAMESPEED_STANDARD", game_speed_name="Standard",
        speed_cost_multiplier=100,
        enabled_victories={"VICTORY_TECHNOLOGY", "VICTORY_CONQUEST"},
    )
    assert native == expected
    assert narrate_overview(native) == narrate_overview(expected)


def test_gameover_builder_emits_strict_active_and_terminal_frames_under_lua51():
    conn = TerminalConn()
    terminal = asyncio.run(conn.execute_write(lq.build_gameover_check()))
    assert terminal[0].startswith("GAME_OVER|{") and len(terminal) == 1
    status = lq.observe_gameover_response(terminal).require_complete()
    assert status.is_defeat and status.winner_name == "Sweden"
    assert status.victory_type == "VICTORY_TECHNOLOGY"

    conn.lua.execute("winner=nil")
    active = asyncio.run(conn.execute_write(lq.build_gameover_check()))
    assert decode_rows(active, "GAME_OVER") == [["GAME_ACTIVE"]]
    assert lq.observe_gameover_response(active).require_complete() is None


def test_score_and_scenario_victories_are_named_in_overview():
    rows = [r for r in JSON_ROWS if r[0] != "VENABLED"]
    rows.append(["VENABLED", ["VICTORY_SCORE", "VICTORY_SCENARIO"]])
    overview = lq.parse_overview_response(frame("OVERVIEW_JSON", rows))
    victory = next(line for line in narrate_overview(overview).splitlines() if line.startswith("Victory:"))
    assert "Score" in victory and "VICTORY_SCENARIO" in victory


def test_treasury_display_preserves_fractional_balance_and_income():
    rows = [row.copy() for row in JSON_ROWS]
    rows[0][5:7] = [99.75, -19.5]
    rows[0][9] = 14.75
    rows[0][-2:] = [13.5, 33]
    report = narrate_overview(lq.parse_overview_response(frame("OVERVIEW_JSON", rows)))
    assert "Gold: 99.75 (-19.5/turn) | Income: 13.5 | Maintenance: -33" in report
    assert "Faith: 14.75" in report


@pytest.mark.parametrize("mutation", ["wrong_tag", "second_world", "fractional_player", "boolean_turn"])
def test_overview_requires_one_typed_primary_world_row(mutation):
    rows = [row.copy() for row in JSON_ROWS]
    if mutation == "wrong_tag":
        rows[0][0] = "OTHER_REPORT"
    elif mutation == "second_world":
        rows.append(["OVERVIEW", 250, 1, *rows[0][3:]])
    elif mutation == "fractional_player":
        rows[0][2] = 0.75
    else:
        rows[0][1] = True
    with pytest.raises(ValueError):
        lq.parse_overview_response(frame("OVERVIEW_JSON", rows))


@pytest.mark.parametrize("tag,column,value", [
    ("SCORECATEGORY", 4, 21.5), ("SCORECATEGORIES", 2, 50.9),
    ("SCORECATEGORY", 3, True), ("SCORECATEGORIES", 3, False),
])
def test_category_history_requires_integer_scores_and_scope(tag, column, value):
    rows = [row.copy() for row in JSON_ROWS]
    next(r for r in rows if r[0] == tag)[column] = value
    assert lq.parse_overview_response(frame("OVERVIEW_JSON", rows)).score_categories is None


def test_multiple_religions_cannot_be_attributed_to_the_same_founder():
    with pytest.raises(ValueError):
        lq.parse_overview_response(frame("OVERVIEW_JSON", JSON_ROWS + [["REL", 0, "Sumeria", "Freya"]]))


def overview_rows(**flags):
    from lupa.lua51 import LuaRuntime

    lua = LuaRuntime()
    output = []
    lua.globals().capture = output.append
    lua.globals().flags = lua.table_from(dict(met=True, alive=True, major=True, water=False, revealed=True) | flags)
    lua.execute("""
        print=capture
        local function zero() return 0 end
        local function none() return -1 end
        local function yes() return true end
        local function empty() return function() end end
        local me={GetResearchingTech=none, GetProgressingCivic=none, GetReligionTypeCreated=none,
            IsMajor=yes, IsAlive=yes, Members=empty, HasMet=function() return flags.met end,
            GetLeaderName=function() return "Queen" end,
            GetCivilizationShortDescription=function() return "Egypt" end}
        local function self() return me end
        for _,k in ipairs({"Techs","Culture","Treasury","Religion","Cities","Units","Diplomacy"}) do
            me["Get"..k]=self
        end
        setmetatable(me,{__index=function() return zero end})
        Players={[0]=me,[1]={
            IsMajor=function() return flags.major end, IsAlive=function() return flags.alive end,
            GetCivilizationShortDescription=function() return "Rival" end, GetScore=zero,
            GetReligion=function() return {GetReligionTypeCreated=function() return 1 end} end}}
        PlayerConfigurations=Players
        PlayersVisibility={[0]={IsRevealed=function() return flags.revealed end}}
        Map={GetPlotCount=function() return 1 end, GetPlotByIndex=function()
            return {IsWater=function() return flags.water end, GetX=zero, GetY=zero} end}
        Game={GetLocalPlayer=zero,GetCurrentGameTurn=zero,GetEras=self}
        GameInfo={Eras={},Religions={[1]={Name="Rival religion"}}}
        Locale={Lookup=function(x) return x end}
    """)
    lua.execute(lq.build_overview_query())
    return decode_rows(output, "OVERVIEW_JSON")


@pytest.mark.parametrize("flag", ["met", "alive", "major"])
def test_rankings_and_religions_share_diplomacy_contact_boundary(flag):
    assert {"RANK", "REL"} <= {r[0] for r in overview_rows()}
    assert not {"RANK", "REL"} & {r[0] for r in overview_rows(**{flag: 0})}


@pytest.mark.parametrize("flag", ["water", "revealed"])
def test_uncertain_land_visibility_cannot_certify_a_map_total(flag):
    assert ["EXPLORE", 1, 1] in overview_rows()
    assert "EXPLORE" not in {r[0] for r in overview_rows(**{flag: 0})}


def test_spy_capacity_is_optional_but_unique_and_integral():
    assert ["SPY_CAPACITY", 0] in overview_rows()
    def parse(extra):
        return lq.parse_overview_response(frame("OVERVIEW_JSON", JSON_ROWS + extra)).spy_capacity
    assert parse([]) is None
    assert parse([["SPY_CAPACITY", 5]]) == 5
    for bad in (-1, True, 1.5, "2"):
        with pytest.raises(ValueError):
            parse([["SPY_CAPACITY", bad]])
    with pytest.raises(ValueError):
        parse([["SPY_CAPACITY", 3]] * 2)
