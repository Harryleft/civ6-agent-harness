from __future__ import annotations

import asyncio, re, sqlite3
from collections.abc import Awaitable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable
from uuid import uuid4

from civ_mcp import lua as lq
from civ_mcp.connection import GameConnection, LuaError
from civ_mcp.crash_effects import NativeEffectWitness
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, native_civilization, native_game_identity, native_integer
from civ_mcp.native_action_recovery import NativePurchaseWitness
from civ_mcp.pending import ObserverTiming
from civ_mcp.results import ResultText
from civ_mcp.runtime_journal import NativeWatch, watch_scope
from civ_mcp.submission import complete_submission, continue_submission, enter_submission, observe_submission

bind_live_action: ContextVar[Callable[[str, str], None] | None] = ContextVar("bind_live_action", default=None)
_FINAL_REFUSAL = "ERR:GAME_OVER|ACTION_REFUSED: game ended before submission"
_UNKNOWN_REFUSAL = "ERR:GAME_OUTCOME_UNKNOWN|ACTION_REFUSED: outcome unavailable before submission"
_SCOPE_REFUSAL = "ERR:ACTION_SCOPE_NO_SUBMIT|Native action scope changed or unavailable"

_PLAYER_CHOICES = frozenset({"change_government", "choose_dedication", "set_research", "set_civic"})


@dataclass(frozen=True)
class _ActionEvidence:
    tool: str; entrypoint: str; accepted: tuple[str, ...]; refused: str | None
    confirm: Callable[[list[str], str], str | None]
    guidance: str = "Run pending for the original confirmation route. Do not resubmit. "
    explicit_confirmation: bool = False; tool_action: str | None = None
    noops: tuple[str, ...] = (); legacy_terminal: tuple[str, ...] = ()
    prepare_confirmation: Callable[[str, list[str]], str | None] | None = None
    invalidates_scope: Callable[[list[str]], bool] | None = None
    probe_without_ack: bool = True; ack_proves_submission: bool = True; completes_journal_request: bool = True

@dataclass(frozen=True)
class ActionIntent:
    kind: str; entity: tuple[str, int] | None; intent: tuple | None = None; details: Mapping = field(default_factory=dict)
    def __post_init__(self): object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

@dataclass(frozen=True)
class ActionContinuation:
    ready: Callable[[list[str]], bool]; code: str; steps: int; label: str

@dataclass(frozen=True)
class ActionPlan:
    kind: str; entity: tuple[str, int]; query: str; context: str = "read"; success: str = ""
    details: Mapping = field(default_factory=dict); intent: tuple | None = None
    evidence: _ActionEvidence = field(kw_only=True); submit_context: str = "write"
    gamecore_query: str | None = None; continuation: ActionContinuation | None = None
    recovery: NativePurchaseWitness | NativeEffectWitness | None = None
    def __post_init__(self): object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

@dataclass(frozen=True)
class PendingActionView:
    kind: str; entity: tuple[str, int]; owner: int | None; intent: tuple | None; acknowledged: bool; request_id: str; submitted: bool | None

@dataclass
class _PendingAction:
    kind: str; entity: tuple[str, int]; query: str; context: str = "read"; success: str = ""
    acknowledged: bool = False; identity: tuple[str, int] | None = None; turn: int | None = None; owner: int | None = None
    details: dict = field(default_factory=dict); observed: list[str] = field(default_factory=list)
    scope_confirmable: bool = False; confirmed: str | None = None; intent: tuple | None = None
    evidence: _ActionEvidence | None = None; submit_context: str = "write"; gamecore_query: str | None = None
    continuation: ActionContinuation | None = None; request_id: str = field(default_factory=lambda: uuid4().hex)
    journal_id: int | None = None; recovery: NativePurchaseWitness | NativeEffectWitness | None = None
    invalidate_witness: NativeWatch | None = None

    def invalidate_scope(self) -> None:
        self.details["scope_invalid"] = True
        if self.invalidate_witness is not None:
            self.invalidate_witness()
            self.invalidate_witness = None

    @property
    def submitted(self) -> bool | None:
        if not self.acknowledged: return None
        if self.evidence is None: return True
        if "OK:" + self.success.partition("|")[0] in self.evidence.noops: return False
        return True if self.evidence.ack_proves_submission else None

