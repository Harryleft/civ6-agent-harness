"""Attribute native notifications to one observed assignment, never to a balance delta."""

from __future__ import annotations

import re


# A casualty report can name the mission, but its notification type says
# nothing about the mission result.
_MISSIONS = {
    "BREACH_DAM": "破坏堤坝", "COUNTERSPY": "反间谍", "DISRUPT_ROCKETRY": "破坏火箭研究",
    "FABRICATE_SCANDAL": "捏造丑闻", "FOMENT_UNREST": "煽动骚乱", "GAIN_SOURCES": "获取信息源",
    "GREAT_WORK_HEIST": "偷窃巨作", "LISTENING_POST": "情报站", "NEUTRALIZE_GOVERNOR": "陷害总督",
    "RECRUIT_PARTISANS": "招募游击队员", "SABOTAGE_PRODUCTION": "破坏生产",
    "SIPHON_FUNDS": "抽取资金", "STEAL_TECH_BOOST": "窃取科技提升", "ZOMBIFY": "僵尸化",
}
_OPERATIONS = {"CITY_SOURCES_GAINED": "GAIN_SOURCES", "COUNTERSPY_PROMOTED": "COUNTERSPY"}
_FATES = {"KILLED": "killed", "CAPTURED": "captured"}


def native_outcome(record: dict) -> dict | None:
    """The overview resolves the operation first, then the escape (EspionageSupport.lua)."""
    initial, escape = record.get("initial"), record.get("escape")
    if initial in ("SUCCESS_MUST_ESCAPE", "FAIL_MUST_ESCAPE"):
        # In the escape field FAIL_MUST_ESCAPE means the pursuers failed.
        if escape not in ("FAIL_MUST_ESCAPE", "CAPTURED", "KILLED"):
            return None
        fate = _FATES.get(escape, "escaped")
    elif initial in ("SUCCESS_UNDETECTED", "FAIL_UNDETECTED", "CAPTURED", "KILLED") and escape == "NO_RESULT":
        fate = _FATES.get(initial)
    else:
        return None
    if record["mission"] == "COUNTERSPY":
        # Only a completed history row is evidence. Expiry alone proves nothing.
        return dict(result="success", detected=None, fate=None, reward=None)
    return dict(result="success" if initial.startswith("SUCCESS_") else "failure",
                detected=not initial.endswith("_UNDETECTED"), fate=fate, reward=None)


def _reward(mission: str, summary: str) -> dict | None:
    if mission == "GAIN_SOURCES":
        match = (re.search(r"以(\d{1,3})级以上的级别工作(\d{1,3})回合", summary)
                 or re.search(r"operate at (\d{1,3}) levels? higher for (\d{1,3}) turns?\b", summary, re.I))
        if match:
            return {"level_bonus": int(match[1]), "turns": int(match[2])}
    if mission == "NEUTRALIZE_GOVERNOR":
        match = re.search(r"(\d{1,3})回合内无法行使职责|disabled for (\d{1,3}) turns?", summary, re.I)
        if match:
            return {"governor_disabled_turns": int(match[1] or match[2])}
    if mission == "SIPHON_FUNDS":
        match = re.search(r"(?:窃取了?|抽取了?|siphoned |stole )\s*(\d{1,9})\s*(?:\[ICON_Gold\]\s*)?(?:金币|gold\b)", summary, re.I)
        if match:
            return {"gold": int(match[1])}
    return None


def _report(kind: str, mission: str | None, summary: str, title: str) -> dict | None:
    fate = _FATES.get(kind)
    escaped = kind == "ESCAPED_CAPTURE"
    text = title + " " + summary
    result = None
    if fate or escaped or kind in ("MISSION_FAILED", "MISSION_SUCCESS"):
        named = {op for op, label in _MISSIONS.items() if f"执行{label}任务" in summary
                 or op.replace("_", " ").casefold() in summary.casefold()}
        if mission and (named or re.search(r"执行.+?任务", summary)) and named != {mission}:
            return None
        if not fate and not escaped:
            if not named:
                return None
            result = "failure" if kind == "MISSION_FAILED" else "success"
    elif _OPERATIONS.get(kind, kind) == mission:
        # A counterspy promotion proves an individual intervention, not the
        # successful conclusion of the full assignment.
        if kind != "COUNTERSPY_PROMOTED":
            failed = re.search(r"失败|未能|未成功|\b(?:failed|unsuccessful|not successful)\b", text, re.I)
            success = kind == "CITY_SOURCES_GAINED" or re.search(
                r"^成功|(?<!未)成功(?:陷害|除掉|破坏|窃取|抽取)|完成了在.+情报站的工作|(?<!not )\bsuccessful(?:ly)?\b",
                text, re.I)
            if failed and not success:
                result = "failure"
            elif success and not failed:
                result = "success"
    else:
        return None
    detected = None
    exposed = fate or escaped or re.search(r"已被发现|但被发现|身份暴露|\b(?:was|been) detected\b", summary, re.I)
    hidden = re.search(r"未被发现|没有被发现|\b(?:undetected|not detected)\b", summary, re.I)
    if exposed and not hidden:
        detected = True
    elif hidden and not exposed:
        detected = False
    return {"result": result, "reward": _reward(mission, summary) if result == "success" else None,
            "detected": detected, "fate": fate}


