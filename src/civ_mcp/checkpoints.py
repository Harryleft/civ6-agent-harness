from __future__ import annotations

import hashlib, json, os, re, sqlite3, stat, tempfile, unicodedata, uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from civ_mcp._runtime_helpers import dumps_json, is_hex32, is_hex64, is_int
from civ_mcp.lua.models import GameOverview

CHECKPOINT_DIR = Path.home() / ".civ6-mcp" / "checkpoints"
BASELINE_SHA256 = "688b12eddbf1ec6bdb44da4f558d39191e96a6893a538f57ccc531beb5339ffd"
_BASELINES = {
    "ai_challenge_01_qin_mountains_deity_t1": ("dad844be77562650820ddb01dacc72ff77fc5752f73d13da211310af083f9676", ("china", 209738326, 1)),
    "qin_mountains_deity_source": ("f8bbd6e2d3553588a2986bdbda3e0530563fdb85cfcf5f56bbd25f202f377332", ("china", 209738326, 1)),
    "benchmark_gold_v2": ("cb84122718eac4e4e21514de1e6cb9fa2f850d9036c2180656cf92b354f85dff", ("china", 1501391872, 1)),
    "benchmark_turn_1": (BASELINE_SHA256, ("sumeria", 719665280, 1)),
    "benchmark_gold_tun_1": ("0d25d557e68b0efbd1aed7e66de9b8434f3a9ac9d321291d45cbe9df83fe3abf", ("sumeria", -1896272000, 1)),
}
_BASELINE_SOURCES = {"ai_challenge_01_qin_mountains_deity_t1": "qin_mountains_deity_source"}
# Native GAME_TURN integer property in the uncompressed Civ6Save metadata.
_SAVE_TURN_PROPERTY = bytes.fromhex("9d2ce6bd02000000") + bytes(8)
_SOURCE_KEYS = ("name", "run_id", "sha256", "civilization", "seed", "turn")
_completed: dict[str, str] = {}

def _stem(name: str) -> str: return name.removesuffix(".Civ6Save")
def _record_path(name: str) -> Path: return CHECKPOINT_DIR / (hashlib.sha256(name.encode()).hexdigest() + ".json")
def _slot_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).rstrip(" .").casefold().removesuffix(".civ6save").rstrip(" .")


def _baselines() -> dict:
    path = CHECKPOINT_DIR / "originals.sqlite3"
    if not path.exists():
        return _BASELINES
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT name, sha256, civilization, seed, turn FROM originals")
            local = {name: (digest, (civ, seed, turn)) for name, digest, civ, seed, turn in rows}
    except sqlite3.Error as exc:
        raise ValueError("Local original registrations could not be read") from exc
    return local | _BASELINES


def is_original_baseline_name(name: str) -> bool:
    key = _slot_key(name)
    return key in _BASELINES or any(_slot_key(original) == key for original in _baselines())


