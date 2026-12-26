"""Agent and mission attribution through the notification reader and observed decisions."""

import asyncio
from dataclasses import asdict

import pytest

from civ_api import GameState, SpyTimeline, lua, mission_evidence
from test_decision_domains import Egypt
from test_game_state import _json_frame, _snap, _unit
from test_notification_details import NotificationConn
from test_spy_lifecycle import AGENT, frame


def governor_notice(target="0,1638409,1", valid="true"):
    # EM844: the success and promotion notices shared a valid original UNIT
    # target. The casualty notice on the same screen had no target.
    conn = NotificationConn()
    conn.lua.execute(f"""
PlayerComponentTypes={{UNIT=1}}
entry.GetTypeName=function() return 'NOTIFICATION_SPY_NEUTRALIZE_GOVERNOR' end
entry.GetMessage=function() return '成功陷害总督' end
entry.GetSummary=function() return '您的探员穆纳伊萨成功陷害瓦克卡布纳尔的总督，使其3回合内无法行使职责。' end
entry.GetLocation=function() return -9999,-9999 end
entry.IsTargetValid=function() return {valid} end
entry.GetTarget=function() return {target} end
""")
    row, = asyncio.run(GameState(conn).get_notifications())
    return asdict(row)


def governor_report(*notices):
    return mission_evidence(list(notices), name="穆纳伊萨", unit_id=1638409, x=15, y=17,
                            mission="NEUTRALIZE_GOVERNOR", start_turn=56, turn=60, city_name="瓦克卡布纳尔")


def test_valid_target_links_reward_once_even_without_coordinates():
    row = governor_notice()
    assert row["spy_unit_id"] == 1638409
    item, = governor_report(row, row)
    assert item["identity"] == "verified" and item["result"] == "success"
    assert item["reward"] == {"governor_disabled_turns": 3}
    assert item["detected"] is None and item["fate"] is None


@pytest.mark.parametrize("target,valid", [
    ("0,1638409,1", "false"), ("1,1638409,1", "true"), ("0,1638409,2", "true"),
    ("0,-1,1", "true"), ("0,1.5,1", "true"), ("0,4294967296,1", "true"), ("error('unavailable')", "true")
])
def test_missing_local_target_never_confirms_a_reward(target, valid):
    row = governor_notice(target, valid)
    assert "spy_unit_id" not in row
    item, = governor_report(row)
    assert item["identity"] == "candidate" and item["reported_result"] == "success"
    assert item["reward"] is None and item["result"] is None
    assert item["reported_reward"] == {"governor_disabled_turns": 3}


def test_wrong_agent_mission_or_window_never_reuses_a_notice():
    row = governor_notice()
    for patch in ({"spy_unit_id": 9}, {"spy_unit_id": True}, {"turn": 56}, {"turn": 61},
                  {"turn": True}, {"type_name": "NOTIFICATION_SPY_ENEMY_NEUTRALIZE_GOVERNOR"},
                  {"type_name": "NOTIFICATION_SPY_LISTENING_POST"}, {"x": 16, "y": 17},
                  {"summary": row["summary"].replace("穆纳伊萨", "穆纳伊萨尔")},
                  {"summary": row["summary"].replace("瓦克卡布纳尔", "瓦克卡布纳尔城")},
                  {"summary": row["summary"].replace("瓦克卡布纳尔", "邯郸")}):
        assert governor_report(row | patch) == []


@pytest.mark.parametrize("same_name", [True, False])
def test_full_native_target_disambiguates_colocated_spies_in_turn_report(same_name):
    # Even an identical name and low 16-bit unit slot cannot replace a full ID.
    lost = _unit(2293766, name="阿迪亚拉图", x=16, y=19)
    other = _unit(2359296, name=lost.name, x=16, y=19)
    lost.unit_type = other.unit_type = "UNIT_SPY"
    before = _snap(turn=245, units={u.unit_id: u for u in ([lost, other] if same_name else [lost])})
    after = _snap(turn=246, units={other.unit_id: other} if same_name else {})
    row = ["NOTIF", "NOTIFICATION_SPY_KILLED", "间谍已被杀", 246, 16, 19,
           "您的探员阿迪亚拉图在日内瓦执行捏造丑闻任务时被杀！", False]

    def event_for(target_id):
        notices = lua.parse_notifications_response(_json_frame("NOTIF", row + [target_id], ["TOTAL", 1, 1]))
        event, = GameState._diff_snapshots(before, after, notices)
        return event.message

    assert "NOTIFICATION_SPY_KILLED (unit ID verified)" in event_for(lost.unit_id)
    assert "cause unknown" in event_for(lost.unit_id + 65536)
    assert "cause unknown" in event_for(other.unit_id)