@dataclass(frozen=True)
class _ActionScope:
    civilization: str; seed: int; turn: int; owner: int
    @classmethod
    def from_fields(cls, civilization: str, seed: str, turn: str, owner: str) -> _ActionScope:
        _, seed_value = native_game_identity(civilization, seed)
        return cls(civilization, seed_value, native_integer(turn, minimum=0, maximum=2**53 - 1), native_integer(owner, minimum=0, maximum=63))
    @property
    def identity(self) -> tuple[str, int]: return self.civilization.removeprefix("CIVILIZATION_").lower(), self.seed
    def guard_submission(self, code: str) -> str:
        # The same owner, turn and world can outlive the match. Check in
        # the actual send packet, never on a readback of an existing order.
        return self.guard(f"""do
{LUA_GAME_TERMINAL}
local known,finished=pcall(gameTerminal,{self.owner})
if not known or finished then
 print(known and "{_FINAL_REFUSAL}" or "{_UNKNOWN_REFUSAL}")
 print("{lq.SENTINEL}");return
end
end
{code}""")

    def guard(self, code: str) -> str:
        return (f'-- ACTION_SUBMIT_SCOPE|{self.civilization}|{self.seed}|{self.turn}|{self.owner}\n'
                'do local ok,scope=pcall(function() local o=Game.GetLocalPlayer(); return {PlayerConfigurations[o]:GetCivilizationTypeName(),GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),Game.GetCurrentGameTurn(),o} end)\n'
                f'if not ok or scope[1] ~= "{self.civilization}" or scope[2] ~= {self.seed} or scope[3] ~= {self.turn} or scope[4] ~= {self.owner} then print("{_SCOPE_REFUSAL}"); print("{lq.SENTINEL}"); return end end\n{code}')

def _scope_probe(tag: str, *, bound_owner: int | None = None, game_identity: bool = False) -> str:
    civ_owner = "owner" if bound_owner is None else str(bound_owner)
    # Lua 5.1 tostring can round integers and emit exponents. Format only
    # validated values. The empty field must stay unknown, never become 0.
    id_row = 'print("GAMESEED|"..civ.."|"..seed)' if game_identity else ""
    return (
        '\ndo local function integer(v) return type(v)=="number" and v==v and math.abs(v)<math.huge and v==math.floor(v) end\n'
        'local function read(g,okf) local ok,v=pcall(g); if ok and okf(v) then return v end; return "" end\n'
        'local owner=read(function() return Game.GetLocalPlayer() end,function(v) return integer(v) and v>=0 and v<=63 end)\n'
        f'local civ=read(function() return PlayerConfigurations[{civ_owner}]:GetCivilizationTypeName() end,function(v) return type(v)=="string" and v:match("^CIVILIZATION_[A-Z0-9_]+$")~=nil end)\n'
        'local seed=read(function() return GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") end,integer)\n'
        'local turn=read(function() return Game.GetCurrentGameTurn() end,function(v) return integer(v) and v>=0 end)\n'
        'local function decimal(v) if v=="" then return "" end; return string.format("%.0f",v) end\n'
        'seed,turn,owner=decimal(seed),decimal(turn),decimal(owner)\n'
        f'print("{tag}|"..civ.."|"..seed.."|"..turn.."|"..owner); {id_row} end\n'
    )

def _not_submitted(message: str, code: str = "NOT_SUBMITTED", **data) -> ResultText:
    return ResultText(message, kind="action", status="not_submitted", code=code, data=data)

def _submission_receipt(lines: list[str]) -> str | None:
    receipts = [line for line in lines if line.startswith(("OK:", "ERR:", "MAYBE:"))]
    if len(receipts) != 1:
        return None
    receipt = receipts[0]
    for guard in (_SCOPE_REFUSAL, _FINAL_REFUSAL, _UNKNOWN_REFUSAL):
        if receipt.startswith(guard.partition("|")[0]) and lines != [guard]:
            return None
    return receipt

