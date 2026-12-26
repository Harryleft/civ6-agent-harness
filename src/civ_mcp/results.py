from __future__ import annotations
from functools import wraps
import json, re

from mcp.server.fastmcp.utilities.func_metadata import FuncMetadata

from civ_mcp._runtime_helpers import dumps_json, is_int

_MOVE_ERRORS = {"NO_MOVES", "MOVE_DEFERRED", "NO_PATH", "PATH_UNKNOWN", "CANNOT_MOVE", "CANNOT_MOVE_TARGET", "STACKING_CONFLICT", "ATTACK_DEFERRED", "ZOC", "NO_ENEMY"}
_PRODUCTION_ERRORS = {"TRADER_CAP", "NO_TILES", "CANNOT_PRODUCE", "CANNOT_START", "ITEM_NOT_FOUND", "ITEM_PURCHASE_REFUSED", "PREFLIGHT_UNAVAILABLE"}
_RESEARCH_ERRORS = {"CHOICE_REFUSED", "INVALID_RESEARCH", "TECH_NOT_FOUND", "CIVIC_NOT_FOUND"}
_KNOWN_REFUSALS = _MOVE_ERRORS | _PRODUCTION_ERRORS | _RESEARCH_ERRORS | {
    "NOT_SUBMITTED", "ACTION_SCOPE_NO_SUBMIT", "ACTION_SCOPE_UNAVAILABLE", "INVALID_TOOL_ARGUMENT",
    "NOT_ACCEPTABLE", "TRADE_FINGERPRINT_REQUIRED", "TRADE_QUOTE_CHANGED", "GAME_OVER",
}
_ERROR_HINTS = {
    "QUERY_UNCONFIRMED": "Run turn status and inspect identity, unknown_fields and error before retrying the read.",
    "NO_TILES": "Use city production CITY_ID and current state to choose a different eligible city/district, then query city district CITY_ID DISTRICT_TYPE. No construction was submitted.",
    "OUTCOME_UNKNOWN": "Retain this session and run pending. Use the named confirmation route and the original arguments; do not resubmit a new intent.",
}


class ResultText(str):
    def __new__(cls, message: str, *, kind: str, status: str, code: str | None = None, data: dict | None = None):
        value = super().__new__(cls, message)
        value.outcome = {"version": 1, "kind": kind, "status": status, "code": code, "data": data or {}}
        return value

    def append(self, suffix: str) -> ResultText:
        return ResultText(str(self) + suffix, **{k: self.outcome[k] for k in ("kind", "status", "code", "data")})


class JournaledText(str): pass


def government_started(outcome: dict) -> bool:
    data = outcome.get("data")
    return (outcome.get("kind") == "action" and outcome.get("status") == "started" and outcome.get("code") is None
            and isinstance(data, dict) and data.get("action") == "change_government" and data.get("submitted") is True
            and isinstance(data.get("target"), str) and is_int(data.get("anarchy_until"), 1) and is_int(data.get("remaining"), 1))


def query_result(payload: dict) -> ResultText:
    status = payload.get("status", "observed")
    code = ("QUERY_UNCONFIRMED" if status == "unknown" else "TOOL_REPORTED_ERROR") if status in {"unknown", "error"} and payload.get("error") else None
    return ResultText(dumps_json(payload), kind="query", status=status, code=code, data=payload)


class _WireMetadata(FuncMetadata):
    # FastMCP otherwise parses strings as nested JSON, coerces scalars and
    # discards extra keys. Validate once, then let the Python signature bind
    # the original values and fill only omitted defaults. All wires are async.
    async def call_fn_with_arg_validation(self, fn, fn_is_async, arguments_to_validate, arguments_to_pass_directly=None):
        if extra := arguments_to_validate.keys() - self.arg_model.model_fields.keys():
            raise ValueError(f"Unexpected tool argument: {min(extra)}")
        self.arg_model.model_validate(arguments_to_validate, strict=True)
        return await fn(**arguments_to_validate, **(arguments_to_pass_directly or {}))


