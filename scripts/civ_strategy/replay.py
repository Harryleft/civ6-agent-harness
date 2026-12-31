import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from .forecast import forecast
from .history import load_history
from .strategy import assess, next_project, VERSIONS


def replay(frames):
    states = {}
    tracks = {}
    intent = dict(route="science", fallback="survival", milestone="check prerequisites",
                  reason="science feasibility probe", reconsider="war or milestone slip")
    for obs in frames:
        project = next_project(obs)
        if project:
            intent = dict(intent, item=project["project_type"], milestone=project["name"])
        facts = {k: v for k, v in obs.items() if k not in ("intel", "intel_source")}
        states = {v: assess(v, facts, states.get(v), intent if v != "S0" else None) for v in VERSIONS}
        race, tracks = forecast(obs["turn"], obs["intel"], obs["ours"], tracks)
        native = [c for c in race["clocks"] if c["native"] and not c["ours"] and c["fixed"] is not None]
        current = states["S3"]
        path = current["path"]
        chosen = path["fastest_witness"]
        yield dict(turn=obs["turn"], source=obs["source"], intel_source=obs["intel_source"],
                   s1=states["S1"]["events"], item=intent.get("item"), finish=states["S1"].get("finish"),
                   s0_fixed=min((c["fixed"] for c in native), default=None),
                   s2_native=min((c["eta"] for c in native), default=None),
                   s2_all=race["deadline"], rival=race["rival"], stress=race["stress"],
                   s3=dict(source=chosen, deadline=path["remaining"], slack=path["slack"],
                           events=current["events"], missing=path["missing"],
                           duration=path["paths"][chosen]["duration"] if chosen else None))


def errors(rows, field):
    diffs = [r[field] - r["actual"] for r in rows if r[field] is not None and r["actual"] is not None]
    return dict(n=len(diffs), exact=diffs.count(0), late=sum(d > 0 for d in diffs), early=sum(d < 0 for d in diffs),
                mae=round(mean(map(abs, diffs)), 3) if diffs else None, absolute=sum(map(abs, diffs)))


def score(rows, label):
    science = label["is_defeat"] and label["victory_type"] == "VICTORY_TECHNOLOGY"
    for r in rows:
        r["actual"] = label["turn"] + 1 - r["turn"] if science else None
    events = Counter(e for r in rows for e in r["s1"])
    return dict(turns=len(rows), intent_events=dict(events), target_observed=sum("victory" in r["source"] for r in rows),
                s3_timed=sum(r["s3"]["duration"] is not None for r in rows),
                s3_comparable=sum(r["s3"]["slack"] is not None for r in rows),
                s3_late=sum((r["s3"]["slack"] or 0) < 0 for r in rows),
                first_risk=next((r["turn"] for r in rows if r["s2_all"] is not None), None),
                first_under_10={k: next((r["turn"] for r in rows if r[k] is not None and r[k] <= 10), None)
                                for k in ("s0_fixed", "s2_native", "s2_all")},
                **{k: errors(rows, k) for k in ("s0_fixed", "s2_native", "s2_all")})


def evaluate(frames, labels):
    traces = {k: list(replay(seq)) for k, seq in frames.items()}
    by_game = {k: score(rows, labels[k]) for k, rows in traces.items()}
    all_rows = [r for rows in traces.values() for r in rows]
    groups = {"all": all_rows}
    for lo, hi in [(1, 10), (11, 30), (31, 80), (81, 9999)]:
        groups[f"{lo}-{hi}"] = [r for r in all_rows if r["actual"] and lo <= r["actual"] <= hi]
    metrics = {s: {k: errors(rows, k) for k in ("s0_fixed", "s2_native", "s2_all")} for s, rows in groups.items()}
    return dict(metrics=metrics, games=by_game, labels=labels, traces=traces)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--actions", type=Path, default=Path.home() / ".civ6-mcp/actions")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(*load_history(args.archive, args.actions))
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False)
    print(json.dumps(report["metrics"], ensure_ascii=False))