def _native_refusal_code(receipt: str) -> str | None:
    if not receipt.startswith("ERR:"): return None
    return m[1] if (m := re.match(r"^ERR:(?:ERR:)?([A-Z][A-Z0-9_]*)(?=[|\s]|$)", receipt)) else "TOOL_REPORTED_ERROR"

def _refusal_details(receipt: str, code: str | None) -> tuple[str, dict]:
    if code == "POLICY_PLAN_REFUSED":
        clean = receipt.splitlines()[0]
        why = re.sub(r'^\[string "[^"]*"\]:\d+: ', '', clean.partition("|")[2]).removeprefix("ERR:").partition("|")[0]
        if re.fullmatch(r"[A-Z][A-Z0-9_]*", why):
            return clean, {"reason": why, "next_command": "policy show"}
    envoy = code in {"ENVOY_REFUSED", "KEEP_ENVOYS_REFUSED"}
    if envoy or code in {"ITEM_PURCHASE_REFUSED", "DISTRICT_PURCHASE_REFUSED", "UNIT_PROMOTION_REFUSED", "UNIT_NAME_REFUSED", "RELATIONSHIP_REFUSED", "TRADER_REFUSED", "TILE_PURCHASE_REFUSED", "QUEUE_EDIT_REFUSED", "FORMATION_ORDER_REFUSED"}:
        # Preserve the native tag before localization or a Lua traceback.
        reason = re.match(r'(?:\[string "[^"]*"\]:\d+: )?([A-Z][A-Z0-9_]*)(?=[|:\r\n]|$)',
                          receipt.partition("|")[2])
        if reason:
            if code in {"TILE_PURCHASE_REFUSED", "DISTRICT_PURCHASE_REFUSED", "QUEUE_EDIT_REFUSED", "FORMATION_ORDER_REFUSED"}:
                return f"ERR:{code}|{reason[1]}", {"reason": reason[1]}
            if code == "TRADER_REFUSED":
                person = re.search(r"\|great_person:([0-9]+)$", receipt)
                command = f"great-person advisor {person[1]}" if person else "trade routes"
                return f"ERR:{code}|{reason[1]}", {"reason": reason[1], "next_command": command}
            return (f"ERR:{code}|{reason[1]}" if envoy else receipt), {"reason": reason[1]}
    return receipt, {}


def preparation_refusal(lines: list[str]) -> ResultText:
    code = _native_refusal_code(receipt) if (receipt := _submission_receipt(lines)) else None
    receipt, details = _refusal_details(receipt, code) if receipt else ("", {})
    msg = f"Error: {receipt[4:]}" if code else "Error: ACTION_PREPARATION_FAILED|Native preparation facts missing or ambiguous."
    return _not_submitted(msg, code or "ACTION_PREPARATION_FAILED", submitted=False, **details)

