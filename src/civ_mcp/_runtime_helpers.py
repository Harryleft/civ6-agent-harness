from __future__ import annotations

import hashlib
import json
import math
import re

HEX32_RE = re.compile(r"[0-9a-f]{32}")
HEX64_RE = re.compile(r"[0-9a-f]{64}")


def is_hex32(value: object) -> bool:
    return isinstance(value, str) and bool(HEX32_RE.fullmatch(value))


def is_hex64(value: object) -> bool:
    return isinstance(value, str) and bool(HEX64_RE.fullmatch(value))


def is_int(value: object, lo: int | None = None, hi: int | None = None) -> bool:
    return type(value) is int and (lo is None or value >= lo) and (hi is None or value <= hi)


def loads_strict(value: str):
    def pairs(items):
        out = {}
        for k, v in items:
            if k in out: raise ValueError(f"Duplicate key: {k}")
            out[k] = v
        return out
    def reject(tok): raise ValueError(f"Non-JSON number: {tok}")
    def number(tok):
        if not math.isfinite(val := float(tok)): raise ValueError(f"Non-finite JSON number: {tok}")
        return val
    try:
        if not isinstance(value, str):
            raise ValueError("Expected a JSON text frame")
        decoded = json.loads(value, object_pairs_hook=pairs, parse_constant=reject, parse_float=number)
        # json.loads accepts isolated UTF-16 surrogates. Such values cannot
        # be sent as UTF-8 or stored in a SQLite TEXT column.
        if "\\u" in value or not value.isascii():
            dumps_json(decoded, compact=True).encode("utf-8")
        return decoded
    except RecursionError as exc:
        raise ValueError("JSON nesting exceeds the interpreter limit") from exc


def dumps_json(obj: object, *, sort_keys: bool = False, compact: bool = False) -> str:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=sort_keys,
                      separators=(",", ":") if compact else None)


def sha256_json(obj: object) -> str:
    return hashlib.sha256(dumps_json(obj, sort_keys=True, compact=True).encode("utf-8")).hexdigest()


def tagged_values(rows: list[str], prefix: str) -> list[str]:
    return [row.split("|", 1)[1] for row in rows if row.startswith(prefix)]


def tagged_parts(rows: list[str], prefix: str) -> list[list[str]]:
    return [row.split("|") for row in rows if row.startswith(prefix)]


def skip_completed(uid: int, outcome: object) -> bool:
    """Only the requested unit's own result can advance a batch."""
    if (not isinstance(outcome, dict) or not is_int(outcome.get("version"), 1, 1)
            or outcome.get("kind") != "action" or "code" not in outcome or outcome["code"] is not None):
        return False
    data = outcome.get("data")
    if not isinstance(data, dict) or data.get("action") != "skip":
        return False
    entity = data.get("entity")
    if entity != ["unit", uid] or type(entity[1]) is not int:
        return False
    if outcome.get("status") == "confirmed":
        return data.get("submitted") is True and data.get("noop", False) is False and is_hex32(data.get("request_id"))
    return outcome.get("status") == "not_submitted" and data.get("noop") is True and data.get("submitted", False) is False