def result_tool(mcp, **options):
    def decorate(fn):
        @wraps(fn)
        async def wire(*args, **kwargs):
            result = await fn(*args, **kwargs)
            receipt_id = getattr(result, "runtime_receipt", None)
            if not isinstance(result, ResultText) and receipt_id is None:
                return result
            from mcp.types import CallToolResult, TextContent
            data = {"result": str(result)}
            if isinstance(result, ResultText): data["outcome"] = result.outcome
            if receipt_id is not None: data["runtime_receipt"] = receipt_id
            return CallToolResult(content=[TextContent(type="text", text=str(result))], structuredContent=data)
        if "description" not in options and not (fn.__doc__ or "").strip():
            options["description"] = fn.__name__.replace("_", " ")
        mcp.tool(**options)(wire)
        tool = mcp._tool_manager.get_tool(options.get("name") or fn.__name__)
        if tool.fn is not wire:
            raise ValueError(f"Duplicate tool registration: {fn.__name__}")
        tool.fn_metadata = _WireMetadata(**tool.fn_metadata.model_dump())
        tool.parameters["additionalProperties"] = False
        return fn
    return decorate


def explicit_outcome(result: dict) -> dict | None:
    sc = result.get("structuredContent")
    val = sc.get("outcome") if isinstance(sc, dict) else None
    if (isinstance(val, dict) and type(val.get("version")) is int and val["version"] == 1
            and val.get("kind") in ("query", "action", "protocol")
            and isinstance(val.get("status"), str) and isinstance(val.get("data"), dict)
            and "code" in val and (val["code"] is None or isinstance(val["code"], str))):
        return val
    return None


def _has_outcome(result: dict) -> bool:
    return isinstance(result.get("structuredContent"), dict) and "outcome" in result["structuredContent"]


def result_error(tool: str, result) -> dict | None:
    payload = result.model_dump(mode="json")
    texts = [item.text for item in result.content if item.type == "text"]
    outcome = explicit_outcome(payload)
    if outcome is None and _has_outcome(payload):
        return {"code": "INVALID_DOMAIN_RESULT", "message": "Malformed domain outcome; result is unconfirmed",
                "hint": "Inspect the original response and pending; do not replay the request.",
                "details": {"tool": tool, "source": "domain_outcome"}}
    if outcome is not None:
        if not result.isError and outcome["code"] is None: return None
        code, message, source = outcome["code"] or "MCP_TOOL_ERROR", "\n".join(texts) or (outcome["code"] or "MCP_TOOL_ERROR"), "domain_outcome"
    else:
        error_prefixes = ("Error:", "ERR:", "FAILED:") if tool == "launch_game" else ("Error:", "ERR:")
        legacy = next((t for t in texts if t.startswith(error_prefixes)), None)
        structured = None
        for t in texts:
            try:
                v = json.loads(t)
                if isinstance(v, dict) and v.get("status") in ("error", "unknown") and v.get("error"):
                    structured = v; break
            except ValueError: pass
        if not result.isError and legacy is None and structured is None: return None
        message = legacy or (str(structured["error"]) if structured else None) or "\n".join(texts) or "MCP reported a tool error without text"
        m = re.match(r"^(?:Error:\s*(?:ERR:)?|ERR:)([A-Z][A-Z0-9_]*)(?=\||$|\s)", message)
        code = m[1] if m else ("MCP_TOOL_ERROR" if result.isError else "TOOL_REPORTED_ERROR")
        if structured and structured.get("status") == "unknown":
            code = "QUERY_UNCONFIRMED" if tool.startswith(("get_", "search_")) else "OUTCOME_UNKNOWN"
        source = "protocol" if result.isError else "structured_json" if structured else "legacy_text"
    hint = _ERROR_HINTS.get(code, "Run pending to inspect the current request. Correct known input or eligibility errors before issuing a new command; keep any unknown write.")
    if outcome is not None and isinstance(outcome["data"].get("next_command"), str):
        hint = f"Run {outcome['data']['next_command']} before deciding whether to continue."
    return {"code": code, "message": message, "hint": hint, "details": {"tool": tool, "source": source}}


