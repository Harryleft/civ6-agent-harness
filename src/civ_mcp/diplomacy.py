from __future__ import annotations

import asyncio, re, uuid
from dataclasses import dataclass

from civ_mcp import lua as lq
from civ_mcp._runtime_helpers import sha256_json, tagged_parts, tagged_values
from civ_mcp.connection import LuaError
from civ_mcp.lua import trade as native
from civ_mcp.narrate import narrate_test_trade
from civ_mcp.pending import ObserverTiming, latch_scope_invalidation, world_conflict, world_identity
from civ_mcp.results import ResultText
from civ_mcp.submission import complete_submission, continue_submission, enter_submission, observe_submission

RESPONSE_CONFIRM_SECONDS, RESPONSE_POLL_SECONDS = 2.0, 0.15
TRADE_CONFIRM_SECONDS, TRADE_POLL_SECONDS = 5.0, 0.1
_ACTION_VIEW, _DEAL_VIEW = "DiplomacyActionView", "DiplomacyDealView"
_WAR_POPUP = "DeclareWarPopup"

def _single_status(rows: list[str], *prefixes: str) -> str | None:
    s = [r for r in rows if r.startswith(prefixes)]; return s[0] if len(s) == 1 else None
def _terms_fingerprint(terms) -> str: return sha256_json(terms)
def diplomacy_refusal(reason: str, *, code: str = "NOT_SUBMITTED", next_command: str = "trade pending") -> ResultText:
    return ResultText(f"ERR:{code}|{reason}", kind="action", status="not_submitted", code=code, data={"submitted": False, "next_command": next_command})
def _trade_response_refusal(code: str, reason: str) -> ResultText:
    return diplomacy_refusal(f"{reason} No response was submitted. Run trade pending to review the current terms.", code=code)
async def _named(conn, context: str, source: str) -> list[str]: return await conn.execute_in_named_state(context, source)
async def _act(conn, source: str) -> list[str]: return await _named(conn, _ACTION_VIEW, source)
async def _deal(conn, source: str) -> list[str]: return await _named(conn, _DEAL_VIEW, source)
def _is_rejected(action: str, subtype: str) -> bool: return action in ("REJECTED", "EQUALIZE_FAILED") or subtype == "AI_REFUSE_DEAL"
def _is_not_ready(rows: list[str], prefix: str) -> bool: return len(rows) == 1 and (rows[0].startswith(prefix) or rows[0] == "TRADE_DEAL|NOT_READY")

def _trade_response(rows: list[str]):
    headers, signatures = tagged_parts(rows, "TRADE_RESPONSE|"), tagged_values(rows, "TRADE_COUNTER|")
    if len(headers) != 1 or len(signatures) != 1 or len(headers[0]) != 5:
        return None
    _, status, action, subtype, sequence = headers[0]
    if status != "KNOWN" or not sequence.isdecimal() or not subtype or subtype in {"nil", "UNKNOWN"}:
        return None
    if action not in {"ACCEPTED", "PROPOSED", "ADJUSTED", "REJECTED", "EQUALIZE_FAILED"}:
        return None
    return action, subtype, signatures[0], sequence

def _parse_trade_eval(rows: list[str]):
    if (response := _trade_response(rows)) is None: return None
    action, subtype, signature, sequence = response
    parsed = lq.parse_test_trade_response(rows); parsed.rejected = _is_rejected(action, subtype)
    return action, subtype, signature, sequence, parsed

@dataclass
class IncomingAttempt:
    token: str; target: int; sid: int; scope: str; action: str; revision: int; demand: bool = False
    original: str | None = None; current: str | None = None; expected_fingerprint: str | None = None; journal_id: int | None = None

@dataclass
class TradeAttempt:
    token: str; target: int; preview: bool; offer: list[dict]; request: list[dict]; phase: str = "OPEN_ENTERED"
    sid: int | None = None; original: str | None = None; counter: str | None = None; result: str | None = None; journal_id: int | None = None

    evaluation: tuple[str, str, str] | None = None
    trade_status: str | None = None

    @property
    def has_captives(self) -> bool:
        return any(item["type"].upper() == "CAPTIVE" for item in self.offer + self.request)

    def receipt(self, text: str, submitted: bool, *, closed: bool = False, empty: bool = False) -> str:
        if self.trade_status is None:
            return text
        data = {"request_id": self.token, "target": self.target, "submitted": submitted,
                "trade_status": self.trade_status, "accepted": self.trade_status == "accepted",
                "cleanup_confirmed": closed, "draft_empty_confirmed": empty}
        if not closed:
            data["next_command"] = "diplomacy pending" if self.phase == "DIALOGUE" else "trade pending"
        if self.evaluation:
            data["evaluation"] = self.evaluation[0]
        if self.has_captives:
            data["captive_release"] = "unverified"
            text += "\nCaptive release unverified. Check spy list after the negotiation closes."
        return ResultText(text, kind="action", status="confirmed", data=data)