def test_separate_scandal_success_and_death_with_no_native_targets():
    # IV195: both messages arrived together. Neither identifies a native unit.
    notices = [
        dict(type_name="NOTIFICATION_SPY_FABRICATE_SCANDAL", message="成功捏造丑闻", turn=232, x=-1, y=-1,
             summary="您的探员阿梅斯在库马西成功除掉了敌方使者。"),
        dict(type_name="NOTIFICATION_SPY_KILLED", message="间谍已被杀", turn=232, x=17, y=32,
             summary="您的探员阿梅斯在库马西执行捏造丑闻任务时被杀！"),
    ]
    def reports(mission):
        return mission_evidence(notices, name="阿梅斯", unit_id=1769472, x=17, y=32,
                                mission=mission, start_turn=229, turn=232, city_name="库马西")
    success, killed = reports("FABRICATE_SCANDAL")
    assert success["reported_result"] == "success" and success["result"] is None
    assert killed["reported_fate"] == "killed" and killed["reported_result"] is None and killed["fate"] is None
    assert reports("GAIN_SOURCES") == []


def test_capture_only_reports_fate_not_whether_rocketry_was_disrupted():
    row = dict(type_name="NOTIFICATION_SPY_CAPTURED", message="间谍被俘", turn=231, x=20, y=29,
               summary="您的探员哈马迪在邯郸执行破坏火箭研究任务时被捕！")
    for target in ({}, {"spy_unit_id": 1900555}):
        item, = mission_evidence([row | target], name="哈马迪", unit_id=1900555, x=20, y=29,
                                 mission="DISRUPT_ROCKETRY", start_turn=227, turn=231)
        assert item["fate"] == ("captured" if target else None)
        assert item["result"] is None and item["reward"] is None


@pytest.mark.parametrize("kind,message,summary,mission,result,reward", [
    ("CITY_SOURCES_GAINED", "已获得资源", "您的探员费米获得了与邯郸内部运作相关的信息。您的间谍在那座城市将以2级以上的级别工作12回合。",
     "GAIN_SOURCES", "success", {"level_bonus": 2, "turns": 12}),
    ("LISTENING_POST", "情报站已建成", "您的探员费米完成了在邯郸情报站的工作。", "LISTENING_POST", "success", None),
    ("SIPHON_FUNDS", "Siphon Funds", "Your Agent 费米 successfully siphoned 215 Gold.", "SIPHON_FUNDS", "success", {"gold": 215}),
    ("MISSION_FAILED", "Mission failed", "Your Spy 费米 failed to Siphon Funds.", "SIPHON_FUNDS", "failure", None),
    ("ESCAPED_CAPTURE", "间谍已逃离", "您的间谍费米已逃脱追捕并将在1回合后回到您的首都。", "SIPHON_FUNDS", None, None),
])
def test_reward_requires_explicit_mission_signal(kind, message, summary, mission, result, reward):
    event = dict(type_name="NOTIFICATION_SPY_" + kind, message=message, summary=summary,
                 turn=235, x=23, y=29, spy_unit_id=1703947)
    item, = mission_evidence([event], name="费米", unit_id=1703947, x=23, y=29, mission=mission,
                             start_turn=232, turn=235)
    assert item["result"] == result and item["reward"] == reward
    assert item["fate"] is None
    assert item["detected"] == (True if kind == "ESCAPED_CAPTURE" else None)


