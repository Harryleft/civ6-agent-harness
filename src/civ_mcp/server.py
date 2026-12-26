import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
import json
import logging
import os
import re
import sqlite3
import sys
import time
from typing import Annotated, Any, AsyncIterator, Awaitable, Callable, Literal, Optional
from uuid import uuid4

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field
from civ_mcp import knowledge, lua as lq, narrate as nr
from civ_mcp.scenario import COMMANDS as SCENARIO_COMMANDS
from civ_mcp._runtime_helpers import is_hex32, loads_strict
from civ_mcp.actions import bind_live_action
from civ_mcp.connection import GameConnection, LuaError
from civ_mcp.crash_effects import UNIT_EFFECT_INTENTS, confirm_original_effect
from civ_mcp.game_state import GameState
from civ_mcp.gate import Gate
from civ_mcp.logger import GameLogger
from civ_mcp.lua import religion_defense
from civ_mcp.native_action_recovery import NativePurchaseWitness, ScopeConflict, confirm_original_purchase
from civ_mcp.operations import AIR_ACTIONS, MODE_ACTIONS, UNIT_ACTIONS, WMD_TYPES, operation, parse_ballot_json, parse_policy_assignments, trade_items as _trade_items, tool_annotations, validate_arguments
from civ_mcp.results import JournaledText, ResultText, government_started, query_result, result_tool
from civ_mcp.runtime_journal import RuntimeJournal, decode_witness, runtime_directory, unresolved_without_owner
from civ_mcp.snapshot import pending_facts, pending_requests, read_snapshot
from civ_mcp.submission import SubmissionTracker, audited_observation, track_submission

log = logging.getLogger(__name__)
EntityId = Annotated[int, Field(ge=0, strict=True)]
READ_TIMEOUT_SECONDS = 45.0
_REPLACEMENT_TOOLS = {"load_save", "load_game_save", "reload_game_save", "kill_game", "return_to_main_menu",
                      "launch_game", "load_save_from_menu", "restart_and_load", "restart_run"}


@dataclass
class AppContext:
    game: GameState; logger: GameLogger
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    session_id: str = field(default_factory=lambda: uuid4().hex)
    journal: RuntimeJournal | None = None


@asynccontextmanager
async def lifespan(server: FastMCP) -> AsyncIterator[AppContext]:
    conn, journal = GameConnection(), RuntimeJournal(runtime_directory())
    try:
        game = GameState(conn)
        game.record_native_action = journal.record_native_action
        yield AppContext(game=game, logger=GameLogger(), journal=journal)
    finally:
        try: await conn.disconnect()
        finally: journal.close()


mcp = FastMCP(
    "Civilization VI",
    instructions="Internal Runtime for civ6 CLI; AI clients use the CLI as their only operation entrypoint. Keep one foreground civ6 debug session and use named commands. Read state overview before actions, knowledge search/show for uncertain rules, and pending for unresolved requests. Static knowledge does not establish current eligibility. A lost response may mean an action already ran; retain the original owner and confirm without replay. Save reload is a normal swap; game recover is explicit full-process recovery to a current-run checkpoint. Only explicit task authorization may abandon the run with game restart-run BASELINE --execute. Direct MCP registration and arbitrary Lua are not normal gameplay interfaces.",
    lifespan=lifespan,
)


def _get_game(ctx: Context) -> GameState: return ctx.request_context.lifespan_context.game
def _is_read_tool(tool_name: str) -> bool: return operation(tool_name).bounded_read
def _owner_ids(game) -> set[int]: return ids if isinstance(ids := getattr(game, "owned_journal_ids", None), set) else set()
def _param_summary(params: dict[str, Any]) -> str:
    return " ".join(f"{k}={s[:37] + '...' if len(s := str(v)) > 40 else s}" for k, v in params.items()) if params else ""
def _result_summary(result: str) -> str:
    line = result.split("\n", 1)[0].strip()
    return line[:120] + "..." if len(line) > 120 else line


async def _bounded_read(tool_name: str, fn: Callable[[], Awaitable[str]]) -> str:
    try:
        async with asyncio.timeout(READ_TIMEOUT_SECONDS): return await fn()
    except TimeoutError:
        return ResultText(
            f"ERR:TOOL_TIMEOUT|{tool_name} exceeded the {READ_TIMEOUT_SECONDS:.0f}s read budget; the query did not return complete data. "
            "No new game action was submitted. Run pending, then turn status if the game is paused or waiting, before retrying the query.",
            kind="query", status="unknown", code="TOOL_TIMEOUT", data={"submitted": False, "next_command": "pending"},
        )


def _journal_error(message: str, *, submitted: bool | None) -> ResultText:
    return ResultText(f"ERR:OUTCOME_UNKNOWN|{message}", kind="action", status="not_submitted" if submitted is False else "unknown",
                      code="OUTCOME_UNKNOWN", data={"submitted": submitted, "blocked_by": "runtime_journal", "next_command": "pending"})


def _uncertain_result(result: str) -> bool:
    if not isinstance(result, ResultText): return result.startswith(("ERR:OUTCOME_UNKNOWN", "Error: OUTCOME_UNKNOWN"))
    outcome = result.outcome
    if outcome["kind"] == "action" and outcome["data"].get("submitted") is False: return False
    conf = outcome["data"].get("action_confirmation")
    if (isinstance(conf, dict) and (conf.get("status") == "confirmed" or government_started(conf)) and conf.get("data", {}).get("request_id")
            and (conf["data"].get("submitted") is True or conf["data"].get("noop") is True)):
        return False
    return outcome["status"] in {"pending", "unknown"} or (outcome["status"] == "error" and outcome["data"].get("submitted") is None)


def _client_request_id(ctx: Context) -> str | None:
    value = getattr(getattr(ctx.request_context, "meta", None), "civ6/requestId", None)
    return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) else None


def _pending_purchase_record(app: AppContext, records: list[dict], tool_name: str, params: dict) -> dict | None:
    if tool_name not in {"purchase_tile", "purchase_item", "purchase_district"} or app.game.pending_action_tool != tool_name: return None
    req_id = app.game.pending_recovery_facts["action"]["request_id"]
    for row in records:
        if row["tool"] == tool_name and row["session_id"] == app.session_id and row.get("action_request_id") == req_id:
            return row if NativePurchaseWitness.decode(app.journal.native_action(row["journal_id"])).command_matches(tool_name, params) else None
    return None


def _zero_submission(tracker: SubmissionTracker, before: int | None, conn) -> bool:
    if tracker.external: return False
    if tracker.state == "not_entered" and (tracker.audited or tracker.observation_failed): return True
    return type(before) is int and conn.send_attempts == before


