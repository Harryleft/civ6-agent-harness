import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from civ_mcp.file_lock import acquire
from civ_mcp._runtime_helpers import is_int
from civ_mcp.submission import current_journal_id


def runtime_directory() -> Path:
    return Path.home() / ".civ6-mcp" / "runtime"


def valid_delivery(receipt: object) -> bool:
    if not isinstance(receipt, dict) or not is_int(receipt.get("journal_id"), 1, 2**63 - 1):
        return False
    rows = receipt.get("requests")
    if not isinstance(rows, list) or not rows or not isinstance(receipt.get("result"), str):
        return False
    # deliver() orders active originals by id and uses the last id as the receipt.
    previous = 0
    for row in rows:
        if not isinstance(row, dict) or not is_int(row.get("journal_id"), previous + 1):
            return False
        previous = row["journal_id"]
    return previous == receipt["journal_id"] and isinstance(receipt.get("tool"), str)


@dataclass
class NativeWatch:
    journal: "RuntimeJournal"
    number: int
    invalidated: bool = False

    def __call__(self) -> None:
        self.invalidated = True
        self.journal.invalidate_native_action(self.number)


@contextmanager
def watch_scope(watch: NativeWatch | None):
    """Persist the read boundary before awaiting a live identity observation."""
    if watch is None or watch.invalidated:
        yield
        return
    journal, number = watch.journal, watch.number
    witness = journal.native_action(number)
    if (witness is None or witness.get("probe_open", False) is not False
            or witness.get("scope_invalid", False) is not False):
        raise ValueError("Original native scope needs explicit recovery")
    journal.begin_probe(number, witness)
    try:
        yield
    except Exception:
        # A handled unavailable read is retryable. Cancellation, process
        # death or a failed conflict commit must leave the barrier intact.
        if not watch.invalidated:
            journal.finish_inconclusive_probe(number)
        raise
    else:
        if not watch.invalidated:
            journal.finish_inconclusive_probe(number)