def command_disposition(tool: str, arguments: dict, payload: dict, error: dict | None, *, readonly: bool, help_command: str = "help") -> dict:
    outcome = explicit_outcome(payload)
    data, code = (outcome["data"] if outcome is not None else {}), (error["code"] if error else None)
    status = (outcome["status"] if outcome is not None else
              "not_submitted" if code in _KNOWN_REFUSALS else "unknown" if code == "OUTCOME_UNKNOWN" else
              "error" if error else ("observed" if readonly else "reported"))
    submitted = False if (readonly or status in {"blocked", "not_submitted"}) else (data.get("submitted") if type(data.get("submitted")) is bool else None)
    next_command, explanation = data.get("next_command"), None
    if not isinstance(next_command, str):
        if status == "blocked" or code == "OUTCOME_UNKNOWN": next_command = "pending"
        elif code in {"KEEP_ENVOYS_REFUSED", "ENVOY_REFUSED", "INVALID_CITY_STATE"}: next_command = "city-state list"
        elif code in {"GOVERNOR_REFUSED", "GOVERNOR_IDLE_REFUSED"}:
            next_command = "governor list --include-ineligible"
        elif code in {"SPY_ASSIGNMENT_REFUSED", "INVALID_SPY_ASSIGNMENT", "ESCAPE_GATE_UNAVAILABLE",
                      "SPY_NOT_ESCAPING", "ESCAPE_ROUTE_UNAVAILABLE", "ESCAPE_CHOICE_CHANGED"}:
            next_command = "spy list"
        elif code == "FOCUS_INVALID": next_command = "city list"
        elif code in {"FOCUS_STATE_UNKNOWN", "FOCUS_CHANGED_NO_SUBMIT", "FOCUS_COMMAND_NO_SUBMIT"}:
            cid = arguments.get("city_id")
            next_command = f"city workforce {cid}" if is_int(cid, 65536, 0xFFFFFFFF) else "city list"
        elif code == "RELATIONSHIP_REFUSED":
            next_command = ("diplomacy pending" if str(data.get("reason")).startswith("DIPLOMACY_SESSION_")
                            else "diplomacy list")
        elif code in _MOVE_ERRORS and tool == "unit_action":
            coords = [arguments.get(k) for k in ("unit_id", "target_x", "target_y")]
            next_command = ("unit path {} {} {}".format(*coords)
                            if code in {"MOVE_DEFERRED", "NO_PATH", "PATH_UNKNOWN", "CANNOT_MOVE_TARGET", "ATTACK_DEFERRED"} and all(type(v) is int for v in coords)
                            else "unit list")
            if code == "MOVE_DEFERRED": explanation = "The native first movement step is after the current turn. Inspect the path, choose a different reachable target, or wait."
        elif code == "UNIT_PROMOTION_REFUSED" and tool == "promote_unit":
            uid = arguments.get("unit_id")
            next_command = (f"unit promotions {uid}" if is_int(uid, 65536) and data.get("reason") in
                            ("PROMOTION_NOT_ELIGIBLE", "CANNOT_PROMOTE", "ALREADY_HAS_PROMOTION_OR_UNKNOWN",
                             "PROMOTION_UNAVAILABLE") else "unit list")
        elif code in {"CITY_ID_CHANGED", "CITY_NOT_FOUND", "CITY_NOT_OWNED"}:
            next_command = "city list"
        elif code == "QUEUE_REPLACEMENT_REQUIRED" and tool == "set_city_production":
            next_command = f"city queue {arguments['city_id']}" if is_int(arguments.get("city_id"), 65536, 0xFFFFFFFF) else "city list"
        elif (tool == "set_city_production" and code in {"CANNOT_START", "MISSING_COORDS", "ALREADY_PLACED"}
              and is_int(arguments.get("city_id"), 65536, 0xFFFFFFFF)
              and isinstance(arguments.get("item_name"), str)
              and ((arguments.get("item_type") == "DISTRICT" and re.fullmatch(r"DISTRICT_[A-Z0-9_]+", arguments["item_name"]))
                   or (arguments.get("item_type") == "BUILDING" and code in {"MISSING_COORDS", "ALREADY_PLACED"}
                       and re.fullmatch(r"BUILDING_[A-Z0-9_]+", arguments["item_name"])))):
            advisor = "district" if arguments["item_type"] == "DISTRICT" else "wonder"
            next_command = f"city {advisor} {arguments['city_id']} {arguments['item_name']}"
        elif code == "NO_TILES" or (code in _PRODUCTION_ERRORS and tool in {"set_city_production", "purchase_item"}):
            cid = arguments.get("city_id")
            kind, name = arguments.get("item_type"), arguments.get("item_name")
            reason = data.get("reason") if code == "ITEM_PURCHASE_REFUSED" else None
            if not is_int(cid, 0) or reason == "CITY_ID_CHANGED":
                next_command = "city list"
            else:
                next_command = f"city production {cid}"
                # The general list omits completed buildings and hidden units.
                if (code not in {"ITEM_NOT_FOUND", "NO_TILES"} and reason != "ITEM_UNAVAILABLE"
                        and kind in ("UNIT", "BUILDING") and isinstance(name, str)
                        and re.fullmatch(r"[A-Z][A-Z0-9_]*", name)):
                    next_command += f" --item-type {kind} --item {name}"
            if code == "NO_TILES": explanation = "Choose a different eligible city/district after reviewing the available placements."
        elif code in _RESEARCH_ERRORS and tool == "set_research":
            next_command = "civic status" if arguments.get("category") == "civic" else "technology status"
        elif tool in {"respond_to_trade", "negotiate_incoming_trade"} and error: next_command = "trade pending"
        elif tool == "end_turn" and status in {"unknown", "pending", "not_submitted", "error"}: next_command = "turn status"
        elif code in {"ACTION_SCOPE_UNAVAILABLE", "ACTION_SCOPE_NO_SUBMIT", "GAME_OVER"}: next_command = "state overview"
        elif code == "INVALID_TOOL_ARGUMENT" or (status == "not_submitted" and error): next_command = help_command
        elif status in {"unknown", "pending", "error", "stopped"}: next_command = "pending"
        else: next_command = None
    message = data.get("error") or (error["message"] if error else None)
    if message is None and status in {"pending", "unknown", "blocked", "not_submitted", "stopped", "error"}:
        message = next((i["text"] for i in payload.get("content", []) if i.get("type") == "text"), None)
    hint = None
    if next_command is not None:
        sub = ("No new game action was submitted." if submitted is False else
               "The reported game action was submitted." if submitted is True else "Submission is unverified. Keep the original request.")
        hint = f"{sub} Run {next_command}."
        if code == "OUTCOME_UNKNOWN" and next_command == "pending": hint += " Confirm only through the reported route and original arguments."
        if explanation: hint += " " + explanation
    return {"status": status, "submitted": submitted, "code": code, "message": message, "next_command": next_command, "hint": hint}


