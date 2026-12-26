"""Project spy observations in a debug session or replay its original receipts offline."""
from pathlib import Path
import re

from civ_mcp.devtools.decision_display import PENDING, REPLACEMENT_TOOLS
from civ_mcp.devtools.evidence import CommandError
from civ_mcp.devtools.turn_timing import valid_identity
from civ_mcp.planning import _decision, frame_from_result
from civ_mcp.planning.search import integer, require
from civ_mcp.results import explicit_outcome
from civ_mcp.spy_advice import advise, validate_preferences
from civ_mcp.spy_lifecycle import SpyTimeline


SPY_RECEIPTS = ("spy_action", "promote_unit", "end_turn")


def record_spy_order(timeline, request, event):
    """Only a matching, submitted and confirmed action may annotate a track."""
    if (event["tool"] not in SPY_RECEIPTS or (not timeline.identity and event["tool"] != "promote_unit")
            or request["sequence"] != event.get("request") or request["tool"] != event["tool"]
            or event.get("is_error") is not False or event.get("protocol_is_error") or event.get("evidence_error")
            or event["disposition"]["status"] != "confirmed"):
        return
    result = event["result"]
    outcome = explicit_outcome(result)
    if (not outcome or outcome["kind"] != "action" or outcome["status"] != "confirmed"
            or outcome["code"] is not None or result.get("isError")):
        return
    args, data = request["arguments"], outcome["data"]
    if event["tool"] == "end_turn":
        if (data.get("reopened") is True and data.get("submitted") is True
                and data.get("from_turn") == data.get("to_turn") == timeline.identity["turn"]):
            timeline.record_interruption(data.get("interrupted_spy"), event["sequence"])
        return
    uid, rid = args.get("unit_id"), data.get("request_id")
    if (type(uid) is not int or data.get("entity") != ["unit", uid] or data.get("submitted") is not True
            or not isinstance(rid, str) or not rid):
        return
    content = result.get("content")
    if (not isinstance(content, list) or len(content) != 1 or not isinstance(content[0], dict)
            or content[0].get("type") != "text" or not isinstance(content[0].get("text"), str)):
        return
    message = content[0]["text"]
    action = args.get("promotion_type" if event["tool"] == "promote_unit" else "action")
    if not isinstance(action, str):
        return
    if event["tool"] == "spy_action":
        action = ("escape:" + action.split(":", 1)[1].strip().upper()
                  if action.lower().startswith("escape:") else action.upper())
    order = dict(sequence=event["sequence"], request_id=rid, unit_id=uid, action=action)
    if event["tool"] == "promote_unit":
        if data.get("action") != "promote_unit" or not message.startswith(f"PROMOTED|unit:{uid}|{action},"):
            return
        if "scope" in data:
            if action.startswith("PROMOTION_SPY_") and valid_identity(data["scope"]):
                timeline.record_promotion(order, data["scope"])
            return
    elif action.startswith("escape:"):
        route = action.removeprefix("escape:")
        if data.get("action") != "spy_escape" or not message.startswith(f"ESCAPE_ROUTE_CONFIRMED|spy:{uid}|{route}|"):
            return
    else:
        x, y = args.get("target_x"), args.get("target_y")
        prefix = f"SPY_ASSIGNMENT_STARTED|spy:{uid}|{action}|target:{x},{y}|"
        if data.get("action") != "spy_assignment" or not message.startswith(prefix):
            return
        end = re.match(r"city:([0-9]{1,2}),([0-9]{1,10})\|end_turn:([0-9]{1,10})(?:\||$)", message[len(prefix):])
        if not end:
            return
        order.update(target=[x, y], city_owner=int(end[1]), city_id=int(end[2]), due_turn=int(end[3]))
    timeline.record_order(order)


def project_spies(timeline, result, *, sequence, view, preferences, blocked):
    """Keep projection errors local: never replace the original query receipt."""
    if blocked:
        extra = {"spy_observation_blocked": True}
        if view:
            extra["spy_lifecycle"] = dict(status="blocked", reason="Session or decision unconfirmed", submitted=False)
        return extra
    try:
        frame = frame_from_result(result)
        timeline.observe(frame, sequence)
        if not view:
            return {}
        value = timeline.report(history=view == "history")
        if view == "plan":
            value["plan"] = advise(frame["sections"]["spies"]["data"], preferences,
                                   promoted_this_turn=timeline.promoted_this_turn())
    except (CommandError, ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        value = dict(status="blocked", reason=str(exc), submitted=False)
    return {"spy_lifecycle": value} if view else {}


def read_spy_log(path: Path, *, through=None, preferences=None):
    """Never trust a saved projection or join across reloads, even on the same turn."""
    from civ_mcp.devtools.debug import strict_json

    validate_preferences(preferences)
    if through is not None:
        integer(through, 1)
    timeline = SpyTimeline()
    branches, skipped = [], []
    last = observed = legacy_frames = 0
    query = run = request = None
    legacy = False
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            event = strict_json(line)
            seq = integer(event["sequence"], 1)
            require(seq == last + 1, "Incomplete debug sequence")
            last = seq
            kind = event["event"]
            if seq == 1:
                run = event["run_id"]
                require(kind == "session_ready" and isinstance(run, str) and run, "Missing session header")
                legacy = set(event["runtime"]["pending"]) == PENDING - {"handoff"}
            require(event["run_id"] == run, "Mixed debug sessions")
            tool = event.get("tool")
            if kind == "tool_started":
                request = event
                query = None
                if tool in REPLACEMENT_TOOLS:
                    if timeline.identity:
                        branches.append(timeline.report(history=True))
                    timeline.reset()
                if tool == "get_decision_context":
                    args = event["arguments"]
                    if args.get("view") == "structured" and "spies" in (args.get("include") or []):
                        query = seq
            elif kind == "tool_result" and tool in SPY_RECEIPTS and request:
                record_spy_order(timeline, request, event)
            elif kind == "tool_result" and tool == "get_decision_context" and query is not None:
                require(integer(event["request"], 1) == query, "Unmatched decision response")
                query = None
                if (event["disposition"]["status"] != "ready" or event.get("evidence_error") or event.get("spy_observation_blocked")
                        or event["is_error"] or event.get("protocol_is_error")):
                    skipped.append(seq)
                else:
                    frame = _decision(event)
                    # Only older single-seat receipts predate the handoff flag.
                    if legacy and set(frame["pending"]) == PENDING - {"handoff"}:
                        frame["pending"]["handoff"] = False
                        legacy_frames += 1
                    if frame["sections"]["outcome"]["data"] is not None:
                        if timeline.identity:
                            branches.append(timeline.report(history=True))
                            timeline.reset()
                        skipped.append(seq)
                    else:
                        if timeline.replaced(frame["identity"]):
                            branches.append(timeline.report(history=True))
                        timeline.observe(frame, seq)
                        observed += 1
                        roster = frame["sections"]["spies"]["data"]
            if through == last:
                break
    require(through is None or last == through, "Missing requested event")
    require(observed, "No ready structured spy observations")
    if timeline.identity:
        branches.append(timeline.report(history=True))
    report = dict(run_id=run, through=last, observations=observed, branches=branches,
                  skipped=skipped, legacy_frames=legacy_frames, submitted=False)
    if preferences is not None:
        require(timeline.sequence == last, "Select a ready spy observation with --through for offline advice")
        report["plan"] = advise(roster, preferences, promoted_this_turn=timeline.promoted_this_turn())
    return report
