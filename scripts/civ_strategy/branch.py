import json
from pathlib import Path

from civ_mcp.devtools.decision_display import REPLACEMENT_TOOLS
from civ_mcp.planning import frame_from_result
from civ_mcp.planning.search import require
from scripts.civ_learn.review import outcome, read
from . import defense, science
from .record import append, events


class Branch:
    def __init__(self, transcript, directory, version, scenario, start, sha):
        self.policy = {"defense": defense.policy, "science": science.policy}[scenario]
        self.transcript = Path(transcript)
        self.version = version
        self.previous = None
        self.turn = start
        self.load = None
        self.offset = self.transcript.stat().st_size
        for branch, event in events(self.transcript):
            if event.get("event") == "tool_started" and event["tool"] == "load_game_save":
                self.sha = event["arguments"].get("expected_sha256")
            if event["sequence"] == branch:
                self.load = None
                if event.get("tool") == "load_game_save" and event["event"] == "tool_result" and event["disposition"]["status"] == "confirmed":
                    self.load = branch
                    saved = outcome(event["result"])
        require(self.load and self.sha == sha and saved["turn"] == start and saved["checkpoint_verified"] is True,
                "Unverified branch")
        self.ledger = Path(directory) / f"{scenario}-{self.load}.jsonl"
        if self.ledger.exists():
            for row in read(self.ledger):
                require(row["scope"][:3] == [event["run_id"], self.load, version], "Different branch")
                self.previous = row["state"]
                self.turn = self.previous["turn"]
        self.run = event["run_id"]
        self.last = event

    def consult(self, event):
        last = self.last
        with self.transcript.open("rb") as stream:
            stream.seek(self.offset)
            for line in stream:
                row = json.loads(line)
                require(row["run_id"] == self.run and row["sequence"] == last["sequence"] + 1
                        and (row["event"] == "dry_run" or row.get("tool") not in REPLACEMENT_TOOLS),
                        "Missing history or changed branch")
                last = row
            require(last == event and last["sequence"] > self.load, "Not the current branch observation")
            self.offset = stream.tell()
            self.last = last
        frame = frame_from_result(event["result"])
        t = frame["identity"]["turn"]
        require(t == self.turn or (self.previous and t == self.turn + 1), "Unexpected turn")
        intent, prefs = self.policy(frame, self.version, self.previous)
        row = append(self.ledger, event, self.load, self.version, prefs, intent)
        self.previous, self.turn = row["state"], t
        require(row["solver"]["status"] in ("optimal", "no_candidates"), "Unproven choice")
        return row


def order(row, city):
    step = next((s for s in row["solver"]["first_decisions"] if s["group"] == f"city:{city}"), None)
    if not step or step["choice"].startswith("keep:"):
        return None
    verb, category, item = step["choice"].split(":")
    require(verb == "produce" and category in ("PROJECT", "UNIT") and item in row["preferences"]["values"],
            "No ordinary production")
    return dict(choice=item, command=f"city set-production {city} {category} {item} --execute")