def _finish_request(app, tool: str, result: str, tracker: SubmissionTracker, before: int | None, client_id: str | None) -> str:
    journal, current = app.journal, tracker.journal_id
    outcome = result.outcome if isinstance(result, ResultText) else {}
    data = outcome.get("data", {})
    zero_sub = current is not None and not tracker.continued and data.get("submitted") is not True and _zero_submission(tracker, before, app.game.conn)
    if zero_sub and _uncertain_result(result) and current in _owner_ids(app.game): app.game.release_unsubmitted(current)
    owners = _owner_ids(app.game)
    completed, reason = tracker.completed - owners, None
    if outcome.get("status") == "confirmed":
        if tool == "restart_and_load" and data.get("checkpoint_verified") is True: reason = "verified_checkpoint"
        elif tool == "restart_run" and data.get("run_restarted") is True: reason = "abandoned_run"
    if reason and current is not None: completed = {row["journal_id"] for row in journal.requests()}
    elif current is not None:
        if current in owners:
            if tracker.state == "not_entered": tracker.enter()
            journal.unknown(current)
        elif (tracker.state == "not_entered" and client_id is not None
              and completed & tracker.continued and (outcome.get("status") == "confirmed" or government_started(outcome))):
            # One receipt binds both the original submission and this confirmation.
            # deliver() removes the unsent row atomically after copying its client ID.
            completed.add(current)
        elif (tracker.state == "not_entered" and (tracker.continued or (owners and client_id is None))
              or (client_id is None and tool in {"restart_and_load", "restart_run"} and tracker.state == "not_entered"
                  and data.get("submitted") is False and any(row["journal_id"] != current for row in journal.requests()))):
            journal.discard(current)
        elif _uncertain_result(result):
            completed.discard(current)
            if zero_sub:
                journal.discard(current, zero_sends=tracker.state == "entered")
                result = ResultText(str(result), kind="action", status="not_submitted", code="NOT_SUBMITTED", data={"submitted": False})
            else:
                if tracker.state == "not_entered": tracker.enter()
                journal.unknown(current)
        else: completed.add(current)
    if completed:
        receipt = journal.deliver(tool, result, completed, retirement_reason=reason, discard_id=current if tracker.state == "not_entered" else None)
        if not isinstance(result, ResultText): result = JournaledText(result)
        result.runtime_receipt = receipt
    return result


# The game can advance the displayed turn before population, production and
# unit arrivals settle. Keep these reads available while the original turn is pending.
_TURN_REPORTS = {
    "get_game_overview", "get_cities", "get_units", "get_spies", "get_diplomacy",
    "get_city_states", "get_city_production", "get_trade_routes", "get_trade_options",
    "get_tech_civics", "get_dedications", "get_governors", "get_great_people", "get_gp_advisor",
}


def _provisional_report(tool, params, result):
    if isinstance(result, ResultText):
        if result.outcome["kind"] != "query" or result.outcome["status"] != "observed":
            return result
        data = result.outcome["data"].copy()
    elif result.startswith(("Error:", "ERR:")):
        return result
    else:
        data = {}
    note = "Provisional observation during turn resolution. Check turn status and reread after the original turn is confirmed."
    data.update(submitted=False, provisional=True, next_command="turn status")
    if tool == "get_city_production" and params.get("view") == "structured":
        message = json.dumps({**json.loads(result), "provisional": True, "warning": note}, ensure_ascii=False)
    else:
        message = note + "\n" + result
    return ResultText(message, kind="query", status="unknown", data=data)


async def _logged(ctx: Context, tool_name: str, params: dict[str, Any], fn: Callable[..., Awaitable[str]],
                  *, pass_journal_id: bool = False, validation_error: str | None = None, confirmations: list[str] | None = None) -> str:
    app = ctx.request_context.lifespan_context
    async with app.lock:
        start, cap = time.monotonic(), operation(tool_name)
        journal = app.journal if cap.game_io and validation_error is None else None
        journal_id = client_id = purchase_record = None
        if journal is not None:
            try:
                app.game.conn.controller_epoch = journal.claim()
                records = journal.requests_before_dispatch()
                detached = unresolved_without_owner(records, journal.epoch, _owner_ids(app.game))
                # The in-memory pending flags cannot see a request without a live
                # owner. Keep diagnostic reads available, but never certify a
                # snapshot that a planner could use as a clean decision point.
                if detached and tool_name in {"get_game_snapshot", "get_decision_context"}:
                    return query_result(dict(schema_version=1, status="blocked", submitted=False,
                                             pending={"runtime_journal": True}, next_command="pending",
                                             error="An earlier request needs recovery. Run pending."))
                if not cap.readonly and journal.delivery() is not None:
                    return _journal_error("A previous result is awaiting delivery. Inspect pending.", submitted=False)
                if detached and not cap.readonly and tool_name not in {"restart_and_load", "restart_run"}:
                    return _journal_error("An earlier request has no live owner. Inspect pending and use explicit verified checkpoint recovery.", submitted=False)
                if not cap.readonly:
                    client_id = _client_request_id(ctx)
                    purchase_record = _pending_purchase_record(app, records, tool_name, params)
                    if purchase_record is None: journal_id = journal.record(app.session_id, tool_name, params, client_id)
                    elif client_id is not None: journal.bind_confirmation(purchase_record, client_id)
            except (OSError, sqlite3.Error, ValueError) as exc:
                return _journal_error(f"Runtime request journal unavailable: {exc}", submitted=False)

        async def execute_call() -> str:
            if purchase_record is not None: return await app.game.confirm_pending_action()
            if pass_journal_id: return await fn(journal_id)
            if _is_read_tool(tool_name): return await _bounded_read(tool_name, fn)
            if journal_id is None or client_id is None: return await fn()
            token = bind_live_action.set(lambda action_tool, req_id: journal.bind_action_request(journal_id, req_id) if action_tool == tool_name else None)
            try: return await fn()
            finally: bind_live_action.reset(token)

        async def dispatch():
            if validation_error is not None:
                return ResultText(validation_error, kind="action", status="not_submitted", code="INVALID_TOOL_ARGUMENT", data={"submitted": False})
            if not cap.game_io: return await fn()
            with audited_observation(): blocked = await Gate(app.game).check(tool_name, params)
            return blocked or await execute_call()

        tracker = SubmissionTracker(journal_id, journal.submitting if journal is not None else None,
                                    on_skip=journal.checkpoint_skips if journal_id is not None and tool_name == "skip_remaining_units" else None)
        sends_before = getattr(app.game.conn, "send_attempts", None) if journal_id is not None else None
        try:
            with track_submission(tracker): result = await dispatch()
        except (LuaError, ValueError, OSError, IndexError, TypeError) as exc:
            if cap.readonly and isinstance(exc, (IndexError, TypeError)) and confirmations is None: raise
            code, command = "TOOL_REPORTED_ERROR", "pending"
            if tool_name == "get_trade_destinations" and isinstance(exc, ValueError):
                tag = str(exc).partition("|")[0]
                if tag in {"TRADE_DESTINATIONS_UNKNOWN", "TRADE_DESTINATIONS_UNAVAILABLE"}:
                    code, command = tag, "trade routes"
            if tool_name == "get_policies":
                tag = str(exc).removeprefix("ERR:").partition("|")[0]
                if tag in {"POLICY_NOT_FOUND", "POLICY_LOOKUP_MISMATCH"}:
                    code, command = tag, "policy show"
            result = ResultText(f"Error: {exc}", kind="query" if cap.readonly else "action", status="error", code=code,
                                data={"submitted": False if cap.readonly else None, "next_command": command})
        except BaseException:
            if journal_id is not None:
                if not tracker.continued and _zero_submission(tracker, sends_before, app.game.conn):
                    if journal_id in _owner_ids(app.game): app.game.release_unsubmitted(journal_id)
                    journal.discard(journal_id, zero_sends=tracker.state == "entered")
                else:
                    if tracker.state == "not_entered": tracker.enter()
                    journal.unknown(journal_id)
            raise
        if tool_name in _TURN_REPORTS and app.game.turn_pending is True:
            result = _provisional_report(tool_name, params, result)
        if confirmations:
            conf = confirmations[0]
            receipt = conf.outcome if isinstance(conf, ResultText) else {"kind": "action", "status": "confirmed"}
            data, msg = {"submitted": False, "action_confirmation": {**receipt, "message": str(conf)}}, result + "\n\nAction confirmation: " + conf
            result = (ResultText(msg, kind=result.outcome["kind"], status=result.outcome["status"], code=result.outcome["code"], data={**result.outcome["data"], **data})
                      if isinstance(result, ResultText) else ResultText(msg, kind="query", status="observed", data=data))
        if journal is not None:
            try: result = _finish_request(app, tool_name, result, tracker, sends_before, client_id)
            except (OSError, sqlite3.Error, ValueError) as exc: return _journal_error(f"Runtime request finalization failed: {exc}", submitted=None)
        ms = int((time.monotonic() - start) * 1000)
        log.info("%s(%s) %dms: %s", tool_name, _param_summary(params), ms, _result_summary(result))
        try: await app.logger.log_tool_call(tool_name, params, result, ms)
        except OSError: log.warning("Local action log could not be written", exc_info=True)
        return result


