import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from civ_mcp.file_lock import acquire
from civ_mcp._runtime_helpers import dumps_json, is_hex32, is_int, loads_strict, skip_completed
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


def valid_skip_units(units: object) -> bool:
    return (isinstance(units, list) and all(is_int(uid, 0, 0xFFFFFFFF) for uid in units)
            and units == sorted(units) and len({uid % 65536 for uid in units}) == len(units))


def valid_skip_prefix(units: object, results: object) -> bool:
    if not valid_skip_units(units) or not isinstance(results, list) or len(results) > len(units):
        return False
    return all(isinstance(step, dict) and type(step.get("unit_id")) is int and step["unit_id"] == uid
               and skip_completed(uid, step.get("outcome")) for uid, step in zip(units, results))


def check_skip_delivery(receipt: dict) -> None:
    # Verified recovery archives old batches without claiming their success.
    if receipt.get("retirement_reason") is not None:
        return
    for row in receipt["requests"]:
        if "skip_progress" not in row:
            continue
        progress, outcome = row["skip_progress"], receipt.get("outcome")
        if (row.get("tool") != "skip_remaining_units" or receipt.get("tool") != "skip_remaining_units"
                or row["journal_id"] != receipt["journal_id"] or not isinstance(progress, dict)
                or not isinstance(outcome, dict) or not is_int(outcome.get("version"), 1, 1)
                or outcome.get("kind") != "action" or outcome.get("code", False) is not None):
            raise ValueError("Invalid skip batch receipt")
        units, results = progress.get("candidates"), progress.get("results")
        if not valid_skip_prefix(units, results):
            raise ValueError("Invalid skip receipt prefix")
        data, n = outcome.get("data"), len(results)
        if (not isinstance(data, dict) or data.get("action") != "skip_remaining_units"
                or dumps_json(data.get("completed_units")) != dumps_json(units[:n])
                or dumps_json(progress.get("completed_units")) != dumps_json(units[:n])
                or not isinstance(data.get("results"), list)
                or dumps_json(data["results"][:n], sort_keys=True) != dumps_json(results, sort_keys=True)
                or (row.get("state") == "recorded" and units)):
            raise ValueError("Skip result differs from the committed prefix")
        if n == len(units):
            if outcome.get("status") != "confirmed" or "stopped_unit" in data or len(data["results"]) != n:
                raise ValueError("Invalid completed skip batch")
        else:
            if (outcome.get("status") != "stopped" or type(data.get("stopped_unit")) is not int
                    or data["stopped_unit"] != units[n] or len(data["results"]) != n + 1):
                raise ValueError("Invalid stopped skip batch")
            last = data["results"][n]
            if (not isinstance(last, dict) or type(last.get("unit_id")) is not int or last["unit_id"] != units[n]
                    or not isinstance(last.get("outcome"), dict) or last["outcome"].get("status") != "not_submitted"
                    or skip_completed(units[n], last["outcome"])):
                raise ValueError("Invalid last skip result")


def decode_witness(raw: str) -> dict:
    data = loads_strict(raw)
    if not isinstance(data, dict):
        raise ValueError("Malformed native action witness")
    return data


