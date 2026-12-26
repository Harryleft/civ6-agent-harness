"""Decision facts cross the real GameState/CLI seam; no gameplay driver."""
import asyncio
import json

import pytest

from civ_api import decision, server
from civ_api import GameState
from test_server import make_ctx, _json_frame, _unit_row


WORLD = "CIVILIZATION_ROME|4242|0|12"


def response(overrides=None, *, rankings=()):
    sections = {
        "overview": _json_frame("OVERVIEW_JSON", [
            ["OVERVIEW", 12, 0, "Rome", "Trajan", 100, 5, 10, 8, 0,
             "None", "None", 0, 1, 10, 0, 0, 0, 5, 0],
            ["IDENTITY", 0, "CIVILIZATION_ROME", "LEADER_TRAJAN"],
            *rankings,
        ]),
        "units": _json_frame("UNITS_JSON", [_unit_row()]),
        "cities": _json_frame("CITY_JSON", [["CITY_COUNT", 0]]),
        "threats": _json_frame("THREATS_JSON", []),
        "victory": _json_frame("VICTORY_JSON", [
            ["VICTORY_CONTEXT", 12, 0], ["VICTORY_ENABLED_KNOWN", True],
            ["VFACT", 0, "Rome", 0, 33.5, 0, 0, 0, 0, 1, 0, 0, 0, 0],
            ["VICTORY_COMPLETE"],
        ]),
        "notifications": _json_frame("NOTIF", [["TOTAL", 0, 0]]),
        "blockers": ["NONE"],
        "outcome": _json_frame("GAME_OVER", [["GAME_ACTIVE"]]),
    }
    sections.update(overrides or {})
    rows = []
    for name, data in sections.items():
        rows.extend([f"DECISION_BEGIN|{name}", *data, f"DECISION_END|{name}"])
    return rows + [f"TURN_WORLD_SEEN|{WORLD}", f"TURN_WORLD_SEEN|{WORLD}", f"TURN_WORLD|{WORLD}"]


class Conn:
    def __init__(self, rows=None):
        self.rows = response() if rows is None else rows
        self.calls = []

    async def execute_write(self, query, timeout=None):
        self.calls.append(query)
        return self.rows


def read(rows=None, **kwargs):
    conn = Conn(rows)
    game = GameState(conn)
    result = asyncio.run(game.get_decision_context(**kwargs))
    return result, game, conn


@pytest.mark.parametrize("section,rows", [
    ("units", _json_frame("UNITS_JSON", [["malformed entity"]])),
    ("victory", _json_frame("VICTORY_JSON", [["VICTORY_CONTEXT", 12, 0]])),
    ("notifications", []), ("outcome", []), ("blockers", []),
    ("threats", ["DECISION_ERROR|native getter unavailable"]),
])
def test_failed_section_is_unknown_while_other_facts_remain_available(section, rows):
    value, _, _ = read(response({section: rows}))
    assert value["status"] == "unknown"
    assert value["sections"][section]["status"] == "unknown"
    assert "data" not in value["sections"][section]
    assert value["sections"]["overview"]["status"] == "ready"


@pytest.mark.parametrize("scope", ["UNKNOWN", "CIVILIZATION_ROME|4242|0|13", "CIVILIZATION_ROME|4243|0|12"])
def test_changed_or_unknown_scope_cannot_certify_old_facts(scope):
    rows = response()
    rows[-1] = "TURN_WORLD|" + scope
    value, _, _ = read(rows)
    assert value["status"] == "unknown"
    # A changed final witness may be well formed, but cannot match overview.
    assert not value["checks"]["overview_scope"]


@pytest.mark.parametrize("view", ["brief", "compact", "structured"])
@pytest.mark.parametrize("flag", ["_pending_save", "_pending_load", "_pending_end_turn"])
def test_pending_refuses_before_any_transport_and_preserves_owner(flag, view):
    conn = Conn()
    game = GameState(conn)
    setattr(game, flag, True)
    value = json.loads(asyncio.run(server.get_decision_context(make_ctx(game=game), view=view)))
    assert value["status"] == "blocked" and any(value["pending"].values())
    assert conn.calls == [] and getattr(game, flag)


