import argparse
import json
from pathlib import Path

from civ_mcp.planning import digest, frame_from_result
from . import tactical
from .production import decide, situation


SOURCE = "cd838ce10a214c52bc590e517af81c50"
V4 = "99bd4a1b45d99f035c948d7323453a947cfa8171fcfb23873cf7fcdc7365d1cd"
SAVE = "Qin07s0950T180"
SHA = "1819f6f022f23efa7431e02239f82e88fcac490f96349e704d4b8473aff378e2"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def signature(frame):
    data = {k: v["data"] for k, v in frame["sections"].items()}
    units = sorted((u["unit_id"], u["unit_type"], u["x"], u["y"], u["health"], u["activity"])
                   for u in data["units"])
    return digest(dict(state=situation(frame), identity=frame["identity"], units=units,
                       population=data["cities"]["cities"][0]["population"], score=data["overview"]["score"]))


def batches(events):
    calls = {}
    group = []
    run = None
    seq = 0
    for event in events:
        if "sequence" not in event:
            require(event["event"] == "command_finished", "Missing event sequence")
            continue
        if run is None:
            run = event["run_id"]
        require(event["run_id"] == run and event["sequence"] == seq+1, f"Broken session after #{seq}")
        seq = event["sequence"]
        if event["event"] == "tool_started":
            calls[event["sequence"]] = event
        if event["event"] != "tool_result":
            continue
        start = calls.pop(event["request"], None)
        require(start is not None, f"Missing request #{seq}")
        require(start["tool"] == event["tool"] and start["run_id"] == event["run_id"], f"RPC mismatch #{seq}")
        tool = event["tool"]
        status = event["disposition"]["status"]
        if tool == "load_game_save" and status == "confirmed":
            if group:
                yield group
            group = []
        if group or (tool == "load_game_save" and status == "confirmed"):
            group.append((seq, tool, status, start["arguments"], event["result"]))
    require(not calls, "Unresolved CLI calls")
    if group:
        yield group


def outcome(result):
    return result["structuredContent"]["outcome"]["data"]


def zero_output(frame):
    city, = frame["sections"]["cities"]["data"]["cities"]
    options = frame["sections"][f"production_{city['city_id']}"]["data"]
    quotes = [o["turns"] for o in options if o["can_produce"]]
    return (city["production"] == 0 and
            bool(quotes) and all(turns is None for turns in quotes))