def _probe_available(pending: dict[str, bool], records: list[dict]) -> bool:
    # Check the entire journal. An unresolved replacement can change the
    # meaning of an older witness even if the replacement has a live owner.
    return not any(pending.values()) and not any(r["tool"] in _REPLACEMENT_TOOLS for r in records)


def _can_probe_witness(witness: dict | None, orig: dict) -> bool:
    # An intent can survive a crash before its native evidence is registered.
    return (isinstance(witness, dict) and witness.get("scope_invalid", False) is False
            and witness.get("probe_open", False) is False
            and is_hex32(witness.get("request_id"))
            and witness.get("request_id") == orig.get("action_request_id"))


def _enrich_pending(owners: list[dict], records: list[dict], session: str, epoch: int | None) -> None:
    # The journal key comes from the live operation. A matching token on
    # another row cannot transfer ownership, even inside the same session.
    by_id = {r["journal_id"]: r for r in records}
    for owner in owners:
        row = by_id.get(owner.get("journal_id"))
        if row is None or row["session_id"] != session or row["controller_epoch"] != epoch:
            continue
        if owner["owner"] == "action":
            token = owner.get("request_id")
            if not is_hex32(token) or row.get("action_request_id") != token:
                continue
            for field in ("client_request_id", "confirmation_client_request_ids"):
                if field in row:
                    owner[field] = row[field]
        owner["state"] = row["state"]
        if owner["owner"] == "handoff":
            if row["tool"] == "begin_hotseat_turn": owner["next_command"] = "hotseat begin"
            if row["tool"] == "end_hotseat_turn": owner["next_command"] = "hotseat end"


@result_tool(mcp, annotations=tool_annotations("get_runtime_status"))
async def get_runtime_status(ctx: Context) -> str:
    app = ctx.request_context.lifespan_context
    async with app.lock:
        game = app.game; pending = pending_facts(game); owners = pending_requests(game, pending)
        conf, crash_recovery = getattr(game, "last_action_confirmation", None), None
        if app.journal is not None:
            try:
                records, delivery, witnesses = app.journal.status_snapshot()
                detached = unresolved_without_owner(records, app.journal.epoch, _owner_ids(game))
                if delivery is not None:
                    crash_recovery = {"status": "settled", "receipt": delivery, "requests": detached,
                                      "next_command": f"pending --ack {delivery['journal_id']}"}
                elif detached:
                    cand = None
                    if _probe_available(pending, records):
                        cand = next((r for r in detached if r["controller_epoch"] != app.journal.epoch
                                     and (r["tool"] in {"purchase_tile", "purchase_item", "purchase_district", "end_turn", "city_attack"}
                                          or (r["tool"] == "unit_action" and str(r["arguments"].get("action")).lower() in UNIT_EFFECT_INTENTS))
                                     and r["journal_id"] in witnesses
                                     and _can_probe_witness(decode_witness(witnesses[r["journal_id"]]), r)), None)
                    crash_recovery = {"status": "pending", "requests": detached, "submitted": None, "next_command": f"pending --probe {cand['journal_id']}" if cand else "save list"}
                _enrich_pending(owners, records, app.session_id, app.journal.epoch)
            except (OSError, sqlite3.Error, ValueError) as exc:
                crash_recovery = {"status": "unavailable", "error": str(exc), "next_command": "pending"}
        return json.dumps({
            "schema_version": 1, "session_id": app.session_id, "process_id": os.getpid(), "connected": game.conn.is_connected,
            "pending": pending, "action": {"summary": game.pending_action_summary, "tool": game.pending_action_tool, "entity": game.pending_action_entity},
            "has_pending": any(pending.values()), "pending_requests": owners, "supports_client_request_id": app.journal is not None,
            "last_action_confirmation": conf if isinstance(conf, dict) else None, "crash_recovery": crash_recovery, "scope": "server_memory",
        }, ensure_ascii=False)


@result_tool(mcp, annotations=tool_annotations("ack_runtime_result"))
async def ack_runtime_result(ctx: Context, receipt_id: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]) -> str:
    app = ctx.request_context.lifespan_context
    async with app.lock:
        if app.journal is not None:
            try:
                app.game.conn.controller_epoch = app.journal.claim()
                if app.journal.acknowledge(receipt_id): return query_result({"status": "observed", "acknowledged": receipt_id})
            except (OSError, sqlite3.Error, ValueError) as exc: return _journal_error(f"Could not acknowledge the Runtime result: {exc}", submitted=False)
        return _journal_error("No settled Runtime result matches this receipt.", submitted=False)


@result_tool(mcp, annotations=tool_annotations("probe_runtime_action"))
async def probe_runtime_action(ctx: Context, journal_id: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]) -> str:
    app = ctx.request_context.lifespan_context
    async with app.lock:
        journal = app.journal
        if journal is not None:
            try:
                app.game.conn.controller_epoch = journal.claim()
                records = journal.requests(); orig = next((r for r in records if r["journal_id"] == journal_id), None)
                if (orig is not None and orig["controller_epoch"] != journal.epoch and journal.delivery() is None
                        and _probe_available(pending_facts(app.game), records)):
                    witness = journal.native_action(journal_id)
                    if _can_probe_witness(witness, orig):
                        journal.begin_probe(journal_id, witness)
                        try:
                            res = await (confirm_original_purchase(app.game.conn, witness, orig)
                                         if orig["tool"] in {"purchase_tile", "purchase_item", "purchase_district"} else confirm_original_effect(app.game, witness, orig))
                        except ScopeConflict:
                            journal.invalidate_native_action(journal_id)
                        else:
                            if res is not None:
                                res.runtime_receipt = journal.settle_request(orig, res)
                                return res
                            journal.finish_inconclusive_probe(journal_id)
            except (OSError, LuaError, sqlite3.Error, ValueError, TypeError, KeyError): pass
        return _journal_error("No conclusive native evidence for the original action; its outcome remains unknown.", submitted=None)


def _tool(name: str): return result_tool(mcp, annotations=tool_annotations(name))


async def _json_read(ctx: Context, name: str, params: dict[str, Any], fn: Callable[[], Awaitable[dict[str, Any]]],
                     *, exc_types: tuple[type[BaseException], ...] = (LuaError, OSError, ValueError, TimeoutError), extra: dict[str, Any] | None = None) -> str:
    async def read():
        try: return query_result(await fn())
        except exc_types as exc: return query_result({"schema_version": 1, **(extra or {}), "status": "unknown", "error": f"{type(exc).__name__}: {exc}"})
    return await _logged(ctx, name, params, read)


async def _narrate_tool(ctx: Context, name: str, params: dict[str, Any], fn: Callable[[], Awaitable[Any]],
                        narrator: Callable[..., str], *narrate_args: Any, str_err: bool = False) -> str:
    async def run():
        res = await fn()
        return f"Error: {res}" if str_err and isinstance(res, str) else narrator(res, *narrate_args)
    return await _logged(ctx, name, params, run)


def _validation_msg(tool: str, params: dict[str, Any], prefix: str | None) -> str | None:
    if prefix is None: return None
    issues = validate_arguments(tool, params)
    return prefix + issues[0]["message"] if issues else None


async def _dump_awaitable(coro: Awaitable[Any]) -> str: return json.dumps(await coro, ensure_ascii=False)


