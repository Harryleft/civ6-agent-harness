from __future__ import annotations
from copy import deepcopy
from difflib import SequenceMatcher
import hashlib, json
from civ_mcp.devtools.turn_timing import DECISION_CHECKS, valid_identity
from civ_mcp.results import explicit_outcome

CORE = frozenset(("overview", "units", "cities", "threats", "victory", "notifications", "blockers", "outcome"))
PENDING = frozenset(("action", "turn", "diplomacy", "congress", "save", "replacement", "popup", "handoff"))
REPLACEMENT_TOOLS = frozenset(("load_save", "load_game_save", "reload_game_save", "kill_game", "return_to_main_menu", "launch_game",
    "load_save_from_menu", "restart_and_load", "restart_run", "run_lua", "begin_hotseat_turn", "end_hotseat_turn"))
_ENC, _PATCH_ENC, _ENTITIES = "decision-lines-v1", "line-splices-v1", {"cities", "units"}
_json = lambda v: json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
_digest = lambda v: hashlib.sha256(_json(v).encode("utf-8")).hexdigest()
_scan_back = lambda lines, start, pred: next(((i, lines[i]) for i in range(start, -1, -1) if pred(lines[i])), None)
def _require(ok, msg):
    if not ok: raise ValueError(msg)

def ready_frame(v):
    return (isinstance(v, dict) and v.get("schema_version") == 1 and v.get("status") == "ready" and valid_identity(v.get("identity"))
        and isinstance(v.get("pending"), dict) and set(v["pending"]) == PENDING and all(x is False for x in v["pending"].values())
        and isinstance(v.get("checks"), dict) and all(v["checks"].get(k) is True for k in DECISION_CHECKS) and isinstance(v.get("sections"), dict)
        and CORE <= v["sections"].keys() and all(isinstance(s, dict) and s.get("status") == "ready" and "data" in s for s in v["sections"].values()))

def _entity_id(line):
    if not line.startswith("["): return None
    try: row = json.loads(line)
    except ValueError: return None
    return row[0] if isinstance(row, list) and row and type(row[0]) is int else None

def _text_patch(old, new, section):
    before, after = old.splitlines(keepends=True), new.splitlines(keepends=True)
    ops = [op for op in SequenceMatcher(None, before, after, autojunk=False).get_opcodes() if op[0] != "equal"]
    ranges, is_ent = [(x, y) for _, _, _, x, y in ops], lambda ln: _entity_id(ln) is not None
    is_anc = lambda ln: (section in _ENTITIES and is_ent(ln)) or ln.startswith("JSON rows:") or (section == "victory" and ln.strip().isupper())
    anc = dict(h for s, e in ranges if s != e and (h := _scan_back(after, s, is_anc)) and not any(a <= h[0] < b for a, b in ranges))
    patch = {"encoding": _PATCH_ENC, "base_sha256": _digest(old), "splices": [[i, j - i, "".join(after[x:y])] for _, i, j, x, y in ops], "anchors": [list(p) for p in sorted(anc.items())]}
    if section in _ENTITIES:
        seen = {_entity_id(ln) for ln in after}
        if rem := [[i, ln] for i, ln in enumerate(before) if (eid := _entity_id(ln)) is not None and eid not in seen]: patch["removed_from_observation"] = rem
        if old_anc := dict(h for _, i, j, _, _ in ops if i < j and not is_ent(before[i]) and (h := _scan_back(before, i - 1, is_ent))): patch["old_anchors"] = [list(p) for p in sorted(old_anc.items())]
    return patch if len(_json(patch)) < len(_json(new)) else new