@pytest.mark.parametrize("body,detected", [
    (" but was detected.", True), (" and remained undetected.", False), (".", None),
])
def test_no_balance_or_exposure_inference_from_success(body, detected):
    row = dict(type_name="NOTIFICATION_SPY_SIPHON_FUNDS", turn=35, x=23, y=29, spy_unit_id=1703947,
               summary="Your Spy Femi was successful" + body + " Treasury balance: 200 Gold.")
    item, = mission_evidence([row], name="Femi", unit_id=1703947, x=23, y=29,
                             mission="SIPHON_FUNDS", start_turn=33, turn=35)
    assert item["result"] == "success" and item["reward"] is None
    assert item["detected"] is detected


def test_conflicting_title_and_summary_do_not_confirm_a_result():
    row = governor_notice()
    row["summary"] = row["summary"].replace("成功陷害", "未成功陷害")
    item, = governor_report(row)
    assert item["result"] is None and item["reward"] is None


def test_a_target_without_the_original_assignment_id_remains_a_candidate():
    item, = mission_evidence([governor_notice()], name="穆纳伊萨", unit_id=None, x=15, y=17,
                             mission="NEUTRALIZE_GOVERNOR", start_turn=56, turn=60)
    assert item["identity"] == "candidate" and item["reported_result"] == "success"
    assert item["result"] is None and item["reward"] is None


def test_previous_escape_does_not_expose_a_new_assignment():
    event = dict(type_name="NOTIFICATION_SPY_ESCAPED_CAPTURE", turn=235, x=23, y=29, spy_unit_id=1703947,
                 summary="您的间谍费米已逃脱追捕并将在1回合后回到您的首都。")
    assert not mission_evidence([event], name="费米", unit_id=1703947, x=23, y=29,
                                mission="SIPHON_FUNDS", start_turn=235, turn=236)


# Egypt T235, #406. This is a notice on the city plot, not a native unit target.
SOURCES = dict(type_name="NOTIFICATION_SPY_CITY_SOURCES_GAINED", message="已获得资源", x=23, y=29, turn=235,
               summary="您的探员费米获得了与邯郸内部运作相关的信息。您的间谍在那座城市将以2级以上的级别工作12回合。")
FEMI = dict(AGENT, name="费米", unit_id=1900555)


@pytest.fixture(scope="module")
def egypt():
    return Egypt().read()


def sources_timeline(egypt, *, notice=SOURCES, ordered=True, last=234, finished=235, extra=(), returned=FEMI):
    log = SpyTimeline()
    log.observe(frame(egypt, 231, FEMI), 188)
    if ordered:
        log.record_order(dict(sequence=198, request_id="acquire", unit_id=1900555, action="GAIN_SOURCES",
                              target=[23, 29], due_turn=235))
    active = dict(FEMI, status="on_mission", current_mission="GAIN_SOURCES", mission_end_turn=235)
    log.observe(frame(egypt, 231, active), 204)
    log.observe(frame(egypt, last, active, *extra), 400)
    log.observe(frame(egypt, finished, returned, *extra, notices=[notice, notice]), 406)
    return log


def test_corroboration_preserves_the_raw_targetless_notice_and_is_reversible(egypt):
    log = sources_timeline(egypt)
    job, = log.report(history=True)["spies"][0]["assignments"]
    assert job["result"] == "success" and job["reward"] == {"level_bonus": 2, "turns": 12}
    assert job["result_basis"] == job["reward_basis"] == "corroborated"
    event, = job["evidence"]
    assert event["identity"] == "candidate" and event["spy_unit_id"] is None
    assert event["result"] is event["reward"] is job["detected"] is job["fate"] is None
    assert event["reported_reward"] == job["reward"]
    conflict = dict(SOURCES, summary=SOURCES["summary"].replace("12回合", "10回合"))
    log.observe(frame(egypt, 236, FEMI, notices=[conflict]), 410)
    job = log.report()["spies"][0]["latest_assignment"]
    assert job["result"] is job["reward"] is None
    assert not job.get("result_basis") and not job.get("reward_basis")