async def _spec_dispatch(ctx: Context, name: str, opts: dict[str, Any], values: dict[str, Any]) -> str:
    values.pop("ctx"); params = dict(values)
    if (log_map := opts.get("log_map")) is not None: params = {dst: values[src] for dst, src in log_map.items()}
    elif (log_keys := opts.get("log_keys")) is not None: params = {k: values[k] for k in log_keys}
    elif opts.get("drop_none_xy") and params.get("target_x") is None and params.get("target_y") is None: params.pop("target_x", None); params.pop("target_y", None)
    call_vals = dict(values)
    for k in opts.get("drop_none", ()):
        if call_vals.get(k) is None: call_vals.pop(k); params.pop(k, None)
    for k in opts.get("drop_false", ()):
        if not call_vals.get(k): call_vals.pop(k); params.pop(k, None)
    if opts.get("drop_none_call"): call_vals = {k: v for k, v in call_vals.items() if v is not None}
    for k in opts.get("upper", ()): call_vals[k] = call_vals[k].upper()
    for k in opts.get("or_empty", ()): call_vals[k] = call_vals[k] or ()
    verr = _validation_msg(name, params, opts.get("validate"))
    if name == "queue_wc_votes" and verr is None:
        call_vals["votes"] = parse_ballot_json(call_vals["votes"])
    kw_only = opts.get("kw_only", ())
    keywords = call_vals if kw_only == "*" else {k: v for k, v in call_vals.items() if k in kw_only}
    positional = [] if kw_only == "*" else [v for k, v in call_vals.items() if k not in kw_only]
    target = opts.get("target")
    def make_call(jid=None):
        fn = target if target is not None else getattr(_get_game(ctx), opts.get("method", name))
        return fn(*positional, **({**keywords, "journal_id": jid} if opts.get("pass_journal_id") else keywords))
    if (jr := opts.get("json_read")): return await _json_read(ctx, name, params, make_call, **({"exc_types": jr} if isinstance(jr, tuple) else {}))
    if (narr := opts.get("narrator")):
        return await _narrate_tool(ctx, name, params, make_call, narr,
                                   *(values[k] for k in opts.get("narrate_args", ())), str_err=opts.get("str_err", False))
    if opts.get("json_dump"): return await _logged(ctx, name, params, lambda: _dump_awaitable(make_call()))
    if opts.get("pass_journal_id"): return await _logged(ctx, name, params, lambda jid: make_call(jid), pass_journal_id=True, validation_error=verr)
    return await _logged(ctx, name, params, make_call, validation_error=verr)


def _promotion_report(report):
    text = nr.narrate_unit_promotions(report)
    data = {"unit_id": report.unit_id, "unknown_fields": report.unknown_fields}
    if report.status == "unknown":
        return ResultText(text, kind="query", status="unknown", code="PROMOTIONS_UNCONFIRMED",
                          data={**data, "next_command": "unit list"})
    return ResultText(text, kind="query", status="partial" if report.status == "partial" else "observed", data=data)


_CITY_ERR = (LuaError, OSError, ValueError, KeyError, TimeoutError)
_DISTRICT_PURCHASE_PARAMS = ('city_id: EntityId, district_type: Annotated[str, Field(pattern=r"^DISTRICT_[A-Z0-9_]+$")], '
                             'x: EntityId, y: EntityId, yield_type: Literal["YIELD_GOLD", "YIELD_FAITH"] = "YIELD_GOLD"')