def test_unowned_production_city_is_unknown_not_an_empty_candidate_set():
    value, _, _ = read(response({"production_7": ["DISTRICTS:", "PROJECTS:", "REPAIRS:", "PRODUCTION_COUNT|7|0"]}), city_ids=[7])
    assert value["status"] == "unknown"
    assert "owned-city" in value["sections"]["production_7"]["error"]
    assert "data" not in value["sections"]["production_7"]


def test_missing_section_frame_cannot_look_like_zero_entities():
    rows = response()
    rows.remove("DECISION_END|outcome")
    value, _, _ = read(rows)
    assert value["status"] == "unknown" and value["sections"]["outcome"]["status"] == "unknown"


def test_composed_native_threat_reader_keeps_barbarians_distinct_and_hides_fog():
    from lupa.lua51 import LuaRuntime
    from civ_api import lua as lq
    lua = LuaRuntime()
    rows = []
    lua.globals().print = lambda row: rows.append(str(row))
    lua.execute('''
Game={GetLocalPlayer=function()return 0 end,GetCurrentGameTurn=function()return 12 end}
GameConfiguration={GetValue=function()return 4242 end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function()return "CIVILIZATION_ROME"end},
 [1]={GetCivilizationShortDescription=function()return "Major"end},
 [10]={GetCivilizationShortDescription=function()return "City State"end}}
Locale={Lookup=function(v)return v end}
GameInfo={Units={[0]={Combat=25,RangedCombat=0,UnitType="UNIT_SPEARMAN"}}}
Map={GetPlotDistance=function(x,y,a,b)return math.abs(x-a)+math.abs(y-b)end}
PlayersVisibility={[0]={IsVisible=function(_,x)return x<9 end, IsUnitVisible=function(_,u)return u:GetX()~=4 end}}
local function unit(x,owner) return{GetOwner=function()return owner end,GetX=function()return x end,GetY=function()return 0 end,
 GetType=function()return 0 end,GetCombat=function()return 35 end,GetRangedCombat=function()return 8 end,GetMaxDamage=function()return 100 end,
 GetDamage=function()return 0 end,GetID=function()return x end}end
local function collection(values)return{Members=function()return ipairs(values)end}end
Players={[0]={GetDiplomacy=function()return{IsAtWarWith=function(_,id)return id==10 end}end,
 GetCities=function()return collection({})end,GetUnits=function()return collection({unit(0,0)})end}}
for _,id in ipairs({1,10,63})do
 local owner=id
 Players[id]={IsAlive=function()return true end,IsMajor=function()return owner==1 end,
  GetUnits=function()return collection({unit(2,owner),unit(4,owner),unit(9,owner)})end}
end
UI={RequestPlayerOperation=function()error("No mutations")end}
''')
    source = decision.build_query({"threats": (lq.build_threat_scan_query(), None, None)})
    lua.execute(source)
    data = decision.unpack_sections(rows, {"threats": None})["threats"]["rows"]
    threats = lq.parse_threat_scan_response(data)
    assert len(threats) == 3 and all(t.x == 2 for t in threats)
    assert all((t.combat_strength, t.ranged_strength) == (35, 8) for t in threats)
    assert {t.owner_id: t.is_city_state for t in threats} == {1: False, 10: True, 63: False}


@pytest.mark.parametrize("view", ["brief", "compact", "structured"])
def test_real_stdio_pending_action_is_not_confirmed_by_decision_reader(tmp_path, view):
    from test_debug_cli import MOVE, run_fake
    _, _, events, _, _ = run_fake(tmp_path, MOVE + f"game decision --view {view}\npending\nquit --abandon\n")
    event = next(r for r in events if r["event"] == "tool_result" and r["tool"] == "get_decision_context")
    value = json.loads(event["result"]["content"][0]["text"])
    assert value["status"] == "blocked" and value["pending"]["action"]


