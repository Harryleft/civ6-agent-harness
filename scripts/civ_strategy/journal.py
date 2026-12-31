import os
from contextlib import nullcontext
from pathlib import Path

from civ_mcp._runtime_helpers import dumps_json, loads_strict
from civ_mcp.file_lock import acquire
from civ_mcp.planning import digest
from civ_mcp.planning.search import fields, integer, label, require


INHERITED = ("level", "choice", "expected", "reconsider", "alternatives", "city", "item")
OPTIONAL = (*INHERITED, "due", "parent", "verdict")


def _declaration(note, row, history):
    fields(note, ("kind", "reason"), OPTIONAL)
    kind, parent, verdict = note["kind"], note.get("parent"), note.get("verdict")
    turn, sequence = row["state"]["turn"], row["sequence"]
    require(not history or sequence >= history[-1]["sequence"], "Stale decision frame")
    data = dict.fromkeys(OPTIONAL)
    previous_due = None
    if kind == "review":
        label(parent)
        require(verdict in ("keep", "revise", "close", "defer"), "Invalid review verdict")
        last = next((e for e in reversed(history) if (e["parent"] or e["id"]) == parent), None)
        require(last and last["verdict"] != "close", "Missing or closed decision")
        require(sequence > last["sequence"], "Review needs a newer frame")
        if verdict == "revise":
            require(label(note.get("choice")).strip() != last["choice"], "Missing revised choice")
        else:
            require(all(note.get(k, last[k]) == last[k] for k in INHERITED), "Revision required")
            if verdict == "close":
                require(note.get("due") is None, "Closed decision cannot have a deadline")
            else:
                previous_due = last["due"]
                data["due"] = note.get("due", previous_due)
                require(previous_due is None or data["due"] is not None, "Cannot clear a deadline")
        data.update({key: last[key] for key in INHERITED})
    else:
        require(kind == "decide" and parent is None and verdict is None, "Invalid declaration")
        data["alternatives"] = []
    data.update(note)
    require(data["level"] in ("A", "B"), "Invalid decision level")
    for key in ("choice", "reason", "expected", "reconsider"):
        data[key] = label(data[key]).strip()
    require(isinstance(data["alternatives"], list), "Invalid alternatives")
    data["alternatives"] = [label(text).strip() for text in data["alternatives"]]
    require(data["level"] == "B" or any(text != data["choice"] for text in data["alternatives"]),
            "Major decision needs a distinct alternative")
    if data["due"] is not None:
        integer(data["due"], previous_due if data["due"] == previous_due else turn)
    if data["city"] is not None:
        integer(data["city"])
    if data["item"] is not None:
        data["item"] = label(data["item"]).strip()
    if kind == "decide":
        require(not any(e["sequence"] == sequence and e["kind"] == kind and e["city"] == data["city"]
                        and e["choice"] == data["choice"] for e in history), "Duplicate decision")
    data.update(sequence=sequence, turn=turn, scope=row["scope"], advice_sha256=digest(row),
                prior=digest(history[-1] if history else None))
    return dict(data, id=digest(data))


def _read(stream, rows, through=None):
    index = {}
    if through is not None:
        integer(through)
    for row in rows:
        sequence = integer(row["sequence"], 1)
        if through is not None and sequence > through:
            break
        require(row["scope"] == rows[0]["scope"] and (not index or sequence > next(reversed(index))),
                "Mixed branches or unordered frames")
        index[sequence] = row
    history = []
    for line in stream:
        entry = loads_strict(line.decode("utf-8"))
        require(isinstance(entry, dict), "Invalid journal entry")
        sequence = integer(entry.get("sequence"), 1)
        if through is not None and sequence > through:
            break
        require(line.endswith(b"\n") and sequence in index, "Incomplete entry or missing decision frame")
        note = {k: entry[k] for k in ("kind", "reason", *OPTIONAL) if k in entry}
        expected = _declaration(note, index[sequence], history)
        require(digest(entry) == digest(expected), "Journal or advice mismatch")
        history.append(entry)
    return history


def entries(path, rows, through=None):
    if path is None or not Path(path).exists():
        return []
    with Path(path).open("rb") as stream:
        return _read(stream, rows, through)


def add(path, rows, note):
    require(rows, "Missing decision frame")
    path = Path(path)
    with path.open("a+b") as stream:
        lock = path.with_name(path.name + ".lock").open("a+b") if os.name == "nt" else nullcontext(stream)
        with lock as handle:
            acquire(handle)
            stream.seek(0)
            history = _read(stream, rows)
            entry = _declaration(note, rows[-1], history)
            stream.write((dumps_json(entry) + "\n").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
    return entry