_PLAIN_TOOLS = [
    ("get_settle_advisor", "unit_id: EntityId"),
    ("review_governor_idle", "expected_titles: EntityId | None = None"), ("appoint_governor", "governor_type: str"), ("promote_governor", "governor_type: str, promotion_type: str"),
    ("promote_unit", "unit_id: EntityId, promotion_type: str"), ("send_envoy", "player_id: EntityId"), ("keep_envoys", "expected_tokens: EntityId"),
    ("choose_pantheon", "belief_type: str"), ("add_belief", "belief_type: str"), ("found_religion", "religion_type: str, follower_belief: str, founder_belief: str, custom_name: str | None = None"),
    ("name_unit", "unit_id: EntityId, name: str"),
    ("name_rock_band", "unit_id: EntityId, band_name: str"),
    ("upgrade_unit", "unit_id: EntityId"), ("choose_dedication", "dedication_index: EntityId"), ("propose_peace", "other_player_id: EntityId"),
    ("close_diplomacy_session", "other_player_id: EntityId"), ("get_rock_band_status", "unit_id: EntityId"), ("get_scenario_unit_actions", "unit_id: EntityId"), ("get_artifact_choices", ""), ("skip_remaining_units", ""),
    ("choose_artifact", "unit_id: EntityId, artifact_index: EntityId, player_id: Annotated[int, Field(ge=0, le=63, strict=True)]"),
    ("purchase_item", "city_id: EntityId, item_type: str, item_name: str, yield_type: str = 'YIELD_GOLD'"),
    ("get_turn_status", ""), ("end_turn", ""), ("change_government", "government_type: str"), ("open_world_congress", ""),
    ("set_city_focus", "city_id: EntityId, focus: str"), ("dismiss_popup", ""), ("save_game", "save_name: str"),
    ("list_saves", ""), ("load_save", "save_index: EntityId"), ("reload_game_save", "save_name: str"),
    ("kill_game", ""), ("return_to_main_menu", ""), ("launch_game", ""), ("restart_and_load", "save_name: str | None = None"),
]
_AUTO_NARRATED = [
    ("get_spies", "", nr.narrate_spies),
    ("get_builder_tasks", "", nr.narrate_builder_tasks),
    ("get_strategic_map", "", nr.narrate_strategic_map),
    ("get_diplomacy", "", nr.narrate_diplomacy),
    ("get_tech_civics", "", nr.narrate_tech_civics),
    ("get_unit_promotions", "unit_id: EntityId", _promotion_report),
    ("get_city_states", "", nr.narrate_city_states),
    ("get_dedications", "", nr.narrate_dedications),
    ("get_trade_routes", "", nr.narrate_trade_routes),
    ("get_victory_progress", "", nr.narrate_victory_progress),
]
_SIMPLE_SPECS: list[tuple[str, str, dict[str, Any]]] = [
    *((n, p, {}) for n, p in _PLAIN_TOOLS),
    ("get_combat_preview", "unit_id: EntityId, target_x: int, target_y: int, immortal_melee: bool = False",
     {"kw_only": ("immortal_melee",), "drop_false": ("immortal_melee",)}),
    *((n, p, {"narrator": render}) for n, p, render in _AUTO_NARRATED),
    ("get_decision_context", 'include: list[Literal["research", "diplomacy", "trade", "spies", "envoys", "congress"]] | None = None, city_ids: list[EntityId] | None = None, view: Literal["brief", "compact", "structured"] = "brief"', {"json_read": True, "or_empty": ("include", "city_ids")}),
    ("get_city_yields", 'city_id: EntityId | None = None, view: Literal["brief", "structured", "evidence"] = "brief"', {"json_read": (*_CITY_ERR[:4], IndexError, TimeoutError)}),
    ("get_city_growth", 'city_id: EntityId | None = None, view: Literal["brief", "structured", "evidence"] = "brief"', {"json_read": _CITY_ERR}),
    ("get_city_workforce", 'city_id: EntityId, view: Literal["brief", "structured", "evidence"] = "brief"', {"json_read": _CITY_ERR}),
    ("search_knowledge", "query: Annotated[str, Field(min_length=1)], topic: Optional[knowledge.KnowledgeTopic] = None, limit: Annotated[int, Field(ge=1, le=20, strict=True)] = 5, view: knowledge.KnowledgeSearchView = 'evidence'", {"target": knowledge.search}),
    ("search_research", 'kind: str, query: str = "", filters: Optional[list[str]] = None, match: str = "any", limit: int = 20, offset: int = 0', {"target": knowledge.research, "kw_only": "*"}),
    ("get_knowledge", "entry_id: Annotated[str, Field(min_length=1)], level: knowledge.KnowledgeLevel = 'summary', section: str | None = None", {"target": knowledge.get}),
    ("get_unit_status", "unit_id: EntityId", {"json_dump": True}),
    ("get_air_targets", "unit_id: EntityId, action: str", {"json_dump": True}),
    ("get_wmd_status", "", {"json_read": True}),
    ("silo_strike", 'city_id: EntityId, source_x: int, source_y: int, action: Literal["nuclear_strike", "thermonuclear_strike"], target_x: int, target_y: int', {"validate": "Error: "}),
    ("get_coastal_raid_targets", "unit_id: EntityId", {"json_dump": True}),
    ("get_heroes", "city_id: EntityId", {"json_dump": True}),
    ("get_mode_actions", "unit_id: EntityId", {"json_dump": True}),
    ("get_city_queue", "city_id: EntityId", {"json_read": True}),
    ("edit_city_queue", 'city_id: EntityId, action: Literal["append", "replace", "move", "swap", "remove"], '
                        'expected: Annotated[str, Field(pattern=r"^[a-f0-9]{16}$")], item_name: str | None = None, '
                        'position: EntityId | None = None, destination: EntityId | None = None, '
                        'target_x: EntityId | None = None, target_y: EntityId | None = None', {}),
    ("get_district_purchase_quote", _DISTRICT_PURCHASE_PARAMS, {"json_read": True}),
    ("purchase_district", _DISTRICT_PURCHASE_PARAMS, {}),
    ("get_formation_production", 'city_id: EntityId, unit_type: Annotated[str, Field(pattern=r"^UNIT_[A-Z0-9_]+$")]', {"json_read": True}),
    ("train_formation", 'city_id: EntityId, unit_type: Annotated[str, Field(pattern=r"^UNIT_[A-Z0-9_]+$")], '
     'formation: Literal["corps", "army", "fleet", "armada"], '
     'method: Annotated[Literal["production", "gold", "faith"], Field(description="Production replaces the queue head. Gold or faith purchases immediately.")]', {}),
    ("get_unit_naming", "unit_id: EntityId", {"json_read": True}),
    ("get_unit_formations", "unit_id: EntityId", {"json_dump": True}),
    ("set_unit_formation", "unit_id: EntityId, action: str, target_unit_id: EntityId | None = None", {"method": "change_unit_formation", "kw_only": "*"}),
    ("get_pathing_estimate", "unit_id: EntityId, target_x: int, target_y: int", {"narrator": nr.narrate_pathing_estimate}),
    ("get_pending_trades", "", {"method": "get_pending_deals", "narrator": nr.narrate_pending_deals}),
    ("get_policies", 'policy_type: Annotated[str, Field(pattern=r"^POLICY_[A-Z0-9_]+$")] | None = None', {"log_keys": (), "drop_none_call": True, "narrator": nr.narrate_policies}),
    ("get_pending_diplomacy", "", {"method": "get_diplomacy_sessions", "narrator": nr.narrate_diplomacy_sessions}),
    ("get_governors", "include_ineligible: bool = False", {"kw_only": "*", "drop_false": ("include_ineligible",), "narrator": nr.narrate_governors}),
    ("assign_governor", "governor_type: str, city_id: EntityId, target_owner: Annotated[int, Field(ge=0, le=63, strict=True)] | None = None", {"kw_only": ("target_owner",)}),
    ("get_pantheon_beliefs", "", {"method": "get_pantheon_status", "narrator": nr.narrate_pantheon_status}),
    ("get_religion_beliefs", "", {"method": "get_religion_founding_status", "narrator": nr.narrate_religion_founding_status}),
    ("get_trade_options", "other_player_id: EntityId", {"method": "get_deal_options", "narrator": nr.narrate_deal_options}),
    ("respond_to_trade", "other_player_id: EntityId, accept: bool, expected_fingerprint: str | None = None", {"method": "respond_to_deal", "validate": ""}),
    ("negotiate_incoming_trade", 'other_player_id: EntityId, expected_fingerprint: str, our_gold: int | None = None, their_gold: int | None = None, our_gpt: int | None = None, their_gpt: int | None = None, mode: str = "inspect"', {"kw_only": ("our_gold", "their_gold", "our_gpt", "their_gpt", "mode")}),
    ("respond_to_diplomacy", "other_player_id: EntityId, response: str", {"method": "diplomacy_respond"}),
    ("form_alliance", 'other_player_id: EntityId, alliance_type: str = "MILITARY"', {"upper": ("alliance_type",)}),
    ("set_city_production", "city_id: EntityId, item_type: str, item_name: str, target_x: int | None = None, target_y: int | None = None", {"drop_none_xy": True, "validate": "Error: "}),
    ("get_trade_origins", "unit_id: EntityId", {"json_read": True}),
    ("get_trade_destinations", "unit_id: EntityId", {"narrator": nr.narrate_trade_destinations}),
    ("get_district_advisor", "city_id: EntityId, district_type: str", {"narrator": nr.narrate_district_advisor, "narrate_args": ("district_type",), "str_err": True}),
    ("get_wonder_advisor", "city_id: EntityId, wonder_name: str", {"narrator": nr.narrate_wonder_advisor, "narrate_args": ("wonder_name",), "str_err": True}),
    ("get_purchasable_tiles", "city_id: EntityId", {"narrator": nr.narrate_purchasable_tiles, "str_err": True}),
    ("purchase_tile", "city_id: EntityId, x: int, y: int", {"pass_journal_id": True}),
    ("get_great_people", "individual_id: EntityId | None = None, class_type: Annotated[str, Field(pattern=r'^GREAT_PERSON_CLASS_[A-Z0-9_]+$')] | None = None",
     {"method": "get_great_people_report", "narrator": lambda r: nr.narrate_great_people(r.people, report=r)}),
    ("recruit_great_person", "individual_id: EntityId", {"log_map": {"id": "individual_id"}}),
    ("patronize_great_person", 'individual_id: EntityId, yield_type: str = "YIELD_GOLD"', {"log_map": {"id": "individual_id", "yield": "yield_type"}}),
    ("reject_great_person", "individual_id: EntityId", {"log_map": {"id": "individual_id"}}),
    ("queue_wc_votes", "votes: str", {"validate": "Error: "}),
    ("get_religion_defense", "", {"narrator": religion_defense.narrate}),
    ("get_religion_spread", "", {"method": "get_religion_status", "narrator": nr.narrate_religion_status}),
    ("run_lua", 'code: str, context: str = "gamecore"', {"method": "execute_lua", "log_keys": ("context",)}),
    ("load_game_save", "save_name: str, source_run_id: Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')] | None = None, expected_sha256: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = None",
     {"kw_only": ("source_run_id", "expected_sha256"), "drop_none": ("source_run_id", "expected_sha256")}),
    ("restart_run", "baseline: str, abandon_current_run: Annotated[bool, Field(strict=True)]", {"kw_only": ("abandon_current_run",), "validate": "Error: "}),
]
_SPEC_OPTS = {name: opts for name, _, opts in _SIMPLE_SPECS}
for _name, _params, _opts in _SIMPLE_SPECS:
    exec(compile(f"async def {_name}(ctx: Context{', ' if _params else ''}{_params}) -> str:\n"
                 f"    return await _spec_dispatch(ctx, {_name!r}, _SPEC_OPTS[{_name!r}], locals())", __file__, "exec"), globals())
    if "target" not in _opts: globals()[_name].__game_state_method__ = _opts.get("method", _name)
    globals()[_name] = _tool(_name)(globals()[_name])