class RuntimeJournal:
    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "pending.sqlite3"
        self._lease = None
        self._db = None
        self.epoch = None

    def claim(self) -> int:
        if self._lease is not None:
            return self.epoch
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        lease = (self.directory / "controller.lock").open("a+b")
        try:
            acquire(lease)
            db = sqlite3.connect(self.path, timeout=0, autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL)
            try:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("CREATE TABLE IF NOT EXISTS pending ("
                           "id INTEGER PRIMARY KEY AUTOINCREMENT, epoch INTEGER NOT NULL, session TEXT NOT NULL, "
                           "tool TEXT NOT NULL, arguments TEXT NOT NULL, retired_by INTEGER, "
                           "client_request_id TEXT, action_request_id TEXT, confirmation_client_request_ids TEXT)")
                columns = {row[1] for row in db.execute("PRAGMA table_info(pending)")}
                for column in ("client_request_id", "action_request_id", "confirmation_client_request_ids"):
                    if column not in columns:
                        db.execute(f"ALTER TABLE pending ADD COLUMN {column} TEXT")
                if "state" not in columns:
                    db.execute("ALTER TABLE pending ADD COLUMN state TEXT NOT NULL DEFAULT 'unknown' "
                               "CHECK(state IN ('recorded','submitting','unknown','settled','retired'))")
                if "retirement_reason" not in columns:
                    db.execute("ALTER TABLE pending ADD COLUMN retirement_reason TEXT")
                db.execute("UPDATE pending SET state='unknown' WHERE state IN ('recorded','submitting')")
                db.execute("UPDATE pending SET state='retired' WHERE retired_by IS NOT NULL AND state='unknown'")
                db.execute("CREATE TABLE IF NOT EXISTS native_action (id INTEGER PRIMARY KEY, witness TEXT NOT NULL)")
                db.execute("DELETE FROM native_action WHERE id NOT IN (SELECT id FROM pending)")
                db.execute("CREATE TABLE IF NOT EXISTS retirement (id INTEGER PRIMARY KEY, receipt TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS epochs (id INTEGER PRIMARY KEY AUTOINCREMENT)")
                db.execute("CREATE TABLE IF NOT EXISTS delivery ("
                           "id INTEGER PRIMARY KEY, receipt TEXT NOT NULL)")
                epoch = db.execute("INSERT INTO epochs DEFAULT VALUES").lastrowid
                db.execute("DELETE FROM epochs")
                db.commit()
            except BaseException:
                db.close()
                raise
        except BaseException:
            lease.close()
            raise
        self._db, self._lease, self.epoch = db, lease, epoch
        return epoch

    def close(self) -> None:
        if self._lease is not None:
            try:
                self._db.close()
            finally:
                self._lease.close()
                self._db, self._lease, self.epoch = None, None, None

    def requests(self) -> list[dict]:
        return self._inspect(self._read, [])

    def requests_before_dispatch(self) -> list[dict]:
        records = self.requests()
        if any(row["state"] in {"recorded", "submitting"} for row in records):
            with self._db:
                self._db.execute(
                    "UPDATE pending SET state='unknown' WHERE epoch=? AND retired_by IS NULL "
                    "AND state IN ('recorded','submitting')", (self.epoch,))
            return self.requests()
        return records

    def delivery(self) -> dict | None:
        return self._inspect(self._read_delivery, None)

    def _inspect(self, read, missing):
        if self._db is not None:
            return read(self._db)
        try:
            self.path.stat()
        except FileNotFoundError:
            return missing
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
            return read(db)

    @staticmethod
    def _read_delivery(db) -> dict | None:
        row = db.execute("SELECT id, receipt FROM delivery ORDER BY id").fetchone()
        if row is None:
            return None
        receipt = json.loads(row[1])
        if not valid_delivery(receipt) or receipt["journal_id"] != row[0]:
            raise ValueError("Invalid Runtime delivery or inconsistent receipt ID")
        return receipt

    @staticmethod
    def _read(db) -> list[dict]:
        cursor = db.execute("SELECT * FROM pending WHERE retired_by IS NULL ORDER BY id")
        cursor.row_factory = sqlite3.Row
        requests = []
        for row in cursor:
            request = {"journal_id": row["id"], "controller_epoch": row["epoch"], "session_id": row["session"],
                       "tool": row["tool"], "arguments": json.loads(row["arguments"]),
                       "state": row["state"] if "state" in row.keys() else "unknown"}
            for field in ("client_request_id", "action_request_id"):
                if field in row.keys() and row[field] is not None:
                    request[field] = row[field]
            if "confirmation_client_request_ids" in row.keys() and row["confirmation_client_request_ids"]:
                request["confirmation_client_request_ids"] = json.loads(row["confirmation_client_request_ids"])
            requests.append(request)
        return requests

    def record(self, session: str, tool: str, arguments: dict, client_request_id: str | None = None) -> int:
        with self._db:
            insert = self._db.execute("INSERT INTO pending (epoch, session, tool, arguments, client_request_id, state) VALUES (?, ?, ?, ?, ?, 'recorded')",
                                      (self.epoch, session, tool, json.dumps(arguments, ensure_ascii=False, allow_nan=False), client_request_id))
            return insert.lastrowid

    def record_native_action(self, witness, request_id: str, scope) -> NativeWatch:
        dispatch_id = current_journal_id()
        if witness.kind == "purchase_tile":
            number = witness.journal_id
            if dispatch_id is not None and dispatch_id != number:
                raise ValueError("Tile purchase witness belongs to another dispatch")
        else:
            number = dispatch_id
        original = next((row for row in self.requests() if row["journal_id"] == number), None)
        if original is None:
            raise ValueError("Missing original journaled action")
        if original["controller_epoch"] != self.epoch or not witness.command_matches(original["tool"], original["arguments"]):
            raise ValueError("No matching original journaled action")
        data = {"kind": witness.kind, "args": list(witness.args), "token": witness.token,
                "request_id": request_id, "scope": [scope.civilization, str(scope.seed), str(scope.turn), str(scope.owner)]}
        with self._db:
            self._db.execute("INSERT INTO native_action (id, witness) VALUES (?, ?)",
                             (original["journal_id"], json.dumps(data, ensure_ascii=False, allow_nan=False)))
            self._db.execute("UPDATE pending SET action_request_id = ? WHERE id = ?", (request_id, original["journal_id"]))

        # Bind to the original ID. A later observation can run under a different dispatch.
        return NativeWatch(self, number)

    def _store_native_action(self, journal_id: int, witness: dict) -> None:
        with self._db:
            changed = self._db.execute("UPDATE native_action SET witness = ? WHERE id = ?",
                                       (json.dumps(witness, ensure_ascii=False, allow_nan=False), journal_id))
            if changed.rowcount != 1:
                raise ValueError("Missing native action witness")

    def invalidate_native_action(self, journal_id: int) -> None:
        witness = self.native_action(journal_id)
        if witness is not None and witness.get("scope_invalid") is not True:
            witness.pop("probe_open", None)
            self._store_native_action(journal_id, {**witness, "scope_invalid": True})

    def begin_probe(self, journal_id: int, witness: dict) -> None:
        # The controller lease and app lock span the probe. Commit before the
        # first native read so a crash cannot erase an observed contradiction.
        self._store_native_action(journal_id, {**witness, "probe_open": True})

    def finish_inconclusive_probe(self, journal_id: int) -> None:
        witness = self.native_action(journal_id)
        if witness is None or witness.pop("probe_open", None) is not True:
            raise ValueError("No matching native probe")
        self._store_native_action(journal_id, witness)

    def native_action(self, journal_id: int) -> dict | None:
        def read(db):
            if self._db is None and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_action'").fetchone():
                return None  # A read-only status check can precede migration.
            row = db.execute("SELECT witness FROM native_action WHERE id = ?", (journal_id,)).fetchone()
            if row is None:
                return None
            data = json.loads(row[0])
            if not isinstance(data, dict):
                raise ValueError("Malformed native action witness")
            return data

        return self._inspect(read, None)

    def bind_action_request(self, journal_id: int, request_id: str) -> None:
        with self._db:
            changed = self._db.execute(
                "UPDATE pending SET action_request_id = ? WHERE id = ? AND epoch = ? "
                "AND action_request_id IS NULL AND retired_by IS NULL", (request_id, journal_id, self.epoch))
            if changed.rowcount != 1:
                raise ValueError("The journal cannot bind a new action to this request")

    def bind_confirmation(self, original: dict, client_id: str) -> None:
        ids = original.get("confirmation_client_request_ids", [])
        if client_id in ids:
            return
        with self._db:
            changed = self._db.execute(
                "UPDATE pending SET confirmation_client_request_ids = ? "
                "WHERE id = ? AND epoch = ? AND action_request_id = ? AND retired_by IS NULL",
                (json.dumps([*ids, client_id]), original["journal_id"], self.epoch, original["action_request_id"]))
            if changed.rowcount != 1:
                raise ValueError("Original purchase is no longer pending")

    def submitting(self, journal_id: int) -> None:
        self._transition(journal_id, "recorded", "submitting")

    def _transition(self, journal_id: int, before: str, after: str) -> None:
        with self._db:
            changed = self._db.execute("UPDATE pending SET state=? WHERE id=? AND epoch=? AND state=? AND retired_by IS NULL",
                                       (after, journal_id, self.epoch, before))
            if changed.rowcount != 1:
                raise ValueError(f"Cannot move request {journal_id} from {before} to {after}")

    def unknown(self, journal_id: int) -> None:
        self._transition(journal_id, "submitting", "unknown")

    def discard(self, journal_id: int, *, zero_sends: bool = False) -> None:
        with self._db:
            self._discard(journal_id, zero_sends)

    def _discard(self, journal_id: int, zero_sends: bool) -> None:
        changed = self._db.execute(
            "DELETE FROM pending WHERE id=? AND epoch=? AND retired_by IS NULL "
            "AND (state='recorded' OR (state='submitting' AND ?))", (journal_id, self.epoch, zero_sends))
        if changed.rowcount != 1:
            raise ValueError("Only the current unsubmitted request can be discarded")
        self._db.execute("DELETE FROM native_action WHERE id=?", (journal_id,))

    def settle_request(self, original: dict, result) -> int:
        return self.deliver(original["tool"], result, {original["journal_id"]}, probe=True)

    def deliver(self, tool: str, result: str, ids: set[int], *, probe: bool = False,
                retirement_reason: str | None = None, discard_id: int | None = None) -> int:
        with self._db:
            requests = [row for row in self.requests() if row["journal_id"] in ids]
            if not requests or len(requests) != len(ids):
                raise ValueError("Delivery must identify existing, active original requests")
            receipt_id = requests[-1]["journal_id"]
            if retirement_reason:
                required = {"verified_checkpoint": ("restart_and_load", "checkpoint_verified"),
                            "abandoned_run": ("restart_run", "run_restarted")}.get(retirement_reason)
                outcome = getattr(result, "outcome", {})
                recovery = requests[-1]
                if (not required or tool != required[0] or recovery["tool"] != tool
                        or recovery["controller_epoch"] != self.epoch or recovery["state"] != "submitting"
                        or outcome.get("status") != "confirmed"
                        or outcome.get("data", {}).get(required[1]) is not True):
                    raise ValueError("Retirement requires a verified result from the current recovery request")
            for row in requests:
                number = row["journal_id"]
                if retirement_reason and number != receipt_id:
                    changed = self._db.execute(
                        "UPDATE pending SET state='retired', retired_by=?, retirement_reason=? "
                        "WHERE id=? AND state='unknown' AND retired_by IS NULL",
                        (receipt_id, retirement_reason, number))
                elif number == discard_id and row["state"] == "recorded" and row["controller_epoch"] == self.epoch:
                    self._discard(number, False)
                    continue
                else:
                    if row["controller_epoch"] != self.epoch and not (probe and row["state"] == "unknown"):
                        raise ValueError("Only native readback can settle another epoch")
                    changed = self._db.execute(
                        "UPDATE pending SET state='settled', retired_by=? WHERE id=? AND epoch=? "
                        "AND state IN ('submitting','unknown') AND retired_by IS NULL",
                        (receipt_id, number, row["controller_epoch"]))
                if changed.rowcount != 1:
                    raise ValueError("Original request no longer permits delivery")
            receipt = {"journal_id": receipt_id, "tool": tool, "result": str(result),
                       "outcome": getattr(result, "outcome", None), "requests": requests,
                       "checkpoint_recovery": retirement_reason == "verified_checkpoint"}
            if retirement_reason:
                receipt["retirement_reason"] = retirement_reason
            encoded = json.dumps(receipt, ensure_ascii=False, allow_nan=False)
            self._db.execute("INSERT INTO delivery (id, receipt) VALUES (?, ?)", (receipt_id, encoded))
            if retirement_reason:
                self._db.execute("INSERT INTO retirement (id, receipt) VALUES (?, ?)", (receipt_id, encoded))
        return receipt_id

    def acknowledge(self, receipt_id: int) -> bool:
        with self._db:
            receipt = self.delivery()
            if not is_int(receipt_id, 1) or receipt is None or receipt["journal_id"] != receipt_id:
                return False
            removed = self._db.execute("DELETE FROM delivery WHERE id = ?", (receipt_id,))
            if removed.rowcount != 1:
                return False
            self._db.execute("DELETE FROM native_action WHERE id IN "
                             "(SELECT id FROM pending WHERE state='settled' AND retired_by=?)", (receipt_id,))
            self._db.execute("DELETE FROM pending WHERE state='settled' AND retired_by=?", (receipt_id,))
            return True


def unresolved_without_owner(records: list[dict], epoch: int | None, owners: set[int]) -> list[dict]:
    return [row for row in records if row["controller_epoch"] != epoch
            or (row["state"] in {"recorded", "submitting", "unknown"} and row["journal_id"] not in owners)]