def register_original(name: str, expected_sha256: str, civilization: str, seed: int, turn: int) -> dict:
    """Pin an explicitly identified opening file. Only a verified native load starts its run."""
    from civ_mcp.game_lifecycle import _validate_save_name
    from civ_mcp.lua._helpers import native_civilization

    if error := _validate_save_name(name):
        raise ValueError(error)
    stem = _stem(name)
    if stem != stem.strip(" .") or stem.casefold().endswith(".civ6save"):
        raise ValueError("Provide the exact save stem or a single .Civ6Save suffix")
    digest = expected_sha256.lower()
    civ = native_civilization(civilization)
    if civ == "unknown" or not is_hex64(digest) or not is_int(seed, -(2**31), 2**32 - 1) or not is_int(turn, 1, 2**31 - 1):
        raise ValueError("Opening registration requires the independent SHA-256, native civilization, seed, and observed game turn")
    key = _slot_key(stem)
    if key in _BASELINES or digest in {sha for sha, _ in _BASELINES.values()}:
        raise ValueError("Built-in originals already have a fixed registration")
    path = save_target(stem)
    if path.is_symlink() or not path.is_file() or _digest(stem, expected_turn=turn) != digest:
        raise ValueError("Opening file unavailable or its fingerprint differs from the supplied SHA-256")
    if _record_path(stem).exists():
        raise ValueError("A checkpoint already occupies this source name")
    for record in CHECKPOINT_DIR.glob("*.json"):
        if not re.fullmatch(r"[0-9a-f]{64}\.json", record.name):
            continue
        row = _read_json(record)
        if row is None or not isinstance(row.get("name"), str) or record != _record_path(row["name"]):
            continue
        if row.get("sha256") == digest or _same_slot(path, row["name"]):
            raise ValueError("This save is already registered as a checkpoint")
    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    entry = (stem, digest, civ, seed, turn)
    with closing(sqlite3.connect(CHECKPOINT_DIR / "originals.sqlite3")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS originals (slot TEXT PRIMARY KEY, name TEXT NOT NULL, "
                   "sha256 TEXT UNIQUE NOT NULL, civilization TEXT NOT NULL, seed INTEGER NOT NULL, turn INTEGER NOT NULL)")
        prior = db.execute("SELECT name, sha256, civilization, seed, turn FROM originals WHERE slot=? OR sha256=?",
                           (key, digest)).fetchall()
        if prior and prior != [entry]:
            raise ValueError("A different original already owns this filename or SHA-256")
        if not prior:
            db.execute("INSERT INTO originals VALUES (?, ?, ?, ?, ?, ?)", (key, *entry))
    return {"name": stem, "sha256": digest, "civilization": civ, "seed": seed, "turn": turn,
            "run_started": False}

def _atomic_write(target: Path, data: bytes | str) -> None:
    with tempfile.TemporaryDirectory(dir=target.parent) as stage:
        tmp = Path(stage) / target.name
        tmp.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        tmp.replace(target)

def _read_json(path: Path) -> dict | None:
    try: return data if isinstance(data := json.loads(path.read_text(encoding="utf-8")), dict) else None
    except (OSError, ValueError): return None

@dataclass(frozen=True)
class Run:
    run_id: str; baseline_sha256: str; civilization: str; seed: int; source_name: str | None = None
    source: CheckpointSource | None = None
    @property
    def identity(self) -> tuple[str, int]: return self.civilization, self.seed

    def owns(self, identity: tuple[str, int]) -> bool:
        return is_int(identity[1]) and self.identity == identity

def _historical_baseline(identity: tuple[str, int]) -> str | None:
    origins = {_BASELINE_SOURCES.get(n, n) for n, (_, w) in _BASELINES.items() if w[:2] == identity}
    return _BASELINES[origins.pop()][0] if len(origins) == 1 else None

def current_run() -> Run | None:
    try:
        if (data := _read_json(CHECKPOINT_DIR / "current-run.json")) is None: return None
        run_id, digest = data["run_id"], data["baseline_sha256"]
        identity = next((w[:2] for sha, w in _baselines().values() if sha == digest), None)
        if not is_hex32(run_id) or identity is None: return None
        if ("civilization" in data or "seed" in data) and (not is_int(data.get("seed")) or (data.get("civilization"), data["seed"]) != identity): return None
        source_name = None
        if "source_checkpoint" in data:
            src = data["source_checkpoint"]; source_name = src["name"]
            if (not isinstance(source_name, str) or not source_name
                    or src["run_id"] == run_id or not is_hex32(src["run_id"]) or not is_hex64(src["sha256"])
                    or not is_int(src["turn"], 1) or not is_int(src["seed"]) or (src["civilization"], src["seed"]) != identity): return None
            orig = _read_json(_record_path(source_name))
            if orig is None or _record_origin(orig) != digest or not is_int(orig["seed"]) or not is_int(orig["turn"]) or any(orig[k] != src[k] for k in _SOURCE_KEYS): return None
        return Run(run_id, digest, *identity, source_name, CheckpointSource.from_record(src) if source_name else None)
    except (OSError, ValueError, TypeError, KeyError): return None

def _write_run(baseline_sha256: str, identity: tuple[str, int], source: dict | None = None) -> None:
    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    value = {"run_id": uuid.uuid4().hex, "baseline_sha256": baseline_sha256, "civilization": identity[0], "seed": identity[1]}
    if source is not None: value["source_checkpoint"] = {k: source[k] for k in _SOURCE_KEYS}
    _atomic_write(CHECKPOINT_DIR / "current-run.json", json.dumps(value)); _completed.clear()

def current_run_for(identity: tuple[str, int]) -> str | None:
    return run.run_id if (run := current_run()) is not None and run.owns(identity) else None

def _begin_run(sha256: str, identity: tuple[str, int], err: str, source: dict | None = None) -> str | None:
    try: _write_run(sha256, identity, source); return None
    except OSError as exc: return f"ERR:OUTCOME_UNKNOWN|{err}: {exc}"

def begin_baseline_run(name: str = "benchmark_turn_1") -> str | None:
    if (b := _baselines().get(_stem(name))) is None: return "Error: Unregistered original cannot establish run ownership."
    return _begin_run(b[0], b[1][:2], "Baseline loaded but run ownership could not be recorded")

def _file(name: str) -> Path:
    from civ_mcp.game_launcher import SINGLE_SAVE_DIR
    if not name or Path(name).name != name or "\\" in name: raise ValueError("Checkpoint name must identify one file in the Single save directory")
    return Path(SINGLE_SAVE_DIR) / (_stem(name) + ".Civ6Save")

def save_target(name: str) -> Path:
    path = _file(name)
    try:
        if path.resolve().parent != path.parent.resolve(): raise ValueError("Save target resolves outside the Single save directory")
    except RuntimeError as exc: raise ValueError("Save target has a circular link") from exc
    return path

def check_overwrite_target(name: str) -> Path:
    path, run = save_target(name), current_run()
    if run is not None and run.source_name is not None and _same_slot(path, run.source_name):
        raise ValueError("The historical source checkpoint of this run cannot be overwritten")
    try: target = path.stat()
    except FileNotFoundError:
        if path.is_symlink(): raise ValueError("Save target is a dangling link")
        return path
    if not stat.S_ISREG(target.st_mode): raise ValueError("Save target is not a regular file")
    for original in _baselines():
        try:
            if os.path.samestat(target, _file(original).stat()): raise ValueError("An original baseline cannot be overwritten")
        except FileNotFoundError: continue
    if target.st_nlink > 1 and sum(os.path.samestat(target, e.lstat()) for e in path.parent.iterdir()) != target.st_nlink:
        raise ValueError("Save target also has a hard link outside the Single save directory")
    return path

def _digest(name: str, *, expected_turn: int | None = None) -> str:
    path = save_target(name)
    before, data, after = path.stat(), path.read_bytes(), path.stat()
    fp = lambda st: (st.st_mtime_ns, st.st_size, st.st_ino)
    if fp(before) != fp(after) or len(data) != after.st_size or not data: raise ValueError("Checkpoint changed while reading or is empty")
    if expected_turn is not None:
        marker = data.find(_SAVE_TURN_PROPERTY)
        start = marker + len(_SAVE_TURN_PROPERTY)
        if (not data.startswith(b"CIV6") or marker < 0 or data.find(_SAVE_TURN_PROPERTY, start) >= 0
                or data[start:start + 4] != expected_turn.to_bytes(4, "little")):
            raise ValueError(f"The native save file does not identify the supplied turn {expected_turn}")
    return hashlib.sha256(data).hexdigest()

def _same_slot(target: Path, name: str) -> bool:
    try: candidate = save_target(name)
    except ValueError: return False
    if target.name == candidate.name: return True
    try: return target.samefile(candidate)
    except FileNotFoundError:
        return (not target.exists() and not candidate.exists()
                and unicodedata.normalize("NFC", target.resolve().name).casefold() == unicodedata.normalize("NFC", candidate.resolve().name).casefold())

def disarm_checkpoint(name: str) -> dict[Path, bytes]:
    target = _file(name)
    for k in [k for k in _completed if _same_slot(target, k)]: _completed.pop(k)
    try: paths = list(CHECKPOINT_DIR.iterdir())
    except FileNotFoundError: return {}
    backups: dict[Path, bytes] = {}
    for path in paths:
        if not re.fullmatch(r"[0-9a-f]{64}\.json", path.name): continue
        prev = path.read_bytes()
        if path != _record_path(name):
            try:
                other = data.get("name") if isinstance((data := json.loads(prev)), dict) else None
                if not isinstance(other, str) or path != _record_path(other) or not _same_slot(target, other): continue
            except ValueError: continue
        backups[path] = prev
    removed: dict[Path, bytes] = {}
    try:
        for path, prev in backups.items(): path.unlink(); removed[path] = prev
    except OSError: restore_unsubmitted_checkpoint(removed); raise
    return backups

def restore_unsubmitted_checkpoint(previous: dict[Path, bytes]) -> None:
    for target, contents in previous.items(): _atomic_write(target, contents)

def mark_complete(name: str) -> None: _completed[_stem(name)] = _digest(name)

def score_evidence(overview: GameOverview) -> dict:
    return {"official": overview.score, "categories": None if (cats := overview.score_categories) is None else {c.category_type: c.score for c in cats}}

def _validated_score(value: object) -> dict | None:
    if not isinstance(value, dict) or not is_int(value.get("official"), 0) or "categories" not in value: return None
    cats = value["categories"]
    if cats is not None and (not isinstance(cats, dict) or not cats or any(not isinstance(k, str) or not k.isidentifier() or not is_int(v, 0) for k, v in cats.items())): return None
    return {"official": value["official"], "categories": cats}

def record_checkpoint(name: str, identity: tuple[str, int], turn: int, score: dict | None = None, *, expected_run_id: str | None = None) -> str | None:
    name, digest = _stem(name), _completed.pop(_stem(name), None)
    try:
        run = current_run()
        run_id = run.run_id if run is not None and run.owns(identity) else None
        if not run_id or (expected_run_id is not None and run_id != expected_run_id) or not digest or digest != _digest(name) or not is_int(turn, 1):
            return "ERR:OUTCOME_UNKNOWN|Checkpoint completion, identity or current-run ownership evidence was lost; recovery is unavailable."
        CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
        record = {"name": name, "sha256": digest, "civilization": identity[0], "seed": identity[1], "turn": turn, "run_id": run_id, "baseline_sha256": run.baseline_sha256}
        if (evidence := _validated_score(score)) is not None: record["score"] = evidence
        _atomic_write(_record_path(name), dumps_json(record))
    except (OSError, ValueError) as exc: return f"ERR:OUTCOME_UNKNOWN|Checkpoint record could not be confirmed: {exc}"
    return None

def _verified_record(name: str, *, source_run_id: str | None = None) -> dict | None:
    name = _stem(name)
    try:
        digest, data = _digest(name), _read_json(_record_path(name))
        if (data is None or not isinstance(data.get("civilization"), str) or not data["civilization"]
                or data["civilization"] == "unknown" or not is_int(data.get("seed")) or not is_int(data.get("turn"), 1)): return None
        run = current_run()
        run_id = source_run_id if source_run_id is not None else (run.run_id if run is not None else None)
        if run is not None and run_id == run.run_id:
            if not run.owns((data["civilization"], data["seed"])) or data.get("baseline_sha256", run.baseline_sha256) != run.baseline_sha256:
                return None
        if run_id and data.get("run_id") == run_id and data["name"] == name and data["sha256"] == digest: return data
    except (OSError, ValueError, KeyError, TypeError): pass
    return None

def _record_origin(data: dict) -> str | None:
    identity = (data["civilization"], data["seed"])
    if "baseline_sha256" not in data:
        return _historical_baseline(identity)
    digest = data["baseline_sha256"]
    if any(sha == digest and owner[:2] == identity for sha, owner in _baselines().values()):
        return digest
    return None


def archived_checkpoint(name: str, source_run_id: str, expected_sha256: str) -> dict | None:
    if not is_hex32(source_run_id) or not is_hex64(expected_sha256): return None
    data = _verified_record(_stem(name), source_run_id=source_run_id)
    if data is None or data["sha256"] != expected_sha256: return None
    origin = _record_origin(data)
    return None if origin is None else data | {"baseline_sha256": origin, "score": _validated_score(data.get("score"))}

def begin_archived_run(name: str, source_run_id: str, expected_sha256: str) -> str | None:
    if (data := archived_checkpoint(name, source_run_id, expected_sha256)) is None:
        return "ERR:OUTCOME_UNKNOWN|Historical source changed during load; new test run not established."
    return _begin_run(data["baseline_sha256"], (data["civilization"], data["seed"]), "Historical load confirmed but new run record failed", data)

def registered_names() -> list[str]:
    if (run := current_run()) is None: return []
    try: paths = sorted(CHECKPOINT_DIR.glob("*.json"))
    except OSError: return []
    found = []
    for path in paths:
        if not re.fullmatch(r"[0-9a-f]{64}\.json", path.name):
            continue
        data = _read_json(path)
        if data is None or data.get("run_id") != run.run_id:
            continue
        name = data.get("name")
        if (isinstance(name, str) and name and path == _record_path(name)
                and run.owns((data.get("civilization"), data.get("seed")))
                and data.get("baseline_sha256", run.baseline_sha256) == run.baseline_sha256
                and is_int(data.get("turn"), 1) and is_hex64(data.get("sha256"))):
            found.append((data["turn"], name))
    return [name for _turn, name in sorted(found)]

@dataclass(frozen=True)
class CheckpointSource:
    identity: tuple[str, int, int]; sha256: str; run_id: str | None
    origin_run_id: str | None = None
    @classmethod
    def from_record(cls, data: dict) -> CheckpointSource: return cls((data["civilization"], data["seed"], data["turn"]), data["sha256"], data["run_id"])

def registered_original(stem: str) -> CheckpointSource | None:
    """Expected identity of an exact registered stem. Does not inspect a save file."""
    entry = _baselines().get(stem)
    return CheckpointSource(entry[1], entry[0], None) if entry is not None else None

def verified_checkpoint(name: str, *, allow_baseline: bool = True) -> CheckpointSource | None:
    name = _stem(name)
    try:
        if (original := registered_original(name)) is not None:
            return original if allow_baseline and _digest(name) == original.sha256 else None
        return CheckpointSource.from_record(data) if (data := _verified_record(name)) is not None else None
    except (OSError, ValueError, KeyError, TypeError): return None


def recovery_checkpoint(name: str) -> CheckpointSource | None:
    """The verified opening of a historical branch is also its first recovery point.

    Keep ordinary loads scoped to newly saved files. Pin both run IDs so changing
    branches even to the same starting bytes invalidates an in-flight restart.
    """
    if local := verified_checkpoint(name, allow_baseline=False):
        return local
    run = current_run()
    if run is None or not run.source or run.source_name != _stem(name):
        return None
    source = run.source
    record = archived_checkpoint(name, source.run_id, source.sha256)
    if record is None or CheckpointSource.from_record(record) != source or record["baseline_sha256"] != run.baseline_sha256:
        return None
    return CheckpointSource(source.identity, source.sha256, run.run_id, source.run_id)


def expected_checkpoint(name: str) -> tuple[str, int, int] | None: return src.identity if (src := verified_checkpoint(name)) is not None else None
def expected_score(name: str) -> dict | None: return None if (rec := _verified_record(name)) is None else _validated_score(rec.get("score"))
