import argparse
import json
import os
from pathlib import Path

from civ_mcp.devtools.decision_display import REPLACEMENT_TOOLS
from civ_mcp.planning import digest, frame_from_result
from civ_mcp.planning.search import require

from .strategy import VERSIONS, advise


def ready(event):
    require(event["event"] == "tool_result" and event["tool"] == "get_decision_context"
            and event["is_error"] is False and event["disposition"]["status"] == "ready"
            and not event.get("evidence_error") and not event.get("protocol_is_error"), "Need a ready frame")
    return frame_from_result(event["result"])


def append(path, event, branch, version, preferences, intent=None, *, decision=None):
    frame = ready(event)
    seq = event["sequence"]
    scope = [event["run_id"], branch, version, *[frame["identity"][k] for k in ("civilization", "seed", "player_id")]]
    with path.open("a+", encoding="utf-8") as stream:
        stream.seek(0)
        last = None
        for line in stream:
            last = json.loads(line)
        if last:
            require(last["scope"] == scope and last["sequence"] < seq, "Different branch or stale decision")
        row = advise(frame, version, preferences, last["state"] if last else None, intent)
        row.update(scope=scope, sequence=seq, prior=digest(last), decision=decision)
        print(json.dumps(row, ensure_ascii=False, allow_nan=False), file=stream)
        stream.flush()
        os.fsync(stream.fileno())
    return row


def events(transcript):
    run = branch = None
    with transcript.open(encoding="utf-8") as stream:
        for i, line in enumerate(stream, 1):
            event = json.loads(line)
            if i == 1:
                run = event["run_id"]
            require(event["run_id"] == run and event["sequence"] == i, "Incomplete transcript")
            if event.get("tool") in REPLACEMENT_TOOLS and event["event"] != "dry_run":
                branch = i
            yield branch, event


def record(transcript, path, version, preferences, intent=None, decision=None):
    event = None
    for branch, event in events(transcript):
        pass
    require(event is not None, "Empty transcript")
    return append(path, event, branch, version, preferences, intent, decision=decision)


def verify(transcript, path, policy=None, *, through=None):
    source = events(transcript)
    previous = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if through is not None and row["sequence"] > through:
                break
            require(not previous or row["sequence"] > previous["sequence"], "Stale decision")
            found = next(((b, e) for b, e in source if e["sequence"] >= row["sequence"]), None)
            require(found is not None, "Missing decision event")
            branch, event = found
            require(row["sequence"] == event["sequence"] and row["prior"] == digest(previous), "Missing decision")
            version = row["state"]["version"]
            frame = ready(event)
            scope = [event["run_id"], branch, version, *[frame["identity"][k] for k in ("civilization", "seed", "player_id")]]
            require(row["scope"] == scope and (not previous or previous["scope"] == scope), "Scope mismatch")
            old = previous["state"] if previous else None
            goal, prefs = policy(frame, version, old) if policy else (row["state"].get("intent"), row["preferences"])
            result = advise(frame, version, prefs, old, goal)
            require(all(row[k] == v for k, v in result.items()), "Decision mismatch")
            previous = row
            yield row
    require(previous is not None, "Empty ledger")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("transcript", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("version", choices=VERSIONS)
    parser.add_argument("--intent", type=json.loads)
    parser.add_argument("--preferences", type=json.loads, default={})
    parser.add_argument("--decision")
    args = parser.parse_args()
    print(json.dumps(record(args.transcript, args.ledger, args.version, args.preferences,
                            args.intent, args.decision), ensure_ascii=False))
