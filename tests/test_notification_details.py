"""Native notification details through public queries and confirmed reports."""

import asyncio
import json

from lupa.lua51 import LuaRuntime
import pytest

from civ_api import GameState
from civ_api import narrate_notifications


def json_rows(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows})]


def notification_rows(notification_type, title, summary="", turn=60, x=-1, y=-1):
    return json_rows("NOTIF", [
        ["NOTIF", notification_type, title, turn, x, y, summary],
        ["TOTAL", 1, 1],
    ])


class NotificationConn:
    """Execute the production query against only a fake native API."""

    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
Game={GetLocalPlayer=function() return 0 end, GetWinningTeam=function() return -1 end}
Players={[0]={IsAlive=function()return true end}}
Locale={Lookup=function(key)
    if key=="LOC_TITLE" then return "失败！" end
    if key=="LOC_SUMMARY" then return "一名未相遇的城邦已被击败。" end
    return key
end}
entry={
    IsDismissed=function() return false end,
    GetTypeName=function() return "NOTIFICATION_PLAYER_DEFEATED" end,
    GetMessage=function() return "LOC_TITLE" end,
    GetSummary=function() return "LOC_SUMMARY" end,
    GetAddedTurn=function() return 60 end,
    GetLocation=function() return -1,-1 end,
}
NotificationManager={GetList=function() return {294} end,
                     Find=function() return entry end}
