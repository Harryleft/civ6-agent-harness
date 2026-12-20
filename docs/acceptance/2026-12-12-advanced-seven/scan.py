"""Scan full native observations. Never infer a mismatch from a clipped excerpt."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import re
from time import perf_counter


# Header and identity patterns for the English CLI (names may be localized).
TABLES = {
    "get_cities": (r"^(\d+) cities:", r"^  \S.*?\[id:(\d+)\]"),
    "get_units": (r"^(\d+) units:", r"^  \S.*?\[id:(\d+), idx:"),
    "get_city_states": (r"^(\d+) known city-states:", r"^  \S.*?\[player (\d+)\]"),
    "get_spies": (r"^Spies \((\d+)\):", r"^  id:(\d+) "),
    "get_policies": (r"^Candidate coverage: .*?'shown': (\d+)", r"^    .*?\((POLICY_\w+)\):"),
    "get_trade_routes": (r"^Trade Routes: (\d+)/", r"^  Trader \(id:(\d+)\) .*? -> "),
}


def scan(index, *additional):
    checked, skipped, flagged = Counter(), Counter(), Counter()
    sessions, seen = {}, set()
    pending = 0
    for line in (row for path in (index, *additional) for row in path.read_text().splitlines()):
        entry = json.loads(line)
        name, n = entry["session"], entry["sequence"]
        if name not in sessions:
            path = Path(f".scratch/civ6/AdvancedSeven-20261212-{name}/debug.jsonl")
            sessions[name] = {json.loads(b)["sequence"]: b for b in path.read_bytes().splitlines()}
        raw = sessions[name][n]
        if (name, n) in seen or sha256(raw).hexdigest() != entry["raw_line_sha256"]:
            raise ValueError(f"Invalid receipt {name}{n}")
        seen.add((name, n))
        record = json.loads(raw)
        if entry.get("event") == "pending":
            if record["event"] != "pending":
                raise ValueError(f"Expected pending state {name}{n}")
            pending += 1
            continue
        tool = record["tool"]
        if record["event"] != "tool_result" or tool != entry["tool"]:
            raise ValueError(f"Tool mismatch {name}{n}")
        if tool not in TABLES or record["disposition"]["status"] != "observed":
            continue
        body = record["result"]["content"][0]["text"]
        header, item = TABLES[tool]
        if tool == "get_policies" and "GAME OVER" in body.splitlines():
            if re.search(item, body, re.M) or "Use set_policies" in body:
                raise ValueError(f"Final policy choices leaked at {name}{n}")
            header, item = r"^(\d+) policy slots:", r"^  Slot (\d+) "
        count = re.search(header, body, re.M)
        empty = {"get_spies": "No spies available yet.", "get_city_states": "No known city-states."}
        if not count and empty.get(tool) not in body.splitlines():
            skipped[tool] += 1
            continue
        ids = re.findall(item, body, re.M)
        checked[tool] += 1
        # Transit has no live unit ID. Include it in cardinality only.
        transit = body.count("unit ID unavailable until arrival") if tool == "get_spies" else 0
        expected = int(count[1]) if count else 0
        if len(ids) + transit != expected or len(ids) != len(set(ids)):
            flagged[tool] += 1
            print(f"{name}{n} {tool} expected={expected} observed={len(ids)+transit} unique={len(set(ids))}")
    if ("EV", 388) in seen:
        check_boundary(sessions)
    print(len(seen) - pending, "verified receipts", pending, "pending checks", sum(checked.values()), "checked lists", dict(checked))
    print("unrecognized headers", dict(skipped), "review", dict(flagged))


def check_boundary(sessions):
    def receipt(session, sequence, tool):
        event = json.loads(sessions[session][sequence])
        assert event["tool"] == tool and not event["is_error"]
        return event["result"]["content"][0]["text"]

    for session, seq, final, expected in [
        ("EU", 183, False, (6, 5, 100, 15)),
        ("EU", 210, True, (6, 5, 106, 18)),
        ("EV", 7, True, (0, 0, 0, 0)),
        ("EV", 62, False, (6, 5, 100, 15)),
        ("EV", 208, True, (0, 0, 0, 0)),
    ]:
        doc = json.loads(receipt(session, seq, "get_decision_context"))
        assert doc["status"] == "ready" and all(doc["checks"].values())
        assert doc["identity"] == dict(civilization="mali", seed=-1000779520, player_id=0, turn=251 if final else 250)
        data = {k: v["data"] for k, v in doc["sections"].items()}
        outcome = data["outcome"]
        assert (outcome and outcome["is_defeat"] and outcome["victory_type"] == "VICTORY_SCORE") if final else outcome is None
        items = [o for k, group in data.items() if k.startswith("production_") for o in group]
        quotes = [q for o in items for q in o["purchases"]]
        assert (len(items), len(quotes)) == (171, 228)
        actual = (sum(len(c["available_actions"] or []) for c in data["diplomacy"]),
                  sum(u["ready_to_move"] is True for u in data["units"]),
                  sum(o["can_produce"] is True for o in items),
                  sum(q["can_purchase"] is True for q in quotes))
        assert actual == expected, (session, seq, actual)
        if session == "EV" and final:
            assert all(o["can_produce"] is False and "GAME_OVER" in o["production_reasons"] for o in items)
            assert all(q["can_purchase"] is False and "GAME_OVER" in q["reasons"] for q in quotes)

    for session, seq, turn, choices, mobile in [
        ("EX", 247, 251, (4, 2), [1769476, 1900553]),
        ("EY", 13, 251, (4, 2), []),
        ("FB", 30, 250, (4, 2), [2162700]),
        ("FB", 65, 251, (0, 0), []),
    ]:
        doc = json.loads(receipt(session, seq, "get_decision_context"))
        assert doc["status"] == "ready" and all(doc["checks"].values())
        assert doc["identity"] == dict(civilization="mali", seed=-1000779520, player_id=0, turn=turn)
        data = {k: v["data"] for k, v in doc["sections"].items()}
        assert (data["outcome"] is not None) == (turn == 251)
        assert tuple(len(data["research"][key]) for key in ("available_techs", "available_civics")) == choices
        assert [t["unit_id"] for t in data["trade"]["traders"] if t["has_moves"]] == mobile
        if session == "FB" and turn == 251:
            assert data["research"]["game_over"] and data["trade"]["game_over"]
            assert data["research"]["current_civic_progress_pct"] == 43
            assert not any(c["available_actions"] for c in data["diplomacy"])
            assert data["production_65536"] and all(
                o["can_produce"] is False and all(q["can_purchase"] is False for q in o["purchases"])
                for o in data["production_65536"])

    keys = ["1181986504", "194445045", "334823573", "WC_EMERGENCY_CLIMATE_ACCORDS_-1_-1"]
    for session, opened, reviewed, ended, plan in [
        ("EV", 343, 351, 360, [(2, 1), (2, 2), (1, 5), (1, 4)]),
        ("EZ", 239, 253, 267, [(2, 1), (2, 2), (1, 6), (1, 2)]),
        ("FA", 101, 107, 119, [(1, 2), (1, 1), (2, 4), (2, 5)]),
    ]:
        intro = receipt(session, opened, "get_world_congress")
        assert "native stage: STAGE1" in intro and intro.count("Resolution #") == 3
        review = receipt(session, reviewed, "get_world_congress")
        assert "local request FINISHED" in review and "favor=68/73" in review
        assert "favor balance debit STAGE1 : UNKNOWN" in review
        assert review.count("Native vote review STAGE1") == 4
        for key, (option, count) in zip(keys, plan, strict=True):
            votes = f"option={option}, votes={count}"
            assert f"{key}: RECORDED; planned {votes}; observed {votes}" in review
            if key.isdecimal():
                assert f"individual target STAGE1 {key}: MATCH" in review
        assert "Turn 237 -> 238" in receipt(session, ended, "end_turn")
    assert "spy:2293766|FABRICATE_SCANDAL|target:16,19|city:9,65536|end_turn:246" in receipt("EV", 380, "spy_action")


if __name__ == "__main__":
    start = perf_counter()
    scan(Path(__file__).with_name("live-receipts.jsonl"), Path(__file__).with_name("live-followup.jsonl"))
    print(f"{perf_counter() - start:.3f} s")
