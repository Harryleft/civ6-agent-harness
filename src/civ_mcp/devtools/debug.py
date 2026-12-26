from __future__ import annotations

import asyncio, json, os, re, shlex, signal, sys, threading, time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Callable, TextIO
from uuid import uuid4

from civ_mcp._runtime_helpers import dumps_json, is_hex32, is_int, loads_strict
from civ_mcp.devtools.commands import GROUPS, HelpRequested, domain_parser, parse_command
from civ_mcp.devtools.evidence import CommandError, Evidence, now
from civ_mcp.devtools.knowledge import check_interpreter
from civ_mcp.operations import OFFLINE_TOOLS, OPERATIONS, checked_batch, operation, trade_items, wire_issues
from civ_mcp.results import command_disposition, explicit_outcome, government_started, result_error as tool_error
from civ_mcp.runtime_journal import valid_confirmations, valid_delivery

STATES = {"overview": "get_game_overview", "units": "get_units", "cities": "get_cities", "turn": "get_turn_status", "snapshot": "get_game_snapshot", "decision": "get_decision_context"}
_PENDING_OWNERS = {"action", "turn", "diplomacy", "congress", "save", "replacement", "popup", "handoff"}
_HOTSEAT_TOOLS = {"begin_hotseat_turn", "end_hotseat_turn", "hotseat_actions"}
HELP = {
    "overview": {"description": "Choose a named command topic; help TOPIC COMMAND or TOPIC COMMAND --help reads its local arguments/boundaries. tools/call are protocol diagnostics only.", "topics": ["tools", "pending", "state", *GROUPS, "verify", "timing", "call", "quit"], "usage": "help [TOPIC [COMMAND]]", "output": "One JSON object per line; prompts use stderr."},
    "tools": {"usage": "tools [NAME]", "description": "Protocol diagnostics: list internal names, or inspect one tool's inputSchema and annotations. Normal gameplay uses named commands.", "examples": ["tools", "tools get_runtime_status"]},
    "pending": {"usage": "pending [--probe JOURNAL_ID | --ack RECEIPT_ID]", "description": "Read live and recovered requests. Acknowledge an exact stored result without game I/O."},
    "state": {"usage": "state overview|units|cities|turn|snapshot|decision", "aliases": STATES, "description": "Query current game state through MCP. These queries are unavailable in --offline mode."},
    "verify": {"usage": "verify state", "description": "Run a bounded live read-only snapshot check in this same MCP session; no game mutations or retries."},
    "timing": {"usage": "timing export", "description": "Refresh local timing snapshots for preceding commands; no game I/O."},
    "call": {"usage": "call [--dry-run] TOOL [JSON_OBJECT]", "description": "Protocol compatibility diagnostics only; normal gameplay uses named commands. Validate against tools TOOL inputSchema, then explicitly send once.", "dry_run": "Returns a schema-checked plan without sending the target tool or reading game state. Does not check gameplay prerequisites or confirm pending.", "examples": ['call get_runtime_status {}', 'call --dry-run get_units {}'], "json_input": "One strict JSON object; default {}. No shell expansion. Feed one command per line through stdin to compose scripts."},
    "quit": {"usage": "quit [--abandon] [--dry-run]", "description": "Normal quit refuses pending/unknown context. --abandon is the explicit escape: it closes the session, records the lost context and never retires or replays the game-side request.", "dry_run": "Shows whether exit would lose unresolved context; retains the session.", "examples": ["quit --abandon --dry-run", "quit"]},
}

def _command_help(line: str) -> str:
    words = line.split(maxsplit=2)
    if words and words[0] in GROUPS:
        return f"help {words[0]} {words[1]}" if len(words) > 1 and re.fullmatch(r"[a-z][a-z-]*", words[1]) else f"help {words[0]}"
    return "help state" if words and words[0] == "state" else "help"

class ObservedRead:
    def __init__(self, stream, closed: asyncio.Event): self.stream, self.closed = stream, closed
    async def __aenter__(self): await self.stream.__aenter__(); return self
    async def __aexit__(self, *args): return await self.stream.__aexit__(*args)
    def __aiter__(self): return self
    async def __anext__(self):
        import anyio
        try: return await self.stream.receive()
        except (anyio.EndOfStream, anyio.ClosedResourceError, anyio.BrokenResourceError): self.closed.set(); raise StopAsyncIteration