class DiplomacyProgress:
    def __init__(self) -> None:
        self.nonce, self.scope_invalid, self.observer_ready, self.observer_scope = uuid.uuid4().hex, False, False, None
        self.trade = self.incoming = self.response_journal_id = self.response = None

    @property
    def pending(self) -> bool: return self.response is not None or self.trade is not None or self.incoming is not None

    def invalidate_scope(self) -> None:
        self.scope_invalid = latch_scope_invalidation(self.scope_invalid, self.pending)
        if not self.pending: self.nonce, self.observer_ready, self.observer_scope = uuid.uuid4().hex, False, None

    def _finish_incoming(self, attempt: IncomingAttempt) -> None: complete_submission(attempt.journal_id); self.incoming = None
    def _finish_response(self) -> None: complete_submission(self.response_journal_id); self.response = None
    def _other_pending(self, gs) -> bool:
        return bool(self.trade is not None or self.response is not None or gs.save_pending
                    or gs.replacement_pending or gs.pending_action_summary or gs._diplomacy_cleanup.pending)

    async def ensure_observer(self, conn) -> bool:
        if self.scope_invalid or (execute := getattr(conn, "execute_in_named_state", None)) is None: return False
        try: rows = await execute(_ACTION_VIEW, native.build_observer_install(self.nonce))
        except (OSError, TimeoutError, LuaError): return False
        scopes = tagged_values(rows, "DIPLO_SCOPE|")
        self.observer_ready = "DIPLO_OBSERVER|READY" in rows and len(scopes) == 1
        if self.observer_ready: self.observer_scope = scopes[0]
        return self.observer_ready

    async def choices(self, conn, sid: int, target: int) -> tuple[list[lq.DiplomacyChoice] | None, int | None]:
        if not await self.ensure_observer(conn): return None, None
        try:
            rows = await _act(conn, native.build_choices_query(self.nonce, sid, target))
            if not rows or not re.fullmatch(r"DIPLO_CHOICES\|KNOWN\|[1-9][0-9]*", rows[0]):
                return None, None
            seq, choices, seen = int(rows[0].split("|")[2]), [], set()
            for row in rows[1:]:
                if not row.startswith("DIPLO_CHOICE|"): return None, None
                fields = row.split("|")
                key = fields[1] if len(fields) > 1 else ""
                if len(fields) - 1 not in (1, 4) or not re.fullmatch(r"CHOICE_[A-Z0-9_]+", key) or key in seen: return None, None
                seen.add(key); vals = [bytes.fromhex(v).decode("utf-8") for v in fields[2:]] if len(fields) == 5 else ["", "", ""]
                choices.append(lq.DiplomacyChoice(key, vals[0], vals[1] or None, vals[2] or None))
            return choices, seq
        except (OSError, TimeoutError, LuaError, ValueError, IndexError): return None, None

    def _incoming_world_allowed(self, gs, rows: list[str]) -> bool:
        worlds = tagged_values(rows, "INCOMING_WORLD|")
        allowed = [gs.allows_incoming_trade_world(w) for w in worlds] if gs is not None else []
        def identity(scope):
            try: player, civ, seed = (scope or "").split("|"); return world_identity(civ, seed, player)
            except ValueError: return None
        expected, observed = identity(self.incoming.scope if self.incoming is not None else self.observer_scope), [identity(w) for w in worlds]
        if self.incoming is not None and any(world_conflict(expected, w) for w in observed):
            self.scope_invalid = latch_scope_invalidation(self.scope_invalid, self.pending)
        return not self.scope_invalid and expected is not None and observed == [expected] and all(allowed)

    async def _incoming_call(self, gs, context: str, source: str) -> list[str] | None:
        rows = await _named(gs.conn, context, source); return rows if self._incoming_world_allowed(gs, rows) else None

    async def _finish_incoming_call(self, gs, attempt: IncomingAttempt, *, zero: bool = False) -> bool:
        continue_submission(attempt.journal_id)
        rows = await self._incoming_call(gs, _ACTION_VIEW, native.build_incoming_finish(self.nonce, attempt.token, zero=zero))
        return rows is not None and _single_status(rows, "INCOMING_FINISH|") == "INCOMING_FINISH|CONFIRMED"

    async def incoming_quote(self, conn, sid: int, target: int, *, gs=None, final: bool = False) -> dict | None:
        if self.scope_invalid or (self.incoming is None and not await self.ensure_observer(conn)): return None
        try:
            # Native evaluation can return to exactly the same terms after a rejected edit.
            revision = await _act(conn, native.build_incoming_revision(self.nonce))
            if not self._incoming_world_allowed(gs, revision): return None
            seq = tagged_values(revision, "INCOMING_REVISION|")
            if len(seq) != 1 or not seq[0].isdecimal() or len(seq[0]) > 16: return None
            rows = await _deal(conn, native.build_incoming_quote(self.observer_scope, target, sid, final=final))
            if not self._incoming_world_allowed(gs, rows): return None
            data = {"revision": int(seq[0]), "observer": self.nonce}
            for name in ("SCOPE", "SESSION", "PHASE", "ORIGINAL", "CURRENT"):
                if len(vals := tagged_values(rows, f"INCOMING_{name}|")) != 1: return None
                data[name.lower()] = vals[0]
            kinds = tagged_values(rows, "INCOMING_DEMAND|")
            if data["scope"] != self.observer_scope or data["session"] != f"{sid}|{target}" or kinds not in (["true"], ["false"]): return None
            data["demand"], data["fingerprint"] = kinds == ["true"], _terms_fingerprint(data); return data
        except (OSError, TimeoutError, LuaError): return None

    async def describe_incoming(self, conn, context) -> None:
        if context.status != "INCOMING" or len(context.sessions) != 1: return
        session = context.sessions[0]
        if (quote := await self.incoming_quote(conn, session.session_id, session.other_player_id, final=True)) is None:
            context.negotiation_summary = "Negotiation UNKNOWN; no current acceptance or counteroffer is authorized."; return
        context.negotiation_fingerprint, context.negotiation_phase = quote["fingerprint"], quote["phase"]
        context.negotiation_summary = (
            f"Negotiation {quote['phase']} — session {session.session_id}, player {session.other_player_id}\nfingerprint={quote['fingerprint']}\n"
            f"incoming_terms={quote['original']}\ncurrent_terms={quote['current']}\nRaw term fields: owner,type,value,subtype,amount,duration. "
            f"Edited/evaluated terms are not a concluded deal. Use trade negotiate to evaluate an ordinary offer. To accept the reviewed terms, "
            f"use trade respond {session.other_player_id} --accept --fingerprint {quote['fingerprint']} --dry-run when the phase is ACCEPTABLE.")

    async def _verified_incoming_quote(self, gs, target: int, *, final: bool, read_err: str, missing_err: str):
        try: context = await gs.get_pending_deals()
        except (OSError, LuaError) as exc: return None, None, diplomacy_refusal(read_err.format(exc=exc))
        if context.status != "INCOMING" or len(context.sessions) != 1 or context.sessions[0].other_player_id != target:
            return None, None, diplomacy_refusal(missing_err.format(status=context.status, reason=context.reason))
        sid = context.sessions[0].session_id
        return sid, await self.incoming_quote(gs.conn, sid, target, final=final), None

    async def _arm_and_send_incoming(self, gs, attempt: IncomingAttempt, send_query: str, *, arm_err: str, on_guard) -> str | None:
        attempt.journal_id, self.incoming = enter_submission(), attempt
        try:
            if (armed := await self._incoming_call(gs, _ACTION_VIEW, native.build_incoming_arm(self.nonce, attempt.token, attempt.target, attempt.sid, attempt.action, attempt.revision))) is None:
                return self.trade_summary()
            arm_status = [r for r in armed if r.startswith("INCOMING|")]
            if arm_status == ["INCOMING|NOT_ARMED"]: self._finish_incoming(attempt); return diplomacy_refusal(arm_err)
            if arm_status != ["INCOMING|ARMED"] or not gs.allows_incoming_trade_world(attempt.scope): return self.trade_summary()
            continue_submission(attempt.journal_id)
            if (rows := await self._incoming_call(gs, _DEAL_VIEW, send_query)) is None: return self.trade_summary()
            status = _single_status(rows, "INCOMING|", "INCOMING_FINAL|")
            if status is not None and (status.startswith("INCOMING|NOT_SUBMITTED|") or status == "INCOMING|NOT_READY"):
                if not await self._finish_incoming_call(gs, attempt, zero=True): return self.trade_summary()
                self._finish_incoming(attempt)
                if status in ("INCOMING|NOT_SUBMITTED|GAME_OVER", "INCOMING|NOT_SUBMITTED|GAME_OUTCOME_UNKNOWN"):
                    return diplomacy_refusal("Match ended or outcome unavailable before response.", code=status.split("|")[-1])
                return on_guard(rows)
        except (OSError, TimeoutError, LuaError): return self.trade_summary()
        return None

    async def negotiate_incoming(self, gs, target: int, fingerprint: str, edits: dict, mode: str) -> str:
        if self.scope_invalid: return self.trade_summary()
        if self.incoming is not None: return await self.confirm_incoming(gs) if target == self.incoming.target else self.trade_summary()
        if self._other_pending(gs): return diplomacy_refusal("Another action, save, replacement or diplomacy attempt is pending.")
        if mode not in ("inspect", "equalize") or not isinstance(fingerprint, str) or not fingerprint: return diplomacy_refusal("A current fingerprint and inspect/equalize mode are required.")
        if any(type(v) is not int or v < 1 or v > 2147483647 for v in edits.values()): return diplomacy_refusal("Gold amounts must be positive integers.")
        sid, quote, err = await self._verified_incoming_quote(gs, target, final=False, read_err="Current incoming negotiation is unknown; no evaluation sent.", missing_err="No verified current incoming negotiation for this target.")
        if err is not None: return err
        if quote is None or quote["fingerprint"] != fingerprint: return diplomacy_refusal("Quote changed or is unknown; read current incoming terms again.")
        if not gs.allows_incoming_trade_world(quote["scope"]): return diplomacy_refusal("Pending end-turn world is changed or unbound; no incoming evaluation submitted.")
        attempt = IncomingAttempt(uuid.uuid4().hex, target, sid, quote["scope"], mode.upper(), quote["revision"])
        send_q = native.build_incoming_send(attempt.scope, target, sid, attempt.token, quote["original"], quote["current"], quote["phase"], edits, attempt.action)
        early = await self._arm_and_send_incoming(gs, attempt, send_q, arm_err="Native session could not be armed.",
                                                  on_guard=lambda rows: diplomacy_refusal("Native guard rejected the unchanged quote/amount; no evaluation sent. " + " ".join(rows)))
        return early if early is not None else await self.confirm_incoming(gs)

    async def confirm_incoming(self, gs) -> str:
        attempt = self.incoming
        if attempt is None or self.scope_invalid or not gs.allows_incoming_trade_world(attempt.scope): return self.trade_summary()
        observe_submission(attempt.journal_id)
        if attempt.action in ("ACCEPTED", "REJECTED"): return await self.confirm_incoming_final(gs)
        try:
            async with asyncio.timeout(TRADE_CONFIRM_SECONDS):
                while True:
                    if (receipt := await self._incoming_call(gs, _DEAL_VIEW, native.build_incoming_receipt(attempt.scope, attempt.target, attempt.sid, attempt.token))) is None: return self.trade_summary()
                    if (status := _single_status(receipt, "INCOMING_RECEIPT|")) == "INCOMING_RECEIPT|ZERO":
                        if not await self._finish_incoming_call(gs, attempt, zero=True): return self.trade_summary()
                        self._finish_incoming(attempt); return "ERR:NOT_SUBMITTED|Native edit was rejected and the original draft restored; no evaluation sent."
                    if status != "INCOMING_RECEIPT|SENT" or len(proposals := tagged_values(receipt, "INCOMING_PROPOSAL|")) != 1: return self.trade_summary()
                    if (rows := await self._incoming_call(gs, _ACTION_VIEW, native.build_trade_response(self.nonce, attempt.token, incoming=True))) is None: return self.trade_summary()
                    if (evaled := _parse_trade_eval(rows)) is None: await asyncio.sleep(TRADE_POLL_SECONDS); continue
                    action, subtype, sig, _, parsed = evaled
                    quote = await self.incoming_quote(gs.conn, attempt.sid, attempt.target, gs=gs)
                    if quote is None or not gs.allows_incoming_trade_world(quote["scope"]) or quote["original"] != sig or quote["current"] != sig: return self.trade_summary()
                    if _is_rejected(action, subtype): outcome = "REJECTED"
                    elif sig != proposals[0] and action in ("ACCEPTED", "PROPOSED", "ADJUSTED") and quote["phase"] == "ACCEPTABLE": outcome = "COUNTER_OFFER"
                    elif action in ("ACCEPTED", "PROPOSED", "ADJUSTED") and quote["phase"] == "ACCEPTABLE" and (subtype == "AI_ACCEPT_DEAL" or attempt.action == "EQUALIZE"): outcome = "WILLING"
                    else: return self.trade_summary()
                    if not await self._finish_incoming_call(gs, attempt): return self.trade_summary()
                    self._finish_incoming(attempt)
                    return f"{outcome}|Native {attempt.action} evaluation; deal not concluded.\n{narrate_test_trade(parsed, same_terms=outcome == 'WILLING', preview=False)}\nfingerprint={quote['fingerprint']}\nUse a fresh query for another explicit offer or final response."
        except (OSError, TimeoutError, LuaError, ValueError, IndexError): return self.trade_summary()

    async def respond(self, conn, sid: int, target: int, response: str) -> str:
        if self.incoming is not None: return self.trade_summary()
        if self.scope_invalid: return "ERR:OUTCOME_UNKNOWN|Diplomacy belongs to a changed world; explicit recovery required."
        if self.response is not None:
            return await self.confirm_response(conn, confirmation_only=True)
        choices, seq = await self.choices(conn, sid, target)
        if choices is None or seq is None: return diplomacy_refusal("Current native diplomacy choices UNKNOWN; no response submitted.", next_command="diplomacy pending")
        keys, key = [c.key for c in choices], "CHOICE_" + response.upper()
        if key not in keys: return diplomacy_refusal(f"{key} is not a current native choice; no response submitted. Choices: {', '.join(keys)}", code="NOT_AVAILABLE", next_command="diplomacy pending")
        token = uuid.uuid4().hex; self.response_journal_id, self.response = enter_submission(), (token, sid, target, seq)
        try:
            rows = await _act(conn, native.build_native_response(self.nonce, token, sid, target, seq, key))
            if rows in (["DIPLO_RESPONSE|NOT_SUBMITTED|GAME_OVER"], ["DIPLO_RESPONSE|NOT_SUBMITTED|GAME_OUTCOME_UNKNOWN"]):
                self._finish_response()
                return diplomacy_refusal("Match ended or outcome unavailable before selection.", code=rows[0].split("|")[-1], next_command="diplomacy pending")
            if rows in (["DIPLO_RESPONSE|NOT_SUBMITTED|STATEMENT_CHANGED"], ["DIPLO_RESPONSE|NOT_SUBMITTED|NOT_AVAILABLE"]):
                self._finish_response(); return diplomacy_refusal("Native statement changed; no response submitted.", code="NOT_AVAILABLE", next_command="diplomacy pending")
        except (OSError, TimeoutError, LuaError): return "ERR:OUTCOME_UNKNOWN|Diplomacy response outcome unknown; repeat only confirms it."
        return await self.confirm_response(conn)

    async def confirm_response(self, conn, *, confirmation_only: bool = False) -> str:
        if self.scope_invalid: return "ERR:OUTCOME_UNKNOWN|Diplomacy belongs to a changed world; explicit recovery required."
        observe_submission(self.response_journal_id); token, sid, target, seq = self.response; timing = ObserverTiming(RESPONSE_CONFIRM_SECONDS)
        while True:
            try:
                rows = await _act(conn, native.build_response_query(self.nonce, token, sid, target, seq))
                if rows in (["DIPLO_RESPONSE|CLOSED"], ["DIPLO_RESPONSE|CONTINUES"]):
                    self._finish_response()
                    closed = rows == ["DIPLO_RESPONSE|CLOSED"]
                    detail = "SESSION_CLOSED" if closed else "SESSION_CONTINUES; inspect current native choices."
                    result = ("OK:CONFIRMED|" if confirmation_only else "OK:RESPONDED|") + detail
                    if confirmation_only:
                        result += f" Only the earlier response to player {target} was confirmed. The new choice was NOT submitted."
                    next_command = "diplomacy pending" if not closed else "turn status"
                    if closed and self.trade is not None:
                        mode = "test" if self.trade.preview else "send"
                        next_command = "pending"
                        result += (f"\nTRADE_CONFIRMATION_PENDING|player:{self.trade.target}|phase:{self.trade.phase}|mode:{mode}"
                                   f"\nRepeat the original trade propose {self.trade.target} --mode {mode} with the same offer and request only to confirm; it does not resend. Native trade cleanup is still pending and gameplay remains blocked.")
                    return ResultText(result, kind="action", status="confirmed",
                                      data={"submitted": not confirmation_only, "player_id": target, "session_id": sid,
                                            "session_closed": closed, "next_command": next_command})
            except (OSError, TimeoutError, LuaError): pass
            if timing.remaining <= 0: break
            await asyncio.sleep(RESPONSE_POLL_SECONDS)
        return "ERR:OUTCOME_UNKNOWN|Native diplomacy response is unconfirmed; Repeat the original diplomacy respond command to confirm it (no response is resent). Run diplomacy pending for current choices."

    def trade_summary(self) -> str:
        if self.scope_invalid: return "ERR:OUTCOME_UNKNOWN|Diplomacy world changed; explicit protected recovery required."
        if self.incoming is not None:
            tool = "trade respond" if self.incoming.action in ("ACCEPTED", "REJECTED") else "trade negotiate"
            return f"ERR:OUTCOME_UNKNOWN|Incoming {self.incoming.action} with player {self.incoming.target} is pending; repeat {tool} only confirms, never resends."
        if self.trade is not None:
            return f"ERR:OUTCOME_UNKNOWN|Trade attempt {self.trade.phase} with player {self.trade.target} is pending. Repeat the original trade tool only to confirm; no RequestSession, proposal or response will be resent."
        return "ERR:OUTCOME_UNKNOWN|Native diplomacy response is pending; repeat response only to confirm."

    async def diagnostics(self, conn) -> str:
        if (attempt := self.incoming or self.trade) is None: return ""
        if self.scope_invalid or self.observer_scope is None: return "diplomacy_observation: world=UNKNOWN reason=SCOPE_UNCONFIRMED"
        try:
            rows = await _act(conn, native.build_trade_diagnostics(self.nonce, self.observer_scope, attempt.token, attempt.sid))
            if facts := tagged_values(rows, "DIPLO_DIAGNOSTIC|"):
                if self.incoming is not None:
                    try: facts.append("incoming_evaluation_receipt: diagnostic_only=true " + " ".join(await _deal(conn, native.build_incoming_receipt(attempt.scope, attempt.target, attempt.sid, attempt.token))))
                    except (OSError, TimeoutError, LuaError): facts.append("incoming_evaluation_receipt: UNKNOWN reason=READ_FAILED diagnostic_only=true")
                return "\n".join(facts)
        except (OSError, TimeoutError, LuaError): return "diplomacy_observation: UNKNOWN reason=READ_FAILED"
        return "diplomacy_observation: UNKNOWN reason=NO_DIAGNOSTIC_RECEIPT"

    async def run_trade(self, gs, target: int, offer: list[dict], request: list[dict], *, preview: bool) -> str:
        if self.trade is not None and (target != self.trade.target or preview != self.trade.preview or offer != self.trade.offer or request != self.trade.request):
            mode = "test_trade" if self.trade.preview else "propose_trade"
            return f"ERR:PENDING_TRADE_MISMATCH|Existing trade with player {self.trade.target}, mode={mode}, phase={self.trade.phase}; new request not submitted. Repeat the original target, mode, offer and request to confirm."
        if self.incoming is not None or self.scope_invalid or self.response is not None: return self.trade_summary()
        if self.trade is None and gs._diplomacy_cleanup.pending:
            return "No new trade submitted; confirming previous native cleanup.\n" + (await gs._diplomacy_cleanup.close(gs.conn)).message
        if self.trade is None:
            if gs.turn_pending or gs.save_pending or gs.replacement_pending or gs.pending_action_summary:
                return diplomacy_refusal("An action/save/load/end-turn is pending; no trade submitted.", next_command="pending")
            if not await self.ensure_observer(gs.conn): return diplomacy_refusal("Native statement observer unavailable; no trade submitted.")
            attempt = TradeAttempt(uuid.uuid4().hex, target, preview, [dict(r) for r in offer], [dict(r) for r in request])
            attempt.journal_id, self.trade = enter_submission(), attempt
            try:
                rows = await _act(gs.conn, native.build_trade_open(self.nonce, attempt.token, target, ai_only=True))
                if len(rows) == 1 and rows[0].startswith("TRADE|NOT_SUBMITTED|"):
                    complete_submission(attempt.journal_id); self.trade = None; return diplomacy_refusal(" ".join(rows))
            except (OSError, TimeoutError, LuaError): return self.trade_summary()
        return await self.resume_trade(gs)

    async def resume_trade(self, gs) -> str:
        if self.scope_invalid: return self.trade_summary()
        if (attempt := self.trade) is None: return "No trade attempt pending."
        observe_submission(attempt.journal_id)
        # Only count a proposal, acceptance or explicit decline in this call.
        # A later invocation may merely observe a prior result or close the UI.
        submitted = False
        async def cont_act(src): continue_submission(attempt.journal_id); return await _act(gs.conn, src)
        async def cont_deal(src): continue_submission(attempt.journal_id); return await _deal(gs.conn, src)
        async def war_popup(*, confirm: bool) -> list[str]:
            if confirm:
                continue_submission(attempt.journal_id)
            source = native.build_trade_war_popup(
                self.observer_scope, attempt.target, attempt.sid, attempt.token, attempt.counter, confirm=confirm,
            )
            return await _named(gs.conn, _WAR_POPUP, source)
        try:
            async with asyncio.timeout(TRADE_CONFIRM_SECONDS):
                timing = ObserverTiming(TRADE_CONFIRM_SECONDS)
                while timing.remaining > 0:
                    if attempt.phase == "OPEN_ENTERED":
                        rows = await _act(gs.conn, native.build_trade_session(self.nonce, attempt.token))
                        bound = [r for r in rows if r.startswith("TRADE_SESSION|BOUND|")]
                        if len(bound) != 1 or len(rows) != 1: await asyncio.sleep(TRADE_POLL_SECONDS); continue
                        attempt.sid = int(bound[0].split("|")[2])
                        if await _deal(gs.conn, native.build_trade_deal_ready(self.observer_scope, attempt.target, attempt.sid)) != ["TRADE_DEAL|READY"]:
                            await asyncio.sleep(TRADE_POLL_SECONDS); continue
                        action = "EQUALIZE" if attempt.preview else "INSPECT"
                        if await cont_act(native.build_trade_arm_action(self.nonce, attempt.token, action)) != ["TRADE|ARMED"]: return self.trade_summary()
                        attempt.phase = "TERMS_ENTERED"
                        if _is_not_ready(await cont_deal(native.build_trade_send(self.observer_scope, attempt.target, attempt.sid, attempt.token, attempt.offer, attempt.request, action)), "TRADE|NOT_SUBMITTED|"):
                            attempt.phase = "OPEN_ENTERED"; return self.trade_summary()
                        submitted = True
                    if attempt.phase == "TERMS_ENTERED":
                        rows = await _deal(gs.conn, native.build_trade_deal_receipt(self.observer_scope, attempt.token))
                        originals, failures = tagged_values(rows, "TRADE_ORIGINAL|"), [r.split("|", 2)[2] for r in rows if r.startswith("TRADE_PREPARE|NOT_SUBMITTED|")]
                        if len(originals) > 1 or len(failures) > 1 or "TRADE_RECEIPT|UNKNOWN" in rows: return self.trade_summary()
                        if failures:
                            attempt.original = originals[0] if originals else None
                            attempt.result, attempt.phase = f"ERR:NOT_SUBMITTED|{failures[0]}; no proposal or equalize was sent.", "PREPARE_EXIT_READY"
                        elif not originals: return self.trade_summary()
                        else: attempt.original, attempt.phase = originals[0], "RESPONSE_WAIT"
                    if attempt.phase in ("RESPONSE_WAIT", "ACCEPT_WAIT"):
                        if attempt.phase == "ACCEPT_WAIT":
                            if await _deal(gs.conn, native.build_trade_accept_receipt(self.observer_scope, attempt.target, attempt.sid, attempt.token, attempt.counter)) != ["TRADE_ACCEPT_RECEIPT|ENTERED"]: return self.trade_summary()
                            final = await _act(gs.conn, native.build_trade_human_accept(self.nonce, attempt.token))
                            if len(final) == 1 and final[0].startswith("TRADE_FINAL|HUMAN_ACCEPT_DEAL|") and final[0].split("|")[-1].isdigit():
                                attempt.result, attempt.phase = "ACCEPTED|Native HUMAN_ACCEPT_DEAL confirms this entered acceptance.", "DIALOGUE"
                                attempt.trade_status = "accepted"
                                return attempt.receipt(attempt.result + "\nRun diplomacy pending and inspect the current native choices. No response was chosen.", submitted)
                            if ",WarType=" in attempt.counter and await war_popup(confirm=True) != ["TRADE_WAR_POPUP|ENTERED"]:
                                return self.trade_summary()
                        if (evaled := _parse_trade_eval(await _act(gs.conn, native.build_trade_response(self.nonce, attempt.token)))) is None: await asyncio.sleep(TRADE_POLL_SECONDS); continue
                        action, subtype, signature, sequence, parsed = evaled
                        expected = attempt.counter if attempt.phase == "ACCEPT_WAIT" else attempt.original
                        report = narrate_test_trade(parsed, same_terms=signature == expected,
                                                    preview=attempt.preview, action=action)
                        if attempt.phase == "ACCEPT_WAIT" and signature != attempt.counter:
                            return self.trade_summary()
                        attempt.counter = signature
                        attempt.evaluation = action, subtype, sequence
                        if attempt.preview:
                            attempt.trade_status = "preview"
                            attempt.result, attempt.phase = report, "PREVIEW_EXIT_READY"
                        elif attempt.phase == "ACCEPT_WAIT":
                            if subtype not in ("AI_ACCEPT_DEAL", "HUMAN_ACCEPT_DEAL") or action != "ACCEPTED": return self.trade_summary()
                            attempt.result, attempt.phase = "ACCEPTED|Native response confirms the explicitly authorized trade.\n" + report, "DIALOGUE"
                            attempt.trade_status = "accepted"
                            return attempt.receipt(attempt.result + "\nRun diplomacy pending and inspect the current native choices. No response was chosen.", submitted)
                        elif _is_rejected(action, subtype):
                            attempt.result, attempt.phase = "EVALUATION_REJECTED|AI evaluation did not accept these terms; no trade concluded.\n" + report, "COUNTER"
                            attempt.trade_status = "rejected"
                            return attempt.receipt(attempt.result + "\nUse respond_to_trade(accept=False) to exit this evaluation; no final dialogue was inferred.", submitted)
                        elif attempt.counter != attempt.original:
                            attempt.result, attempt.phase = "COUNTER_OFFER|Fresh native counter differs from your proposal.\n" + report, "COUNTER"
                            attempt.trade_status = "counter"
                            return attempt.receipt(attempt.result + "\nRun trade pending to review the changed counteroffer before choosing a response.", submitted)
                        else: attempt.phase = "ACCEPT_READY"
                    if attempt.phase in ("ACCEPT_READY", "ACCEPT_ENTERED"):
                        if attempt.phase == "ACCEPT_READY":
                            if ",WarType=" in attempt.counter and await war_popup(confirm=False) != ["TRADE_WAR_POPUP|ARMED"]:
                                attempt.phase = "COUNTER"
                                return "ERR:NOT_SUBMITTED|Native war confirmation could not be prepared. Use trade pending to review or decline the evaluation."
                            if await cont_act(native.build_trade_arm_action(self.nonce, attempt.token, "ACCEPTED")) != ["TRADE|ARMED"]: return self.trade_summary()
                            attempt.phase = "ACCEPT_ENTERED"
                            accept = native.build_trade_accept(self.observer_scope, attempt.target, attempt.sid, attempt.token,
                                                               attempt.counter, captives=attempt.has_captives)
                            if _is_not_ready(await cont_deal(accept), "TRADE_ACCEPT|NOT_SUBMITTED|"): attempt.phase = "ACCEPT_NOT_SUBMITTED"
                            else: submitted = True
                        if attempt.phase != "ACCEPT_NOT_SUBMITTED": attempt.phase = "ACCEPT_WAIT"; continue
                    if attempt.phase == "ACCEPT_NOT_SUBMITTED":
                        if await cont_act(native.build_trade_restore_evaluation(self.nonce, attempt.token)) != ["TRADE|EVALUATION_RESTORED"]: return self.trade_summary()
                        attempt.phase = "COUNTER"; return "ERR:NOT_SUBMITTED|Native acceptance guard changed; evaluation retained for an explicit decision or exit."
                    if attempt.phase in ("PREVIEW_EXIT_READY", "PREPARE_EXIT_READY"):
                        exit_phase = attempt.phase
                        if exit_phase == "PREPARE_EXIT_READY" and await _act(gs.conn, native.build_trade_session(self.nonce, attempt.token)) != [f"TRADE_SESSION|BOUND|{attempt.sid}"]: return self.trade_summary()
                        attempt.phase, builder = "EXIT_ENTERED", (native.build_trade_abort_prepare if exit_phase == "PREPARE_EXIT_READY" else native.build_trade_close_preview)
                        if await cont_deal(builder(self.observer_scope, attempt.target, attempt.sid, attempt.token)) in (["TRADE_DEAL|NOT_READY"], ["TRADE_EXIT|NOT_SUBMITTED"]): attempt.phase = exit_phase; return self.trade_summary()
                        if attempt.trade_status == "declined":
                            submitted = True
                    if attempt.phase in ("EXIT_ENTERED", "DIALOGUE", "COUNTER"):
                        if await _act(gs.conn, native.build_trade_closed(self.nonce, attempt.token)) != ["TRADE_CLOSED|CONFIRMED"]:
                            if attempt.phase in ("DIALOGUE", "COUNTER"): return (attempt.result or "") + "\n" + self.trade_summary()
                            await asyncio.sleep(TRADE_POLL_SECONDS); continue
                        if "TRADE_VIEW|HIDDEN" not in await _deal(gs.conn, native.build_trade_deal_receipt(self.observer_scope, attempt.token)): await asyncio.sleep(TRADE_POLL_SECONDS); continue
                        attempt.phase = "CLEANUP"
                    if attempt.phase == "CLEANUP":
                        if (cleanup := await gs._diplomacy_cleanup.close(gs.conn, journal_id=attempt.journal_id)).status != "confirmed": return (attempt.result or "") + "\n" + cleanup.message
                        finish = await cont_act(native.build_trade_finish(self.nonce, attempt.token, attempt.target, attempt.sid, attempt.original, attempt.counter))
                        if finish not in (["TRADE_FINISH|CONFIRMED"], ["TRADE_FINISH|DRAFT_PRESERVED"]): return self.trade_summary()
                        result = (attempt.result or "Native trade session closed.") + "\n" + cleanup.message
                        if finish == ["TRADE_FINISH|DRAFT_PRESERVED"]:
                            result += "\nDRAFT_PRESERVED | Could not confirm an empty outgoing draft. Review the draft before the next trade."
                        complete_submission(attempt.journal_id)
                        self.trade = None
                        if result.startswith("ERR:NOT_SUBMITTED|"):
                            return diplomacy_refusal(result.removeprefix("ERR:NOT_SUBMITTED|"),
                                                     next_command=f"trade options {attempt.target}")
                        return attempt.receipt(result, submitted, closed=True, empty=finish == ["TRADE_FINISH|CONFIRMED"])
        except (OSError, TimeoutError, LuaError, ValueError, IndexError): pass
        return (attempt.result + "\n" if attempt.result else "") + self.trade_summary()

    async def explicit_cleanup(self, gs) -> str:
        if self.trade is None: return "No trade attempt pending."
        if self.trade.phase not in ("DIALOGUE", "COUNTER", "TERMS_ENTERED", "PREPARE_EXIT_READY", "ACCEPT_NOT_SUBMITTED", "EXIT_ENTERED", "CLEANUP"): return self.trade_summary()
        return await self.resume_trade(gs)

    async def respond_incoming(self, gs, target: int, accept: bool, expected_fingerprint: str | None) -> str:
        action = "ACCEPTED" if accept else "REJECTED"
        if self.incoming is not None:
            return await self.confirm_incoming_final(gs) if self.incoming.target == target and self.incoming.action == action and self.incoming.expected_fingerprint == expected_fingerprint else self.trade_summary()
        if self.scope_invalid or self._other_pending(gs): return diplomacy_refusal("Another action or diplomacy attempt is pending.", next_command="pending")
        sid, quote, err = await self._verified_incoming_quote(gs, target, final=True, read_err="Current incoming negotiation could not be read: {exc}; no response submitted.", missing_err="{status}: {reason}; no verified incoming negotiation for this target.")
        if err is not None: return err
        if quote is None or not gs.allows_incoming_trade_world(quote["scope"]): return _trade_response_refusal("NOT_SUBMITTED", "The incoming quote or its original world could not be verified.")
        if expected_fingerprint is not None and quote["fingerprint"] != expected_fingerprint: return _trade_response_refusal("TRADE_QUOTE_CHANGED", "The reviewed terms have changed.")
        if accept and quote["phase"] != "ACCEPTABLE": return _trade_response_refusal("NOT_ACCEPTABLE", "The current native incoming quote is not acceptable.")
        if accept and expected_fingerprint is None: return _trade_response_refusal("TRADE_FINGERPRINT_REQUIRED", "Acceptance requires a reviewed quote fingerprint.")
        attempt = IncomingAttempt(uuid.uuid4().hex, target, sid, quote["scope"], action, quote["revision"], demand=quote["demand"], original=quote["original"], current=quote["current"], expected_fingerprint=expected_fingerprint)
        send_q = native.build_incoming_final_send(attempt.scope, target, sid, attempt.token, quote["original"], quote["current"], accept, demand=attempt.demand)
        early = await self._arm_and_send_incoming(gs, attempt, send_q, arm_err="Original incoming session could not be armed.", on_guard=lambda _rows: _trade_response_refusal("TRADE_QUOTE_CHANGED", "The incoming quote changed before response."))
        return early if early is not None else await self.confirm_incoming_final(gs)

    async def confirm_incoming_final(self, gs) -> str:
        attempt = self.incoming
        if attempt is None or self.scope_invalid or not gs.allows_incoming_trade_world(attempt.scope): return self.trade_summary()
        observe_submission(attempt.journal_id)
        try:
            async with asyncio.timeout(TRADE_CONFIRM_SECONDS):
                while True:
                    receipt = await self._incoming_call(gs, _DEAL_VIEW, native.build_incoming_final_receipt(attempt.scope, attempt.target, attempt.sid, attempt.token, attempt.action, original=attempt.original, current=attempt.current, demand=attempt.demand))
                    if receipt is None or _single_status(receipt, "INCOMING_FINAL_RECEIPT|") != "INCOMING_FINAL_RECEIPT|ENTERED": return self.trade_summary()
                    if (rows := await self._incoming_call(gs, _ACTION_VIEW, native.build_incoming_final_confirmation(self.nonce, attempt.token, attempt.action, demand=attempt.demand))) is None: return self.trade_summary()
                    if _single_status(rows, "INCOMING_FINAL|") == "INCOMING_FINAL|CONFIRMED":
                        self._finish_incoming(attempt)
                        return ResultText(f"DEAL_{attempt.action}|Native final response confirmed for player {attempt.target}.", kind="action", status="confirmed", data={"submitted": True, "player_id": attempt.target, "next_command": "turn status"})
                    await asyncio.sleep(TRADE_POLL_SECONDS)
        except (OSError, TimeoutError, LuaError): return self.trade_summary()

    async def respond_counter(self, gs, target: int, accept: bool, expected_fingerprint: str | None) -> str | None:
        if self.incoming is not None: return await self.respond_incoming(gs, target, accept, expected_fingerprint)
        if (attempt := self.trade) is None: return None
        if self.scope_invalid or attempt.target != target: return self.trade_summary()
        if attempt.phase != "COUNTER": return await self.resume_trade(gs) if attempt.phase == "ACCEPT_NOT_SUBMITTED" else self.trade_summary()
        rows = await _act(gs.conn, native.build_trade_response(self.nonce, attempt.token))
        response = _trade_response(rows)
        if response is None or response[2] != attempt.counter or (response[0], response[1], response[3]) != attempt.evaluation:
            return _trade_response_refusal("TRADE_QUOTE_CHANGED", "The current counteroffer changed or could not be verified.")
        if accept and _is_rejected(response[0], response[1]):
            return _trade_response_refusal("NOT_SUBMITTED", "The current evaluation was rejected. Decline it to exit.")
        if (accept or expected_fingerprint is not None) and expected_fingerprint != self.counter_fingerprint(attempt):
            return _trade_response_refusal("TRADE_QUOTE_CHANGED" if expected_fingerprint else "TRADE_FINGERPRINT_REQUIRED",
                                           "The reviewed counteroffer has changed." if expected_fingerprint else "Acceptance requires a reviewed counteroffer fingerprint.")
        if not accept:
            attempt.trade_status = "declined"
            attempt.result = ("DECLINED|Exited the rejected evaluation." if _is_rejected(*response[:2])
                              else "DECLINED|Explicitly declined the current native counter.")
        attempt.phase = "ACCEPT_READY" if accept else "PREVIEW_EXIT_READY"
        return await self.resume_trade(gs)

    async def outgoing_report(self, conn) -> str:
        attempt = self.trade
        if attempt is None or attempt.phase != "COUNTER" or self.scope_invalid: return ""
        rows = await _act(conn, native.build_trade_response(self.nonce, attempt.token))
        evaluated = _parse_trade_eval(rows)
        if evaluated is None or evaluated[2] != attempt.counter:
            return ""
        action, subtype, signature, sequence, parsed = evaluated
        # A second statement can carry identical items with a different decision.
        if attempt.evaluation != (action, subtype, sequence) or not attempt.result:
            attempt.evaluation = action, subtype, sequence
            label = "EVALUATION_REJECTED" if parsed.rejected else "EVALUATION_UPDATED"
            attempt.result = label + "|Review the current evaluation.\n" + narrate_test_trade(
                parsed, same_terms=signature == attempt.original, preview=False)
        return f"{attempt.result}\nfingerprint={self.counter_fingerprint(attempt)}"

    def counter_fingerprint(self, attempt) -> str: return _terms_fingerprint([self.nonce, self.observer_scope, attempt.sid, attempt.target, attempt.counter, attempt.evaluation])