@pytest.mark.parametrize('view', ['brief', 'compact', 'structured'])
def test_actual_decision_envelope_is_timing_anchor_without_extra_queries(view):
    from civ_api import TurnTiming
    from test_turn_timing import record
    value, _, conn = read(view=view)
    timing = TurnTiming()
    timing.observe(record('state decision', 0, 1, tool='get_decision_context', text=json.dumps(value)))
    timing.observe(record('turn end', 2, 3, tool='end_turn', text='Turn 12 -> 13\n'))
    assert timing.report()['completed_turns'] == 1
    assert timing.report()['rounds'][0]['turn'] == 12
    assert len(conn.calls) == 1


@pytest.mark.parametrize('section,rows', [
    ('notifications', _json_frame("NOTIF", [["NOTIF", "truncated"], ["TOTAL", "broken", 0]])),
    ('notifications', _json_frame("NOTIF", [["TOTAL", 1, 1]])),
    ('blockers', ['NONE', 'BLOCKING|CHOOSE_TECH|Choose tech']),
    ('outcome', _json_frame("GAME_OVER", [["GAME_OVER"]])),
    ('units', _json_frame("UNITS_JSON", [[*_unit_row()[:6], "nan", *_unit_row()[7:]]])),
])
def test_malformed_completed_section_stays_unknown_through_game_state(section, rows):
    value, game, conn = read(response({section: rows}), view='structured')
    assert value['status'] == 'unknown' and value['sections'][section]['status'] == 'unknown'
    if section == 'blockers':
        assert value['sections'][section]['data'] == [['CHOOSE_TECH', 'Choose tech']]
        assert value['sections'][section]['next_command'] == 'turn status'
    else:
        assert 'data' not in value['sections'][section]
    assert value['sections']['overview']['status'] == 'ready'
    assert len(conn.calls) == 1 and game._last_snapshot is None


@pytest.mark.parametrize("view", ["brief", "compact", "structured"])
def test_final_decision_cannot_restore_ready_units_or_diplomatic_choices(view):
    from test_domain_batch import SAMPLE

    unit = _unit_row()
    unit[1:7] = [1769476, 4, "Trader", "UNIT_TRADER", 20, 24]
    unit[21] = True
    final, = json.loads(SAMPLE.with_name("terminal-mali.json").read_text(encoding="utf-8"))
    rows = response({
        "units": _json_frame("UNITS_JSON", [unit]),
        "outcome": _json_frame("GAME_OVER", [["GAME_OVER", "DEFEAT", "Maya", "VICTORY_SCORE", "alive", "Lady Six Sky", 2]]),
        "trade": _json_frame("TRADE_ROUTES_JSON", [["IDLE_TRADER", 1769476, "20,24", True], ["TRADE_STATUS", 3, 0, 0, True, 0, 1]]),
        "diplomacy": final["frames"]["diplomacy"],
    }, rankings=[["RANK", 1, "印度尼西亚", 100], ["RANK", 2, "玛雅", 300], ["RANK", 3, "西班牙", 200]])
    report, _, conn = read(rows, include=["diplomacy", "trade"], view=view)
    trade = report["sections"]["trade"]["data"]
    assert len(conn.calls) == 1 and report["status"] == "ready"
    units, civs = (report["sections"][k]["data"] for k in ("units", "diplomacy"))
    if view == "structured":
        assert trade["game_over"] and not trade["traders"][0]["has_moves"]
        assert units[0]["ready_to_move"] is False and units[0]["game_over"]
        assert not any(c["available_actions"] for c in civs)
    else:
        assert "GAME OVER" in trade and "moves available" not in trade and "free route" not in trade
        assert "GAME OVER" in units and "ready:true" not in units
        assert "GAME OVER" in civs and "Can:" not in civs


@pytest.mark.parametrize("outcome", [[], _json_frame("GAME_OVER", [
    ["GAME_OVER", "DEFEAT", "China", "VICTORY_SCORE", "alive", "Qin", 1]])])
def test_partial_blocker_without_active_game_does_not_offer_recovery(outcome):
    report, _, _ = read(response({
        "outcome": outcome, "blockers": ["NONE", "BLOCKING|CHOOSE_TECH|Choose tech"],
    }), view="structured")
    section = report["sections"]["blockers"]
    assert section["status"] == "unknown"
    assert "next_command" not in section and "data" not in section
    if not outcome:
        for name in ("notifications", "cities"):
            assert "data" not in report["sections"][name]