def _incomplete_query(label: str, cmd: str, code: str, obs, rendered: str | None, extra: dict | None = None) -> ResultText:
    status = "partial" if rendered else "unknown"
    details = f"\n\n{rendered}" if rendered else ""
    return ResultText(f"{label} {status}: {'; '.join(obs.problems)}. No new game action was submitted. Run {cmd} to recheck.{details}",
                      kind="query", status=status, code=code, data={"submitted": False, "next_command": cmd, "problems": list(obs.problems), **(extra or {})})


@_tool("get_game_snapshot")
async def get_game_snapshot(ctx: Context) -> str:
    return await _json_read(ctx, "get_game_snapshot", {}, lambda: read_snapshot(_get_game(ctx)), extra={"scope": "current_player"})


@_tool("get_public_report")
async def get_public_report(ctx: Context, section: str, target_player: Annotated[int, Field(ge=-1, strict=True)] = -1,
                            limit: int = 50, offset: int = 0, since_turn: int = 0, search_kind: str = "resource", query: str = "",
                            include_rules: bool = False, view: Literal['brief', 'structured'] = 'structured') -> str:
    params = dict(section=section, target_player=target_player, limit=limit, offset=offset, since_turn=since_turn, search_kind=search_kind, query=query)
    async def run():
        if view == 'brief' and section != 'map-search':
            return json.dumps(dict(status='error', error='brief view is available only for map-search; use structured for other reports'))
        res = await _get_game(ctx).get_public_report(**params)
        if include_rules and section == "encountered" and res.get("data"):
            for civ in res["data"].get("civilizations", []):
                civ["cached_rules"] = {k: json.loads(await knowledge.get(civ[k], "rule")) for k in ("civilization", "leader") if civ.get(k)}
                for field, rule in civ["cached_rules"].items():
                    if rule.get("status") == "error":
                        if res.get("status") in ("ready", "observed"):
                            res["status"] = "partial"
                        res.setdefault("unknown_fields", []).append("cached_rules." + civ[field])
        if view == 'brief':
            from civ_mcp.resource_search import brief
            res = brief(res, search_kind=search_kind, query=query, limit=limit, offset=offset)
        if res["status"] == "unknown":
            from civ_mcp.devtools.commands import public_report_retry_command
            res.update(section=section, submitted=False, next_command=public_report_retry_command(**params, view=view))
        return query_result(res)
    return await _logged(ctx, "get_public_report", params | {"include_rules": include_rules, "view": view}, run)


@_tool("get_game_overview")
async def get_game_overview(ctx: Context) -> str:
    gs = _get_game(ctx)
    async def _run():
        await gs.get_game_identity(); ov = await gs.get_game_overview(); text = nr.narrate_overview(ov)
        if (go := await gs.check_game_over()) is not None:
            text += f"\n\nGAME OVER: {'DEFEAT' if go.is_defeat else 'VICTORY'} — {go.winner_name}, {go.victory_type}"
        return ResultText(text, kind="query", status="observed", data={"turn": ov.turn})
    return await _logged(ctx, "get_game_overview", {}, _run)


@_tool("get_world_congress")
async def get_world_congress(ctx: Context) -> str:
    gs = _get_game(ctx)
    async def _run():
        status = await gs.get_world_congress()
        report = nr.narrate_world_congress(status)
        # Voting can itself block turn resolution. Its review belongs to the same request.
        if gs.turn_pending is True and not status.is_in_session and status.local_request not in ("CONTINUE_REQUESTED", "FINISHED"):
            return _provisional_report("get_world_congress", {}, report)
        return report
    return await _logged(ctx, "get_world_congress", {}, _run)


@_tool("get_units")
async def get_units(ctx: Context) -> str:
    gs, confirmations = _get_game(ctx), []
    async def _run():
        units = await gs.get_units(on_confirmation=confirmations.append)
        unavailable = []
        try: threats = await gs.get_threat_scan()
        except Exception:
            threats = None
            unavailable.append("Visible threats unknown.")
        try: trade_status = await gs.get_trade_routes()
        except Exception:
            trade_status = None
            unavailable.append("Trade route assignments unknown.")
        return "\n".join([nr.narrate_units(units, threats, trade_status), *unavailable])
    return await _logged(ctx, "get_units", {}, _run, confirmations=confirmations)


@_tool("spy_action")
async def spy_action(ctx: Context, unit_id: EntityId, action: str, target_x: int, target_y: int) -> str:
    gs, params = _get_game(ctx), {"unit_id": unit_id, "action": action, "target_x": target_x, "target_y": target_y}
    async def _run():
        if action.lower().startswith("escape:"): return await gs.spy_escape(unit_id, action.split(":", 1)[1].strip().upper())
        if action.lower() == "travel": return await gs.spy_travel(unit_id, target_x, target_y)
        return await gs.spy_mission(unit_id, action.upper(), target_x, target_y)
    return await _logged(ctx, "spy_action", params, _run, validation_error=_validation_msg("spy_action", params, "Error: "))


@_tool("get_cities")
async def get_cities(ctx: Context) -> str:
    gs, confirmations = _get_game(ctx), []
    async def _run():
        obs = await gs.observe_cities(on_confirmation=confirmations.append); cities, distances = obs.value
        if obs.complete: return nr.narrate_cities(cities, distances)
        return _incomplete_query("City list", "city list", "CITY_LIST_INCOMPLETE", obs, nr.narrate_cities(cities, distances) if cities else None, {"observed_city_ids": [c.city_id for c in cities]})
    return await _logged(ctx, "get_cities", {}, _run, confirmations=confirmations)


@_tool("get_city_production")
async def get_city_production(ctx: Context, city_id: EntityId, item_type: Literal['UNIT', 'BUILDING', 'DISTRICT', 'PROJECT'] | None = None,
                              item_name: str | None = None, view: Literal['brief', 'structured'] = 'brief') -> str:
    gs, params = _get_game(ctx), {"city_id": city_id, "item_type": item_type, "item_name": item_name, "view": view}
    async def _run():
        opts = await (gs.list_city_production(city_id, item_type, item_name) if (item_type is not None or item_name is not None) else gs.list_city_production(city_id))
        if view == 'structured':
            return json.dumps(dict(schema_version=1, city_id=city_id, options=[asdict(o) for o in opts],
                                   scope='native current cost/progress/turns; static base cost separate; quotes are observations, not submissions'), ensure_ascii=False, allow_nan=False)
        return nr.narrate_city_production(opts)
    return await _logged(ctx, "get_city_production", params, _run, validation_error=_validation_msg("get_city_production", params, ""))


@_tool("get_map_area")
async def get_map_area(ctx: Context, center_x: int, center_y: int, radius: int = 2) -> str:
    radius = max(1, min(radius, 4))
    return await _logged(ctx, "get_map_area", {"center_x": center_x, "center_y": center_y, "radius": radius},
                         lambda: _narrate(lambda: _get_game(ctx).get_map_area(center_x, center_y, radius), nr.narrate_map))


@_tool("get_global_settle_advisor")
async def get_global_settle_advisor(ctx: Context, limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 20,
                                    offset: Annotated[int, Field(ge=0, strict=True)] = 0, center_x: Annotated[int, Field(strict=True)] | None = None,
                                    center_y: Annotated[int, Field(strict=True)] | None = None, radius: Annotated[int, Field(ge=0, le=20, strict=True)] | None = None) -> str:
    params = dict(limit=limit, offset=offset, center_x=center_x, center_y=center_y, radius=radius)
    async def _run():
        region = {} if all(v is None for v in (center_x, center_y, radius)) else dict(center_x=center_x, center_y=center_y, radius=radius)
        cands = await _get_game(ctx).get_global_settle_scan(**region); page, total = cands[offset:offset + limit], len(cands)
        return json.dumps(dict(
            schema_version=1, total=total, shown=len(page), offset=offset, limit=limit, omitted=total - len(page),
            truncated=offset + len(page) < total, next_offset=offset + len(page) if offset + len(page) < total else None,
            scope=region or 'revealed terrain possibilities; ownership may be unknown',
            scope_note='Current dynamic yields/resources require visibility; incomplete coverage has observed subtotals, not complete yields.',
            order='map scan order; unranked', report=nr.narrate_settle_candidates(page) if page else 'No candidates in this page; inspect total and offset.',
        ), ensure_ascii=False)
    return await _logged(ctx, "get_global_settle_advisor", params, _run)