def mission_evidence(notices: list[dict], *, name: str, unit_id: int | None, x: int, y: int,
                     mission: str | None, start_turn: int, turn: int, city_name: str | None = None) -> list[dict]:
    """Keep text-only evidence separate from facts bound to the original full local ID."""
    evidence = []
    if not name.strip() or (mission is not None and mission not in _MISSIONS):
        return evidence
    actor = re.compile(r"(?:您的(?:探员|间谍)|\byour (?:agent|spy)\s+)" + re.escape(name)
                       + r"(?=在|已|完成|获得|成功|未能|未成功|被|\W|$)", re.I)
    city = None
    if city_name and city_name != "none":
        # A place name can itself be a prefix of a different city name.
        city = re.compile(r"(?:(?<!\w)|在|与|陷害)" + re.escape(city_name)
                          + r"(?=的|执行|情报站|成功|内部|\W|$)", re.I)
    for notice in notices:
        if not isinstance(notice, dict):
            continue
        key, when = notice.get("type_name"), notice.get("turn")
        if not isinstance(key, str) or not key.startswith("NOTIFICATION_SPY_") or type(when) is not int:
            continue
        kind = key.removeprefix("NOTIFICATION_SPY_")
        if mission is None and kind not in _FATES:
            continue
        # A notice already visible when a spy starts the next operation can
        # describe its previous assignment, even if it is the same mission.
        if not start_turn < when <= turn:
            continue
        location = notice.get("x"), notice.get("y")
        if any(type(v) is not int for v in location):
            continue
        placed = location not in ((-1, -1), (-9999, -9999))
        if placed and (min(location) < 0 or location != (x, y)):
            continue
        summary, title = notice.get("summary", ""), notice.get("message", "")
        if not isinstance(summary, str) or not isinstance(title, str):
            continue
        target = notice.get("spy_unit_id")
        if target is not None and (type(target) is not int or not 0 <= target <= 0xFFFFFFFF
                                   or (unit_id is not None and (type(unit_id) is not int or target != unit_id))):
            continue
        if not actor.search(summary):
            continue
        if not placed and city and not city.search(summary):
            continue
        report = _report(kind, mission, summary, title)
        if report is None:
            continue
        verified = target is not None and unit_id is not None
        if not verified:
            report = {field: None for field in report} | {f"reported_{k}": v for k, v in report.items()}
        event = dict(turn=when, type=key, message=title, summary=summary, spy_unit_id=target,
                     identity="verified" if verified else "candidate", **report)
        if kind == "CITY_SOURCES_GAINED":
            event.update(x=location[0], y=location[1])
        if event not in evidence:
            evidence.append(event)
    return evidence


def corroborate_sources(assignment: dict) -> None:
    """Link a city-level reward to one order without inventing a unit target."""
    due = assignment["due_turn"]
    if (assignment["mission"] != "GAIN_SOURCES" or not assignment.get("unique_completion")
            or not assignment.get("order_sequence") or type(due) is not int
            or assignment["last_active_turn"] != due - 1 or assignment["first_inactive_turn"] != due
            or assignment["next_status"] != "idle" or assignment["conflicts"]
            or assignment["result"] == "failure" or len(assignment["evidence"]) != 1):
        return
    event, = assignment["evidence"]
    reward = event.get("reported_reward")
    if (event["type"] != "NOTIFICATION_SPY_CITY_SOURCES_GAINED" or event["turn"] != due
            or event["identity"] != "candidate" or event["spy_unit_id"] is not None
            or (event["x"], event["y"]) != (assignment["x"], assignment["y"])
            or event["reported_result"] != "success" or not reward):
        return
    # Even with matching coordinates, require the exact actor and city in
    # LOC_NOTIFICATION_SPY_CITY_SOURCES_GAINED_SUMMARY. A prefix of another
    # agent's name or an unrelated number in a custom text is insufficient.
    name, city = assignment["name"], assignment["city_name"]
    bonus, turns = reward["level_bonus"], reward["turns"]
    if not city or city == "none" or min(bonus, turns) <= 0:
        return
    remaining = assignment.get("source_turns_at_completion")
    if remaining is not None and not assignment.get("source_turns_at_start", 0) < remaining <= turns:
        assignment["conflicts"].append("source_turns")
        return
    if event["summary"] not in (
        f"您的探员{name}获得了与{city}内部运作相关的信息。您的间谍在那座城市将以{bonus}级以上的级别工作{turns}回合。",
        f"Your agent {name} has acquired sources knowledgeable of the inner workings of {city}. "
        f"Your spies in that city will operate at {bonus} levels higher for {turns} turns.",
    ):
        return
    if assignment["result"] is None:
        assignment.update(result="success", result_basis="corroborated")
    if assignment["reward"] is None:
        assignment.update(reward=reward.copy(), reward_basis="corroborated")