''')

    async def execute_write(self, code):
        self.rows.clear()
        self.lua.execute(code)
        return list(self.rows)


@pytest.mark.parametrize("title,summary,expected", [
    ("失败！", "失败！", "失败！"),
    (" 失败！ ", " 失败！ ", "失败！"),
    ("失败！", "失败！ 一名未相遇的城邦已被击败。", "失败！ 一名未相遇的城邦已被击败。"),
    ("一名未相遇的城邦已被击败。", "城邦已被击败", "一名未相遇的城邦已被击败。"),
    ("失败！", "", "失败！"),
    ("", "一名未相遇的城邦已被击败。", "一名未相遇的城邦已被击败。"),
])
def test_list_and_confirmed_report_share_concise_native_notification_text(title, summary, expected):
    from test_game_state import FakeConn

    rows = notification_rows("NOTIFICATION_PLAYER_DEFEATED", title, summary)
    listing = narrate_notifications(asyncio.run(GameState(FakeConn([
        ("write", rows),
    ])).get_notifications()))
    overview = json_rows("OVERVIEW_JSON", [[
        "OVERVIEW", 61, 0, "Sumeria", "Gilgamesh", 29, 12, 13.2, 13.5, 20,
        "Wheel", "Mysticism", 0, 1, 92, 0, 0, 0, 12, 0,
    ]])
    victory = json_rows("VICTORY_JSON", [
        ["VICTORY_CONTEXT", 61, 0], ["VICTORY_ENABLED_KNOWN", True], ["VICTORY_COMPLETE"],
    ])
    conn = FakeConn([
        ("write", overview),
        ("write", json_rows("UNITS_JSON", [])),
        ("write", json_rows("CITY_JSON", [["CITY_COUNT", 0]])),
        ("write", []),
        ("write", rows),
        ("write", victory),
    ])
    report = asyncio.run(GameState(conn).report_turn_advance(60, 61, None))
    assert f"  - {expected}" in listing.splitlines()
    assert f"  - {expected}" in report.splitlines()
    assert conn.exhausted


def test_json_wire_row_can_have_no_summary_and_keeps_action_hint():
    from test_game_state import FakeConn

    rows = notification_rows("NOTIFICATION_CHOOSE_TECH", "Choose research", x=19, y=17)
    notifications = asyncio.run(GameState(FakeConn([("write", rows)])).get_notifications())
    notification, = notifications
    assert notification.summary == "" and notification.is_action_required
    text = narrate_notifications(notifications)
    assert "Choose research at (19,17)" in text and "technology status" in text


@pytest.mark.parametrize(('type_name', 'blocking', 'required'), [
    ('NOTIFICATION_GOVERNOR_ESTABLISHED_IN_CITY', 0, False),
    ('NOTIFICATION_COMMAND_UNITS', 124, True),
    ('NOTIFICATION_WORLD_CONGRESS_RESULTS', 0, False),
    ('NOTIFICATION_MOD_DECISION', 23, True),
])
def test_current_native_blocking_classifies_the_notification(type_name, blocking, required):
    conn = NotificationConn()
    native = conn.lua.globals()
    native.typeName, native.blocking = type_name, blocking
    conn.lua.execute("""
EndTurnBlockingTypes={NO_ENDTURN_BLOCKING=0}
entry.GetTypeName=function() return typeName end
entry.GetEndTurnBlocking=function() return blocking end
""")
    result, = asyncio.run(GameState(conn).get_notifications())
    assert result.is_action_required is required


@pytest.mark.parametrize(('owner', 'expected'), [(0, (33, 2)), (1, (-1, -1))])
def test_production_notice_resolves_a_local_city_target_when_location_is_absent(owner, expected):
    conn = NotificationConn()
    conn.lua.globals().targetOwner = owner
    conn.lua.execute("""
PlayerComponentTypes={CITY=2}
entry.IsLocationValid=function() return false end
entry.IsTargetValid=function() return true end
entry.GetTarget=function() return targetOwner,131073,2 end
entry.GetTypeName=function() return "NOTIFICATION_CHOOSE_CITY_PRODUCTION" end
Players={[0]={IsAlive=function()return true end,GetCities=function() return {FindID=function(_,id)
 assert(id==131073);return {GetX=function()return 33 end,GetY=function()return 2 end} end} end}}
""")
    result, = asyncio.run(GameState(conn).get_notifications())
    assert (result.x, result.y) == expected


def test_artifact_decision_points_to_the_native_choice_reader():
    from test_game_state import FakeConn

    rows = notification_rows("NOTIFICATION_CHOOSE_ARTIFACT_PLAYER", "选择文物")
    notifications = asyncio.run(GameState(FakeConn([("write", rows)])).get_notifications())
    assert "unit artifact-choices" in narrate_notifications(notifications)


def test_idle_governor_notification_points_to_current_assignments():
    from test_game_state import FakeConn

    rows = notification_rows("NOTIFICATION_GOVERNOR_IDLE", "总督闲置")
    notifications = asyncio.run(GameState(FakeConn([("write", rows)])).get_notifications())
    assert "governor list" in narrate_notifications(notifications)


def test_spy_escape_notification_routes_to_choices_without_raw_translation_key():
    conn = NotificationConn()
    conn.lua.execute("""
entry.GetTypeName=function()return 'NOTIFICATION_SPY_CHOOSE_ESCAPE_ROUTE' end
entry.GetMessage=function()return '选择逃离路线' end
entry.GetSummary=function()return 'LOC_NOTIFICATION_SPY_CHOOSE_ESCAPE_ROUTE_SUMMARY' end
""")
    text = narrate_notifications(asyncio.run(GameState(conn).get_notifications()))
    assert '选择逃离路线' in text and 'spy list' in text
    assert 'LOC_NOTIFICATION' not in text


@pytest.mark.parametrize("ids", ["{[2]=294}", "{294,294}"])
def test_damaged_notification_index_cannot_confirm_a_complete_list(ids):
    conn = NotificationConn()
    conn.lua.execute("NotificationManager.GetList=function() return " + ids + " end")
    obs = asyncio.run(GameState(conn).observe_notifications())
    assert not obs.complete


def test_renewed_alliance_does_not_look_like_a_second_expiry():
    from civ_api import lua
    rows = json_rows("NOTIF", [
        ["NOTIF", "NOTIFICATION_DIPLO_ALLIANCE_EXPIRED", "联盟已失效", 227, 11, 3, "", False],
        ["NOTIF", "NOTIFICATION_RIVER_FLOODS_SEV1", "大型江河泛滥", 228, 17, 27, "", False],
        ["TOTAL", 2, 2],
    ])
    notices = lua.parse_notifications_response(rows)
    for text in (narrate_notifications(notices), GameState._build_turn_report(227, 228, [], notices)):
        assert "added T227" in text and "added T228" in text
        assert "diplomacy list" in text and text.count("联盟已失效") == 1
        assert "Action Required" not in text


def test_partial_notification_read_is_reported_with_retained_evidence(monkeypatch):
    from test_game_state import FakeConn

    rows = json_rows("NOTIF", [
        ["NOTIF", "NOTIFICATION_RIVER_FLOODS_SEV1", "大型江河泛滥", 228, 17, 27, "", False],
        ["NOTIFICATION_READ_INCOMPLETE"], ["TOTAL", 2, 1],
    ])
    async def unavailable(self):
        raise ConnectionError
    monkeypatch.setattr(GameState, "capture_turn_snapshot", unavailable)
    state = GameState(FakeConn([("write", rows), ("write", [])]))
    report = asyncio.run(state.report_turn_advance(227, 228, None))
    assert "Notifications incomplete" in report and "大型江河泛滥" in report


@pytest.mark.parametrize("lookup,expected", [
    ("nil", False),
    ("{GetID=function()return 1638409 end,GetOwner=function()return 0 end}", True),
    ("{GetID=function()return 9 end,GetOwner=function()return 0 end}", None),
    ("{GetID=function()return 1638409 end,GetOwner=function()return 2 end}", None),
    ("error('unavailable')", None),
])
def test_promotion_notice_cannot_certify_a_removed_spy_is_still_present(lookup, expected):
    conn = NotificationConn()
    conn.lua.execute("""
PlayerComponentTypes={UNIT=1}
EndTurnBlockingTypes={NO_ENDTURN_BLOCKING=0}
entry.GetTypeName=function()return 'NOTIFICATION_UNIT_PROMOTION_AVAILABLE' end
entry.GetMessage=function()return '单位可升级' end
entry.GetSummary=function()return '穆纳伊萨可升级。' end
entry.GetEndTurnBlocking=function()return 0 end
entry.IsTargetValid=function()return true end
entry.GetTarget=function()return 0,1638409,1 end
Players={[0]={IsAlive=function()return true end,GetUnits=function()return {FindID=function(_,id)
 assert(id==1638409);return LOOKUP end}end}}
""".replace("LOOKUP", lookup))
    notice, = asyncio.run(GameState(conn).get_notifications())
    assert notice.promotion_unit_present is expected
    assert not notice.is_action_required
    for text in (narrate_notifications([notice]), GameState._build_turn_report(59, 60, [], [notice])):
        assert "穆纳伊萨" in text
        assert ("unit no longer present" in text) is (expected is False)
        assert ("unit presence unknown" in text) is (expected is None)
        assert ("unit list" in text) is (expected is not False)


@pytest.mark.parametrize("finish", ["Game.GetWinningTeam=function()return 1 end", "Players[0].IsAlive=function()return false end"])
def test_terminal_reminder_becomes_history_even_if_native_notice_persists(finish):
    conn = NotificationConn()
    conn.lua.execute('entry.GetTypeName=function()return "NOTIFICATION_COMMAND_UNITS" end')
    game = GameState(conn)
    assert "Action Required" in narrate_notifications(asyncio.run(game.get_notifications()))
    conn.lua.execute(finish)
    report = narrate_notifications(asyncio.run(game.get_notifications()))
    assert "GAME OVER" in report and "T60" in report
    assert "Action Required" not in report and "->" not in report


@pytest.mark.parametrize("qualification", ["false", "true", "nil", "0"])
def test_notice_is_not_proof_of_current_promotion_eligibility(qualification):
    conn = NotificationConn()
    conn.lua.execute("""
PlayerComponentTypes={UNIT=1}
EndTurnBlockingTypes={NO_ENDTURN_BLOCKING=0}
entry.GetTypeName=function() return "NOTIFICATION_UNIT_PROMOTION_AVAILABLE" end
entry.GetMessage=function() return "单位可升级" end
entry.GetSummary=function() return "哈马迪可升级。" end
entry.GetAddedTurn=function() return 227 end
entry.GetEndTurnBlocking=function() return 0 end
entry.IsTargetValid=function() return true end
entry.GetTarget=function() return 0,1900555,1 end
local u={GetID=function() return 1900555 end,GetOwner=function() return 0 end}
u.GetExperience=function()return {HasPromotion=function()return false end}end
Players[0].GetUnits=function() return {FindID=function() return u end} end
UnitCommandTypes={PROMOTE=2}
UnitCommandResults={PROMOTIONS=4}
GameInfo={UnitPromotions={[33]={Index=33,UnitPromotionType="PROMOTION_SPY_QUARTERMASTER"}}}
UnitManager={CanStartCommand=function(unit,op,ui,results)
 assert(unit==u and op==2 and ui==false and results==true)
 return QUALIFIED,{[4]={33}}
end}
""".replace("QUALIFIED", qualification))
    notice, = asyncio.run(GameState(conn).get_notifications())
    assert notice.promotion_unit_present is True
    assert notice.promotion_available is {"true": True, "false": False}.get(qualification)
    for text in (narrate_notifications([notice]), GameState._build_turn_report(227, 228, [], [notice])):
        assert "哈马迪" in text
        assert ("promotion unavailable now" in text) == (qualification == "false")
        assert ("promotion eligibility unknown" in text) == (qualification in {"0", "nil"})
        assert ("unit list" in text) == (qualification != "false")


@pytest.mark.parametrize("size,current,expected", [
    ("0", "0", False), ("1", "0", True), ("1", "-249", False),
    ("1", "nil", None), ("-1", "0", None), ("0.5", "0", None),
])
def test_production_choice_never_proves_completion_over_an_interrupted_queue(size, current, expected):
    conn = NotificationConn()
    conn.lua.execute("""
PlayerComponentTypes={CITY=2}
EndTurnBlockingTypes={NO_ENDTURN_BLOCKING=0}
entry.GetTypeName=function() return "NOTIFICATION_CHOOSE_CITY_PRODUCTION" end
entry.GetMessage=function() return "选择生产项目" end
entry.GetSummary=function() return "该城市的生产已完成。" end
entry.GetEndTurnBlocking=function() return 123 end
entry.IsTargetValid=function() return true end
entry.GetTarget=function() return 0,131073,2 end
local q={GetSize=function() return SIZE end, GetCurrentProductionTypeHash=function() return HASH end}
local c={GetOwner=function()return 0 end,GetID=function()return 131073 end,GetBuildQueue=function()return q end}
Players[0].GetCities=function() return {FindID=function()return c end} end
""".replace("SIZE", size).replace("HASH", current))
    notice, = asyncio.run(GameState(conn).get_notifications())
    assert notice.production_head_unknown is expected and notice.is_action_required
    for text in (narrate_notifications([notice]), GameState._build_turn_report(227, 228, [], [notice])):
        assert "选择生产项目" in text
        if expected:
            assert "生产已完成" not in text and "completion unconfirmed" in text
            assert "city production 131073" in text
        else:
            assert "city list" in text and "queue nonempty" not in text
