"""A same-turn trade transition, captured before FJ247 and after it."""
import asyncio
import json

import pytest

from civ_api import GameState, lua
from test_decision_domains import CITIES, SELECT, Egypt, SOURCE

SAMPLES = json.loads(SOURCE.with_name("trade-egypt.json").read_text(encoding="utf-8"))


class TraderEgypt(Egypt):
    def __init__(self):
        self.rows = SAMPLES["after"]["rows"].copy()
        del self.rows[self.rows.index("DECISION_BEGIN|destinations"):self.rows.index("DECISION_END|destinations")+1]
        self.core = self.rows[self.rows.index("DECISION_BEGIN|envoys")+1:self.rows.index("DECISION_END|envoys")]
        self.tail = ["ACTION_SCOPE|CIVILIZATION_EGYPT|54122368|228|0"]
        self.calls = []

    def report(self, view="structured"):
        return asyncio.run(GameState(self).get_decision_context(SELECT, CITIES, view=view))


def test_preview_matches_real_activated_route():
    before = SAMPLES["before"]["rows"]
    choices = lua.parse_trade_destinations_response(before[1:], expected_unit=1966093)
    city, = [d for d in choices if (d.x, d.y) == (14, 13)]
    report = TraderEgypt().report()
    assert report["status"] == "ready"
    trader, = report["sections"]["trade"]["data"]["traders"]
    assert trader["route_dest"] == city.city_name == "底比斯"
    assert trader["origin_yields"] == city.origin_yields == "Food:2 Prod:2 Gold:4 Faith:1"


@pytest.mark.parametrize("view", ["brief", "compact"])
def test_running_route_is_visible_in_bundled_units(view):
    report = TraderEgypt().report(view)
    assert "ON ROUTE: 亚历山大 -> 底比斯" in report["sections"]["units"]["data"]


def test_idle_trade_frame_cannot_be_reused_after_departure_within_turn():
    game = TraderEgypt()
    idx = next(i for i, row in enumerate(game.rows) if row.startswith("TRADE_ROUTES_JSON|"))
    game.rows[idx] = SAMPLES["before"]["rows"][0]
    assert "data" not in game.report()["sections"]["trade"]


@pytest.mark.parametrize("field,value", [(1, 2031629), (15, 14), (17, True), (2, "另一城市"), (3, "邯郸")])
def test_route_must_match_map_unit_and_owned_endpoints(field, value):
    game = TraderEgypt()
    game.edit("TRADE_ROUTES_JSON", "ROUTE", field, value)
    assert game.report()["sections"]["trade"]["status"] == "unknown"


@pytest.mark.parametrize("field,value", [(7, 0), (17, True), (8, "亚历山大"), (9, 2)])
def test_spy_at_visible_foreign_center_agrees_with_unit_and_diplomacy(field, value):
    game = TraderEgypt()
    game.edit("SPY_JSON", "SPY", field, value, index=1)
    assert game.report()["sections"]["spies"]["status"] == "unknown"


def trade_rows(stage, index):
    rows = [s for s in SAMPLES[stage]["rows"] if s.startswith("TRADE_")]
    tag, frame = rows[index].split("|", 1)
    return tag, json.loads(frame)


@pytest.mark.parametrize("damage", ["empty_name", "blank_owner", "active_slot", "foreign_domestic", "missing_stops"])
def test_active_route_integrity(damage):
    tag, frame = trade_rows("after", 0)
    route, status = frame["rows"]
    if damage == "empty_name":
        route[2] = ""
    elif damage == "blank_owner":
        route[4] = "  "
    elif damage == "active_slot":
        status[-1] += 1
        frame["rows"].append(["IDLE_TRADER", route[1] + 65536, "14,9", True])
    elif damage == "foreign_domestic":
        route[5] = False
    else:
        route[3] = " "
    with pytest.raises(ValueError):
        lua.parse_trade_routes_response([tag + "|" + json.dumps(frame)])


@pytest.mark.parametrize("damage", ["refusal", "blank_city", "blank_owner", "foreign_domestic", "missing_reason"])
def test_destination_never_certifies_ambiguous_preview(damage):
    tag, frame = trade_rows("after" if damage == "missing_reason" else "before", 1)
    rows = frame["rows"]
    if damage == "refusal":
        rows[0][2] = "Trader has no moves"
    elif damage == "blank_city":
        rows[1][1] = " "
    elif damage == "blank_owner":
        rows[1][2] = ""
    elif damage == "foreign_domestic":
        rows[1][4] = False
    else:
        rows[0][2] = ""
    with pytest.raises(ValueError, match="TRADE_DESTINATIONS_UNKNOWN"):
        lua.parse_trade_destinations_response([tag + "|" + json.dumps(frame)], expected_unit=1966093)