def review(group, plans, *, name=SAVE, sha=SHA, civilization="china", seed=20260407, start=180, stop=200,
           allow_interruption=False):
    first, _, _, args, result = group[0]
    require(args.get("save_name") == name and args.get("expected_sha256") == sha
            and outcome(result).get("checkpoint_verified") is True and outcome(result)["turn"] == start,
            "Unverified checkpoint")
    turn = start
    decisions = []
    attacks = []
    initial = finish = war = original_city = None
    observations = {}
    pending = None
    unknown_head_turn = None
    for index, (seq, tool, status, args, result) in enumerate(group[1:], 1):
        if finish:
            if tool == "save_game" and status == "confirmed" and finish[0] == "held":
                continue
            if finish[0] == "interrupted" and tool == "city_action" and args.get("action") == "reject" and status == "not_submitted":
                continue
            if finish[0] == "interrupted" and tool in ("get_cities", "get_governors"):
                continue
            require(tool in ("return_to_main_menu", "get_turn_status", "get_game_overview", "kill_game",
                             "get_game_snapshot", "get_decision_context"), f"Extra gameplay #{seq}")
            continue
        if tool in ("reload_game_save", "load_save", "restart_run", "restart_and_load", "load_save_from_menu"):
            raise ValueError(f"Unexpected world change #{seq}")
        if tool == "get_decision_context" and status == "ready":
            f = frame_from_result(result)
            require(f["identity"] == dict(civilization=civilization, seed=seed, player_id=0, turn=turn),
                    f"Wrong world or turn #{seq}")
            cities = f["sections"]["cities"]["data"]["cities"]
            pending_join = len(cities) > 1 and any(
                b[0] == "ENDTURN_BLOCKING_CONSIDER_DISLOYAL_CITY" for b in f["sections"]["blockers"]["data"]
            )
            if allow_interruption and initial and turn < stop and (pending_join or zero_output(f)):
                city, = [c for c in cities if c["city_id"] == original_city and c["owner_id"] == 0]
                units = f["sections"]["units"]["data"]
                observations[turn] = dict(sequence=seq, hp=city["garrison_hp"], wall=city["wall_hp"],
                                          science=f["sections"]["overview"]["data"]["science_yield"],
                                          forces=sorted(u["unit_type"] for u in units if u["combat_strength"] > 0))
                finish = ("interrupted", seq)
                continue
            state = situation(f)
            if not initial:
                require(turn == start, "No start frame")
                initial = signature(f)
                original_city = state["city"]
            if state["war"] and not war:
                war = turn
            observations[turn] = dict(sequence=seq, forces=state["forces"], hp=state["hp"],
                                      wall=state["wall"], science=state["science"])
            if pending:
                require(turn == pending["state"]["turn"] and state["current"] == pending["choice"],
                        f"Production readback failed #{seq}")
                pending.update(readback=seq, actual_quote=state["remaining"])
                pending = None
            if allow_interruption and turn < stop and decisions and state["current"] == "QUEUE_CURRENT_ITEM_UNKNOWN":
                blocked = any(b[0] == "ENDTURN_BLOCKING_PRODUCTION" for b in f["sections"]["blockers"]["data"])
                if blocked and unknown_head_turn == turn:
                    finish = ("interrupted", seq)
                unknown_head_turn = turn if blocked else None
            else:
                unknown_head_turn = None
            if allow_interruption and turn < stop and state["current"] == "nothing" and not state["quotes"]:
                finish = ("interrupted" if decisions else "no_candidates", seq)
            if turn == stop:
                require(state["hp"] > 0, "No living city")
                finish = ("held", seq)
        if tool == "set_city_production":
            previous, previous_tool, ready, _, source = group[index-1]
            require(status == "confirmed" and not pending and previous_tool == "get_decision_context" and ready == "ready",
                    f"Production missing fresh frame #{seq}")
            require(previous in plans, f"Missing plan #{previous}")
            frozen = plans[previous]
            frame = frame_from_result(source)
            if frozen["version"] == "v4":
                require(frozen["policy"] == V4, "Unknown V4 policy")
                city, = frame["sections"]["cities"]["data"]["cities"]
                _, survey, observed, params, terrain = group[index-2]
                require(survey == "get_map_area" and observed == "observed" and
                        params == dict(center_x=city["x"], center_y=city["y"], radius=1),
                        f"Missing terrain #{previous}")
                expected = tactical.decide(frame, terrain["content"][0]["text"])
            else:
                expected = decide(frame, frozen["version"])
            require(frozen == expected, f"Replay mismatch #{previous}")
            require(args == {"city_id": frozen["state"]["city"], "item_name": frozen["choice"],
                             "item_type": frozen["choice"].split("_")[0]}, f"Execution mismatch #{seq}")
            pending = dict(frozen, sequence=previous, execution=seq, completion=None)
            decisions.append(pending)
        if tool in ("city_action", "unit_action") and args.get("action") == "attack" and status == "confirmed":
            attacks.append(seq)
        if tool == "end_turn" and status == "confirmed":
            require(initial and not pending, f"Missing readback #{seq}")
            change = outcome(result)
            if change.get("reopened") is True:
                require(change["from_turn"] == change["to_turn"] == turn, f"Bad reopen #{seq}")
                continue
            if change.get("terminal"):
                require(type(change.get("is_defeat")) is bool, "Missing verdict")
                finish = ("lost" if change["is_defeat"] else "won", seq)
            else:
                require(change["from_turn"] == turn and change["to_turn"] == turn+1, f"Turn gap #{seq}")
                turn += 1
                if decisions and f"finished building {decisions[-1]['choice']}." in result["content"][0]["text"]:
                    decisions[-1]["completion"] = dict(turn=turn, sequence=seq)
    require(finish and not pending and (decisions or finish[0] == "no_candidates"), f"Incomplete branch #{first}")
    require(len({d["version"] for d in decisions}) <= 1, f"Mixed policies #{first}")
    version = decisions[0]["version"] if decisions else "screen"
    return dict(load=first, start=initial, version=version, decisions=decisions, war=war,
                attacks=attacks, observations=observations, turn=turn, result=finish[0], proof=finish[1])


def rank(branch):
    status = branch["result"]
    require(status in ("held", "won", "lost"), "Incomplete result")
    return (status == "won", status == "held", branch["turn"] > 192, branch["turn"] if status == "lost" else 0)


def select(branches):
    require(branches and branches[0]["version"] == "v0", "Missing control")
    require(len({b["start"] for b in branches}) == 1, "Inconsistent starting positions")
    by_version = {}
    for b in branches:
        by_version.setdefault(b["version"], []).append(b)
    worst = [min(runs, key=rank) for runs in by_version.values()]
    return max(worst, key=rank)


def read(path):
    with path.open(encoding="utf-8") as stream:
        yield from map(json.loads, stream)


def replay(transcript, ledger):
    plans = {}
    for row in read(ledger):
        require(row["sequence"] not in plans, "Duplicate plan")
        plans[row["sequence"]] = row["plan"]
    branches = [review(g, plans) for g in batches(read(transcript))]
    require(set(plans) == {d["sequence"] for b in branches for d in b["decisions"]}, "Unmatched plan")
    return branches


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("transcript", type=Path)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    runs = replay(args.transcript, args.ledger)
    best = select(runs)["version"]
    confirmed = best == "v0" or sum(run["version"] == best for run in runs) >= 2
    print(json.dumps(dict(branches=runs, selected=best, confirmed=confirmed), ensure_ascii=False, indent=2))