def valid_confirmations(row: dict) -> bool:
    ids = row.get("confirmation_client_request_ids", [])
    return (isinstance(ids, list) and all(is_hex32(token) for token in ids)
            and len(set(ids)) == len(ids) and row.get("client_request_id") not in ids)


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
                # DDL does not start a transaction under legacy sqlite3.
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS pending ("
                           "id INTEGER PRIMARY KEY AUTOINCREMENT, epoch INTEGER NOT NULL, session TEXT NOT NULL, "
                           "tool TEXT NOT NULL, arguments TEXT NOT NULL, retired_by INTEGER, "
                           "client_request_id TEXT, action_request_id TEXT, confirmation_client_request_ids TEXT)")
                columns = {row[1] for row in db.execute("PRAGMA table_info(pending)")}
                for column in ("client_request_id", "action_request_id", "confirmation_client_request_ids", "skip_units", "skip_results"):
                    if column not in columns:
                        db.execute(f"ALTER TABLE pending ADD COLUMN {column} TEXT")
                if "state" not in columns:
                    db.execute("ALTER TABLE pending ADD COLUMN state TEXT NOT NULL DEFAULT 'unknown' "
                               "CHECK(state IN ('recorded','submitting','unknown','settled','retired'))")
                if "retirement_reason" not in columns:
                    db.execute("ALTER TABLE pending ADD COLUMN retirement_reason TEXT")
                db.execute("UPDATE pending SET state='unknown' WHERE state IN ('recorded','submitting')")
                if "state" not in columns:
                    db.execute("UPDATE pending SET state='retired' WHERE retired_by IS NOT NULL AND state='unknown'")
                db.execute("CREATE TABLE IF NOT EXISTS native_action (id INTEGER PRIMARY KEY, witness TEXT NOT NULL)")
                db.execute("DELETE FROM native_action WHERE id NOT IN (SELECT id FROM pending)")
                db.execute("CREATE TABLE IF NOT EXISTS retirement (id INTEGER PRIMARY KEY, receipt TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS epochs (id INTEGER PRIMARY KEY AUTOINCREMENT)")
                db.execute("CREATE TABLE IF NOT EXISTS delivery ("
                           "id INTEGER PRIMARY KEY, receipt TEXT NOT NULL)")
                epoch = db.execute("INSERT INTO epochs DEFAULT VALUES").lastrowid
                if db.execute("SELECT 1 FROM pending WHERE epoch>=? LIMIT 1", (epoch,)).fetchone() is not None:
                    raise ValueError("Controller epoch did not advance past prior requests")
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

    def status_snapshot(self) -> tuple[list[dict], dict | None, dict[int, str]]:
        # The advice must refer to the same SQLite snapshot as the requests
        # and receipt. Decode only the witnesses needed by the caller.
        def snapshot(db):
            records = self._read(db)
            delivery = self._read_delivery(db)
            witnesses = {}
            if records and delivery is None and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_action'"
            ).fetchone():
                for key, raw in db.execute(
                    "SELECT n.id, n.witness FROM native_action n JOIN pending p ON p.id=n.id "
                    "WHERE p.retired_by IS NULL"
                ):
                    if not is_int(key, 1) or key in witnesses:
                        raise ValueError("Invalid or duplicate native witness key")
                    witnesses[key] = raw
            return records, delivery, witnesses

        def read(db):
            # A read-only observer or an enclosing transaction already owns
            # its snapshot. Never commit a transaction opened by the caller.
            if db.in_transaction:
                return snapshot(db)
            with db:
                db.execute("BEGIN")
                return snapshot(db)

        return self._inspect(read, ([], None, {}))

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
            db.execute("BEGIN")
            return read(db)

    @staticmethod
    def _read_delivery(db) -> dict | None:
        RuntimeJournal._check_links(db)
        row = db.execute("SELECT id, receipt FROM delivery ORDER BY id").fetchone()
        if row is None:
            return None
        receipt = loads_strict(row[1])
        if not valid_delivery(receipt) or receipt["journal_id"] != row[0]:
            raise ValueError("Invalid Runtime delivery or inconsistent receipt ID")
        RuntimeJournal._check_batch(db, receipt)
        check_skip_delivery(receipt)
        return receipt

    @staticmethod
    def _check_keys(db, table: str) -> None:
        # A damaged or partially reconstructed table may lack its PRIMARY KEY.
        # The table names are internal constants, never request fields.
        invalid = db.execute(f"SELECT id FROM {table} GROUP BY id "
                             "HAVING typeof(id)!='integer' OR id<=0 OR count(*)!=1 LIMIT 1").fetchone()
        if invalid is not None:
            raise ValueError(f"Invalid or duplicate Runtime key in {table}")

    @staticmethod
    def _check_links(db) -> None:
        # Settled rows need a live receipt. Retired rows survive ACK as
        # history. An active state with a batch id would disappear from _read.
        RuntimeJournal._check_keys(db, "delivery")
        RuntimeJournal._check_keys(db, "pending")
        invalid = db.execute(
            "SELECT id FROM pending WHERE state IS NULL OR state NOT IN ('recorded','submitting','unknown','settled','retired') "
            "OR (retired_by IS NOT NULL AND (typeof(retired_by)!='integer' OR retired_by<=0)) "
            "OR (retired_by IS NOT NULL) != (state IN ('settled','retired')) "
            "OR (EXISTS (SELECT 1 FROM delivery WHERE delivery.id=pending.id) AND (state!='settled' OR retired_by!=id)) "
            "OR (state='settled' AND NOT EXISTS (SELECT 1 FROM delivery WHERE delivery.id=pending.retired_by)) LIMIT 1"
        ).fetchone()
        if invalid is not None:
            raise ValueError("Inconsistent Runtime request and delivery states")

    @staticmethod
    def _check_batch(db, receipt: dict) -> None:
        number = receipt["journal_id"]
        reason = receipt.get("retirement_reason")
        if reason not in (None, "verified_checkpoint", "abandoned_run") or receipt.get("checkpoint_recovery") is not (reason == "verified_checkpoint"):
            raise ValueError("Invalid Runtime recovery metadata")
        if reason is not None:
            archived = db.execute("SELECT receipt FROM retirement WHERE id=?", (number,)).fetchone()
            if archived is None or dumps_json(loads_strict(archived[0]), sort_keys=True) != dumps_json(receipt, sort_keys=True):
                raise ValueError("Retirement record does not match the delivery")

        # Project originals onto the committed rows. A recorded, unsent
        # request is copied into the receipt but discarded by deliver().
        expected = []
        for original in receipt["requests"]:
            if original.get("state") == "recorded" and reason is None:
                if original["journal_id"] != number:
                    raise ValueError("Only the newest request may be an unsent confirmation")
                continue
            if original.get("state") not in ("submitting", "unknown"):
                raise ValueError("Invalid delivered request state")
            retired = reason is not None and original["journal_id"] != number
            expected.append(dict(original, state="retired" if retired else "settled",
                                 retirement_reason=reason if retired else None))
        cursor = db.execute("SELECT * FROM pending WHERE retired_by=? ORDER BY id", (number,))
        cursor.row_factory = sqlite3.Row
        actual = []
        for row in cursor:
            if "retirement_reason" not in row.keys() or row["retirement_reason"] not in (None, "verified_checkpoint", "abandoned_run"):
                raise ValueError("Invalid stored retirement reason")
            actual.append(dict(RuntimeJournal._request(row), retirement_reason=row["retirement_reason"]))
        # Check SQL deletion keys directly. Never rely on application data
        # serialization to establish the identity of the rows being removed.
        if [r["journal_id"] for r in expected] != [r["journal_id"] for r in actual]:
            raise ValueError("Runtime delivery has different settlement keys")
        if dumps_json(expected, sort_keys=True) != dumps_json(actual, sort_keys=True):
            raise ValueError("Runtime receipt does not describe the complete settlement batch")

    @staticmethod
    def _request(row: sqlite3.Row) -> dict:
        columns = set(row.keys())
        if not {"id", "epoch", "session", "tool", "arguments"} <= columns:
            raise ValueError("Incomplete Runtime request schema")
        # Older journals have neither column. A half-schema loses either
        # the roster or the evidence used to justify a completed prefix.
        if ("skip_units" in columns) != ("skip_results" in columns):
            raise ValueError("Incomplete skip batch schema")
        if not is_int(row["id"], 1) or not is_int(row["epoch"], 1):
            raise ValueError("Invalid Runtime journal or controller id")
        if not isinstance(row["session"], str) or not isinstance(row["tool"], str):
            raise ValueError("Invalid Runtime request owner")
        arguments = loads_strict(row["arguments"])
        if not isinstance(arguments, dict):
            raise ValueError("Invalid Runtime request arguments")
        request = {"journal_id": row["id"], "controller_epoch": row["epoch"], "session_id": row["session"],
                   "tool": row["tool"], "arguments": arguments,
                   "state": row["state"] if "state" in columns else "unknown"}
        for field in ("client_request_id", "action_request_id"):
            if field in columns and row[field] is not None:
                if not isinstance(row[field], str):
                    raise ValueError("Invalid Runtime request identifier")
                request[field] = row[field]
        if "confirmation_client_request_ids" in columns and row["confirmation_client_request_ids"] is not None:
            request["confirmation_client_request_ids"] = loads_strict(row["confirmation_client_request_ids"])
            if not valid_confirmations(request):
                raise ValueError("Invalid or ambiguous confirmation owners")
        if "skip_units" in columns and (row["skip_units"] is not None or row["skip_results"] is not None):
            units, results = loads_strict(row["skip_units"]), loads_strict(row["skip_results"])
            if row["tool"] != "skip_remaining_units" or not valid_skip_prefix(units, results):
                raise ValueError("Invalid skip batch progress")
            request["skip_progress"] = {"candidates": units, "completed_units": units[:len(results)], "results": results}
        return request

    @staticmethod
    def _read(db) -> list[dict]:
        cursor = db.execute("SELECT * FROM pending WHERE retired_by IS NULL ORDER BY id")
        cursor.row_factory = sqlite3.Row
        requests = []
        for row in cursor:
            request = RuntimeJournal._request(row)
            if request["state"] not in {"recorded", "submitting", "unknown"}:
                raise ValueError("An active Runtime request has a terminal state")
            if requests and request["journal_id"] <= requests[-1]["journal_id"]:
                raise ValueError("Ambiguous active Runtime journal key")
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
            rows = db.execute("SELECT witness FROM native_action WHERE id = ?", (journal_id,)).fetchmany(2)
            if not rows:
                return None
            if len(rows) != 1:
                raise ValueError("Duplicate native witness key")
            return decode_witness(rows[0][0])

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
        if not is_hex32(client_id):
            raise ValueError("Invalid confirmation owner")
        if client_id == original.get("client_request_id") or client_id in ids:
            return
        with self._db:
            changed = self._db.execute(
                "UPDATE pending SET confirmation_client_request_ids = ? "
                "WHERE id = ? AND epoch = ? AND action_request_id = ? AND retired_by IS NULL",
                (json.dumps([*ids, client_id]), original["journal_id"], self.epoch, original["action_request_id"]))
            if changed.rowcount != 1:
                raise ValueError("Original purchase is no longer pending")

    def checkpoint_skips(self, journal_id: int, units: list[int], completed: list[dict]) -> None:
        if not valid_skip_prefix(units, completed):
            raise ValueError("Invalid skip checkpoint")
        roster = dumps_json(units, compact=True)
        results = dumps_json(completed, compact=True, sort_keys=True)
        try:
            with self._db:
                if not completed:
                    changed = self._db.execute(
                        "UPDATE pending SET skip_units=?, skip_results=? WHERE id=? AND epoch=? AND tool='skip_remaining_units' "
                        "AND retired_by IS NULL AND state='recorded' AND skip_units IS NULL AND skip_results IS NULL",
                        (roster, results, journal_id, self.epoch))
                else:
                    previous = dumps_json(completed[:-1], compact=True, sort_keys=True)
                    changed = self._db.execute(
                        "UPDATE pending SET skip_results=? WHERE id=? AND epoch=? AND tool='skip_remaining_units' "
                        "AND retired_by IS NULL AND state='submitting' AND skip_units=? AND skip_results=?",
                        (results, journal_id, self.epoch, roster, previous))
                if changed.rowcount != 1:
                    raise ValueError("Skip checkpoint does not follow the current batch")
        except sqlite3.Error as exc:
            raise ValueError("Cannot persist skip checkpoint") from exc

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
                    if number != receipt_id:
                        raise ValueError("Only the newest request may be discarded at settlement")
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
            check_skip_delivery(receipt)
            encoded = json.dumps(receipt, ensure_ascii=False, allow_nan=False)
            self._db.execute("INSERT INTO delivery (id, receipt) VALUES (?, ?)", (receipt_id, encoded))
            if retirement_reason:
                self._db.execute("INSERT INTO retirement (id, receipt) VALUES (?, ?)", (receipt_id, encoded))
        return receipt_id

    def acknowledge(self, receipt_id: int) -> bool:
        # Entering the connection context first would roll back a caller's
        # transaction when the nested BEGIN raises.
        if self._db.in_transaction:
            raise ValueError("Cannot acknowledge inside another transaction")
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            receipt = self.delivery()
            if not is_int(receipt_id, 1) or receipt is None or receipt["journal_id"] != receipt_id:
                return False
            self._check_keys(self._db, "native_action")
            self._check_keys(self._db, "retirement")
            # Pin both target counts before deletion. A witness is optional,
            # and archived requests must survive their recovery receipt.
            rows, witnesses = self._db.execute(
                "SELECT count(*), count(n.id) FROM pending p LEFT JOIN native_action n ON n.id=p.id "
                "WHERE p.state='settled' AND p.retired_by=?", (receipt_id,)).fetchone()
            before = self._db.total_changes
            removed = self._db.execute("DELETE FROM delivery WHERE id = ?", (receipt_id,))
            if removed.rowcount != 1:
                raise ValueError("Runtime receipt deletion was not unique")
            native = self._db.execute("DELETE FROM native_action WHERE id IN "
                                      "(SELECT id FROM pending WHERE state='settled' AND retired_by=?)", (receipt_id,))
            pending = self._db.execute("DELETE FROM pending WHERE state='settled' AND retired_by=?", (receipt_id,))
            # Raising rolls back all three statements, including trigger
            # effects. A normal return here would commit a partial cleanup.
            if (native.rowcount != witnesses or pending.rowcount != rows
                    or self._db.total_changes - before != 1 + witnesses + rows):
                raise ValueError("Incomplete or unexpected Runtime acknowledgement changes")
            return True


def unresolved_without_owner(records: list[dict], epoch: int | None, owners: set[int]) -> list[dict]:
    # A live child can confirm its own operation only. It cannot own the
    # stopped parent or authorize another write while the parent is open.
    return [row for row in records if row["controller_epoch"] != epoch or row["tool"] == "skip_remaining_units"
            or (row["state"] in {"recorded", "submitting", "unknown"} and row["journal_id"] not in owners)]
