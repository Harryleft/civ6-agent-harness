import argparse
import json
import re
from pathlib import Path

from civ_mcp.planning import digest
from civ_mcp.planning.search import require
from civ_mcp.planning.turn import checked
from civ_mcp.results import explicit_outcome

from . import defense, record, science
from .strategy import VERSIONS


def _calls(transcript, load):
    pending = None
    for branch, event in record.events(transcript):
        n = event["sequence"]
        if n > load and branch != load:
            break
        if event["event"] == "tool_started":
            pending = event
        if event["event"] != "tool_result" or n < load:
            continue
        require(pending and pending["sequence"] == event["request"]
                and pending["tool"] == event["tool"], f"Broken request #{n}")
        yield pending, event
        pending = None
    if pending and pending["sequence"] > load:
        yield pending, None


def _native(event):
    if not event or event.get("evidence_error") or event.get("protocol_is_error"):
        return "unknown", {}
    outcome = explicit_outcome(event["result"])
    if not outcome or outcome["status"] != event["disposition"]["status"]:
        return "unknown", {}
    if outcome["status"] in {"confirmed", "observed"} and (
            event["is_error"] or event["result"].get("isError") or outcome["code"] is not None):
        return "unknown", {}
    return outcome["status"], outcome["data"]


def _snapshot(data, turn, n):
    cities = data["cities"]["cities"]
    victory = data["victory"]
    me = next(p for p in victory["players"] if p["player_id"] == victory["local_player_id"])
    return dict(turn=turn, sequence=n, science=data["overview"]["science_yield"],
                techs=me["techs_researched"], military=me["military_strength"],
                wars=sorted(p["civ_name"] for p in data.get("diplomacy", []) if p["is_at_war"])
                if "diplomacy" in data else None,
                cities={str(c["city_id"]): [c["garrison_hp"], c["wall_hp"]] for c in cities},
                forces={str(u["unit_id"]): [u["unit_type"], u["health"]]
                        for u in data["units"] if u["combat_strength"] > 0},
                flight={p["name"]: [p["science_vp"], p["science_rate"]] for p in victory["players"]
                        if p["science_vp"] or p["science_rate"]})


def _order(request, event, row, turn):
    args = request["arguments"]
    city, item = args["city_id"], args["item_name"]
    expected = None
    if row and row["state"]["turn"] == turn:
        expected = next((s["choice"] for s in row["solver"]["first_decisions"]
                         if s["group"] == f"city:{city}"), None)
    status, data = _native(event)
    if status == "confirmed":
        receipt = event["result"]["structuredContent"].get("result", "").split("|")
        require(data.get("action") == "production" and data.get("entity") == ["city", city]
                and data.get("submitted") is True and receipt[:2] == ["PRODUCING", item],
                f"Inconsistent production receipt #{event['sequence']}")
    return dict(turn=turn, request=request["sequence"], sequence=event and event["sequence"],
                city=city, item=item, advice=row and row["sequence"], expected=expected,
                match=expected == f"produce:{args['item_type']}:{item}" if row else None,
                native=status, readback=None, observed=None, readback_match=None)


