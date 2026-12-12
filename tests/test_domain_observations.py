"""Domain readers own completeness; callers need not interpret wire markers."""

import pytest

from civ_api import observe_notifications_response
from civ_api import observe_gameover_response
from civ_api import observe_victory_progress_response
from test_units_aux_json_wire import frame, threat_row


@pytest.mark.parametrize('rows', [
    [["TOTAL", "broken"], ["NOTIF", "truncated"]],
    [["TOTAL", 1, 1]],
    [["TOTAL", 0, 0], ["TOTAL", 0, 0]],
    [["TOTAL", 0, 1]],
    [["TOTAL", 1, 0], ["NOTIF", "TYPE", "message", "bad", 0, 0, ""]],
    [["TOTAL", 1, 1], ["NOTIF", "truncated"]],
    [["TOTAL", 0, 0], ["unexpected"]],
])
def test_notification_counts_and_bad_rows_never_certify_an_empty_list(rows):
    assert not observe_notifications_response(frame("NOTIF", rows)).complete


@pytest.mark.parametrize('rows', [
    [["GAME_OVER"]],
    [["GAME_OVER", "garbage", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0]],
    [["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "unknown", "Trajan", 0]],
    [["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0, "bad"]],
    [["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0], ["GAME_ACTIVE"]],
    [["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0], ["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0]],
])
def test_terminal_witness_must_be_unique_and_complete(rows):
    observation = observe_gameover_response(frame("GAME_OVER", rows))
    assert not observation.complete and observation.value is None


@pytest.mark.parametrize(("column", "invalid"), [(2, 42), (3, ["victory"]), (5, True),
                                               (6, True), (6, 1.5), (6, "2")])
def test_terminal_witness_requires_native_identity_types(column, invalid):
    row = ["GAME_OVER", "VICTORY", "Rome", "VICTORY_SCORE", "alive", "Trajan", 0]
    row[column] = invalid
    assert not observe_gameover_response(frame("GAME_OVER", [row])).complete


@pytest.mark.parametrize('bad', [
    ["PLAYER", "truncated"],
    ["DEMO", "science", 0, "nan", 0, 0, 0],
    ["VICTORY_CONTACTS_KNOWN", "unknown"],
    ["CAPITAL", "Rome", "unknown"],
    ["VFACT", 1, "Rival", "garbage", 33.5, 0, 0, 0, 0, 1, 0, 0, 0, 0],
])
def test_victory_completion_marker_cannot_hide_malformed_facts(bad):
    rows = [
        ["VICTORY_CONTEXT", 12, 0],
        ["VICTORY_ENABLED_KNOWN", True],
        ["VFACT", 0, "Rome", 0, 33.5, 0, 0, 0, 0, 1, 0, 0, 0, 0],
        ["VICTORY_COMPLETE"],
    ]
    assert observe_victory_progress_response(frame("VICTORY_JSON", rows)).complete
    assert not observe_victory_progress_response(frame("VICTORY_JSON", [*rows, bad])).complete


@pytest.mark.parametrize('failure', [
    'entry.GetMessage=function() error("native read failed") end',
    'NotificationManager.Find=function() error("native lookup failed") end',
    'NotificationManager.Find=function() return nil end',
    'entry.IsDismissed=function() error("dismissal unavailable") end',
    'entry.IsDismissed=function() return nil end',
])
def test_native_notification_entry_failure_cannot_certify_an_empty_list(failure):
    import asyncio
    from test_notification_details import NotificationConn
    from civ_api import build_notifications_query
    from civ_api import SENTINEL

    conn = NotificationConn()
    conn.lua.execute(failure)
    rows = asyncio.run(conn.execute_write(build_notifications_query()))
    observation = observe_notifications_response([row for row in rows if row != SENTINEL])
    assert observation.value == []
    assert not observation.complete


@pytest.mark.parametrize(('first','second','attribute'), [
    (['CAPITAL', 0, True], ['CAPITAL', 0, False], 'capitals_held'),
    (['CULTURE_NATIVE', 0, 3], ['CULTURE_NATIVE', 0, 30], 'culture_turns_until_victory'),
    (['CULTURE_DOMINANCE', 0, 1, True], ['CULTURE_DOMINANCE', 0, 1, False], 'culture_dominance'),
])
def test_conflicting_victory_facts_for_one_subject_are_excluded(first, second, attribute):
    from civ_mcp.lua.victory import parse_victory_progress_response

    rows = [
        ['VICTORY_CONTEXT', 12, 0], ['VICTORY_ENABLED_KNOWN', True],
        ['VFACT', 0, 'Rome', 0, 33.5, 0, 0, 0, 0, 1, 0, 0, 0, 0],
        first, second, ['VICTORY_COMPLETE'],
    ]
    payload = frame('VICTORY_JSON', rows)
    observed = observe_victory_progress_response(payload)
    assert not observed.complete and not observed.value.complete
    assert getattr(observed.value, attribute) == {}
    with pytest.raises(ValueError):
        parse_victory_progress_response(payload)
