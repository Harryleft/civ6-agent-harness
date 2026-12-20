"""Audit the first 1007 rows against Git, the ledger and original receipt bytes.

Run from repository root, passing the original 1007-row CSV and a new output
path. Preserve raw pair IDs and hashes even for comparisons reclassified as
replay. The classification concerns the code under test, not the data source.
"""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).parent
REPLAY = {847, 848, 861, *range(936, 942), *range(1004, 1008)}
TOOLS = {302, 343, 364, 365, 377}
PAIR = "有修前和修后实机证据"
LOCAL = "本地对比实机记录，未计入实机双向复验"


def verify_receipts(rows):
    index, wanted = {}, defaultdict(dict)
    for name in ("live-receipts.jsonl", "live-followup.jsonl"):
        with (ROOT/name).open() as stream:
            for line in stream:
                entry = json.loads(line)
                key = entry["session"] + str(entry["sequence"])
                assert key not in index
                index[key] = entry["raw_line_sha256"]
    for row in rows:
        for ref in row[3].split() + row[4].split() + row[5].split():
            session, n = re.fullmatch(r"([A-Z]+)([0-9]+)", ref).groups()
            wanted[session][int(n)] = index[ref]
        assert bool(row[3]) == bool(row[4]) == bool(row[10]) == bool(row[11])
        if row[3]:
            assert [index[row[3]], index[row[4]]] == row[10:12]
    count = sum(map(len, wanted.values()))
    for name, refs in wanted.items():
        path = Path(f".scratch/civ6/AdvancedSeven-20261212-{name}/debug.jsonl")
        with path.open("rb") as stream:
            for raw in stream:
                match = re.search(rb'"sequence": (\d+)', raw[:128])
                if match and (n := int(match[1])) in refs:
                    assert sha256(raw.rstrip(b"\r\n")).hexdigest() == refs.pop(n), (name, n)
        assert not refs, (name, refs)
    print(count, "distinct raw receipts in", len(wanted), "sessions")


def history():
    output = subprocess.check_output(["git", "log", "--name-only", "--format=@%H", "02292772..ce3e13ec"])
    changes = {}
    for line in output.decode().splitlines():
        if line.startswith("@"):
            key = line[1:9]
            assert key not in changes
            changes[key] = []
        elif line:
            changes[key].append(line)
    return changes


def audit(source, target):
    assert source.resolve() != target.resolve()
    with source.open(encoding="utf-8-sig") as stream:
        header, *rows = csv.reader(stream)
    assert len(rows) == 1007 and len(header) == 12
    text = (ROOT/"README.md").read_text()
    ledger = re.findall(r"^\|(\d+)\|([^|]+)\|([^|]+)\|$", text, re.M)
    changes = history()
    fixes = defaultdict(set)
    for n, row in enumerate(rows, 1):
        assert len(row) == len(header) and row[0] == str(n)
        assert (row[0], row[8], row[9]) == ledger[n-1]
        assert row[1] == ("测试工具" if n in TOOLS else "项目运行代码")
        refs = [k for k in re.findall(r"[0-9a-f]{8}", row[9]) if k in changes]
        assert set(row[7].split()) <= set(refs) and refs, n
        if n == 736:
            assert "a383a0ed" in refs
            row[7] = " ".join(dict.fromkeys(refs))
        assert set(row[7].split()) == set(refs), n
        if n not in TOOLS:
            for key in refs:
                if any(p.startswith("src/") for p in changes[key]):
                    fixes[key].add(n)
            assert any(n in fixes.get(k, ()) for k in refs), n
        if n in REPLAY:
            row[2] = LOCAL
            if row[3]:
                row[6] = "下列回执只记录输入快照。对比在本地运行。" + row[6]
        else:
            assert (row[2] == PAIR) == bool(row[3]), n
    verify_receipts(rows)
    shared = set().union(*(v for v in fixes.values() if len(v) > 1))
    print(len(fixes), "runtime commits,", len(shared), "project rows sharing a runtime commit")
    print(Counter((r[1], r[2]) for r in rows))
    print("original 639", Counter((r[1], r[2]) for r in rows[:639]))
    if target.exists():
        with target.open(encoding="utf-8-sig") as stream:
            assert list(csv.reader(stream)) == [header] + rows
    else:
        with target.open("x", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream).writerows([header] + rows)


if __name__ == "__main__":
    audit(*map(Path, sys.argv[1:]))