class ActionLifecycle:
    def __init__(self, connection: GameConnection):
        self.conn, self.pending, self.last_confirmation, self.record_native_action = connection, None, None, None

    @property
    def view(self) -> PendingActionView | None:
        return PendingActionView(p.kind, p.entity, p.owner, p.intent, p.acknowledged, p.request_id, p.submitted) if (p := self.pending) else None
    @property
    def tool(self) -> str | None: return None if (p := self.pending) is None else (p.evidence.tool if p.evidence else ("unit_action" if p.entity[0] == "unit" else None))
    @property
    def explicit_confirmation_entry(self) -> tuple[str, str | None] | None:
        return (ev.tool, ev.tool_action) if self.pending and (ev := self.pending.evidence) and ev.explicit_confirmation else None
    @property
    def summary(self) -> str | None: return f"{p.kind} {p.entity[0]}:{p.entity[1]} {p.details}" if (p := self.pending) else None
    @property
    def entity(self) -> tuple[str, int] | None: return None if (p := self.pending) is None else (p.entity[0], p.entity[1] % 65536 if p.entity[0] == "unit" else p.entity[1])
    @property
    def blocks_mutations(self) -> bool: return self.pending is not None
    @property
    def entrypoint(self) -> str | None: return self.pending.evidence.entrypoint if self.pending and self.pending.evidence else None

    def _exec(self, context: str, code: str): return (self.conn.execute_write if context == "write" else self.conn.execute_read)(code)
    def _retire(self, pending: _PendingAction, *, complete: bool = True) -> None:
        if self.pending is pending:
            if complete: complete_submission(pending.journal_id)
            self.pending = None

    async def execute(
        self, intent: ActionIntent, prepare: Callable[[_ActionScope], Awaitable[tuple[ActionPlan, str] | str]],
        *, gate: Callable[[], Awaitable[str | None]], known_identity: Callable[[], tuple[str, int] | None],
        timeout: float, interval: float, preflight: Callable[[], Awaitable[str | None]] | None = None,
        mismatch: Callable[[PendingActionView], str | None] | None = None,
        present: Callable[[str], Awaitable[str]] | None = None, scope: _ActionScope | None = None,
    ) -> str:
        if self.matches(intent.kind, intent.entity, intent=intent.intent, **intent.details):
            return await self._continue(p := self.pending, await self.confirm(wait=p.continuation is None, timeout=timeout, interval=interval), timeout=timeout, interval=interval)
        view = self.view
        if mismatch is not None and view is not None and (blocked := mismatch(view)) is not None:
            return blocked
        if (blocked := await gate()) is not None:
            return blocked
        if preflight is not None and (blocked := await preflight()) is not None:
            return blocked
        if isinstance(scope := (await self.prepare_scope(known_identity()) if scope is None else scope), str): return scope
        try: prepared = await prepare(scope)
        except (OSError, LuaError, ValueError, IndexError, KeyError, TypeError) as exc:
            return _not_submitted(f"Error: ACTION_PREPARATION_FAILED|{exc}", "ACTION_PREPARATION_FAILED", action=intent.kind, submitted=False)
        if isinstance(prepared, str): return prepared
        plan, code = prepared
        pending = _PendingAction(
            plan.kind, plan.entity, plan.query, context=plan.context, success=plan.success, identity=scope.identity,
            turn=scope.turn, owner=scope.owner, details=dict(plan.details), intent=plan.intent, evidence=plan.evidence,
            submit_context=plan.submit_context, gamecore_query=plan.gamecore_query, continuation=plan.continuation, recovery=plan.recovery)
        result = await self._continue(pending, await self.submit(pending, scope, code, intent, timeout=timeout, interval=interval), timeout=timeout, interval=interval)
        return await present(result) if present is not None else result

    async def _continue(self, pending: _PendingAction, result: str, *, timeout: float, interval: float) -> str:
        if (cont := pending.continuation) is None: return result
        for _ in range(cont.steps):
            if self.pending is not pending or pending.details.get("scope_invalid") or not pending.scope_confirmable or not cont.ready(pending.observed): return result
            try: continue_submission(pending.journal_id); await self.conn.execute_write(cont.code)
            except (OSError, TimeoutError, LuaError) as exc:
                return pending.confirmed or self._unknown_pending(pending, f"{cont.label} continuation acknowledgement unavailable: {exc}")
            result = await self._confirm(pending, wait=True, timeout=timeout, interval=interval)
        return result

    def matches(self, kind: str, entity: tuple[str, int], *, intent: tuple | None = None, **details) -> bool:
        p = self.pending
        return bool(p and p.kind == kind and p.entity == entity and (intent is None or p.intent == intent) and all(p.details.get(k) == v for k, v in details.items()))

    async def submit(self, pending: _PendingAction, scope: _ActionScope, code: str, intent: ActionIntent, *, timeout: float, interval: float) -> str:
        if self.pending is not None:
            same = self.matches(intent.kind, intent.entity, intent=intent.intent, **intent.details)
            if not same and self.explicit_confirmation_entry is not None:
                return self.unknown("a different action cannot confirm this request; no new action submitted", new_operation_blocked=True)
            confirmed = await self.confirm(timeout=timeout, interval=interval)
            if same: return confirmed
            if self.pending is not None: return self.unknown("dependent action was not submitted", new_operation_blocked=True)
        if (evidence := pending.evidence) is None: raise RuntimeError("Action submission requires receipt evidence")
        try:
            if pending.recovery is not None and self.record_native_action is not None:
                pending.invalidate_witness = self.record_native_action(pending.recovery, pending.request_id, scope)
            elif pending.kind == "purchase_tile" and getattr(pending.recovery, "journal_id", None) is not None: raise ValueError("Missing tile purchase journal writer")
            elif pending.recovery is None and (bind := bind_live_action.get()) is not None: bind(evidence.tool, pending.request_id)
        except (OSError, sqlite3.Error, ValueError) as exc:
            return _not_submitted(f"ERR:NOT_SUBMITTED|Native readback witness could not be recorded: {exc}", submitted=False)
        pending.journal_id, self.pending = enter_submission(), pending
        try: lines = await self._exec(pending.submit_context, scope.guard_submission(code))
        except (OSError, TimeoutError, LuaError) as exc:
            return pending.confirmed or self._unknown_pending(pending, f"submission acknowledgement unavailable: {exc}")
        if (retired := self._retired_result(pending)) is not None: return retired
        receipt = _submission_receipt(lines)
        acknowledged = receipt is not None and receipt.startswith("OK:") and receipt[3:].startswith(evidence.accepted)
        if acknowledged:
            result = receipt[3:]
            if evidence.prepare_confirmation is not None:
                try:
                    if (query := evidence.prepare_confirmation(result, lines)) is not None: pending.query = query
                except ValueError as exc: return self.unknown(str(exc))
            pending.success, pending.acknowledged = result, True
        elif receipt is not None:
            refusal_code, tag = _native_refusal_code(receipt), receipt.partition("|")[0]
            noop = tag in evidence.noops
            refused = ((noop or tag in evidence.legacy_terminal or refusal_code not in {None, "OUTCOME_UNKNOWN", "TOOL_REPORTED_ERROR"})
                       if evidence.refused is None else len(lines) == 1 and (receipt in (_SCOPE_REFUSAL, _FINAL_REFUSAL, _UNKNOWN_REFUSAL) or receipt.startswith(evidence.refused)))
            if refused:
                self._retire(pending, complete=evidence.completes_journal_request)
                details = dict(action=pending.kind, entity=list(pending.entity), noop=noop)
                receipt, extra = _refusal_details(receipt, refusal_code)
                if refusal_code == "QUEUE_EDIT_REFUSED" and pending.kind == "edit_city_queue":
                    extra["next_command"] = f"city queue {pending.entity[1]}"
                if refusal_code == "DISTRICT_PURCHASE_REFUSED" and pending.kind == "purchase_district":
                    district, x, y, currency = pending.intent
                    extra["next_command"] = ("city list" if extra.get("reason") == "CITY_ID_CHANGED" else
                                             f"city district-quote {pending.entity[1]} {district} --x {x} --y {y} --yield {currency}")
                if refusal_code == "TILE_PURCHASE_REFUSED" and pending.kind == "purchase_tile":
                    why = extra.get("reason")
                    if why == "CITY_ID_CHANGED":
                        extra["next_command"] = "city list"
                    elif why in {"BALANCE_UNAVAILABLE", "PURCHASE_SCOPE_CHANGED", "INACTIVE_TURN"}:
                        extra["next_command"] = "state overview"
                    else:
                        extra["next_command"] = f"city tiles {pending.entity[1]}"
                details.update(extra)
                return _not_submitted(_action_result([receipt]), refusal_code, **details)
        if not acknowledged and not evidence.probe_without_ack: return self.unknown("submission acknowledgement missing")
        return await self._confirm(pending, wait=True, timeout=timeout, interval=interval)

    async def prepare_scope(self, known_identity: tuple[str, int] | None) -> _ActionScope | str:
        try:
            lines = await self.conn.execute_write(_scope_probe("ACTION_SCOPE") + f'print("{lq.SENTINEL}")')
            rows = [row.split("|") for row in lines if row.startswith("ACTION_SCOPE|")]
            if len(rows) != 1 or len(rows[0]) != 5: raise ValueError("missing or ambiguous native scope")
            scope = _ActionScope.from_fields(*rows[0][1:])
            if known_identity is not None and scope.identity != known_identity: raise ValueError("world changed; read the current game before acting")
            return scope
        except (OSError, TimeoutError, LuaError, ValueError) as exc:
            return ResultText(f"Error: ACTION_SCOPE_UNAVAILABLE|{exc}; no action submitted.", kind="action", status="error", code="ACTION_SCOPE_UNAVAILABLE", data={"submitted": None})

    def observe_identity(self, civilization: str, seed: str) -> tuple[str, int]:
        self.observe_scope(civilization, seed); return native_game_identity(civilization, seed)

    def observe_scope(self, civilization: str, seed: str, turn: str | None = None, owner: str | None = None) -> bool:
        p, known = self.pending, True
        ident = p.identity if p else None
        for val, parse, exp in (
            (civilization, native_civilization, ident[0] if ident else None), (seed, native_integer, ident[1] if ident else None),
            (turn, lambda v: native_integer(v, minimum=0), p.turn if p else None), (owner, lambda v: native_integer(v, minimum=0, maximum=63), p.owner if p else None),
        ):
            if val is None: continue
            try: obs = parse(val)
            except ValueError: known = False
            else:
                if ident is not None and exp is not None and obs != exp: p.invalidate_scope()
        return known

    def observe_scope_rows(self, rows: list[list[str]]) -> bool:
        complete = len(rows) == 1
        for row in rows:
            if len(row) != 5 or not self.observe_scope(*row[1:]): complete = False
        return complete

    def unknown(self, reason: str = "confirmation deadline reached", *, new_operation_blocked: bool = False) -> str:
        if self.pending is None: return ResultText("CONFIRMED|No pending action", kind="action", status="confirmed")
        return self._unknown_pending(self.pending, reason, new_operation_blocked=new_operation_blocked)

    @staticmethod
    def _unknown_pending(pending: _PendingAction, reason: str, *, new_operation_blocked: bool = False) -> str:
        observed, submitted = "; ".join(pending.observed) or "no confirmed observation", pending.submitted
        guidance = pending.evidence.guidance if pending.evidence else "Run pending for the original confirmation route. Do not resubmit. "
        return ResultText(
            f"ERR:OUTCOME_UNKNOWN|{pending.kind} {pending.entity[0]}:{pending.entity[1]} {pending.details}|{reason}|observed:{observed}. {guidance}Explicit recovery is available if confirmation remains impossible.",
            kind="action", status="not_submitted" if new_operation_blocked else "unknown", code="OUTCOME_UNKNOWN",
            data={"action": pending.kind, "entity": list(pending.entity), "request_id": pending.request_id,
                  "acknowledged": pending.acknowledged, "submitted": False if new_operation_blocked else submitted, "original_submitted": submitted},
        )

    def _retired_result(self, pending: _PendingAction) -> str | None:
        if pending.confirmed is not None: return pending.confirmed
        return self._unknown_pending(pending, "the original request no longer owns this readback") if self.pending is not pending else None

    async def confirm(self, *, wait: bool = True, timeout: float = 5.0, interval: float = 0.15) -> str:
        if (pending := self.pending) is None: return ResultText("CONFIRMED|No pending action", kind="action", status="confirmed")
        observe_submission(pending.journal_id)
        return await self._confirm(pending, wait=wait, timeout=timeout, interval=interval)

    async def _confirm(self, pending: _PendingAction, *, wait: bool, timeout: float, interval: float) -> str:
        timing = ObserverTiming(timeout)
        probe = _scope_probe("ACTION_IDENTITY", bound_owner=pending.owner) if pending.identity is not None else ""
        query = probe + pending.query
        if probe and pending.kind in _PLAYER_CHOICES:
            # All choice queries fall through to the end of the same Lua command.
            # Check world/turn on both sides of the getters. The transport waits
            # for the command END frame, independent of the legacy sentinel.
            query += _scope_probe("CHOICE_IDENTITY", bound_owner=pending.owner)

        async def fetch(ctx: str, sql: str):
            out = await self._exec(ctx, sql)
            return (ret, None) if (ret := self._retired_result(pending)) is not None else (None, out)
        try:
            async with asyncio.timeout(timeout):
                while True:
                    if (ret := self._retired_result(pending)) is not None: return ret
                    pending.scope_confirmable = False
                    with watch_scope(pending.invalidate_witness):
                        ret, rows = await fetch(pending.context, query)
                        if ret is not None: return ret
                        pending.observed = rows
                        if pending.gamecore_query is not None:
                            self.observe_scope_rows(_identity_rows(pending.observed))
                            ret, core_rows = await fetch("read", pending.gamecore_query)
                            if ret is not None: return ret
                            ret, rows = await fetch(pending.context, query)
                            if ret is not None: return ret
                            pending.observed = rows; self.observe_scope_rows(_identity_rows(pending.observed)); pending.observed += core_rows
                        confirmed = self._confirmed_action(pending)
                    if confirmed is not None:
                        data = {"action": pending.kind, "entity": list(pending.entity), "request_id": pending.request_id, "submitted": True}
                        if pending.kind == "promote_unit" and pending.identity is not None:
                            data["scope"] = dict(civilization=pending.identity[0], seed=pending.identity[1],
                                                 turn=pending.turn, player_id=pending.owner)
                        if isinstance(confirmed, ResultText) and confirmed.outcome["data"].get("noop") is True: data.update(submitted=False, noop=True)
                        if pending.kind == "city_focus":
                            data["focus"] = pending.details["item"]
                        if isinstance(confirmed, ResultText) and pending.kind in {"name_unit", "unit_formation", "upgrade_unit"}:
                            fields = ("unit_id", "unit_type", "before_name", "current_name", "display_name", "custom_name",
                                      "name_action") if pending.kind == "name_unit" else ("name_transfer",)
                            facts = confirmed.outcome["data"]
                            data.update({key: facts[key] for key in fields if key in facts})
                        if pending.kind == "relationship" and isinstance(confirmed, ResultText):
                            data.update(confirmed.outcome["data"], diplomatic_action=pending.details["action"])
                        # Anarchy settles this submission so turns can advance. Only a
                        # matching government outside anarchy settles the target effect.
                        status = "confirmed"
                        if pending.kind == "change_government":
                            if not isinstance(confirmed, ResultText): return self.unknown()
                            status = confirmed.outcome["status"]
                            data.update(confirmed.outcome["data"])
                        pending.confirmed = confirmed = ResultText(confirmed, kind="action", status=status, data=data)
                        if self.pending is pending: self.last_confirmation = confirmed
                        self._retire(pending, complete=pending.evidence is not None and pending.evidence.completes_journal_request)
                        return confirmed
                    # Only the original request's _continue may send the next
                    # stage. More reads cannot finish a stage that hasn't run.
                    if pending.continuation and pending.scope_confirmable and pending.continuation.ready(pending.observed):
                        return self.unknown("original action ready for its next stage")
                    if not wait or timing.remaining <= 0: return self.unknown()
                    await asyncio.sleep(min(interval, max(0, timing.remaining)))
        except (OSError, TimeoutError, LuaError, ValueError) as exc:
            return pending.confirmed or self._unknown_pending(pending, f"confirmation unavailable: {exc}")

    def _confirmed_action(self, pending: _PendingAction) -> str | None:
        if pending.evidence is not None and pending.evidence.invalidates_scope is not None and pending.evidence.invalidates_scope(pending.observed):
            pending.invalidate_scope()
        if pending.identity is not None:
            complete = self.observe_scope_rows(_identity_rows(pending.observed))
            if pending.kind in _PLAYER_CHOICES:
                # Read conflicts even when the first observation was incomplete.
                after = self.observe_scope_rows(_identity_rows(pending.observed, "CHOICE_IDENTITY|"))
                complete = complete and after
            pending.scope_confirmable = complete and not pending.details.get("scope_invalid", False)
            if not pending.scope_confirmable: return None
        return pending.evidence.confirm(pending.observed, pending.success) if pending.evidence is not None else None

def _identity_rows(lines: list[str], prefix: str = "ACTION_IDENTITY|") -> list[list[str]]:
    return [line.split("|") for line in lines if line.startswith(prefix)]

def _action_result(lines: list[str]) -> str:
    for line in lines:
        if line.startswith("OK:"): return line[3:]
        if line.startswith("ERR:"): return f"Error: {line[4:]}"
    base = "Error: OUTCOME_UNKNOWN — no action confirmation; read game state before retrying."
    return base if not lines else f"{base}\n" + "\n".join(lines)
