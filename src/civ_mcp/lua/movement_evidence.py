from __future__ import annotations

from dataclasses import dataclass
import math
import re

from civ_mcp.lua._helpers import native_game_identity, native_integer
from civ_mcp.lua.units import parse_blocked_diagnostic


@dataclass(frozen=True)
class MovementEvidence:
    unit_id: int
    owner: int
    identity: tuple[str, int]
    turn: int
    token: str
    target: tuple[int, int]

    def invalidates_scope(self, rows: list[str]) -> bool:
        return f"MOVE_SCOPE_INVALID|{self.token}" in rows

    def confirm(self, rows: list[str], receipt: str) -> str | None:
        match = re.search(r"\|from:(-?\d+),(-?\d+)", receipt)
        origin_from_receipt = (int(match[1]), int(match[2])) if match else None
        for line in rows:
            if not line.startswith("POS|") or "GONE" in line:
                continue
            fields = line.split("|")
            if len(fields) < 3:
                continue
            x, y = int(fields[1]), int(fields[2])
            meta = dict(field.split(":", 1) for field in fields[3:] if ":" in field)
            moves = float(meta["moves"]) if "moves" in meta else None
            busy = meta.get("busy", "unknown")
            target = self.target
            origin = origin_from_receipt
            witness = self._move_witness(rows, meta)
            interrupted = self._interrupted_move_witness(rows, meta)
            if origin is None and witness is not None:
                origin = witness[0]
            if origin is None and interrupted is not None:
                origin = interrupted[0]
            suffix = f"|from:{origin[0]},{origin[1]}" if origin and origin_from_receipt is None else ""
            suffix += f"|now_at:{x},{y}"
            suffix += _move_observation_suffix(meta)
            if (x, y) == target and busy == "false":
                return receipt + suffix
            if moves is not None and moves <= 0 and busy == "false":
                return receipt + suffix + "|STOPPED_MID_PATH (moves exhausted)"
            movement_moves = float(meta["movement_moves"]) if "movement_moves" in meta else None
            native_stop = None
            if movement_moves is not None and movement_moves <= 0:
                native_stop = "native movement exhausted"
            elif meta.get("zoc") == "true":
                native_stop = "entered zone of control"
            if origin is not None and (x, y) != origin and busy == "false" and native_stop:
                return receipt + suffix + f"|STOPPED_MID_PATH ({native_stop})"
            queued = [row for row in rows if row.startswith("QUEUED_TARGET|")]
            if (witness is not None and witness[1] and witness[0] == origin
                    and origin is not None and (x, y) == origin and (x, y) != target
                    and busy == "false" and meta.get("zoc") == "true"
                    and moves is not None and moves > 0
                    and queued == [f"QUEUED_TARGET|{target[0]}|{target[1]}"]):
                return (receipt + suffix
                        + "|BLOCKED (native segment complete in zone of control; no displacement)"
                        + "|" + "|".join(witness[2]))
            if (interrupted is not None and interrupted == (origin, (x, y))
                    and origin is not None and (x, y) != target
                    and busy == "false" and moves is not None and moves > 0 and not queued):
                if (x, y) == origin:
                    return receipt + suffix + "|BLOCKED (native move cleared without displacement)"
                return receipt + suffix + "|PATH_INTERRUPTED (native move cleared)"
            if (witness is not None and witness[1] and witness[0] == origin
                    and len(queued) == 1
                    and origin is not None and (x, y) != origin and busy == "false"
                    and moves is not None and moves > 0
                    and queued[0] == f"QUEUED_TARGET|{target[0]}|{target[1]}"):
                return (receipt + suffix
                        + "|STOPPED_MID_PATH (native segment complete)"
                        + "|" + "|".join(witness[2]))
            impassable = any(line.startswith(("DIAG|MOUNTAIN|", "DIAG|IMPASSABLE|")) for line in rows)
            if (x, y) == origin and busy == "false" and impassable:
                return receipt + suffix + f"|BLOCKED ({parse_blocked_diagnostic(rows)})"
        return None

    def _interrupted_move_witness(
        self, rows: list[str], meta: dict[str, str],
    ) -> tuple[tuple[int, int], tuple[int, int]] | None:
        records = [row.split("|") for row in rows if row.startswith("MOVE_INTERRUPTED|")]
        if len(records) != 1 or len(records[0]) != 17:
            return None
        row = records[0]
        try:
            identifier = native_integer(row[3], minimum=0)
            if (row[1] != self.token
                    or row[2] != str(self.owner) or row[2] != meta.get("owner") or row[3] != meta.get("id")
                    or identifier % 65536 != self.unit_id % 65536
                    or self.unit_id >= 65536 and identifier != self.unit_id
                    or native_game_identity(row[4], row[5]) != self.identity
                    or native_integer(row[6], minimum=0) != self.turn
                    or tuple(native_integer(v, minimum=0) for v in row[9:11]) != self.target):
                return None
            origin = tuple(native_integer(v, minimum=0) for v in row[7:9])
            position = tuple(native_integer(v, minimum=0) for v in row[11:13])
            chain = "BLOCKED" if position == origin else "CLEARED"
            if row[13:] != ["entered:true", "returned:true", f"chain:{chain}", "queue:nil"]:
                return None
            return origin, position
        except ValueError:
            return None

    def _move_witness(self, rows: list[str], meta: dict[str, str]) -> tuple[tuple[int, int], bool, list[str]] | None:
        records = [row.split("|") for row in rows if row.startswith("MOVE_WITNESS|")]
        if len(records) != 1 or len(records[0]) != 14:
            return None
        row = records[0]
        try:
            identity = (row[4].replace("CIVILIZATION_", "").lower(), int(row[5]))
            if (row[1] != self.token
                    or row[2] != str(self.owner) or row[2] != meta.get("owner")
                    or row[3] != meta.get("id")
                    or int(row[3]) % 65536 != self.unit_id % 65536
                    or identity != self.identity or int(row[6]) != self.turn
                    or tuple(map(int, row[9:11])) != self.target
                    or row[11] not in ("true", "false")):
                return None
            return (int(row[7]), int(row[8])), row[11] == "true", row[12:14]
        except ValueError:
            return None


def _move_observation_suffix(meta: dict[str, str]) -> str:
    def number(key):
        try:
            value = float(meta[key])
            return f"{value:g}" if math.isfinite(value) else "unknown"
        except (KeyError, ValueError):
            return "unknown"

    zoc = meta.get("zoc")
    return (f"|moves_remaining:{number('moves')}"
            f"|movement_moves_remaining:{number('movement_moves')}"
            f"|zoc:{zoc if zoc in {'true', 'false'} else 'unknown'}")