@_tool("get_empire_resources")
async def get_empire_resources(ctx: Context) -> str:
    async def _run():
        s, o, n, l, known = await _get_game(ctx).get_empire_resources()
        return nr.narrate_empire_resources(s, o, n, l, visibility_known=known)
    return await _logged(ctx, "get_empire_resources", {}, _run)


@_tool("get_notifications")
async def get_notifications(ctx: Context) -> str:
    async def read():
        obs = await _get_game(ctx).observe_notifications()
        return nr.narrate_notifications(obs.value) if obs.complete else _incomplete_query("Notifications", "notifications show", "NOTIFICATIONS_INCOMPLETE", obs, nr.narrate_notifications(obs.value) if obs.value else None)
    return await _logged(ctx, "get_notifications", {}, read)


@_tool("propose_trade")
async def propose_trade(ctx: Context, other_player_id: EntityId, offer_gold: int = 0, offer_gold_per_turn: int = 0,
                        offer_resources: str = "", offer_favor: int = 0, offer_open_borders: bool = False,
                        request_gold: int = 0, request_gold_per_turn: int = 0, request_resources: str = "",
                        request_favor: int = 0, request_open_borders: bool = False, joint_war_target: EntityId | None = None,
                        mode: Literal["test", "send", "send_non_captive"] = "send_non_captive", joint_war_type: int | None = None,
                        offer_captive: EntityId | None = None, request_captive: EntityId | None = None) -> str:
    # Existing ordinary trades still send by default. Schema-filled defaults
    # must never authorize a transfer of a captive.
    if error := _validation_msg("propose_trade", locals(), "Error: "):
        return ResultText(error, kind="action", status="not_submitted", code="INVALID_TOOL_ARGUMENT", data={"submitted": False})
    offer_items = _trade_items(offer_gold, offer_gold_per_turn, offer_resources, offer_favor, offer_open_borders, offer_captive)
    request_items = _trade_items(request_gold, request_gold_per_turn, request_resources, request_favor, request_open_borders, request_captive)
    if joint_war_target is not None:
        request_items.append({"type": "WAR_AGREEMENT", "target": joint_war_target, **({"war_type": joint_war_type} if joint_war_type is not None else {})})
    if not offer_items and not request_items:
        return ResultText("Error: must specify at least one offer or request item", kind="action",
                          status="not_submitted", code="INVALID_TOOL_ARGUMENT",
                          data={"submitted": False, "next_command": f"trade options {other_player_id}"})
    gs, tool = _get_game(ctx), "test_trade" if mode == "test" else "propose_trade"
    return await _logged(ctx, tool, {"other_player_id": other_player_id, "offer_items": offer_items, "request_items": request_items},
                         lambda: (gs.test_trade if mode == "test" else gs.propose_trade)(other_player_id, offer_items, request_items))


@_tool("set_policies")
async def set_policies(ctx: Context, assignments: str) -> str:
    parsed, error = {}, None
    try:
        parsed = parse_policy_assignments(assignments)
    except ValueError as exc:
        error = f"Error: {exc}"
    return await _logged(ctx, "set_policies", {"assignments": assignments}, lambda: _get_game(ctx).set_policies(parsed), validation_error=error)


@_tool("send_diplomatic_action")
async def send_diplomatic_action(ctx: Context, other_player_id: EntityId, action: str) -> str:
    return await _logged(ctx, "propose_trade" if action.upper() == "OPEN_BORDERS" else "send_diplomatic_action",
                         {"other_player_id": other_player_id, "action": action}, lambda: _get_game(ctx).send_diplomatic_action(other_player_id, action))


@_tool("city_action")
async def city_action(ctx: Context, city_id: EntityId, action: str, target_x: Optional[int] = None, target_y: Optional[int] = None) -> str:
    if (err := _validation_msg("city_action", {"action": action, "target_x": target_x, "target_y": target_y}, "Error: ")):
        return ResultText(err, kind="action", status="not_submitted", code="INVALID_TOOL_ARGUMENT")
    gs = _get_game(ctx)
    if action == "attack": return await _logged(ctx, "city_attack", {"city_id": city_id, "x": target_x, "y": target_y}, lambda: gs.city_attack(city_id, target_x, target_y))
    if action in {"keep", "reject", "raze", "liberate_founder", "liberate_previous"}:
        return await _logged(ctx, "resolve_city_capture", {"city_id": city_id, "action": action}, lambda: gs.resolve_city_capture(city_id, action))
    return f"Error: Unknown city action '{action}'. Available: attack, keep, reject, raze, liberate_founder, liberate_previous"


_UNIT_SIMPLE_ACTIONS = {
    "cancel_move": "cancel_unit_move", "cancel_explore": "cancel_explore", "pillage": "pillage_unit", "pillage_route": "pillage_route", "excavate": "excavate_unit", "fortify": "fortify_unit",
    "skip": "skip_unit", "found_city": "found_city", "repair": "repair_improvement", "remove_improvement": "remove_improvement",
    "remove_feature": "remove_feature", "build_route": "build_route", "automate": "automate_explore", "heal": "heal_unit",
    "alert": "alert_unit", "sleep": "sleep_unit", "wake": "wake_unit", "delete": "delete_unit", "activate": "activate_great_person",
    "repair_route": "repair_route", "clear_contamination": "clear_contamination",
    "harvest_resource": "harvest_resource", "plant_forest": "plant_forest", "wonder_production": "wonder_production",
    "district_production": "district_production", "building_production": "building_production",
    "sacrifice_charges": "sacrifice_builder_charges", "remove_heresy": "remove_heresy", "launch_inquisition": "launch_inquisition",
    "condemn_heretic": "condemn_heretic", "concert": "concert", "evangelize_belief": "evangelize_belief", "convert_barbarians": "convert_barbarians", "religious_heal": "religious_heal", "designate_park": "designate_park",
}
_UNIT_XY_ACTIONS = {"sacrifice_to_gdr": "sacrifice_to_gdr", "crippled_gdr_melee": "crippled_gdr_melee",
                    "move": "move_unit", "rebase": "rebase_unit", "coastal_raid": "coastal_raid_unit", "air_pillage": "air_pillage", "attack": "attack_unit", "immortal_melee": "immortal_melee", "trade_route": "make_trade_route",
                    "priority_target": "priority_target", "religious_attack": "religious_attack", "teleport": "teleport_to_city"}


