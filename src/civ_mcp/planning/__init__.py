"""Advisory, offline optimizer. No action dispatch or mutable session state."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

from civ_mcp.results import explicit_outcome
from .models import congress, race
from .search import compare_choices, compare_information, integer, require, solve
from .turn import turn_model
from .victory import verify_bounds as verify_victory_bounds


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode()).hexdigest()


def optimize(source, *, preferences=None, nodes=20000, compare=False, focus=None, options=None):
    """Return certified objective intervals within the stated model only."""
    require(isinstance(source, dict), "Expected an object")
    integer(nodes, 1)
    require(options is None or focus is not None, "Options require a focus group")
    require(focus is None or not compare, "Use focus and information comparison separately")
    result = dict(advisory=True, submitted=False, input_sha256=digest(source))
    if "kind" in source:
        require(preferences is None, "Preferences require a structured decision")
        kind = source["kind"]
        if kind == "victory":
            from .victory import solve_victory
            require(focus is None and not compare, "Victory graphs use observed history, not focus or compare")
            return dict(result, kind=kind, **solve_victory(source, nodes))
        if kind == "portfolio":
            model = {k: v for k, v in source.items() if k != "kind"}
            context = dict(scope="declared options, resources and scenario gains only")
        elif kind == "congress":
            model, context = congress(source)
        elif kind == "race":
            model, context = race(source)
        else:
            raise ValueError("Unknown planning model")
    else:
        kind = "turn"
        result["identity"] = source.get("identity")
        model, context = turn_model(source, {} if preferences is None else preferences, focus=focus)
    result.update(kind=kind, context=context)
    if preferences is not None:
        result["preferences"] = preferences
    if model is None:
        return dict(result, status="no_candidates", stop_reason="no_scored_choices", policy=[], first_decisions=[])
    result["model_sha256"] = digest(model)
    if focus is not None:
        result.update(compare_choices(model, focus, options, nodes))
        quotes = context.pop("quotes", {})
        for row in result["alternatives"]:
            row.update(quotes.get(row["choice"], {}))
        return result
    if compare:
        comparison = compare_information(model, nodes)
        result.update(comparison.pop("informed"), **comparison)
    else:
        result.update(solve(model, nodes))
    result["first_decisions"] = [step for step in result["policy"] if not step["history"]
                                 and not (kind == "race" and step["group"] == "base")
                                 and not (kind == "turn" and step["choice"] == "hold")]
    return result


def frame_from_result(result):
    from civ_mcp.devtools.debug import strict_json
    require(isinstance(result, dict) and result.get("isError") is not True, "Failed response")
    content = result["content"]
    require(len(content) == 1 and content[0]["type"] == "text", "Expected a single decision response")
    text = content[0]["text"]
    frame = strict_json(text)
    if "structuredContent" in result:
        outcome = explicit_outcome(result)
        require(outcome and outcome["kind"] == "query" and outcome["status"] == "ready"
                and outcome["code"] is None and digest(outcome["data"]) == digest(frame)
                and result["structuredContent"].get("result", text) == text, "Inconsistent decision response")
    require("kind" not in frame, "Expected decision facts")
    return frame


def read_source(path: Path, sequence=None):
    from civ_mcp.devtools.debug import strict_json
    if sequence is None:
        obj = strict_json(path.read_text(encoding="utf-8"))
        return frame_from_result(obj) if "content" in obj else obj
    integer(sequence, 1)
    with path.open(encoding="utf-8") as f:
        events = [row for line in f if (row := strict_json(line)).get("sequence") == sequence]
    require(len(events) == 1, "Missing or ambiguous event sequence")
    return _decision(events[0])


def _decision(event):
    require(event["event"] == "tool_result" and event["tool"] == "get_decision_context"
            and event["is_error"] is False and event["disposition"]["status"] == "ready"
            and not event.get("evidence_error") and not event.get("protocol_is_error"), "Not a ready decision event")
    return frame_from_result(event["result"])


def read_pair(path: Path, previous, current):
    """Do not combine branches, including reloads of the same seed on the same turn."""
    from civ_mcp.devtools.debug import strict_json
    from civ_mcp.devtools.decision_display import REPLACEMENT_TOOLS
    from .observations import changes

    require(integer(previous, 1) < integer(current, 1), "Previous sequence must precede current")
    first = last = None
    expected = previous
    with path.open(encoding="utf-8") as f:
        for line in f:
            event = strict_json(line)
            n = integer(event["sequence"], 1)
            if not previous <= n <= current:
                require(first is None or last is not None, "Out-of-order log")
                continue
            require(n == expected, "Incomplete or ambiguous history")
            expected += 1
            if n == previous:
                first = event
            replacement = event.get("tool") in REPLACEMENT_TOOLS and event["event"] != "dry_run"
            require(event["run_id"] and event["run_id"] == first["run_id"] and not replacement,
                    "Session or game replacement between observations")
            if n == current:
                last = event
    require(first and last, "Missing decision sequence")
    old, new = _decision(first), _decision(last)
    return new, dict(sequences=[previous, current], previous_sha256=digest(old), **changes(old, new))
