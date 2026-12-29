import argparse
import json
import os
from pathlib import Path

from civ_mcp.planning import read_source
from . import tactical
from .production import POLICIES, decide


def record(ledger, sequence, frame, version, *, area=None):
    plan = tactical.decide(frame, area) if version == "v4" else decide(frame, version)
    with ledger.open("a+", encoding="utf-8") as stream:
        stream.seek(0)
        if any(json.loads(line)["sequence"] >= sequence for line in stream):
            raise ValueError("Stale or duplicate sequence in this session")
        print(json.dumps({"sequence": sequence, "plan": plan}, ensure_ascii=False), file=stream)
        stream.flush()
        os.fsync(stream.fileno())
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("transcript", type=Path)
    parser.add_argument("sequence", type=int)
    parser.add_argument("version", choices=POLICIES)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    source = read_source(args.transcript, args.sequence)
    print(record(args.ledger, args.sequence, source, args.version)["command"])
