import re
from itertools import islice
from pathlib import Path

from civ_mcp._runtime_helpers import dumps_json, is_int
from civ_mcp.devtools.commands import HelpRequested, parse_command
from civ_mcp.devtools.debug import _matches_action_confirmation
from civ_mcp.devtools.evidence import CommandError
from civ_mcp.operations import operation
from civ_mcp.planning.search import integer, require
from civ_mcp.planning.turn import checked
from civ_mcp.results import explicit_outcome

from . import record
from .audit import _native, _order


def _execution_preview(tail):
    last = tail[-1]
    preview = last if last["event"] == "dry_run" else None
    command = tail[0] if preview else last
    if command["event"] != "command":
        return None
    line = command.get("input")
    if not isinstance(line, str) or line.split(maxsplit=1)[:1] != ["city"]:
        return None
    try:
        intent = parse_command(line)
    except (CommandError, HelpRequested):
        return None
    if intent.tool != "set_city_production" or not intent.execute or intent.dry_run:
        return None
    args = intent.arguments
    if preview and (preview.get("tool") != intent.tool or preview.get("schema_valid") is not True
                    or preview.get("static_arguments_valid") is not True or preview.get("would_send") is not False
                    or dumps_json(preview.get("arguments"), sort_keys=True) != dumps_json(args, sort_keys=True)):
        return None
    return dict(command=command["sequence"], preview=preview and preview["sequence"],
                city=args["city_id"], item=args["item_name"])


def _calls(transcript, scope, first, through, tail):
    request = None
    n = 0
    for branch, event in islice(record.events(transcript), through):
        n = integer(event["sequence"], 1)
        if n < first - 1:
            continue
        require(branch == scope[1] and event["run_id"] == scope[0], f"Different branch #{n}")
        if n >= through - 1:
            tail.append(event)
        kind = event["event"]
        if kind == "tool_started":
            require(request is None, f"Missing response before #{n}")
            request = event
        elif kind in ("tool_result", "tool_outcome_unknown"):
            require(request and request["sequence"] == integer(event["request"], 1)
                    and request["tool"] == event["tool"], f"Broken request #{n}")
            yield request, event if kind == "tool_result" else None
            request = None
    require(n == through, "Incomplete transcript")
    if request:
        yield request, None


def _production(request, event, advice, turn, status):
    if status == "confirmed":
        result = event["result"]
        text = result["content"][0]["text"]
        structured = result["structuredContent"]
        require(structured["outcome"]["kind"] == "action" and structured.get("result", text) == text,
                f"Inconsistent production receipt #{event['sequence']}")
        event = dict(event, result=dict(result, structuredContent=dict(structured, result=text)))
    return dict(_order(request, event, advice, turn), completed_turn=None, completed_sequence=None)


def _production_confirmation(event, data, unresolved, pending):
    receipt = explicit_outcome({"structuredContent": {"outcome": data.get("action_confirmation")}})
    if (not receipt or receipt["status"] != "confirmed" or receipt["code"] is not None
            or event["result"]["structuredContent"]["outcome"]["kind"] != "query"):
        return
    facts = receipt["data"]
    token = facts.get("request_id")
    if not _matches_action_confirmation(receipt, token) or facts.get("submitted") is not True:
        return
    order = unresolved.get(token)
    message = receipt.get("message")
    if (order and order["request"] in pending and facts.get("action") == "production"
            and facts.get("entity") == ["city", order["city"]] and isinstance(message, str)
            and message.split("|")[:2] == ["PRODUCING", order["item"]]):
        order.update(native="confirmed", confirmation_sequence=event["sequence"])
        del pending[order["request"]]


def _turn_observation(item, event, data):
    item["next_command"] = data.get("next_command") or "pending"
    item.pop("observed_turn", None)
    observed = data.get("observed_turn")
    if observed is None:
        text = event["result"]["content"][0]["text"]
        matches = re.findall(r"\| observed_turn=([0-9]{1,10}) (?=\|)", text)
        if len(matches) == 1:
            observed = int(matches[0])
    if is_int(observed, 0):
        item["observed_turn"] = observed


def _readback(active, cities, turn, n):
    for cid, order in list(active.items()):
        city = cities.get(cid)
        if city and order["turn"] == turn and order["readback"] is None:
            actual = city["currently_building"]
            known = actual not in (None, "QUEUE_CURRENT_ITEM_UNKNOWN")
            order.update(readback=n, observed=actual, remaining=city["production_turns_left"],
                         readback_match=actual == order["item"] if known else None)
        if not city or city["currently_building"] != order["item"]:
            del active[cid]


def _completions(active, cities, event, turn):
    result = event["result"]
    message = result["content"][0]["text"]
    if result["structuredContent"].get("result", message) != message:
        return
    events = message.partition("\n== Events ==\n")[2].split("\n\n", 1)[0].splitlines()
    names = [city["name"] for city in cities.values()]
    for cid, order in list(active.items()):
        if order["native"] != "confirmed" or not order["readback_match"] or cid not in cities:
            continue
        name = cities[cid]["name"]
        prefix = f"  >> {name} finished building {order['item']}. Now: "
        if names.count(name) == 1 and sum(line.startswith(prefix) for line in events) == 1:
            order.update(completed_turn=turn, completed_sequence=event["sequence"])
            del active[cid]


