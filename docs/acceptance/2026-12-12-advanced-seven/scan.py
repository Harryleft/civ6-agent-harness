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


def scan(index):
    checked, skipped, flagged = Counter(), Counter(), Counter()
    sessions, seen = {}, set()
    for line in index.read_text().splitlines():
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
        tool = record["tool"]
        if tool not in TABLES or record["disposition"]["status"] != "observed":
            continue
        body = record["result"]["content"][0]["text"]
        header, item = TABLES[tool]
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
    print(len(seen), "verified receipts", sum(checked.values()), "checked lists", dict(checked))
    print("unrecognized headers", dict(skipped), "review", dict(flagged))


if __name__ == "__main__":
    start = perf_counter()
    scan(Path(__file__).with_name("live-receipts.jsonl"))
    print(f"{perf_counter() - start:.3f} s")
