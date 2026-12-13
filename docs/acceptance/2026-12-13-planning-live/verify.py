"""Offline cross-check for the T229 experiment. No game connection."""
import argparse
from itertools import product
import json
from pathlib import Path

from civ_mcp.planning import frame_from_result, optimize
from civ_mcp.planning.turn import turn_model


def exhaustive(model):
    """Enumerate all static, shared choices under the two declared value vectors."""
    assert model["metric"] == "worst" and len(model["worlds"]) == 2
    assert not any(g.get("stage") for g in model["groups"])
    scores = {}
    for picks in product(*(g["options"] for g in model["groups"])):
        assert not any(o.get("requires") for o in picks)
        if any(sum(o.get("cost", {}).get(k, 0) for o in picks) > cap
               for k, cap in model["budgets"].items()):
            continue
        gains = [o["gain"] or [0, 0] for o in picks]
        scores[tuple(o["name"] for o in picks)] = min(map(sum, zip(*gains)))
    return scores


def verify(source, preferences=None):
    result = optimize(source, preferences=preferences)
    if preferences is None:
        model = {k: v for k, v in source.items() if k != "kind"}
    else:
        model, _ = turn_model(source, preferences)
    scores = exhaustive(model)
    solution = {step["group"]: step["choice"] for step in result["policy"]}
    value = scores[tuple(solution[g["name"]] for g in model["groups"])]
    assert result["status"] == "optimal" and result["denominator"] == 1
    assert value == max(scores.values()) == result["lower"] == result["upper"]
    for limit in range(1, result["nodes"]):
        partial = optimize(source, preferences=preferences, nodes=limit)
        assert partial["lower"] is None or partial["lower"] <= value
        assert partial["upper"] >= value
    print(result["model_sha256"][:12], len(scores), value, solution["city:196610"])
    return result


def check_session(path):
    events = {e["sequence"]: e for e in map(json.loads, path.read_text().splitlines())}
    observed = {}
    for seq in (58, 61, 64, 77, 97, 104, 124):
        event = events[seq]
        frame = frame_from_result(event["result"])
        assert frame["identity"]["civilization"] == "gran_colombia" and frame["identity"]["turn"] == 229
        assert verify(frame, event["plan"]["preferences"]) == event["plan"]
        observed[seq] = {k: v["data"] for k, v in frame["sections"].items()}
    before, purchased, queued = (observed[n] for n in (64, 77, 104))
    assert before == observed[97] == observed[124]
    for seq in (33, 55, 74, 83, 101, 110):
        assert events[seq]["disposition"]["status"] == "confirmed"
    assert not events[126]["runtime"]["has_pending"] and events[126]["transport_unknown"] is None
    assert events[128]["unresolved"] is False
    assert before["overview"]["gold"] - purchased["overview"]["gold"] == 745
    assert before["overview"]["gold"] == queued["overview"]["gold"]

    def quito(d):
        return next(c for c in d["cities"]["cities"] if c["city_id"] == 196610)

    assert "RESEARCH_LAB" not in quito(before)["buildings"]
    assert "RESEARCH_LAB" in quito(purchased)["buildings"]
    assert quito(purchased)["currently_building"] == "nothing"
    assert quito(queued)["currently_building"] == "BUILDING_RESEARCH_LAB"
    assert quito(queued)["production_turns_left"] == 4
    assert not any(b[0] == "ENDTURN_BLOCKING_PRODUCTION" for b in queued["blockers"])


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, help="Original local T229 debug JSONL")
    args = parser.parse_args()
    for name in ("produce", "reserve", "buy"):
        verify(json.loads(Path(__file__).with_name(name + ".json").read_text()))
    if args.session:
        check_session(args.session)