def trace(transcript: Path, rows: list[dict], through: int) -> dict:
    integer(through, 1)
    require(rows, "Missing decisions")
    scope = rows[0]["scope"]
    decisions = {}
    previous = 0
    for row in rows:
        seq = integer(row["sequence"], 1)
        require(previous < seq <= through and row["scope"] == scope, "Different branch or stale decision")
        decisions[seq] = row
        previous = seq
    turn = rows[0]["state"]["turn"]
    orders, active, cities, pending = [], {}, {}, {}
    unresolved = {}
    terminal = advice = observation = transition = None
    turn_request = terminal_request = None
    tail = []
    for request, event in _calls(transcript, scope, rows[0]["sequence"], through, tail):
        tool, seq = request["tool"], request["sequence"]
        n = event["sequence"] if event else seq
        status, data = _native(event)
        if terminal and not operation(tool).readonly:
            require(tool == "end_turn" and terminal_request is not None and pending.get("turn") is terminal_request
                    and status == "confirmed" and data.get("terminal") is True
                    and not any(k in data for k in ("to_turn", "reopened")) and data.get("submitted") is not True,
                    f"Action after terminal #{n}")
        if tool == "get_decision_context" and event and event["disposition"]["status"] == "ready":
            if request["arguments"].get("view") in ("compact", "brief"):
                continue
            frame = record.ready(event)
            if n not in decisions and not isinstance(frame["sections"]["cities"].get("data"), dict):
                continue
            identity = frame["identity"]
            require([identity[k] for k in ("civilization", "seed", "player_id")] == scope[3:]
                    and identity["turn"] == turn and not terminal, f"Wrong world or turn #{n}")
            facts = checked(frame)
            cities = {city["city_id"]: city for city in facts["cities"]["cities"]}
            observation = dict(sequence=n, turn=turn, cities=[
                dict(city=cid, name=c["name"], item=c["currently_building"], remaining=c["production_turns_left"])
                for cid, c in cities.items()
            ], wars=[p["civ_name"] for p in facts["diplomacy"] if p["has_met"] and p["is_at_war"]]
               if "diplomacy" in facts else None)
            _readback(active, cities, turn, n)
            if n in decisions:
                advice = decisions.pop(n)
                require(advice["state"]["turn"] == turn, f"Wrong decision turn #{n}")
            continue
        if tool == "set_city_production":
            order = _production(request, event, advice, turn, status)
            orders.append(order)
            if status not in {"not_submitted", "blocked"}:
                active[order["city"]] = order
            if status in {"pending", "unknown"} and data.get("action") == "production" and data.get("submitted") is True:
                token = data.get("request_id")
                if (isinstance(token, str) and token and data.get("entity") == ["city", order["city"]]
                        and event["result"]["structuredContent"]["outcome"]["kind"] == "action"):
                    unresolved[token] = order if token not in unresolved else None
        elif tool in ("get_cities", "get_units") and status == "observed":
            _production_confirmation(event, data, unresolved, pending)
        elif tool in ("edit_city_queue", "train_formation"):
            active.pop(request["arguments"]["city_id"], None)
        if tool == "end_turn" and "from_turn" in data:
            refused = (status == "not_submitted" and data.get("pending") is False
                       and data.get("submitted") is False and data["from_turn"] is None)
            require(refused or data["from_turn"] == turn, f"Wrong turn #{n}")
        if tool == "end_turn" and status == "confirmed":
            require(event["result"]["structuredContent"]["outcome"]["kind"] == "action", f"Invalid turn receipt #{n}")
            original = pending.pop("turn", None)
            if original:
                original.pop("observed_turn", None)
            turn_request = None
            advice = None
            if not data.get("terminal") or "to_turn" in data:
                require(data.get("from_turn") == turn and data.get("to_turn") == turn + (not data.get("reopened")),
                        f"Turn gap #{n}")
                transition = dict(sequence=n, start=turn, end=data["to_turn"], unresolved=original)
                turn = data["to_turn"]
                if not data.get("reopened"):
                    _completions(active, cities, event, turn)
                    cities = {}
        elif tool == "get_turn_status" and "turn" in pending and data.get("pending") is True:
            _turn_observation(pending["turn"], event, data)
            if (not terminal and status == "observed" and data.get("terminal") is True
                    and data.get("phase") == "GAME_OVER" and data.get("next_command") == "turn end"
                    and event["result"]["structuredContent"]["outcome"]["kind"] == "query"
                    and pending["turn"].get("observed_turn") == turn):
                terminal_request = turn_request
        elif not operation(tool).readonly and (not event or status in {"unknown", "pending"}):
            if event and event["disposition"]["status"] == "reported":
                continue
            key = "turn" if tool == "end_turn" else seq
            item = pending.setdefault(key, dict(request=seq, tool=tool))
            if item["request"] == seq and data.get("submitted") is True:
                item["submitted"] = True
            if (key == "turn" and item["request"] == seq and data.get("from_turn") == turn
                    and data.get("pending") is True and data.get("submitted") is True):
                turn_request = item
            hint = event["disposition"].get("next_command") if event else None
            item["next_command"] = data.get("next_command") or hint or "pending"
        if data.get("terminal") is True and status in {"confirmed", "observed"}:
            verdict = data.get("is_defeat")
            require(type(verdict) is bool and (not terminal or terminal["is_defeat"] == verdict)
                    and (not terminal or not terminal["victory_type"] or not data.get("victory_type")
                         or terminal["victory_type"] == data["victory_type"]),
                    f"Unclear verdict #{n}")
            terminal = terminal or dict(turn=turn, sequence=n, is_defeat=verdict,
                                        victory_type=data.get("victory_type"),
                                        message=event["result"]["content"][0]["text"])
    require(not decisions, "Unmatched decision")
    return dict(orders=orders, pending=list(pending.values()), terminal=terminal, turn=turn,
                observation=observation, transition=transition, execution_preview=_execution_preview(tail))