async def next_line(source: TextIO, closed: asyncio.Event, interrupted: threading.Event | None = None) -> str:
    reading, disconnected = asyncio.create_task(readline(source, interrupted)), asyncio.create_task(closed.wait())
    try:
        done, _ = await asyncio.wait({reading, disconnected}, return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done: raise CommandError("MCP_CLOSED", "MCP process/pipe closed; context cannot be resumed automatically", "FAIL")
        return reading.result()
    finally:
        reading.cancel(); disconnected.cancel(); await asyncio.gather(reading, disconnected, return_exceptions=True)

async def readline(source: TextIO, interrupted: threading.Event | None = None) -> str:
    loop, future = asyncio.get_running_loop(), asyncio.get_running_loop().create_future()
    def read():
        value, error = None, None
        try:
            while True:
                try: value = source.readline()
                except InterruptedError: continue
                if signalled := (interrupted is not None and interrupted.is_set()): interrupted.clear()
                if not (value == "" and source.isatty() and signalled): break
        except Exception as exc: error = exc
        try: loop.call_soon_threadsafe(lambda: None if future.done() else (future.set_exception(error) if error else future.set_result(value)))
        except RuntimeError: pass
    threading.Thread(target=read, daemon=True, name="civ6-debug-input").start(); return await future

def strict_json(value: str) -> dict:
    try:
        if not isinstance(result := loads_strict(value), dict):
            raise ValueError("Arguments must be a JSON object")
        return result
    except ValueError as exc: raise CommandError("INVALID_JSON", str(exc)) from exc

def compact_result(result: dict) -> dict:
    content, structured = result.get("content", []), result.get("structuredContent")
    if len(content) == 1 and content[0].get("type") == "text" and isinstance(structured, dict) and structured.get("result") == content[0].get("text"):
        remaining = {k: v for k, v in structured.items() if k != "result"}
        compact = {k: v for k, v in result.items() if k != "structuredContent"}
        if remaining: compact["structuredContent"] = remaining
        return compact
    return result

def _matches_action_confirmation(receipt, request_id) -> bool:
    if not isinstance(request_id, str) or not request_id or not isinstance(receipt, dict): return False
    facts = receipt.get("data")
    return (receipt.get("kind") == "action" and (receipt.get("status") == "confirmed" or government_started(receipt)) and isinstance(facts, dict)
            and facts.get("request_id") == request_id and (facts.get("submitted") is True or (facts.get("submitted") is False and facts.get("noop") is True)))

def _matches_query_delivery(stored, unknown: dict, session_id: str, confirmation: dict) -> bool:
    if (not valid_delivery(stored) or stored["tool"] != unknown["tool"]
            or stored.get("checkpoint_recovery") is not False or stored.get("retirement_reason") is not None):
        return False
    action_id, number = unknown["action_request_id"], unknown.get("journal_id")
    rows = [row for row in stored["requests"] if row.get("action_request_id") == action_id]
    if (not is_int(number, 1) or len(rows) != 1 or rows[0]["journal_id"] != number
            or rows[0].get("session_id") != session_id):
        return False
    outcome = explicit_outcome({"structuredContent": stored})
    if not outcome or outcome["kind"] != "query": return False
    nested = outcome["data"].get("action_confirmation")
    # Python equality would let True impersonate 1 in the stored evidence.
    return dumps_json(nested, sort_keys=True) == dumps_json(confirmation, sort_keys=True)


def _owns_client_request(row: dict, token: str) -> bool:
    confs = row.get("confirmation_client_request_ids", [])
    return row.get("client_request_id") == token or (isinstance(confs, list) and token in confs)

def _journal_intent(tool: str, supplied: dict, schema: dict) -> tuple[str, dict]:
    # Compare the public request with the *logged* arguments. The business
    # method can use different names, parsed values and implicit defaults.
    args = {k: field["default"] for k, field in schema["properties"].items() if "default" in field}
    args.update(supplied)
    if tool == "unit_action":
        args = {k: v for k, v in args.items() if v is not None and (k != "improvement" or v)}
    elif tool == "city_action":
        if args["action"] == "attack":
            return "city_attack", {"city_id": args["city_id"], "x": args["target_x"], "y": args["target_y"]}
        return "resolve_city_capture", {"city_id": args["city_id"], "action": args["action"]}
    elif tool == "send_diplomatic_action" and args["action"].upper() == "OPEN_BORDERS":
        return "propose_trade", args
    elif tool == "propose_trade":
        def items(side):
            return trade_items(*(args[f"{side}_{key}"] for key in ("gold", "gold_per_turn", "resources", "favor", "open_borders")), captive=args.get(f"{side}_captive"))
        offer, request = items("offer"), items("request")
        if args["joint_war_target"] is not None:
            war = {"type": "WAR_AGREEMENT", "target": args["joint_war_target"]}
            if args["joint_war_type"] is not None: war["war_type"] = args["joint_war_type"]
            request.append(war)
        return ("test_trade" if args["mode"] == "test" else tool,
                {"other_player_id": args["other_player_id"], "offer_items": offer, "request_items": request})
    elif tool in {"recruit_great_person", "reject_great_person", "patronize_great_person"}:
        args = {"id": args["individual_id"], **({"yield": args["yield_type"]} if tool == "patronize_great_person" else {})}
    elif tool == "load_game_save" or (tool == "set_city_production" and args["target_x"] is None and args["target_y"] is None):
        args = {k: v for k, v in args.items() if v is not None}
    elif tool == "run_lua":
        # Arbitrary developer code is deliberately absent from the journal.
        args = {"context": args["context"]}
    return tool, args


def _matches_write_delivery(receipt, unknown: dict, session_id: str, schema: dict) -> bool:
    token = unknown.get("client_request_id")
    if not is_hex32(token) or not valid_delivery(receipt): return False
    rows = receipt["requests"]
    if not all(valid_confirmations(row) for row in rows): return False
    originals = [r for r in rows if _owns_client_request(r, token)]
    if len(originals) != 1 or originals[0].get("session_id") != session_id: return False
    orig = originals[0]
    try:
        route, args = _journal_intent(unknown["tool"], unknown["arguments"], schema)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    stored = orig.get("arguments")
    if route != orig.get("tool") or not isinstance(stored, dict): return False
    if token != orig.get("client_request_id"):
        if route not in {"purchase_item", "purchase_tile", "purchase_district"}: return False
        if route == "purchase_item":
            # A repeat confirmation uses the original purchase's spelling.
            args, stored = ({k: v.upper() if isinstance(v, str) else v for k, v in a.items()} for a in (args, stored))
    if dumps_json(args, sort_keys=True) != dumps_json(stored, sort_keys=True): return False
    if route not in {"restart_run", "restart_and_load"} and (
            receipt.get("retirement_reason") is not None or receipt.get("checkpoint_recovery", False) is not False):
        return False
    if (outcome := explicit_outcome({"structuredContent": {"outcome": receipt.get("outcome")}})) is None: return False
    action_id = orig.get("action_request_id")
    if action_id is not None and not is_hex32(action_id): return False
    if receipt.get("tool") == orig.get("tool") and receipt["journal_id"] == orig["journal_id"]:
        if outcome["kind"] != "action": return False
        if token != orig.get("client_request_id"): return outcome["code"] is None and _matches_action_confirmation(outcome, action_id)
        if outcome["status"] == "not_submitted":
            return (outcome["data"].get("submitted", False) is False
                    and receipt.get("retirement_reason") is None and not receipt.get("checkpoint_recovery"))
        if receipt["tool"] in {"restart_run", "restart_and_load"}:
            checkpoint = receipt["tool"] == "restart_and_load"
            reason = "verified_checkpoint" if checkpoint else "abandoned_run"
            flag = "checkpoint_verified" if checkpoint else "run_restarted"
            if (receipt.get("retirement_reason") != reason or receipt.get("checkpoint_recovery") is not checkpoint
                    or outcome["data"].get(flag) is not True):
                return False
        if action_id and "request_id" in outcome["data"] and outcome["data"]["request_id"] != action_id: return False
        if government_started(outcome):
            return route == "change_government" and outcome["data"]["target"] == args.get("government_type")
        return outcome["status"] == "confirmed" and outcome["code"] is None
    conf = explicit_outcome({"structuredContent": {"outcome": outcome["data"].get("action_confirmation")}})
    if conf and government_started(conf) and (route != "change_government" or conf["data"]["target"] != args.get("government_type")):
        return False
    return receipt.get("tool") in {"get_units", "get_cities"} and receipt.get("checkpoint_recovery") is False and outcome["kind"] == "query" and conf is not None and conf["code"] is None and _matches_action_confirmation(conf, action_id)

@contextmanager
def keep_session_on_interrupt():
    previous, interrupted = signal.getsignal(signal.SIGINT), threading.Event()
    def interrupt(signum, frame): interrupted.set(); print("\nSession retained; the current request continues. Use pending or quit when it returns.", file=sys.stderr, flush=True)
    signal.signal(signal.SIGINT, interrupt)
    try: yield interrupted
    finally: signal.signal(signal.SIGINT, previous)

class DebugSession:
    def __init__(self, client, evidence: Evidence, state: dict, emit: Callable[[dict], None], offline: bool,
                 *, developer: bool = False, shared_pending_path: Path | None = None, compact: bool = False):
        self.client, self.evidence, self.state, self.emit = client, evidence, state, emit
        self.offline, self.developer, self.compact, self.shared_pending_path = offline, developer, compact, shared_pending_path
        self.sequence, self.tools, self.identity = 0, {}, None
        self.transport_unknown = self.saved_write_delivery = self.saved_query_delivery = self.command_events = None
        self.identity_lost = False
        from civ_mcp.devtools.decision_display import DecisionDisplay
        from civ_mcp.spy_lifecycle import SpyTimeline
        self.spy_timeline = SpyTimeline()
        from civ_mcp.devtools.turn_timing import TurnTiming
        self.timing, self.decision_display = TurnTiming(), DecisionDisplay(evidence.summary["run_id"])

    def _evidence_error(self, name: str, error: OSError) -> dict:
        issue, count = {"file": name, "error": str(error)}, self.state.get("evidence_write_failures", 0)
        self.state.update(evidence_write_failures=count + 1, last_evidence_error=issue)
        if count == 0: print(f"Evidence write failed for {name}: {error}", file=sys.stderr)
        return issue

    def _record_receipt(self, name: str, value: dict) -> dict | None:
        try: self.evidence.json(name, value); return None
        except OSError as error: return self._evidence_error(name + ".json", error)

    def _append_jsonl(self, filename: str, obj: dict) -> None:
        with (self.evidence.path / filename).open("a", encoding="utf-8") as stream: stream.write(dumps_json(obj) + "\n")

    def _clear_transport_unknown(self) -> None: self.transport_unknown = self.saved_write_delivery = self.saved_query_delivery = None; self.state.pop("transport_unknown", None)
    def _has_bound_transport(self) -> bool: return bool(self.transport_unknown and (self.transport_unknown.get("client_request_id") or self.transport_unknown.get("abandonment")))

    def event(self, event: str, **data) -> dict:
        if event in {"command_blocked", "tool_outcome_unknown"}: self.decision_display.invalidate("command_unconfirmed")
        self.sequence += 1
        value = {"event": event, "sequence": self.sequence, "run_id": self.evidence.summary["run_id"], "timestamp": now(), **data}
        if self.command_events is not None: self.command_events.append(value)
        try: self._append_jsonl("debug.jsonl", value)
        except OSError as error: value["event_log_error"] = self._evidence_error("debug.jsonl", error)
        self.emit(value); return value

    async def runtime(self) -> dict:
        try: result = await self.client.call_tool("get_runtime_status", {})
        except Exception as exc: raise CommandError("RUNTIME_STATUS_UNAVAILABLE", f"Runtime identity and pending could not be verified ({exc}).", hint="Run pending again in this session once the Runtime responds. Keep any original uncertain write.") from exc
        value = strict_json("\n".join(item.text for item in result.content if item.type == "text"))
        def require(cond: bool, msg: str):
            if not cond: raise CommandError("RUNTIME_STATUS_INVALID", msg)
        require(not result.isError and is_int(value.get("schema_version"), 1, 1) and value.get("scope") == "server_memory", "Server did not return its Runtime status envelope")
        sid, pid = value.get("session_id"), value.get("process_id")
        known_sid, known_pid = isinstance(sid, str) and bool(sid.strip()), is_int(pid, 1)
        if self.identity is not None and ((known_sid and sid != self.identity[0]) or (known_pid and pid != self.identity[1])): self.identity_lost = True
        if self.identity_lost: self.decision_display.invalidate("owner_changed"); raise CommandError("SESSION_CHANGED", "Original server identity was lost; do not continue game commands")
        flags, reqs = value.get("pending"), value.get("pending_requests", [])
        require(type(value.get("connected")) is bool and known_sid and known_pid and isinstance(flags, dict) and set(flags) == _PENDING_OWNERS and all(type(f) is bool for f in flags.values()) and type(value.get("has_pending")) is bool and value["has_pending"] == any(flags.values()), "Server did not return complete pending facts")
        require(isinstance(reqs, list) and all(isinstance(r, dict) and isinstance(r.get("owner"), str) and isinstance(r.get("next_command"), str) and r["next_command"].strip() and "submitted" in r and (r["submitted"] is None or type(r["submitted"]) is bool) for r in reqs), "Server returned malformed pending recovery instructions")
        owners = [r["owner"] for r in reqs]
        require(len(set(owners)) == len(owners) and set(owners) == {o for o, a in flags.items() if a}, "Pending flags do not match the original request owners")
        rec = value.get("crash_recovery")
        require(rec is None or (isinstance(rec, dict) and rec.get("status") in {"pending", "settled", "unavailable"} and isinstance(rec.get("next_command"), str)), "Server returned malformed crash recovery facts")
        if self.identity is None: self.identity = (sid, pid)
        if self.shared_pending_path is not None:
            try:
                shared = json.loads(self.shared_pending_path.read_text(encoding="utf-8"))
                if not isinstance(shared, dict) or not shared: raise ValueError("Expected a nonempty hotseat request")
            except FileNotFoundError: shared = None
            except (OSError, ValueError) as exc: raise CommandError("HOTSEAT_PENDING_UNKNOWN", f"Shared pending is unreadable: {exc}") from exc
            value["shared_pending"] = shared
        self.state["runtime"] = value
        if self.transport_unknown: self.decision_display.invalidate("transport_unknown")
        self._record_receipt("runtime-status", value); return value

    async def start(self):
        tools = await self.client.list_tools(); self.evidence.json("debug-tools", tools.model_dump(mode="json"))
        self.tools = {t.name: t for t in tools.tools if self.developer or t.name != "run_lua"}
        if "get_runtime_status" not in self.tools: raise CommandError("RUNTIME_STATUS_MISSING", "Reload the current server code before debugging")
        self.event("session_ready", runtime=await self.runtime(), offline=self.offline, compact=self.compact, help="help [TOPIC [COMMAND]]")

    async def acknowledge_runtime_result(self, receipt_id: int):
        hint = "Run pending to inspect the retained receipt before any new write."
        try: result = await self.client.call_tool("ack_runtime_result", {"receipt_id": receipt_id})
        except Exception as exc: raise CommandError("RUNTIME_ACK_FAILED", "The Runtime delivery acknowledgement was interrupted", hint=hint) from exc
        outcome = explicit_outcome(result.model_dump(mode="json"))
        if (result.isError or not outcome or outcome["kind"] != "query" or outcome["status"] != "observed"
                or outcome["code"] is not None or not is_int(outcome["data"].get("acknowledged"), 1)
                or outcome["data"]["acknowledged"] != receipt_id):
            raise CommandError("RUNTIME_ACK_FAILED", "Runtime did not acknowledge the exact stored result", hint=hint)

    async def recover_write_delivery(self, runtime: dict) -> dict | None:
        if runtime.get("supports_client_request_id") is not True or "crash_recovery" not in runtime: return None
        recovery, proof = runtime["crash_recovery"], self.saved_write_delivery
        if recovery and recovery["status"] == "settled":
            receipt = recovery.get("receipt")
            abandonment = self.transport_unknown.get("abandonment")
            original = abandonment or self.transport_unknown
            if not _matches_write_delivery(receipt, original, runtime["session_id"], self.tools[original["tool"]].inputSchema): return None
            proof = {"lost_write": dict(self.transport_unknown), "runtime_receipt": receipt}
            if abandonment and receipt["outcome"]["status"] == "not_submitted":
                proof["restart_refused"] = True
            if self._record_receipt("transport-recovered", proof) is not None: raise CommandError("EVIDENCE_UNAVAILABLE", "Could not save the original write result. Run pending.")
            self.saved_write_delivery = proof; await self.acknowledge_runtime_result(receipt["journal_id"])
        elif proof is None or (recovery and recovery["status"] != "pending"): return None
        if proof.get("restart_refused"):
            self.transport_unknown.pop("abandonment", None)
            self.saved_write_delivery = None
            return proof
        if recovery and recovery["status"] == "pending": return None
        self._clear_transport_unknown(); return proof

    async def _recover_query(self, runtime: dict) -> tuple[dict | None, dict | None]:
        unknown, confirmation = self.transport_unknown, runtime.get("last_action_confirmation")
        action_id = unknown.get("action_request_id")
        if (not is_hex32(action_id) or not _matches_action_confirmation(confirmation, action_id)
                or explicit_outcome({"structuredContent": {"outcome": confirmation}}) is None
                or confirmation["code"] is not None):
            return None, None
        proof = {"lost_query": unknown, "action_confirmation": confirmation}
        recovery = runtime.get("crash_recovery")
        if recovery is not None:
            stored = recovery.get("receipt")
            if (recovery["status"] != "settled" or unknown["tool"] not in {"get_units", "get_cities"}
                    or not _matches_query_delivery(stored, unknown, runtime["session_id"], confirmation)):
                return None, None
            proof["runtime_receipt"] = stored
        elif unknown.get("journal_id") is not None:
            # ACK can commit before its reply is lost. Only a proof saved
            # before that attempt allows a now empty queue to resolve it.
            if self.saved_query_delivery is None: return None, None
            proof = self.saved_query_delivery
        if (error := self._record_receipt("transport-recovered", proof)) is not None:
            return None, error
        if recovery is not None:
            self.saved_query_delivery = proof
            await self.acknowledge_runtime_result(stored["journal_id"])
        self._clear_transport_unknown()
        return proof, None

    def _validate_call(self, tool: str, arguments: dict, help_command: str) -> None:
        if tool == "run_lua" and not self.developer: raise CommandError("DEVELOPER_MODE_REQUIRED", "Arbitrary Lua is unavailable in gameplay sessions", hint="Use named gameplay commands. Only an explicitly authorized diagnostic session starts with civ6 debug --developer.")
        if tool in _HOTSEAT_TOOLS and tool not in self.tools: raise CommandError("HOTSEAT_MODE_REQUIRED", "Native hotseat commands require the dedicated controller", hint="Use the authorized existing run with civ6 debug --hotseat-seat N --hotseat-run DIR; normal turn end cannot hand off a human seat.")
        if tool not in self.tools: raise CommandError("UNKNOWN_TOOL", f"Unknown tool: {tool}; use tools")
        issues = wire_issues(tool, arguments, self.tools[tool].inputSchema)
        if not issues and tool == "hotseat_actions":
            try:
                checked_batch(arguments.get("actions_json"), {k: t.inputSchema for k, t in self.tools.items()})
            except ValueError as exc:
                issues = [{"path": ["actions_json"], "rule": "batch", "message": str(exc)}]
        if issues:
            raise CommandError("INVALID_TOOL_ARGUMENT", f"{tool}: {issues[0]['message']}", details={"tool": tool, "issues": issues}, hint=f"No game action was submitted. Run {help_command}; correct the fields in details.issues and preview again.")

    def _record_unknown(self, tool: str, arguments: dict, request: dict, binding: dict, readonly: bool, cap, runtime: dict, exc: Exception) -> None:
        unknown = {"tool": tool, "arguments": arguments, "request_sequence": request["sequence"], **binding, "error": f"{type(exc).__name__}: {exc}"}
        # The foreground CLI serializes calls. Entity lists can confirm only
        # an action already owned at dispatch. Without one, waiting for an
        # action receipt would lock the session forever after a lost read.
        pure_list = (tool in {"get_units", "get_cities"} and runtime["pending"]["action"] is False
                     and not runtime.get("shared_pending"))
        if readonly and (not cap.may_confirm_pending or pure_list):
            self.event("tool_outcome_unknown", request=request["sequence"], **unknown, status="query_unavailable", submitted=False, next_command="pending", hint="The query reply was lost. No game action was submitted or confirmed. Run pending in this session to check the same Runtime before continuing.")
            return
        if readonly:
            owner = next((r for r in runtime.get("pending_requests", []) if r["owner"] == "action"), {})
            if action_id := owner.get("request_id"):
                unknown.update(action_request_id=action_id, journal_id=owner.get("journal_id"))
        evidence_error = None
        if self.transport_unknown is None: self.transport_unknown = self.state["transport_unknown"] = unknown; evidence_error = self._record_receipt("transport-unknown", unknown)
        self.event("tool_outcome_unknown", request=request["sequence"], **unknown, status="confirmation_unknown" if readonly else "submission_unknown", submitted=False if readonly else None,
                   next_command="pending", **({"evidence_error": evidence_error} if evidence_error is not None else {}),
                   hint="Run pending in this session and inspect the original request. A confirming query may have confirmed an earlier action; a write may have run. Do not replay the original action blindly.")

    async def call(self, tool: str, arguments: dict, *, dry_run: bool = False, changes: bool = False, since: str | None = None, preferences: dict | None = None, spy_view: str | None = None, help_command: str = "help"):
        self._validate_call(tool, arguments, help_command); cap = operation(tool)
        readonly = cap.readonly if tool in OPERATIONS else bool(self.tools[tool].annotations and self.tools[tool].annotations.readOnlyHint is True)
        abandonment = tool == "restart_run" and arguments.get("abandon_current_run") is True
        transport_blocked = self.identity_lost or (self.transport_unknown and (not abandonment or self.transport_unknown.get("abandonment") or self.transport_unknown["tool"] == "restart_run"))
        if dry_run:
            self.event("dry_run", tool=tool, arguments=arguments, schema_valid=True, static_arguments_valid=True, potentially_mutating=not bool(readonly), would_send=False,
                       local_policy_allows_execution=not (self.offline and tool not in OFFLINE_TOOLS) and not bool(transport_blocked and not readonly), scope="schema_only", pending_checked=False,
                       hint="Preview checks input schema and static argument combinations only. Query current state before using IDs/coordinates; Runtime still enforces pending and game rules."); return
        if tool == "ack_runtime_result":
            return await self._cmd_pending(["pending", "--ack", str(arguments["receipt_id"])])
        if self.offline and tool not in OFFLINE_TOOLS: raise CommandError("OFFLINE_ONLY", f"{tool} is unavailable in --offline sessions")
        if transport_blocked and not readonly: raise CommandError("TRANSPORT_UNRESOLVED", "An RPC outcome/identity is unknown; only read-only inspection is allowed", hint="Inspect current state with reads; if the original outcome cannot be confirmed, close this session explicitly with quit --abandon (records the lost context) or keep it for evidence. Never start a second controller for the same game.")
        runtime = await self.runtime()
        if abandonment and (runtime.get("crash_recovery") or {}).get("status") == "settled": raise CommandError("RUNTIME_ACK_REQUIRED", "Deliver the previous terminal result before starting a new run.", hint="Run pending and acknowledge the retained receipt first.")
        self.decision_display.before_call(tool)
        if cap.reject_shared_pending and runtime.get("shared_pending"): raise CommandError("VERIFY_PENDING", "A shared hotseat request still owns this run", hint="Inspect pending and confirm its original intent; a snapshot cannot retire or bypass the shared request.")
        binding = {"client_request_id": uuid4().hex} if (not readonly and cap.game_io and tool in OPERATIONS and runtime.get("supports_client_request_id") is True) else {}
        from civ_mcp.devtools.decision_display import REPLACEMENT_TOOLS
        if tool in REPLACEMENT_TOOLS:
            self.spy_timeline.reset()
        request = self.event("tool_started", tool=tool, arguments=arguments, **binding)
        if "event_log_error" in request and cap.may_confirm_pending: raise CommandError("EVIDENCE_UNAVAILABLE", "The operation was stopped before sending because its start could not be recorded.", hint="Restore write access to debug.jsonl, then use pending to check the same session.")
        if abandonment and self.transport_unknown:
            if not binding: raise CommandError("TRANSPORT_UNRESOLVED", "This Runtime cannot bind an explicit restart to its delivery.")
            restart = {"tool": tool, "arguments": arguments, "request_sequence": request["sequence"], **binding}
            if self._record_receipt("transport-unknown", {**self.transport_unknown, "abandonment": restart}): raise CommandError("EVIDENCE_UNAVAILABLE", "Could not retain the original uncertain intent before abandoning the run.")
            self.transport_unknown["abandonment"] = restart
        self.state["tool_calls"] += 1
        try: result = await self.client.call_tool(tool, arguments, **({"meta": {"civ6/requestId": binding["client_request_id"]}} if binding else {}))
        except Exception as exc: self._record_unknown(tool, arguments, request, binding, readonly, cap, runtime, exc); return None
        displayed = result.model_dump(mode="json"); evidence_error = self._record_receipt(f"debug-response-{request['sequence']:06}", displayed)
        error, outcome = tool_error(tool, result), explicit_outcome(displayed)
        disposition = command_disposition(tool, arguments, displayed, error, readonly=readonly, help_command=help_command)
        if self.transport_unknown and outcome and cap.may_confirm_pending and readonly and _matches_action_confirmation(outcome["data"].get("action_confirmation"), self.transport_unknown.get("action_request_id")):
            disposition.update(next_command="pending", hint="No new action was submitted. Run pending to verify the original receipt and release the CLI gate.")
        if (tool == "get_decision_context" and (error or not outcome or outcome["status"] != "ready")) or (outcome and outcome["status"] == "unknown"): self.decision_display.invalidate("command_unconfirmed")
        if changes and tool == "get_decision_context" and not self.transport_unknown and not self.identity_lost:
            from civ_mcp.devtools.decision_display import project_result
            displayed = project_result(self.decision_display, displayed, arguments=arguments, owner=self.identity, since=since)
        extra = {}
        if (tool == "get_decision_context" and arguments.get("view") == "structured"
                and "spies" in (arguments.get("include") or [])):
            from civ_mcp.devtools.spy_history import project_spies
            blocked = (transport_blocked or error or evidence_error or disposition["status"] != "ready"
                       or runtime.get("has_pending") or runtime.get("shared_pending") or runtime.get("crash_recovery"))
            extra.update(project_spies(self.spy_timeline, displayed, sequence=self.sequence + 1,
                                       view=spy_view, preferences=preferences, blocked=blocked))
        if preferences is not None and tool == "get_decision_context" and not spy_view:
            from civ_mcp.planning import optimize, frame_from_result
            try:
                if (transport_blocked or error or evidence_error or disposition["status"] != "ready"
                        or runtime.get("has_pending") or runtime.get("shared_pending") or runtime.get("crash_recovery")):
                    raise ValueError("Decision or session unconfirmed")
                priorities = preferences.copy()
                controls = {k: priorities.pop(k) for k in ("focus", "options", "nodes") if k in priorities}
                extra["plan"] = optimize(frame_from_result(displayed), preferences=priorities, **controls)
            except (CommandError, ValueError, TypeError, IndexError, KeyError, AttributeError, ArithmeticError) as exc:
                extra["plan"] = {"status": "blocked", "reason": str(exc), "submitted": False}
        if self.compact: displayed = compact_result(displayed)
        event = self.event("tool_result", request=request["sequence"], tool=tool, is_error=error is not None, protocol_is_error=bool(result.isError), error=error,
                           result=displayed, disposition=disposition, hint=disposition["hint"], **extra, **({"evidence_error": evidence_error} if evidence_error is not None else {}))
        from civ_mcp.devtools.spy_history import SPY_RECEIPTS, record_spy_order
        if tool in SPY_RECEIPTS:
            record_spy_order(self.spy_timeline, request, event)
        receipt_id = (result.structuredContent or {}).get("runtime_receipt")
        if abandonment and self.transport_unknown:
            if receipt_id is None and outcome and outcome["status"] == "not_submitted" and outcome["data"].get("submitted") is False:
                self.transport_unknown.pop("abandonment", None)
            elif is_int(receipt_id, 1) and evidence_error is None and "event_log_error" not in event:
                await self.recover_write_delivery(await self.runtime())
            return result
        if is_int(receipt_id, 1) and evidence_error is None and "event_log_error" not in event and not self.transport_unknown:
            await self.acknowledge_runtime_result(receipt_id)
        return result

    async def verify_state(self, *, expected_turn: int | None = None, expected_civilization: str | None = None):
        from civ_mcp.devtools.live import verify_session
        return await verify_session(self, expected_turn=expected_turn, expected_civilization=expected_civilization)

    async def close_request(self, abandon: bool, eof: bool = False, *, dry_run: bool = False) -> bool:
        try: rt = await self.runtime(); unresolved = rt["has_pending"] or bool(rt.get("shared_pending") or rt.get("crash_recovery") or self.transport_unknown)
        except Exception as exc: unresolved, self.state["close_status_error"] = True, f"{type(exc).__name__}: {exc}"
        if dry_run:
            self.event("dry_run", operation="quit", abandon=abandon, would_exit=abandon or not unresolved, would_lose_context=unresolved, would_send=False, session_retained=True)
            return False
        if unresolved and not abandon and not eof:
            err = CommandError("PENDING_ON_EXIT", "Session retained; unresolved context prevents normal exit")
            self.event("command_blocked", **(err.as_dict() | {"submitted": False, "next_command": "pending", "hint": "The session is still open. Run pending to inspect the original request before retrying quit."}))
            return False
        reason = "eof_unresolved" if eof and unresolved else "abandoned" if abandon and unresolved else "eof" if eof else "quit"
        self.state.update(unresolved_on_exit=unresolved, exit_reason=reason)
        self.event("session_closing", unresolved=unresolved, reason=reason, transport_unknown=self.transport_unknown); return True

    async def execute_command(self, line: str) -> bool:
        started, tick, self.command_events = time.time(), time.monotonic(), []
        first = self.event("command", input=line.rstrip("\r\n"))
        try: return await self.command(line)
        except Exception as exc:
            err = exc if isinstance(exc, CommandError) else CommandError(type(exc).__name__, str(exc))
            may_have_sub = any(e["event"] == "tool_started" and "event_log_error" not in e and not operation(e["tool"]).readonly for e in self.command_events)
            cmd = _command_help(line) if err.code.startswith("INVALID_") else "pending"
            sub = "Submission is unverified." if may_have_sub else "No game action was submitted."
            self.event("command_blocked", **(err.as_dict() | {"submitted": None if may_have_sub else False, "next_command": cmd, "hint": f"{sub} {err.hint} Run {cmd}."}))
            return False
        finally:
            events, self.command_events = self.command_events, None
            try:
                prev = len(self.timing.commands)
                self.timing.observe({"request_id": f"{first['run_id']}:{first['sequence']}", "actor": "cli", "command": line.rstrip("\r\n"),
                                     "started": started, "finished": time.time(), "started_monotonic": tick, "finished_monotonic": time.monotonic(), "state": "response_received", "events": events})
                if len(self.timing.commands) > prev: self._append_jsonl("command-timing.jsonl", self.timing.commands[-1])
                self.timing.checkpoint(self.evidence.path)
            except Exception as error: print(f"Timing export failed: {error}", file=sys.stderr)

    async def _cmd_pending(self, parts: list[str]) -> None:
        if len(parts) == 3 and parts[1] == "--probe" and re.fullmatch(r"[1-9][0-9]{0,18}", parts[2]):
            await self.call("probe_runtime_action", {"journal_id": int(parts[2])}); return
        if len(parts) == 3 and parts[1] == "--ack" and re.fullmatch(r"[1-9][0-9]{0,18}", parts[2]):
            receipt_id, runtime = int(parts[2]), await self.runtime()
            recovery = runtime.get("crash_recovery") or {}
            receipt = recovery.get("receipt") if recovery.get("status") == "settled" else None
            if not valid_delivery(receipt) or receipt["journal_id"] != receipt_id:
                raise CommandError("RUNTIME_ACK_FAILED", "No exact settled result for this ID. Run pending.")
            if self._has_bound_transport():
                recovered = await self.recover_write_delivery(runtime)
                if recovered is None:
                    raise CommandError("RUNTIME_ACK_FAILED", "Receipt does not prove the outstanding write. Run pending.")
            elif self.transport_unknown and self.transport_unknown.get("journal_id") is not None:
                recovered, error = await self._recover_query(runtime)
                if error: raise CommandError("EVIDENCE_UNAVAILABLE", "Could not save the recovered Runtime result. Run pending.")
                if not recovered: raise CommandError("RUNTIME_ACK_FAILED", "Receipt does not prove the outstanding query. Run pending.")
            else:
                recovered = None
                if self._record_receipt(f"runtime-recovered-{receipt_id}", receipt) is not None:
                    raise CommandError("EVIDENCE_UNAVAILABLE", "Could not save the recovered Runtime result. Run pending.")
                await self.acknowledge_runtime_result(receipt_id)
            self.event("runtime_result_acknowledged", journal_id=receipt_id, recovered_confirmation=recovered); return
        if len(parts) != 1: raise CommandError("INVALID_DEBUG_COMMAND", "Use help for foreground session commands")
        runtime = await self.runtime(); reqs = runtime.get("pending_requests", [])
        cmd = runtime["crash_recovery"]["next_command"] if runtime.get("crash_recovery") else (reqs[0]["next_command"] if reqs else ("turn status" if runtime["has_pending"] else None))
        recovered = evidence_error = None
        if self._has_bound_transport():
            if (recovered := await self.recover_write_delivery(runtime)) is not None:
                runtime = await self.runtime()
                cmd = (runtime.get("crash_recovery") or next(iter(runtime["pending_requests"]), {})).get("next_command")
            elif not runtime.get("crash_recovery"):
                cid = self.transport_unknown.get("client_request_id")
                cmd = next((r["next_command"] for r in reqs if cid and _owns_client_request(r, cid) and r["next_command"] in {"unit list", "city list"}), "state overview")
        elif self.transport_unknown:
            unknown = self.transport_unknown
            action_id = unknown.get("action_request_id")
            same_pending = action_id and any(r["owner"] == "action" and r.get("request_id") == action_id for r in reqs)
            if same_pending:
                cmd = "city list" if unknown["tool"] == "get_cities" else "unit list"
            else:
                recovered, evidence_error = await self._recover_query(runtime)
                if recovered:
                    runtime = await self.runtime()
                    cmd = (runtime.get("crash_recovery") or next(iter(runtime["pending_requests"]), {})).get("next_command")
                elif not runtime.get("crash_recovery"):
                    cmd = reqs[0].get("inspect_command", "turn status") if reqs else "state overview"
        self.event("pending", runtime=runtime, transport_unknown=self.transport_unknown, next_command=cmd,
                   recovered_confirmation=recovered, **({"evidence_error": evidence_error} if evidence_error is not None else {}))

    async def command(self, line: str) -> bool:
        if not (parts := line.strip().split(maxsplit=2)): return False
        head = parts[0]
        if head in GROUPS:
            try: intent = parse_command(line)
            except HelpRequested as req: self.event("help", topic=head, **req.document)
            else:
                if intent.execute: await self.call(intent.tool, intent.arguments, dry_run=True, help_command=_command_help(line))
                await self.call(intent.tool, intent.arguments, dry_run=intent.dry_run, changes=intent.changes, since=intent.since, preferences=intent.preferences, spy_view=intent.spy_view, help_command=_command_help(line))
        elif head == "verify" and parts == ["verify", "state"]: await self.verify_state()
        elif head == "timing" and parts == ["timing", "export"]:
            try: report = self.timing.checkpoint(self.evidence.path, force=True)
            except OSError as error: raise CommandError("EVIDENCE_UNAVAILABLE", f"Cannot write timing snapshots: {error}", hint="Restore access to the evidence directory, then run timing export.") from error
            self.event("timing_exported", command_count=report["command_count"], directory=str(self.evidence.path))
        elif head in HELP and parts == [head, "--help"]: self.event("help", topic=head, **HELP[head])
        elif head in {"help", "--help"}:
            try: words = shlex.split(line)
            except ValueError as error: raise CommandError("INVALID_DEBUG_ARGUMENT", str(error), hint="Close the quoted help name; for example: help city list.") from error
            if len(words) > 3: raise CommandError("INVALID_DEBUG_COMMAND", "Use help [TOPIC [COMMAND]] without action arguments", hint="For example: help city list. Help only inspects local command syntax.")
            topic = words[1] if len(words) >= 2 else "overview"
            if topic in GROUPS:
                if len(words) == 3:
                    try: parse_command(shlex.join([topic, words[2], "--help"]))
                    except HelpRequested as req: self.event("help", topic=topic, **req.document)
                else: self.event("help", topic=topic, **domain_parser(topic).help_document())
            elif topic not in HELP or len(words) == 3: raise CommandError("INVALID_DEBUG_COMMAND", f"Unknown help topic: {topic}")
            else: self.event("help", topic=topic, **HELP[topic])
        elif head == "tools" and len(parts) <= 2:
            if len(parts) == 1: self.event("tools", tools=sorted(self.tools))
            elif parts[1] in self.tools: self.event("tool_schema", tool=self.tools[parts[1]].model_dump(mode="json"))
            else: raise CommandError("UNKNOWN_TOOL", f"Unknown tool: {parts[1]}")
        elif head == "pending": await self._cmd_pending(parts)
        elif head == "state" and len(parts) == 2 and parts[1] in STATES: await self.call(STATES[parts[1]], {})
        elif head == "call" and len(parts) >= 2:
            tail = line.strip()[len(head):].strip()
            if dry_run := (tail.split(maxsplit=1)[0] == "--dry-run"): tail = tail[len("--dry-run"):].strip()
            if not (call_parts := tail.split(maxsplit=1)): raise CommandError("INVALID_DEBUG_COMMAND", "Missing TOOL after call --dry-run")
            if call_parts[0] == "restart_run" and not dry_run:
                raise CommandError("INVALID_DEBUG_COMMAND", "Use game restart-run BASELINE --execute to abandon a run.")
            await self.call(call_parts[0], strict_json(call_parts[1]) if len(call_parts) == 2 else {}, dry_run=dry_run)
        elif head == "quit":
            opts = line.strip().split()[1:]
            if len(opts) != len(set(opts)) or set(opts) - {"--abandon", "--dry-run"}: raise CommandError("INVALID_DEBUG_COMMAND", "quit accepts --abandon and --dry-run at most once")
            return await self.close_request("--abandon" in opts, dry_run="--dry-run" in opts)
        else: raise CommandError("INVALID_DEBUG_COMMAND", "Use help for foreground session commands")
        return False

def _stdio_params(project: Path, args: list[str]):
    from mcp.client.stdio import StdioServerParameters
    return StdioServerParameters(command=sys.executable, args=["-X", "utf8", "-B", *args], cwd=str(project), env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", CIV6_KNOWLEDGE_DIR=str(project / "civ6_knowledge")))

async def serve(evidence: Evidence, state: dict, *, offline: bool, timeout: float, source: TextIO | None, emit: Callable[[dict], None], server=None, driver=None, developer: bool = False, shared_pending_path: Path | None = None, compact: bool = False, interrupted: threading.Event | None = None) -> str:
    from mcp import ClientSession; from mcp.client.stdio import stdio_client
    state.update(tool_calls=0, mcp_session_closed=False, offline=offline, developer=developer, compact=compact)
    params = server or _stdio_params(evidence.project, ["-m", "civ_mcp"])
    evidence.json("debug-process", {"command": [params.command, *params.args], "cwd": str(params.cwd), "rpc_timeout_seconds": timeout, "offline": offline})
    opened, debug = False, None
    try:
        with (evidence.path / "debug-stderr.log").open("w", encoding="utf-8") as errors:
            async with stdio_client(params, errlog=errors) as (read, write):
                opened, closed = True, asyncio.Event()
                async with ClientSession(ObservedRead(read, closed), write, read_timeout_seconds=timedelta(seconds=timeout)) as client:
                    evidence.json("debug-initialize", (await client.initialize()).model_dump(mode="json"))
                    debug = DebugSession(client, evidence, state, emit, offline, developer=developer, shared_pending_path=shared_pending_path, compact=compact); await debug.start()
                    if driver is not None: status = await driver(debug); await debug.close_request(False, eof=True); return "BLOCKED" if state["unresolved_on_exit"] else status
                    while True:
                        if source.isatty(): print("civ6> ", file=sys.stderr, end="", flush=True)
                        if not (line := await next_line(source, closed, interrupted)):
                            if await debug.close_request(False, eof=not source.isatty()): break
                            continue
                        closing = await debug.execute_command(line)
                        # A tool result may still be followed by an ACK error.
                        if os.environ.get("CIV6_RELAY_FRAMING") == "1":
                            emit({"event": "command_finished", "input": line.rstrip("\r\n")})
                        if closing: break
    finally:
        state.update(mcp_session_closed=opened, context_lost=state.get("unresolved_on_exit", True))
        if debug is not None:
            try: debug.timing.checkpoint(evidence.path, force=True)
            except Exception as error: print(f"Timing export failed: {error}", file=sys.stderr)
    return "BLOCKED" if state["unresolved_on_exit"] else "PASS"

def hotseat_server(project: Path, seat: int, run: Path):
    run = run.expanduser().resolve()
    if not (run / "evidence/patch-manifest.json").is_file(): raise CommandError("HOTSEAT_MANIFEST_REQUIRED", "Hotseat requires its existing verified experimental run", hint="Choose the authorized two-human-seat run containing evidence/patch-manifest.json; this command does not create or apply patches.")
    if (pending := run / "evidence/shared-pending.json").exists(): raise CommandError("HOTSEAT_PENDING_UNKNOWN", "An existing hotseat request still owns this run", hint="Retain its original CLI/controller and confirm the original request; a new process cannot take ownership.")
    return _stdio_params(project, [str(project / "scripts/hotseat_agent.py"), "--seat", str(seat), "--run", str(run)]), pending

def run_debug(evidence: Evidence, state: dict, *, offline: bool, timeout: float, developer: bool = False, hotseat_seat: int | None = None, hotseat_run: Path | None = None, compact: bool = False) -> str:
    check_interpreter(evidence.project)
    if (hotseat_seat is None) != (hotseat_run is None): raise CommandError("INVALID_ARGUMENT", "--hotseat-seat and --hotseat-run must be supplied together")
    server, shared_pending = (None, None)
    if hotseat_seat is not None:
        if offline or developer: raise CommandError("INVALID_ARGUMENT", "Hotseat cannot be combined with --offline or --developer")
        server, shared_pending = hotseat_server(evidence.project, hotseat_seat, hotseat_run)
    evidence.summary.update(mode="offline" if offline else "debug", game_verification="not_run" if offline else "unverified", event="session_closed"); evidence.save()
    with keep_session_on_interrupt() as interrupted:
        options = {"developer": developer, "shared_pending_path": shared_pending, "interrupted": interrupted, "compact": compact}
        if server is not None: options["server"] = server
        return run_session(serve(evidence, state, offline=offline, timeout=timeout, source=sys.stdin, emit=lambda v: print(dumps_json(v), flush=True), **options))

def run_session(operation):
    try: return asyncio.run(operation)
    except ExceptionGroup as group:
        def leaf(err):
            if isinstance(err, CommandError): return err
            return next((found for c in err.exceptions if (found := leaf(c))), None) if isinstance(err, BaseExceptionGroup) else None
        if found := leaf(group): raise found from group
        raise
