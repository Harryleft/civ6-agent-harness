"""Offline verification of public scenarios, optionally adding Lean and private replays."""
import argparse
from collections import Counter
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def replay(folder):
    """Replay only plan data. Never execute commands from the archived records."""
    from civ_mcp.devtools.debug import strict_json
    from civ_mcp.planning import digest, frame_from_result, optimize

    def load(file):
        return strict_json(file.read_text(encoding="utf-8"))

    calls = {int(p.name): p for p in (folder / "calls").iterdir() if p.is_dir() and p.name.isdecimal()}
    if not calls:
        raise ValueError("No recorded plan calls")
    checked, questions = Counter(), Counter()
    seen = set()
    with (folder / "session/debug.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            event = strict_json(line)
            n = event.get("sequence")
            if n not in calls:
                continue
            path = calls[n]
            result = load(path / "result.json")
            args = result["command"]
            if (n in seen or event.get("tool") != "get_decision_context" or event["event"] != "tool_result"
                    or event["is_error"] or event["disposition"]["status"] != "ready"
                    or event.get("evidence_error") or event.get("protocol_is_error")
                    or result["mode"] != "offline" or args[0] != "plan"
                    or args[args.index("--sequence")+1] != str(n)):
                raise ValueError(f"Invalid decision event {n}")
            seen.add(n)
            frame = frame_from_result(event["result"])
            prefs = load(path / "prefs.json")
            focus, budget = args[args.index("--focus")+1], int(args[args.index("--nodes")+1])
            questions[focus.split(":", 1)[0]] += 1
            try:
                data = optimize(frame, preferences=prefs, nodes=budget, focus=focus)
            except ValueError as err:
                errors = result["errors"]
                if (result["status"] != "BLOCKED" or result["data"] or len(errors) != 1
                        or errors[0]["code"] != "PLAN_INPUT_INVALID" or errors[0]["message"] != str(err)):
                    raise
                checked["blocked"] += 1
            else:
                if result["status"] != "PASS" or result["errors"] or digest(data) != digest(result["data"]):
                    raise ValueError(f"Plan drift at {n}")
                checked["matched"] += 1
    if seen != calls.keys():
        raise ValueError(f"Missing decision events: {calls.keys() - seen}")
    print(folder.name, dict(checked), "focus groups:", dict(questions), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean", type=Path, help="Path to the Lean 4 executable")
    parser.add_argument("--session", type=Path, help="T229 debug.jsonl for the three-city experiment")
    parser.add_argument("--experiment", type=Path, action="append", default=[],
                        help="Directory with calls/ and session/debug.jsonl from a focus experiment")
    args = parser.parse_args()

    def run(*cmd):
        subprocess.run(cmd, cwd=ROOT, check=True)

    if args.lean:
        run(args.lean.resolve(), "-j1", "-DwarningAsError=true", "docs/planning/Bounds.lean")
    run(sys.executable, "docs/acceptance/2026-12-13-planning-live/verify.py",
        *(["--session", args.session.resolve()] if args.session else []))
    for path in args.experiment:
        replay(path)
    print("T229 offline models passed. Lean:", "passed" if args.lean else "not run",
          "Private sessions:", len(args.experiment) + int(bool(args.session)))


if __name__ == "__main__":
    main()