@_tool("unit_action")
async def unit_action(ctx: Context, unit_id: EntityId, action: str, target_x: Optional[int] = None,
                      target_y: Optional[int] = None, improvement: Optional[str] = None) -> str:
    """Unit action (remove_heresy, religious_attack, concert, evangelize_belief, convert_barbarians for Apostles with Heathen Conversion, designate_park on the current tile, priority_target for Spec Ops against visible support). Use get_air_targets before airlift, paradrop,
    move_jump, deploy, air_patrol, return_to_base or rebase. Supply the full unit ID and both target coordinates. Explicit nuclear_strike and thermonuclear_strike require a visible target and consume a device. religious_heal spends one Guru charge on self and adjacent friendly religious units. heal orders rest. For coastal_raid use x/y from get_coastal_raid_targets. For optional modes inspect get_mode_actions.
    soothsayer_sacrifice consumes the eligible friendly combat unit on the adjacent target tile. Persian Immortals shoot with attack and engage in melee with immortal_melee.

    In Red Death, sacrifice_to_gdr consumes unit_id for the friendly damaged
    robot on the specified tile. Use crippled_gdr_melee for a melee assault
    with that robot and attack for a ranged strike.
    """
    gs = _get_game(ctx)
    params = {"unit_id": unit_id, "action": action, **({"target_x": target_x} if target_x is not None else {}),
              **({"target_y": target_y} if target_y is not None else {}), **({"improvement": improvement} if improvement else {})}

    async def _run():
        uid, act = unit_id % 65536, action.lower()
        if act in AIR_ACTIONS: return await gs.air_action(unit_id, act, target_x, target_y)
        if act in MODE_ACTIONS: return await gs.mode_action(unit_id, act, target_x, target_y)
        if (getattr(gs, "pending_action_tool", None) != "unit_action"
                and act not in {"move", "rebase", "coastal_raid", "air_pillage", "attack", "priority_target", "immortal_melee", "found_city", "cancel_move", "cancel_explore", "pillage", "pillage_route", "sacrifice_charges", "delete"}
                and (getattr(gs, "pending_action_entity", None) == ("unit", uid) or getattr(gs, "pending_action_kind", None) in ("pillage", "contribution"))):
            conf = await gs.confirm_pending_action()
            if gs.pending_action_entity == ("unit", uid) or getattr(gs, "pending_action_kind", None) in ("pillage", "contribution"): return conf
        if act in WMD_TYPES: return await gs.wmd_strike(unit_id, act, target_x, target_y)
        if act in SCENARIO_COMMANDS: return await gs.scenario_unit_action(unit_id, act, target_x, target_y)
        if act in _UNIT_SIMPLE_ACTIONS: return await getattr(gs, _UNIT_SIMPLE_ACTIONS[act])(unit_id)
        if act in _UNIT_XY_ACTIONS: return await getattr(gs, _UNIT_XY_ACTIONS[act])(unit_id, target_x, target_y)
        if act == "improve": return await (gs.improve_tile(unit_id, improvement, target_x=target_x, target_y=target_y) if target_x is not None else gs.improve_tile(unit_id, improvement))
        if act == "spread_religion": return await (gs.spread_religion(unit_id) if target_x is None and target_y is None else gs.spread_religion(unit_id, target_x, target_y))
        return f"Error: Unknown action '{action}'. Valid: {', '.join(sorted(UNIT_ACTIONS))}"

    return await _logged(ctx, "unit_action", params, _run, validation_error=_validation_msg("unit_action", params, "Error: "))


@_tool("set_research")
async def set_research(ctx: Context, tech_or_civic: str, category: str = "tech") -> str:
    gs = _get_game(ctx)
    params = {"tech_or_civic": tech_or_civic, "category": category}
    return await _logged(ctx, "set_research", params,
                         lambda: gs.set_civic(tech_or_civic) if category.lower() == "civic" else gs.set_research(tech_or_civic),
                         validation_error=_validation_msg("set_research", params, "Error: "))


@_tool("get_gp_advisor")
async def get_gp_advisor(ctx: Context, unit_index: EntityId) -> str:
    async def _run():
        res = await _get_game(ctx).get_gp_advisor(unit_index)
        if isinstance(res, str): return f"Error: {res}"
        return "Could not get GP advisor info. Is this a Great Person unit?" if res is None else nr.narrate_gp_advisor(res)
    return await _logged(ctx, "get_gp_advisor", {"unit": unit_index}, _run)


@_tool("load_save_from_menu")
async def load_save_from_menu(ctx: Context, save_name: str | None = None) -> str:
    if not save_name: return "Error: Provide an explicit confirmed checkpoint save_name; autosave guessing is disabled."
    return await _logged(ctx, "load_save_from_menu", {"save_name": save_name}, lambda: _get_game(ctx).load_game_save(save_name))


async def _narrate(query_fn: Callable[[], Awaitable[Any]], narrate_fn: Callable[..., str]) -> str: return narrate_fn(await query_fn())


def _same_json(left, right) -> bool:
    # Python equality alone merges true, 1 and 1.0, and both signs of zero.
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return list(left) == list(right) and all(_same_json(left[k], right[k]) for k in left)
    if type(left) is list:
        return len(left) == len(right) and all(_same_json(a, b) for a, b in zip(left, right))
    if type(left) is float:
        return left.hex() == right.hex()
    return left == right


def _valid_call(frame, line: str) -> bool:
    from mcp import types

    if (frame.get("jsonrpc") != "2.0" or type(frame.get("id")) not in (int, str)
            or "result" in frame or "error" in frame):
        return False
    params = frame.get("params")
    if type(params) is not dict or type(params.get("name")) is not str or not params["name"]:
        return False
    args = params.get("arguments", {})
    meta = params.get("_meta", {})
    key = "civ6/requestId"
    if type(args) is not dict or type(meta) is not dict or (key in meta and not is_hex32(meta[key])):
        return False
    if type(params.get("meta")) is dict and key in params["meta"]:
        return False
    # Mirror stdio_server and BaseSession before yielding the original line.
    # In particular, exclude_none and the SDK's arguments-or-{} fallback must
    # never turn a malformed write into a valid one.
    try:
        rpc = types.JSONRPCMessage.model_validate_json(line).root
        if not isinstance(rpc, types.JSONRPCRequest):
            return False
        request = types.ClientRequest.model_validate(rpc.model_dump(by_alias=True, mode="json", exclude_none=True)).root
        return (isinstance(request, types.CallToolRequest)
                and _same_json(frame["id"], rpc.id)
                and _same_json(params["name"], request.params.name)
                and _same_json(args, request.params.arguments or {})
                and _same_json(meta.get(key), getattr(request.params.meta, key, None)))
    except (ValueError, RecursionError, OverflowError):
        return False


async def _checked_lines(source, output) -> AsyncIterator[str]:
    async for raw in source:
        try:
            if not raw.endswith(b"\n"):
                raise ValueError("Incomplete stdio frame")
            line = raw.decode("utf-8")
            frame = loads_strict(line)
        except ValueError:
            await output.write('{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}\n')
            await output.flush()
            continue
        if type(frame) is dict and frame.get("method") == "tools/call" and not _valid_call(frame, line):
            rid = frame.get("id")
            error = {"jsonrpc": "2.0", "id": rid if type(rid) in (int, str) else None,
                     "error": {"code": -32600, "message": "Invalid Request"}}
            await output.write(json.dumps(error) + "\n")
            await output.flush()
            continue
        yield line


async def run_stdio() -> None:
    import anyio
    from mcp.server.stdio import stdio_server

    # Bad frames and normal SDK replies share a single binary writer. Keep
    # full UTF-8 frames together, regardless of the Windows console code page.
    class Output:
        def __init__(self):
            self.stream = anyio.wrap_file(sys.stdout.buffer)
            self.lock = asyncio.Lock()

        async def write(self, text):
            async with self.lock:
                await self.stream.write(text.encode("utf-8"))

        async def flush(self):
            async with self.lock:
                await self.stream.flush()

    output = Output()
    lines = _checked_lines(anyio.wrap_file(sys.stdin.buffer), output)
    async with stdio_server(stdin=lines, stdout=output) as (reader, writer):
        service = mcp._mcp_server
        await service.run(reader, writer, service.create_initialization_options())


def main():
    import signal
    logging.basicConfig(level=logging.INFO)
    if hasattr(signal, "SIGTERM"): signal.signal(signal.SIGTERM, lambda sig, frame: os.kill(os.getpid(), signal.SIGINT))
    if os.environ.get("CIV_MCP_DISABLE_LUA"): mcp._tool_manager.remove_tool("run_lua")
    asyncio.run(run_stdio())