class DecisionDisplay:
    def __init__(self, namespace): self.namespace, self.serial, self.baseline, self.reason = namespace, 0, None, "baseline_unavailable"
    def invalidate(self, reason): self.baseline, self.reason = None, reason
    def before_call(self, tool): tool in REPLACEMENT_TOOLS and self.invalidate("world_replacement")

    def _reset_reason(self, value, arguments, owner, since):
        if since is None: return "baseline_not_requested"
        if (old := self.baseline) is None: return self.reason
        b, a = old["value"]["identity"], value["identity"]
        return next((m for bad, m in ((since != old["token"], "baseline_mismatch"), (owner != old["owner"], "owner_changed"),
            (arguments != old["arguments"], "arguments_changed"), (any(b[k] != a[k] for k in ("civilization", "seed", "player_id")), "world_changed"),
            (a["turn"] not in (b["turn"], b["turn"] + 1), "turn_gap")) if bad), None)

    def project(self, value, *, arguments, owner, since=None):
        current = deepcopy(value)
        if not ready_frame(value):
            self.invalidate("unconfirmed_observation"); current["presentation"] = {"encoding": _ENC, "mode": "full", "token": None, "base": None, "reset_reason": self.reason}; return current
        reason = self._reset_reason(value, arguments, owner, since)
        self.serial += 1; digest = _digest(value); token = _digest([self.namespace, self.serial, digest])[:24]
        current["presentation"] = {"encoding": _ENC, "mode": "full" if reason else "delta", "token": token, "base": None if reason else since, "sha256": digest} | ({"reset_reason": reason} if reason else {})
        if not reason:
            prev_secs = self.baseline["value"]["sections"]
            for name, sec in current["sections"].items():
                if isinstance(sec["data"], str) and isinstance(prev := prev_secs.get(name, {}).get("data"), str): sec["data"] = _text_patch(prev, sec["data"], name)
        self.baseline = {"token": token, "value": deepcopy(value), "arguments": deepcopy(arguments), "owner": owner}; return current

def restore_display(baseline, displayed):
    value = deepcopy(displayed); meta = value.pop("presentation")
    _require(meta.get("encoding") == _ENC, "Unknown decision presentation encoding")
    if meta["mode"] == "delta":
        _require(baseline is not None and baseline.get("presentation", {}).get("token") == meta["base"], "Explicit full display baseline required")
        for name, sec in value["sections"].items():
            if not isinstance(patch := sec.get("data"), dict) or patch.get("encoding") != _PATCH_ENC: continue
            old = baseline["sections"][name]["data"]
            _require(isinstance(old, str) and _digest(old) == patch["base_sha256"], "Decision text baseline digest mismatch")
            lines, parts, pos = old.splitlines(keepends=True), [], 0
            for start, delete, repl in patch["splices"]:
                _require(type(start) is int and type(delete) is int and start >= pos and delete >= 0 and start + delete <= len(lines) and isinstance(repl, str), "Invalid decision text splice")
                parts.extend(("".join(lines[pos:start]), repl)); pos = start + delete
            sec["data"] = "".join((*parts, "".join(lines[pos:])))
    else: _require(meta["mode"] == "full", "Unknown decision presentation mode")
    _require("sha256" not in meta or _digest(value) == meta["sha256"], "Reconstructed decision digest mismatch")
    return value

def project_result(display, result, *, arguments, owner, since):
    content, structured = result.get("content"), result.get("structuredContent")
    try:
        _require(isinstance(content, list) and len(content) == 1 and content[0].get("type") == "text", "Unsupported content")
        payload, outcome = json.loads(content[0]["text"]), explicit_outcome(result)
        _require(isinstance(payload, dict) and result.get("isError") is not True and isinstance(outcome, dict) and outcome["kind"] == "query"
            and outcome["data"] == payload and outcome.get("status") == payload.get("status") and not (payload.get("status") == "ready" and outcome.get("code") is not None)
            and not ("result" in structured and structured["result"] != content[0]["text"]), "Conflicting decision representations")
        projected = display.project(payload, arguments=arguments, owner=owner, since=since)
    except (ValueError, TypeError, KeyError): display.invalidate("unsupported_response"); return result
    result = deepcopy(result); result["content"][0]["text"] = json.dumps(projected, ensure_ascii=False, allow_nan=False)
    result["structuredContent"].pop("result", None); result["structuredContent"]["outcome"]["data"] = projected; return result