def _legacy_text(result: dict) -> str | None:
    if result.get("isError", False) is not False or _has_outcome(result): return None
    return "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")


def observed_turn(result: dict) -> int | None:
    if result.get("isError", False) is not False: return None
    if (outcome := explicit_outcome(result)) is not None:
        turn = outcome["data"].get("turn") if outcome["kind"] == "query" else None
        return turn if outcome["status"] == "observed" and outcome["code"] is None and is_int(turn, 0) else None
    text = _legacy_text(result)
    m = re.search(r"^Turn (\d+) \|", text, re.M) if text is not None else None
    try: return int(m[1]) if m else None
    except ValueError: return None


def confirmed_advance(result: dict) -> tuple[int, int] | None:
    if result.get("isError", False) is not False: return None
    if (outcome := explicit_outcome(result)) is not None:
        d = outcome["data"]
        before, after = d.get("from_turn"), d.get("to_turn")
        return (before, after) if (outcome["kind"] == "action" and outcome["status"] == "confirmed" and outcome["code"] is None and is_int(before, 0) and is_int(after) and before < after) else None
    text = _legacy_text(result)
    m = re.search(r"^Turn (\d+) -> (\d+)(?:\n|$)", text) if text is not None else None
    if m is None: return None
    try: before, after = map(int, m.groups())
    except ValueError: return None
    return (before, after) if before < after else None