def audit(transcript: Path, ledger: Path, version: str, start: int, sha: str):
    match = re.fullmatch(r"(science|defense)-(\d+)\.jsonl", ledger.name)
    require(match and version in VERSIONS and re.fullmatch("[0-9a-f]{64}", sha), "Invalid audit inputs")
    scenario, load = match[1], int(match[2])
    policy = science.policy if scenario == "science" else defense.policy
    calls = _calls(transcript, load)
    request, saved = next(calls, (None, None))
    require(saved and saved["sequence"] == load and saved["tool"] == "load_game_save", "Missing load")
    args = request["arguments"]
    status, data = _native(saved)
    require(status == "confirmed" and data.get("checkpoint_verified") is True
            and args.get("expected_sha256") == sha and data["turn"] == start
            and data["save_name"] == args["save_name"], "Unverified checkpoint")
    rows = {r["sequence"]: r for r in record.verify(transcript, ledger, policy)}
    decisions = list(rows)
    first = rows[decisions[0]]
    scope = first["scope"]
    require(scope[:3] == [saved["run_id"], load, version], "Wrong branch or version")
    turn, last = start, load
    opening = terminal = advice = None
    orders, changes, attacks = [], [], []
    observations, pending = {}, {}
    for request, event in calls:
        tool = request["tool"]
        last = event["sequence"] if event else request["sequence"]
        status, data = _native(event)
        if tool == "set_city_production":
            require(not terminal, f"Production after terminal #{last}")
            order = _order(request, event, advice, turn)
            orders.append(order)
            pending[order["city"]] = order
        if not event:
            break
        if data.get("terminal") is True and status in {"confirmed", "observed"}:
            verdict = data.get("is_defeat")
            require(type(verdict) is bool and (not terminal or terminal["is_defeat"] == verdict),
                    f"Unclear verdict #{last}")
            terminal = terminal or dict(turn=turn, sequence=last, is_defeat=verdict,
                                        victory_type=data.get("victory_type"),
                                        message=event["result"]["content"][0]["text"])
            continue
        if tool == "end_turn":
            pending.clear()
            advice = None
            if status == "confirmed":
                require(data["from_turn"] == turn and data["to_turn"] == turn + (not data.get("reopened")),
                        f"Turn gap #{last}")
                turn = data["to_turn"]
        if tool in ("city_action", "unit_action") and request["arguments"].get("action") == "attack":
            attacks.append(dict(sequence=last, turn=turn, native=status))
        if tool != "get_decision_context" or event["disposition"]["status"] != "ready":
            continue
        frame = record.ready(event)
        identity = frame["identity"]
        require([identity[k] for k in ("civilization", "seed", "player_id")] == scope[3:]
                and identity["turn"] == turn and not terminal, f"Wrong world or turn #{last}")
        facts = checked(frame)
        if opening is None:
            require(turn == start, "Missing opening observation")
            opening = _snapshot(facts, turn, last)
            keys = ("overview", "cities", "units", "victory", "threats", "diplomacy", "research")
            fingerprint = digest(dict(identity=identity, facts={k: facts.get(k) for k in keys}))
        observations[turn] = _snapshot(facts, turn, last)
        for city in facts["cities"]["cities"]:
            order = pending.pop(city["city_id"], None)
            if order:
                actual = city["currently_building"]
                known = actual not in (None, "QUEUE_CURRENT_ITEM_UNKNOWN")
                order.update(readback=last, observed=actual, remaining=city["production_turns_left"],
                             readback_match=actual == order["item"] if known else None)
        if last in rows:
            advice = rows.pop(last)
            state = advice["state"]
            require(advice["solver"]["status"] in ("optimal", "no_candidates"), f"Unproven #{last}")
            if state.get("events") or state.get("intent", {}).get("phase") != (
                    changes[-1]["phase"] if changes else None):
                changes.append(dict(sequence=last, turn=turn, events=state.get("events", []),
                                    phase=state.get("intent", {}).get("phase"), arrival=state.get("arrival")))
    require(not rows and opening, "Unmatched decision")
    return dict(scenario=scenario, version=version, run=scope[0], load=load, save=args["save_name"],
                sha256=sha, start=start, end=turn, last_sequence=last, fingerprint=fingerprint,
                opening=opening, decisions=decisions, first_choices=first["solver"]["first_decisions"],
                terminal=terminal, censored=terminal is None, changes=changes, attacks=attacks,
                orders=orders, observations=list(observations.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("transcript", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("version", choices=VERSIONS)
    parser.add_argument("start", type=int)
    parser.add_argument("sha")
    print(json.dumps(audit(**vars(parser.parse_args())), ensure_ascii=False, allow_nan=False))