@pytest.mark.parametrize("change", [
    dict(ordered=False), dict(last=233), dict(finished=236),
    dict(extra=[dict(FEMI, unit_id=1900555 + 65536)]),
    dict(returned=dict(FEMI, unit_id=1900555 + 65536)), dict(returned=dict(FEMI, city_owner=2)),
    dict(notice=dict(SOURCES, turn=234)), dict(notice=dict(SOURCES, x=-1, y=-1)),
    dict(notice=dict(SOURCES, summary=SOURCES["summary"].replace("邯郸", "邯郸城"))),
    dict(notice=dict(SOURCES, summary=SOURCES["summary"].replace("12回合", "0回合"))),
    dict(notice=dict(SOURCES, spy_unit_id=1900555 + 65536)),
])
def test_city_notice_cannot_credit_an_ambiguous_or_unobserved_completion(egypt, change):
    job = sources_timeline(egypt, **change).report()["spies"][0]["latest_assignment"]
    assert job["result"] is job["reward"] is None


def test_english_sources_bonus_also_requires_the_exact_actor_and_city(egypt):
    summary = ("Your agent 费米 has acquired sources knowledgeable of the inner workings of 邯郸. "
               "Your spies in that city will operate at 2 levels higher for 12 turns.")
    for city, expected in [("邯郸", {"level_bonus": 2, "turns": 12}), ("邯郸城", None)]:
        notice = dict(SOURCES, summary=summary.replace("邯郸", city), message="Sources Gained")
        job = sources_timeline(egypt, notice=notice).report()["spies"][0]["latest_assignment"]
        assert job["reward"] == expected


@pytest.mark.parametrize("remaining,expected", [(12, "success"), (11, "success"), (0, None), (13, None)])
def test_sources_native_duration_can_contradict_a_notification(egypt, remaining, expected):
    timeline = SpyTimeline()
    timeline.observe(frame(egypt, 231, FEMI), 1)
    timeline.record_order(dict(sequence=2, request_id="sources", unit_id=FEMI["unit_id"],
                               action="GAIN_SOURCES", target=[23, 29], due_turn=235))
    for seq, turn, left in [(3, 231, 0), (4, 234, 0), (5, 235, remaining)]:
        agent = FEMI if turn == 235 else dict(FEMI, status="on_mission", current_mission="GAIN_SOURCES", mission_end_turn=235)
        obs = frame(egypt, turn, agent, notices=[SOURCES] if turn == 235 else [])
        obs["sections"]["spies"]["source_turns"] = [dict(unit_id=FEMI["unit_id"], city_id=196610, turns=left)]
        timeline.observe(obs, seq)
    job = timeline.report()["spies"][0]["latest_assignment"]
    assert job["result"] == expected and job["source_turns_at_completion"] == remaining
    assert job["source_turns_at_start"] == 0
    if not expected:
        assert job["conflicts"] == ["source_turns"] and job["reward"] is None


@pytest.mark.parametrize("cities", [[196610, 99999, 99999], [99999, 99999, 99999], [196610, 99999, 196610]])
def test_sources_cannot_credit_a_replaced_city_or_different_order(egypt, cities):
    timeline = SpyTimeline()
    timeline.observe(frame(egypt, 231, FEMI), 1)
    timeline.record_order(dict(sequence=2, request_id="sources", unit_id=FEMI["unit_id"], city_owner=1, city_id=196610,
                               action="GAIN_SOURCES", target=[23, 29], due_turn=235))
    for seq, turn, city in zip((3, 4, 5), (231, 234, 235), cities):
        agent = FEMI if turn == 235 else dict(FEMI, status="on_mission", current_mission="GAIN_SOURCES", mission_end_turn=235)
        obs = frame(egypt, turn, agent, notices=[SOURCES] if turn == 235 else [])
        obs["sections"]["spies"]["source_turns"] = [dict(unit_id=FEMI["unit_id"], city_id=city,
                                                          turns=12 if turn == 235 else 0)]
        timeline.observe(obs, seq)
    assert timeline.report()["spies"][0]["latest_assignment"]["result"] is None
