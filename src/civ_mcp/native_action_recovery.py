import re
from dataclasses import dataclass

from civ_mcp import lua
from civ_mcp.lua import district_purchase
from civ_mcp._runtime_helpers import is_hex32, is_int
from civ_mcp.lua._helpers import SENTINEL, _LUA_ACTION_SCOPE
from civ_mcp.results import ResultText


class ScopeConflict(Exception):
    """At least one known field contradicts the recorded native request."""


async def read_scoped(conn, scope, code: str, *, advance: bool = False):
    # Keep the check and read in one Lua packet. Missing fields alone are retryable.
    guard = f"""do
{_LUA_ACTION_SCOPE}
local expected={{owner={scope.owner},turn={scope.turn},civ="{scope.civilization}",seed={scope.seed}}}
if not sameScope(expected, {str(advance).lower()}) then
 if expected.invalid then print("DETACHED_ACTION_SCOPE_CONFLICT") end
 print("{SENTINEL}"); return
end
end
"""
    rows = await conn.execute_write(guard + code)
    if "DETACHED_ACTION_SCOPE_CONFLICT" in rows:
        raise ScopeConflict
    return rows


@dataclass(frozen=True)
class NativePurchaseWitness:
    kind: str
    args: tuple
    token: str
    journal_id: int | None = None

    def command_matches(self, tool: str, arguments: dict) -> bool:
        if tool != self.kind or not isinstance(arguments, dict):
            return False
        if tool == "purchase_district":
            values = tuple(arguments.get(k) for k in ("city_id", "district_type", "x", "y", "yield_type"))
            return district_purchase.valid(*values) and values == self.args
        fields = ("city_id", "x", "y") if tool == "purchase_tile" else ("city_id", "item_type", "item_name", "yield_type")
        values = tuple(arguments.get(f) for f in fields)
        if tool == "purchase_tile":
            return all(type(v) is int for v in values) and self.args == values
        return type(values[0]) is int and self.args == tuple(v.upper() if isinstance(v, str) else v for v in values)

    @classmethod
    def decode(cls, record: dict):
        if not isinstance(record, dict):
            raise ValueError("Invalid stored native purchase witness")
        kind, args, token = record.get("kind"), record.get("args"), record.get("token")
        if not is_hex32(token) or not isinstance(args, list):
            raise ValueError("Invalid stored native purchase witness")
        if kind == "purchase_district" and len(args) == 5 and district_purchase.valid(*args):
            return cls(kind, tuple(args), token)
        if kind == "purchase_tile" and len(args) == 3 and all(is_int(v, 0, 4294967295) for v in args):
            return cls(kind, tuple(args), token)
        if (kind == "purchase_item" and len(args) == 4 and is_int(args[0], 0, 4294967295)
                and args[1] in ("UNIT", "BUILDING") and isinstance(args[2], str)
                and re.fullmatch(r"[A-Z][A-Z0-9_]*", args[2]) and args[3] in ("YIELD_GOLD", "YIELD_FAITH")):
            return cls(kind, tuple(args), token)
        raise ValueError("Unsupported stored native purchase witness")

    async def read_effect(self, conn, scope):
        if self.kind == "purchase_district":
            rows = await read_scoped(conn, scope, district_purchase.confirmation(*self.args, self.token))
            return district_purchase.confirm(rows, *self.args, self.token)
        if self.kind == "purchase_tile":
            city, x, y = self.args
            rows = await read_scoped(conn, scope, lua.build_tile_purchase_query(city, x, y, self.token))
            return lua.parse_tile_purchase_confirmation(rows, self.token, city, x, y)
        city, kind, name, currency = self.args
        rows = await read_scoped(conn, scope, lua.build_item_purchase_query(city, kind, name, currency, self.token))
        return lua.parse_item_purchase_confirmation(rows, self.token, city, kind, name, currency)


async def confirm_original_purchase(conn, record: dict, intent: dict) -> ResultText | None:
    from civ_mcp.actions import _ActionScope

    scope = _ActionScope.from_fields(*record["scope"])
    request_id = record["request_id"]
    if not is_hex32(request_id):
        return None
    witness = NativePurchaseWitness.decode(record)
    if not witness.command_matches(intent["tool"], intent["arguments"]):
        return None
    result = await witness.read_effect(conn, scope)
    if result is None:
        return None
    return ResultText(result, kind="action", status="confirmed", data={
        "submitted": True, "probe_submitted": False, "request_id": request_id,
        "journal_id": intent["journal_id"], "action": intent["tool"], "native_effect": "observed",
    })
