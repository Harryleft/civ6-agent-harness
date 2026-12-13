"""Replay archived Egypt frames, with no game access, using two fixed objectives."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from itertools import product
import json
from pathlib import Path
from time import perf_counter

from civ_mcp.planning import frame_from_result, optimize
from civ_mcp.planning.turn import turn_model

HERE = Path(__file__).resolve().parent
MANIFEST = HERE.parent / "acceptance/2026-12-12-advanced-seven/terminal-actions.json"


def enumerate_value(model):
    # Independent of the search algorithm, but deliberately shares the compiler.
    assert model["metric"] == "expected" and len(model["worlds"]) == 1
    best = -1
    for picks in product(*(g["options"] for g in model["groups"])):
        if any(sum(o.get("cost", {}).get(k, 0) for o in picks) > v for k, v in model["budgets"].items()):
            continue
        best = max(best, sum(o["gain"] for o in picks))
    return best


def replay(logs):
    refs = json.loads(MANIFEST.read_text(encoding="utf-8"))["rows"]
    prefs = json.loads((HERE / "preferences.json").read_text(encoding="utf-8"))
    rows = {}
    for session in ("FO", "FP", "FQ", "FR"):
        raw = (logs / f"AdvancedSeven-20261212-{session}/debug.jsonl").read_bytes()
        for line in raw.splitlines():
            event = json.loads(line)
            key = session + str(event["sequence"])
            if key not in refs:
                continue
            assert key not in rows and hashlib.sha256(line).hexdigest() == refs[key]["digest"]
            frame = frame_from_result(event["result"])
            rows[key] = {}
            for name, config in (("default", {}), ("priorities", prefs)):
                start = perf_counter()
                try:
                    result = optimize(frame, preferences=config)
                except ValueError as exc:
                    assert refs[key]["final"] and str(exc) == "Game already finished"
                    rows[key][name] = {"status": "terminal"}
                    continue
                elapsed = (perf_counter()-start)*1000
                assert not refs[key]["final"]
                model, _ = turn_model(frame, config)
                if model:
                    assert result["status"] == "optimal"
                    assert result["lower"] == result["upper"] == enumerate_value(model)
                else:
                    assert result["status"] == "no_candidates" and not result["policy"]
                rows[key][name] = {"ms": elapsed, **{k: result.get(k) for k in (
                    "status", "lower", "upper", "nodes", "policies_before_constraints",
                    "first_decisions", "input_sha256", "model_sha256")}}
    assert rows.keys() == refs.keys()
    return rows


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, help="Root containing the archived FO–FR log directories")
    parser.add_argument("--output", type=Path, help="Write new JSON file, never overwrite")
    args = parser.parse_args()
    result = replay(args.logs)
    for mode in ("default", "priorities"):
        print(mode, dict(Counter(row[mode]["status"] for row in result.values())))
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False)
