from __future__ import annotations

import asyncio, json, sqlite3, time, uuid
from dataclasses import dataclass, field
from typing import Callable, Protocol

import civ_mcp.narrate as nr
from civ_mcp import lua as lq
from civ_mcp._runtime_helpers import tagged_parts, tagged_values
from civ_mcp.connection import GameConnection, LuaError
from civ_mcp.game_lifecycle import visible_information_popups
from civ_mcp.lua._helpers import native_integer
from civ_mcp.lua.carrier import carrier_receipts
from civ_mcp.lua.congress import build_congress_phase_query, parse_congress_phase
from civ_mcp.lua.espionage import SPY_OPERATIONS
from civ_mcp.lua.great_engineer import engineer_relocations
from civ_mcp.lua.missile_cruiser import cruiser_defenses
from civ_mcp.lua.notifications import LUA_TURN_WORLD, build_interturn_receipts_query, build_turn_reopened_query, observe_end_turn_blocking, turn_event_history_lua
from civ_mcp.lua.turn_readiness import build_turn_readiness_query
from civ_mcp.operations import WMD_TYPES
from civ_mcp.pending import ObserverTiming, WorldIdentity, latch_scope_invalidation, scope_conflicts, world_conflict, world_identity
from civ_mcp.results import ResultText
from civ_mcp.runtime_journal import NativeWatch, watch_scope
from civ_mcp.submission import complete_submission, enter_submission, observe_submission

class TurnContext(Protocol):
    conn: GameConnection
    @property
    def pending_action_summary(self) -> str | None: ...
    async def confirm_pending_action(self) -> str: ...
    async def check_game_over(self) -> lq.GameOverStatus | None: ...
    async def get_diplomacy_sessions(self) -> lq.DiplomacyContext: ...
    async def get_pending_deals(self) -> lq.DiplomacyContext: ...
    async def capture_turn_snapshot(self) -> lq.TurnSnapshot: ...
    async def report_turn_advance(self, before: int, after: int, baseline: lq.TurnSnapshot | None) -> str: ...

END_TURN_TIMEOUT_SECONDS, POLL_INTERVAL_SECONDS = 180.0, 2.0
INITIAL_POLL_SECONDS = 0.5
DIPLOMACY_PROBE_SECONDS = POLL_INTERVAL_SECONDS
INFORMATION_PROBE_SECONDS = CONGRESS_PROBE_SECONDS = 5.0
LOCAL_READINESS_FACTS = (
    "auto_end_turn", "city_range_turn_blocking", "allow_tactical_commands", "core_busy",
    "first_ready_unit_present", "city_range_notification", "native_blocker",
    "units_have_moves", "city_range_attack", "queued_move_current",
)
LOCAL_ACTION_REASONS = {"BLOCKED", "QUEUED_MOVE_CURRENT", "UNITS_HAVE_MOVES", "CITY_RANGE_ATTACK"}
_TURN_REFUSAL_REASONS = LOCAL_ACTION_REASONS | {
    "WORLD_UNKNOWN", "WORLD_CHANGED", "TURN_CHANGED", "NOT_READY", "UNKNOWN",
    "ALREADY_SENT", "UI_PROCESSING", "CANNOT_END_TURN", "READINESS_UNKNOWN",
}
_BOOL = {"1": True, "0": False}
_LUA_FACT = 'local function fact(fn) local ok,v=pcall(fn); return (ok and type(v)=="boolean") and (v and "1" or "0") or "?" end\n'

def _early_poll_delays():
    # 首轮查询结束后才开始计时。额外探测的耗时计入首个周期，保留原定的外交检查时间。
    deadline = time.monotonic() + POLL_INTERVAL_SECONDS
    yield INITIAL_POLL_SECONDS
    yield max(0.0, deadline - time.monotonic())


def _air_defense_results(rows: list[str], token: str, me: int, before: lq.TurnSnapshot) -> dict[int, list[lq.AirDefenseResult]]:
    results: dict[int, list[lq.AirDefenseResult]] = {}
    for row in dict.fromkeys(r for r in rows if r.startswith(f"AIR_RESULT|{token}|")):
        fields = row.split("|")
        if len(fields) not in (11, 14) or fields[8] not in {"0", "1"}:
            continue
        try:
            uid, owner, plane = (native_integer(fields[i], minimum=0, maximum=2**32 - 1) for i in (2, 4, 5))
            old = new = None
            if fields[6:8] != ["?", "?"]:
                old = native_integer(fields[6], minimum=0, maximum=2**31 - 1)
                new = native_integer(fields[7], minimum=old + 1, maximum=2**31 - 1)
        except ValueError:
            continue
        if uid not in before.air_defense_after or before.units[uid].unit_type != fields[3] or owner == me or owner > 63:
            continue
        if old is not None or fields[8] == "1":
            result = lq.AirDefenseResult(owner, plane, old, new, fields[8] == "1")
            if old is not None and new is not None and (fields[9] != "?" or fields[3] == "UNIT_MISSILE_CRUISER"):
                try:
                    aa = None if fields[9] == "?" else native_integer(fields[9], minimum=0, maximum=new - old)
                    fighter = None if fields[10] == "?" else native_integer(fields[10], minimum=0, maximum=new - old - (aa or 0))
                    result.anti_air_damage, result.interceptor_damage = aa, fighter
                    if len(fields) == 14 and fields[3] == "UNIT_MISSILE_CRUISER":
                        target = native_integer(fields[11], minimum=0, maximum=2**32 - 1)
                        defender = before.units.get(target)
                        if target != uid and defender and defender.unit_type == fields[12]:
                            damage = native_integer(fields[13], minimum=0, maximum=new - old - (aa or 0) - (fighter or 0))
                            result.defender_id, result.defender_damage = target, damage
                except ValueError:
                    pass
            results.setdefault(uid, []).append(result)
    return results


def _parse_reopened(rows: list[str], token: str, turn: int) -> tuple[int, str | None, int | None, int | None] | None:
    if len(rows) != 1:
        return None
    fields = rows[0].split("|")
    if len(fields) not in (5, 6, 9) or fields[:4] != ["TURN_REOPENED", token, str(turn), "ENDTURN_BLOCKING_UNITS"]:
        return None
    uid = native_integer(fields[4], minimum=0, maximum=2**32 - 1)
    if str(uid) != fields[4]:
        return None
    # The original five-field receipt identifies no specific operation.
    if len(fields) == 5:
        return uid, None, None, None
    if len(fields) == 6:
        return (uid, fields[5], None, None) if fields[5] == "AUTOMATE_EXPLORE" else None
    tag, mission, finish, data1 = fields[5:]
    if tag != "SPY" or mission == "TRAVEL" or mission not in SPY_OPERATIONS:
        return None
    due = None if finish == "?" else native_integer(finish, minimum=0, maximum=2**31 - 1)
    raw = None if data1 == "?" else native_integer(data1, minimum=-(2**31), maximum=2**31 - 1)
    return uid, mission, due, raw


def _reopened_outcome(rows: list[str], token: str, turn: int, owner: int) -> ResultText | None:
    parsed = _parse_reopened(rows, token, turn)
    if parsed is None:
        return None
    uid, mission, due, raw = parsed
    data = {"reopened": True, "from_turn": turn, "to_turn": turn, "submitted": True, "next_command": "unit list"}
    detail = ""
    if mission == "AUTOMATE_EXPLORE":
        data["exploration_stopped"] = {
            "player_id": owner, "unit_id": uid, "turn": turn,
            "evidence": "native_operation_deactivated_and_cleared", "cause": "unknown",
        }
        detail = " Auto-exploration stopped. Cause unknown."
    elif mission is not None:
        data["interrupted_spy"] = {
            "player_id": owner, "unit_id": uid, "mission": mission, "turn": turn, "expected_end_turn": due,
            "evidence": "native_operation_deactivated_and_cleared", "deactivation_data1": raw, "cause": "unknown",
        }
        data["next_command"] = "spy list"
        timing = f" before its expected end on turn {due}" if due is not None and turn < due else ""
        detail = f" The game deactivated and cleared {mission}{timing}. Cause unknown. Check spy list."
    return ResultText(f"REOPENED_LOCAL|Turn {turn} remains active; no turn advanced. ENDTURN_BLOCKING_UNITS: unit {uid} is ready.{detail} This attempt is confirmed and retired; choose a unit action, then request end_turn separately.",
                      kind="action", status="confirmed", data=data)


def _native_turn_refusal(rows: list[str]) -> str | None:
    replies = [r for r in rows if not r.startswith("END_TURN_DETAIL|")]
    if len(replies) == 1 and replies[0].startswith("END_TURN|NOT_SUBMITTED|"):
        return reason if (reason := replies[0][23:]) in _TURN_REFUSAL_REASONS else None
    return None

@dataclass
class LocalTurnReadiness:
    reason: str; facts: dict[str, bool | None]; details: list[str]

def _local_reason(blocker: bool | None, queued: bool | None, moves: bool | None, attack: bool | None) -> str:
    # Cross-check the Lua summary before accepting its clearance or advice.
    if blocker is True: return "BLOCKED"
    if queued is True: return "QUEUED_MOVE_CURRENT"
    if moves is True: return "UNITS_HAVE_MOVES"
    if attack is True: return "CITY_RANGE_ATTACK"
    if None in (blocker, queued, moves, attack): return "READINESS_UNKNOWN"
    return "NONE"


def _turn_all(a: bool | None, b: bool | None, c: bool | None) -> bool | None:
    # Lua turnBoth treats a known negative as decisive despite any missing reads.
    if False in (a, b, c): return False
    if None in (a, b, c): return None
    return True


async def read_local_readiness(gs: TurnContext, expected_turn: int, *, world: WorldIdentity | None = None,
                               row_observer: Callable[[list[str]], None] | None = None) -> LocalTurnReadiness:
    code = build_turn_readiness_query()
    if world is not None:
        # Scope both sides of the separate UI read. Even after a successful
        # DONE, a late conflict must reach the pending request's observer.
        key = "|".join(map(str, (*world, expected_turn)))
        check = f"""
local function localScope()
 local actual=turnWorld()
 if actual=={json.dumps(key)} then return true end
 print("TURN_WORLD_SEEN|"..(actual or "UNKNOWN"))
 return false
end
if not localScope() then return end
"""
        code = LUA_TURN_WORLD + check + code + "\nlocalScope()"
    rows = await gs.conn.execute_write(code)
    if row_observer is not None:
        row_observer(rows)
    if any(row.startswith("TURN_WORLD_SEEN|") for row in rows):
        raise ValueError("World changed or was unavailable during local readiness")
    # Direct Lua runners may preserve the transport sentinel.
    if rows and rows[-1] == lq.SENTINEL:
        rows = rows[:-1]
    headers = tagged_parts(rows, "TURN_LOCAL|")
    if (len(headers) != 1 or rows.count("TURN_LOCAL_DONE") != 1 or rows[-1] != "TURN_LOCAL_DONE"
            or any(s.startswith(("ERR:", "MAYBE:", "Error:")) for s in rows)):
        raise ValueError("Native local-turn readiness unavailable")
    _, turn, reason, *fields = headers[0]
    if native_integer(turn, minimum=0) != expected_turn or reason not in LOCAL_ACTION_REASONS | {"NONE", "READINESS_UNKNOWN"}:
        raise ValueError("Native local-turn readiness does not match the observed turn")
    values = dict(f.split("=", 1) for f in fields)
    if set(values) != set(LOCAL_READINESS_FACTS) or len(fields) != len(values) or any(v not in {"0", "1", "?"} for v in values.values()):
        raise ValueError("Malformed native local-turn readiness")
    facts = {k: _BOOL.get(v) for k, v in values.items()}
    if (facts["units_have_moves"] is not _turn_all(facts["auto_end_turn"], facts["allow_tactical_commands"], facts["first_ready_unit_present"])
            or facts["city_range_attack"] is not _turn_all(facts["city_range_turn_blocking"], facts["allow_tactical_commands"], facts["city_range_notification"])):
        raise ValueError("Local readiness summary conflicts with native observations")
    if reason != _local_reason(facts["native_blocker"], facts["queued_move_current"], facts["units_have_moves"], facts["city_range_attack"]):
        raise ValueError("Local readiness reason conflicts with native fields")
    return LocalTurnReadiness(reason, facts, tagged_values(rows, "TURN_LOCAL_DETAIL|"))

def _world_observation(rows: list[str]) -> tuple[WorldIdentity, int]:
    records = tagged_parts(rows, "TURN_WORLD|")
    if len(records) != 1 or len(records[0]) != 5: raise ValueError("Native world identity unavailable")
    _, civ, seed, player, turn = records[0]
    seen = tagged_parts(rows, "TURN_WORLD_SEEN|")
    if any(row[1:] != records[0][1:] for row in seen) or any(row.startswith(("ERR:", "MAYBE:", "Error:")) for row in rows):
        raise ValueError("Contradictory native world evidence")
    try: return world_identity(civ, seed, player), native_integer(turn, minimum=0, maximum=2**53 - 1)
    except ValueError as exc: raise ValueError("Malformed native world identity") from exc

def _world_evidence(rows: list[str]) -> list[WorldIdentity]:
    worlds = []
    for row in rows:
        if row.startswith(("TURN_WORLD|", "TURN_WORLD_SEEN|")):
            try: worlds.append(_world_observation([row.replace("TURN_WORLD_SEEN|", "TURN_WORLD|", 1)])[0])
            except ValueError: pass
    return worlds

@dataclass
class TurnStatus:
    world: WorldIdentity | None = None; world_observations: list[WorldIdentity] = field(default_factory=list)
    observed_turn: int | None = None; local_turn_active: bool | None = None; local_turn_complete: bool | None = None
    ui_processing: bool | None = None; has_sent_turn_complete: bool | None = None; can_end_turn: bool | None = None
    can_unready_turn: bool | None = None; interface_mode: int | None = None
    local_readiness: LocalTurnReadiness | None = None; errors: list[str] = field(default_factory=list)
    native_event_history: dict | None = None

    @property
    def ready(self) -> bool | None:
        facts = (self.local_turn_active, self.local_turn_complete)
        if False in facts or self.ui_processing is True: return False
        if self.errors or (self.local_readiness and self.local_readiness.reason == "READINESS_UNKNOWN"): return None
        return True if all(f is True for f in facts) and self.ui_processing is False else None

    @property
    def phase(self) -> str:
        if self.errors or (self.local_readiness and self.local_readiness.reason == "READINESS_UNKNOWN"): return "UNKNOWN"
        if self.local_turn_active is False: return "WAITING_FOR_PLAYERS"
        if self.local_turn_active is True and self.local_turn_complete is False: return "LOCAL_TURN_STARTING"
        if self.local_turn_active is True and self.local_turn_complete is True:
            if self.ui_processing is True: return "UI_PROCESSING"
            if self.ui_processing is False:
                return "LOCAL_ACTION_REQUIRED" if self.local_readiness and self.local_readiness.reason in LOCAL_ACTION_REASONS else "LOCAL_READY"
        return "UNKNOWN"

    @property
    def signature(self) -> tuple:
        return (self.observed_turn, self.local_turn_active, self.local_turn_complete, self.ui_processing,
                self.has_sent_turn_complete, self.can_end_turn, self.can_unready_turn, self.interface_mode,
                self.local_readiness.reason if self.local_readiness else None)

def _observe_world(lines: list[str], status: TurnStatus, world_observer, row_observer) -> tuple[WorldIdentity, int]:
    if row_observer is not None:
        row_observer(lines)
    status.world_observations.extend(_world_evidence(lines))
    if world_observer is not None: world_observer(status.world_observations)
    return _world_observation(lines)

def _turn_query(body: str) -> str:
    return f'{LUA_TURN_WORLD}{_LUA_FACT}local worldBefore = turnWorld()\n{body}\nprintTurnWorld(worldBefore)\nprint("{lq.SENTINEL}")\n'

async def read_turn_status(gs: TurnContext, *, world_observer: Callable[[list[WorldIdentity]], None] | None = None,
                           row_observer: Callable[[list[str]], None] | None = None,
                           attempt: tuple[str, WorldIdentity, int] | None = None,
                           include_local: bool = True) -> TurnStatus:
    status = TurnStatus()
    try:
        lines = await gs.conn.execute_read(_turn_query(
            'local p = Players[Game.GetLocalPlayer()]\nprint("TURN_STATE|"..turnField(Game.GetCurrentGameTurn()).."|"..fact(function() return p:IsTurnActive() end).."|"..fact(function() return p:IsTurnActiveComplete() end))'))
        core_world, core_turn = _observe_world(lines, status, world_observer, row_observer)
        if len(rows := tagged_parts(lines, "TURN_STATE|")) != 1 or len(rows[0]) != 4: raise ValueError("Malformed native turn state")
        _, turn, active, complete = rows[0]
        if (obs_turn := native_integer(turn, minimum=0)) != core_turn: raise ValueError("Invalid native turn")
        status.observed_turn, status.local_turn_active, status.local_turn_complete = obs_turn, _BOOL.get(active), _BOOL.get(complete)
    except (OSError, TimeoutError, LuaError, ValueError, IndexError) as exc:
        status.errors.append(f"GameCore: {exc}"); return status
    try:
        lines = await gs.conn.execute_write(_turn_query(
            (turn_event_history_lua(*attempt) if attempt else "") +
            'local mode="?"\nlocal ok,v=pcall(UI.GetInterfaceMode); if ok and type(v)=="number" then mode=tostring(v) end\n'
            'print("TURN_UI_READY|"..turnField(Game.GetCurrentGameTurn()).."|"..'
            'fact(function() local pr=UI.IsProcessingMessages(); if type(pr)~="boolean" then return nil end; return not pr end).."|"..'
            'fact(UI.HasSentTurnComplete).."|"..fact(UI.CanEndTurn).."|"..'
            'fact(function() return Players[Game.GetLocalPlayer()]:CanUnreadyTurn() end).."|"..mode)'))
        ui_world, ui_turn = _observe_world(lines, status, world_observer, row_observer)
        if len(rows := tagged_parts(lines, "TURN_UI_READY|")) != 1 or len(rows[0]) != 7: raise ValueError("Malformed native UI turn state")
        _, turn, ready, sent, can_end, can_unready, mode = rows[0]
        if native_integer(turn, minimum=0) != status.observed_turn or ui_turn != status.observed_turn or ui_world != core_world:
            raise ValueError("Native contexts observed different worlds or turns")
        status.ui_processing = {"1": False, "0": True}.get(ready)
        status.has_sent_turn_complete, status.can_end_turn, status.can_unready_turn = _BOOL.get(sent), _BOOL.get(can_end), _BOOL.get(can_unready)
        status.interface_mode, status.world = None if mode == "?" else int(mode), core_world
        if attempt and attempt[1:] == (core_world, core_turn):
            history = tagged_parts(lines, "TURN_EVENT_HISTORY|")
            if len(history) == 1 and len(history[0]) == 7 and history[0][1] == attempt[0]:
                _, token, armed, entered, returned, listening, events = history[0]
                status.native_event_history = {"token": token, "world": core_world, "turn": core_turn,
                    "listeners_installed": _BOOL.get(armed), "request_entered": _BOOL.get(entered),
                    "request_returned_nonfalse": _BOOL.get(returned), "listening": _BOOL.get(listening),
                    "events": events.split(",") if events else []}
    except (OSError, TimeoutError, LuaError, ValueError, IndexError) as exc: status.errors.append(f"InGame: {exc}")
    if not include_local:
        return status
    try:
        status.local_readiness = await read_local_readiness(
            gs, status.observed_turn, world=core_world, row_observer=row_observer)
    except (OSError, TimeoutError, LuaError, ValueError, IndexError) as exc: status.errors.append(f"InGame local readiness: {exc}")
    return status

async def read_turn_state(gs: TurnContext) -> tuple[int | None, bool | None]:
    # Loading a checkpoint needs a stable world with its UI ready. Unit and
    # notification choices matter for advancing a turn, not for loading it.
    s = await read_turn_status(gs, include_local=False)
    return s.observed_turn, s.ready

def _scoped_outcome_query() -> str:
    return (LUA_TURN_WORLD + "\nlocal worldBefore = turnWorld()\nlocal function outcome()\n"
            + lq.build_gameover_check_gamecore() + "\nend\noutcome()\nprintTurnWorld(worldBefore)")

def _game_over_result(gameover: lq.GameOverStatus, **turn_facts) -> ResultText:
    victory = gameover.victory_type.replace("VICTORY_", "").replace("_", " ").title()
    msg = f"GAME OVER — DEFEAT. {gameover.winner_leader} of {gameover.winner_name} won a {victory} victory." if gameover.is_defeat else f"GAME OVER — VICTORY! You won a {victory} victory!"
    return ResultText(msg, kind="action", status="confirmed", data={"terminal": True, "is_defeat": gameover.is_defeat, "victory_type": gameover.victory_type, **turn_facts})

async def _check_mid_turn_diplomacy(gs: TurnContext, lua: str, turn_before: int | None) -> tuple[str | None, bool]:
    observed = await gs.conn.execute_write(f"""
-- DIPLOMACY_PROBE
local me = Game.GetLocalPlayer()
local found, known = false, true
for i = 0, 63 do
    if i ~= me and Players[i] then
        local alive = Players[i]:IsAlive()
        if type(alive)~="boolean" then known=false
        elseif alive then
            local sid = DiplomacyManager.FindOpenSessionID(me, i)
            if sid~=nil and sid~=-1 then
                if type(sid)=="number" and sid>=0 and sid%1==0 then
                    print("DIPLOMACY|" .. i)
                    found = true
                else known=false end
            end
        end
    end
end
if not known then print("DIPLOMACY_UNKNOWN")
elseif not found then
    local q=DiplomacyManager.HasQueuedSession(me)
    print(q==true and "DIPLOMACY_QUEUED" or q==false and "DIPLOMACY_NONE" or "DIPLOMACY_UNKNOWN")
end
print("{lq.SENTINEL}")
""")
    if observed == ["DIPLOMACY_NONE"]:
        return None, False
    queued = observed == ["DIPLOMACY_QUEUED"]
    players = [native_integer(p, minimum=0, maximum=63) for p in tagged_values(observed, "DIPLOMACY|")]
    if not queued and (not players or len(players) != len(observed) or len(set(players)) != len(players)):
        raise LuaError("Diplomacy probe returned no valid status")
    lines = ["Turn paused — diplomacy response required:", *[f"  - player_id={p}" for p in players]]
    if queued: lines.append("  - A diplomacy session is queued; inspect pending diplomacy.")
    lines.append("Run diplomacy pending for a dialogue or trade pending for an offer, then choose an explicit response. After the interaction closes, run turn end to confirm the existing request.")
    return "\n".join(lines), False

class _CongressOneTurnAhead(ValueError):
    """国会已读到下一回合且没有待处理的会期或投票。"""


async def _check_congress_phase(gs: TurnContext, *, pending: bool, expected_turn: int | None) -> str | None:
    rows = await gs.conn.execute_write(build_congress_phase_query())
    if any(not row.startswith(("WC_PHASE|", "WC_ALLOCATION|")) for row in rows):
        raise ValueError("Unexpected World Congress phase result")
    session, stage, turn, receipt = parse_congress_phase(rows)
    if expected_turn is not None and turn != expected_turn:
        if pending and turn == expected_turn + 1 and not session and stage == "NONE" and receipt in ("NONE", "FINISHED"):
            raise _CongressOneTurnAhead("World Congress phase belongs to the next turn")
        raise ValueError("World Congress phase belongs to another turn")
    # A deferred voter must be allowed to start the turn transition that
    # triggers it. Registration alone cannot confirm a completed transition.
    if not session and stage == "NONE" and (receipt in ("NONE", "FINISHED") or (receipt == "REGISTERED" and not pending)):
        return None
    prefix = "Turn paused —" if pending else "Cannot end turn:"
    if stage == "UNKNOWN" or not session or receipt in ("REGISTERED", "VOTES_REQUESTED", "SUBMIT_REQUESTED", "FAILED", "STALE"):
        return f"{prefix} World Congress phase/result unknown (turn {turn}, {stage}, {receipt}). Run congress show to inspect the current stage. Keep the original vote and turn requests."
    if stage in ("STAGE1", "STAGE2") and receipt == "NONE":
        return (f"{prefix} World Congress voting stage active (turn {turn}, {stage}); no local tool request recorded. Start with congress show. "
                "Use congress open for a verified nonempty Intro, then congress votes only for a new explicit vote plan. "
                + ("Run turn end afterward to confirm the existing request." if pending else "Run turn end only after the active stage is resolved."))
    return None if pending else f"{prefix} World Congress {stage}, local request {receipt}. The congress stage is already processing; no ordinary end-turn request was sent."

def _turn_blocked(message: str, code: str, next_command: str, **facts) -> ResultText:
    return ResultText(f"{message} No end-turn request was sent. Run {next_command} before trying again.",
                      kind="action", status="not_submitted", code=code, data={"submitted": False, "next_command": next_command, **facts})

async def _check_blockers(gs: TurnContext, turn: int) -> ResultText | None:
    if (sessions := await gs.get_diplomacy_sessions()).status != "NONE":
        return _turn_blocked("Cannot end turn: diplomacy must be inspected.\n" + nr.narrate_diplomacy_sessions(sessions),
                             "TURN_DIPLOMACY_BLOCKED", "trade pending" if sessions.status == "INCOMING" else "diplomacy pending")
    if (deals := await gs.get_pending_deals()).status != "NONE":
        return _turn_blocked("Cannot end turn: " + nr.narrate_pending_deals(deals), "TURN_TRADE_BLOCKED", "trade pending")
    if congress := await _check_congress_phase(gs, pending=False, expected_turn=turn): return _turn_blocked(congress, "TURN_CONGRESS_BLOCKED", "congress show")
    blockers = observe_end_turn_blocking(await gs.conn.execute_write(lq.build_end_turn_blocking_query()))
    entries = [{"type": k, "message": m, "next_command": lq.BLOCKING_TOOL_MAP.get(k, "notifications show")} for k, m in blockers.value]
    if not blockers.complete:
        return _turn_blocked("Cannot confirm end-turn blockers: the native notification rows are incomplete or conflicting.",
                             "TURN_BLOCKERS_UNVERIFIED", "turn status", problems=list(blockers.problems), blockers=entries)
    if not blockers.value:
        if (local := await read_local_readiness(gs, turn)).reason == "NONE":
            popups = await visible_information_popups(gs.conn)
            if popups is None:
                return _turn_blocked("Cannot confirm whether an information popup is open.", "TURN_POPUPS_UNVERIFIED", "turn status")
            if popups:
                return _turn_blocked("Information popup visible: " + ", ".join(popups), "TURN_POPUP_BLOCKED", "popup dismiss")
            return None
        return _turn_blocked(f"Cannot end turn: NOT_SUBMITTED ({local.reason}).\n" + "\n".join(local.details),
                             local.reason, lq.BLOCKING_TOOL_MAP.get(local.reason, "turn status"))
    lines = ["Cannot end turn — resolve these blockers:",
             *[f"  - {e['type'].removeprefix('ENDTURN_BLOCKING_').replace('_', ' ').title()}: {e['message']} -> {e['next_command']}" for e in entries]]
    return _turn_blocked("\n".join(lines), "TURN_BLOCKED", entries[0]["next_command"], blockers=entries)

class TurnProgress:
    def __init__(self) -> None: self.reset()

    def reset(self) -> None:
        self.journal_id = self.from_turn = self.attempt_token = self.baseline = None
        self.world = self.submitted_at = self.submission_confirmed = self.last_observed_at = self.phase_changed_at = self.last_status = None
        self.pending = self._scope_invalid = False; self.read_failures = 0
        self._invalidate_witness: NativeWatch | None = None

    def observe_identity_rows(self, rows: list[list[str]]) -> None:
        # The game identity packet orders turn before player, unlike TURN_WORLD.
        self._observe_rows(["|".join(("TURN_WORLD_SEEN", r[1], r[2], r[4], r[3])) for r in rows if len(r) == 5])

    def _observe_rows(self, rows: list[str]) -> None:
        if not self.pending or self.world is None:
            return
        for row in rows:
            fields = row.split("|")
            if len(fields) == 5 and fields[0] in {"TURN_WORLD", "TURN_WORLD_SEEN"}:
                _, civ, seed, player, turn = fields
                if scope_conflicts(self.world, civ, seed, player, turn=turn, baseline=self.from_turn):
                    self.invalidate_scope()
                    return

    def _observe_worlds(self, worlds: list[WorldIdentity]) -> None:
        if any(world_conflict(self.world, w) for w in worlds): self.invalidate_scope()

    def observe(self, status: TurnStatus) -> None:
        now = time.monotonic(); self._observe_worlds(status.world_observations)
        if status.observed_turn is not None:
            if self.last_status is None or status.signature != self.last_status.signature: self.phase_changed_at = now
            self.last_observed_at = now
        self.last_status = status; self.read_failures += len(status.errors)

    def describe(self, status: TurnStatus) -> str:
        now = time.monotonic()
        val = lambda x: "unknown" if x is None else str(x).lower() if isinstance(x, bool) else str(x)
        age = lambda t: f"{now - t:g}s" if t is not None else "unknown"
        facts = [f"{n}={val(getattr(status, n))}" for n in ("observed_turn", "local_turn_active", "local_turn_complete", "ui_processing", "has_sent_turn_complete", "can_end_turn", "can_unready_turn", "interface_mode")]
        facts += [f"world_identity={self.scope_state(status)}", f"pending={val(self.pending)}", f"from_turn={val(self.from_turn)}",
                  f"attempt_token={val(self.attempt_token)}", f"elapsed={age(self.submitted_at)}", f"phase_unchanged={age(self.phase_changed_at)}",
                  f"last_observed_age={age(self.last_observed_at)}", f"read_failures={self.read_failures}"]
        if self.pending and status.observed_turn == self.from_turn and status.ready is True and status.has_sent_turn_complete is False and status.can_unready_turn is False:
            facts.append("request_state=LOCAL_COMPLETION_UNCONFIRMED")
        if status.local_readiness is not None:
            facts += [f"{k}={val(status.local_readiness.facts[k])}" for k in LOCAL_READINESS_FACTS] + ["local_actions=" + status.local_readiness.reason]
        if status.errors: facts.append("read_errors=" + "; ".join(status.errors))
        details = status.local_readiness.details if status.local_readiness else []
        return status.phase + " | " + " | ".join(facts) + "".join("\nlocal_action: " + d for d in details)

    def scope_state(self, status: TurnStatus) -> str:
        if self._scope_invalid: return "mismatch"
        return "unknown" if self.world is None or status.world is None else ("match" if status.world == self.world else "mismatch")

    def allows_diplomacy_world(self, world: WorldIdentity | None) -> bool:
        if not self.pending: return True
        if self._scope_invalid or self.world is None or self.from_turn is None or world is None: return False
        self._observe_worlds([world]); return not self._scope_invalid

    async def get_status(self, gs: TurnContext) -> str:
        attempt = (self.attempt_token, self.world, self.from_turn) if (
            self.pending and not self._scope_invalid and self.attempt_token and self.world and self.from_turn is not None) else None
        with watch_scope(self._invalidate_witness):
            status = await read_turn_status(gs, row_observer=self._observe_rows, attempt=attempt); self.observe(status)
        # Diplomatic defeat can leave the player inactive, while a score defeat
        # can leave production prompts active. Neither flag establishes a winner.
        if status.world is not None:
            facts = {"submitted": False, "pending": self.pending, "observed_turn": status.observed_turn}
            try:
                with watch_scope(self._invalidate_witness):
                    rows = await gs.conn.execute_read(_scoped_outcome_query())
                    self._observe_rows(rows)
                if (_world_observation(rows) != (status.world, status.observed_turn)
                        or self.pending and self.scope_state(status) != "match"):
                    raise ValueError("Outcome does not match the observed world and turn")
                winner = lq.parse_gameover_response(rows)
            except (OSError, TimeoutError, LuaError, ValueError) as exc:
                return ResultText(f"UNKNOWN | observed_turn={status.observed_turn} | world_identity={self.scope_state(status)}"
                                  f" | pending={str(self.pending).lower()} | game outcome unavailable: {exc}",
                                  kind="query", status="unknown",
                                  data={**facts, "phase": "UNKNOWN", "next_command": "turn status"})
            if winner is not None:
                terminal = _game_over_result(winner)
                return ResultText(f"{terminal} | observed_turn={status.observed_turn} | pending={str(self.pending).lower()}",
                                  kind="query", status="observed",
                                  data={**terminal.outcome["data"], **facts, "phase": "GAME_OVER",
                                        "next_command": "turn end" if self.pending else "state overview"})
        interactions, active = [], {}
        history = status.native_event_history if not self._scope_invalid else None
        if attempt:
            if history is None: interactions.append("Native turn events: unavailable for this request.")
            else:
                events = " -> ".join(history["events"]) or "none observed"
                interactions.append(f"Native turn events: {events} | request returned nonfalse: {history['request_returned_nonfalse']}"
                                    f" | listening: {history['listening']}")
        for name, probe in (("diplomacy", lambda: _check_mid_turn_diplomacy(gs, "", self.from_turn)),
                            ("congress", lambda: _check_congress_phase(gs, pending=self.pending, expected_turn=status.observed_turn)),
                            ("information", lambda: visible_information_popups(gs.conn))):
            try:
                value = await probe()
                if name == "diplomacy": value = value[0]
                active[name] = bool(value)
                if name == "information": value = "visibility unknown" if value is None else ", ".join(value)
                interactions.append(f"{name}: {value or 'none'}")
            except (OSError, TimeoutError, LuaError, ValueError) as exc:
                self.read_failures += 1; interactions.append(f"{name}: read error: {exc}")
        cmd = ("popup dismiss" if active.get("information") else "diplomacy pending" if active.get("diplomacy")
               else "congress show" if active.get("congress") else "turn end" if self.pending and self.scope_state(status) == "match"
               else lq.BLOCKING_TOOL_MAP.get(status.local_readiness.reason, "notifications show") if status.local_readiness and status.phase == "LOCAL_ACTION_REQUIRED"
               else "state decision" if status.phase == "LOCAL_READY" else "pending")
        return ResultText(self.describe(status) + "\n" + "\n".join(interactions), kind="query",
                          status="unknown" if status.phase == "UNKNOWN" else "observed",
                          data={"submitted": False, "pending": self.pending, "phase": status.phase, "next_command": cmd,
                                **({"native_event_history": history} if attempt else {})})

    def invalidate_scope(self, identity: tuple[str, int] | None = None) -> None:
        if not self.pending: return
        if identity is not None:
            if self.world is None: return
            civ, seed, _ = self.world
            if identity == (civ.removeprefix("CIVILIZATION_").lower(), seed): return
        self._scope_invalid = latch_scope_invalidation(self._scope_invalid, self.pending)
        if self._invalidate_witness is not None:
            self._invalidate_witness()
            self._invalidate_witness = None

    def _scope_error(self) -> str:
        return self._outcome("ERR:OUTCOME_UNKNOWN|Pending end-turn belongs to a changed game. New-world readiness cannot confirm the original request; use explicit recovery. No request was resent.", status="unknown", code="OUTCOME_UNKNOWN")

    def _congress_unavailable(self) -> ResultText:
        return self._outcome("End-turn result unknown: World Congress phase unavailable. Run congress show; the original request is preserved and was not resent.", status="unknown")

    def _outcome(self, message: str, *, status: str, code: str | None = None, **facts) -> ResultText:
        return ResultText(message, kind="action", status=status, code=code,
                          data={"pending": self.pending, "from_turn": self.from_turn, "submitted": False if status == "not_submitted" else self.submission_confirmed, "next_command": "turn status", **facts})

    async def _report_advance(self, gs: TurnContext, before: int, after: int) -> str:
        if self._scope_invalid: return self._scope_error()
        previous, token, world = self.baseline, self.attempt_token, self.world
        complete_submission(self.journal_id); self.reset()
        relocations = []
        if (previous and token and world and after == before + 1 and previous.turn == before
                and (previous.units or any(c.currently_building.startswith(("UNIT_", "PROJECT_")) for c in previous.cities.values()))):
            try:
                rows = await gs.conn.execute_write(build_interturn_receipts_query(token, world, after))
                previous.icbm_notice_after = f"ICBM_NOTICE|{token}" in rows
                interceptions = set()
                for row in tagged_parts(rows, "SAM_ICBM|"):
                    if (len(row) != 9 or row[1] != token or row[5] not in WMD_TYPES.values()
                            or row[6] not in {"SILO", "UNIT_ICBM", "AIR"}):
                        continue
                    try:
                        uid, x, y = (native_integer(field, minimum=0, maximum=2**31 - 1) for field in row[2:5])
                        damage = native_integer(row[7], minimum=1, maximum=2**31 - 1)
                        fighter = None if row[8] == "?" else native_integer(row[8], minimum=0, maximum=2**31 - 1)
                    except ValueError:
                        continue
                    if uid in previous.units and previous.units[uid].unit_type == "UNIT_MOBILE_SAM":
                        interceptions.add((uid, x, y, row[5], row[6], damage, fighter))
                previous.sam_interceptions = sorted(interceptions, key=lambda r: (r[:-1], r[-1] is not None, r[-1]))
                detonations = set()
                for row in tagged_parts(rows, "VISIBLE_WMD|"):
                    if len(row) != 4 or row[1] != token:
                        continue
                    try:
                        x, y = (native_integer(field, minimum=0, maximum=2**31 - 1) for field in row[2:])
                    except ValueError:
                        continue
                    detonations.add((x, y))
                previous.visible_wmd_after = sorted(detonations)
                captures: dict[int, set[int]] = {}
                for _, receipt_token, unit, player in tagged_parts(rows, "CAPTURED|"):
                    if receipt_token == token and unit.isascii() and unit.isdecimal() and player.isascii() and player.isdecimal():
                        uid, captor = int(unit), int(player)
                        if uid in previous.units and 0 <= captor <= 63 and captor != world[2]:
                            captures.setdefault(uid, set()).add(captor)
                previous.captured_after = {uid: next(iter(players)) for uid, players in captures.items() if len(players) == 1}
                plundered = set()
                for _, receipt_token, unit in tagged_parts(rows, "PLUNDERED|"):
                    if receipt_token == token and unit.isascii() and unit.isdecimal():
                        trader = previous.units.get(int(unit))
                        if trader and trader.unit_type == "UNIT_TRADER":
                            plundered.add(trader.unit_id)
                previous.plundered_after = sorted(plundered)
                previous.combat_deaths_after = sorted({
                    int(unit) for _, receipt_token, unit in tagged_parts(rows, "COMBAT_DEATH|")
                    if receipt_token == token and unit.isascii() and unit.isdecimal() and int(unit) in previous.units
                })
                previous.deck_removals_after, previous.deck_notices_after = carrier_receipts(rows, token, world[2], previous)
                air_events = {s for s in rows if s.startswith(("AIR_DEFENSE|", "INTERCEPTOR|"))}
                previous.air_defense_after = sorted(
                    uid for uid, actor in previous.units.items()
                    if f"AIR_DEFENSE|{token}|{uid}|{actor.unit_type}" in air_events
                )
                previous.cruiser_defense_after = cruiser_defenses(rows, token, previous)
                naval_pairs = tagged_parts(rows, "NAVAL_DEFENSE|")
                roster = {str(uid): actor for uid, actor in previous.units.items()} if naval_pairs else {}
                for pair in naval_pairs:
                    if len(pair) != 6 or pair[1] != token:
                        continue
                    battery, defender = roster.get(pair[2]), roster.get(pair[4])
                    if (battery and defender and battery.unit_id in previous.air_defense_after
                            and battery.unit_type == pair[3] and defender.unit_type == pair[5]):
                        previous.naval_defenders_after.setdefault(battery.unit_id, set()).add(defender.unit_id)
                previous.air_defense_results = _air_defense_results(rows, token, world[2], previous)
                previous.interceptors_after = sorted(
                    uid for uid, actor in previous.units.items()
                    if actor.air_status is not None and f"INTERCEPTOR|{token}|{uid}|{actor.unit_type}" in air_events
                )
                exploration = {line for line in rows if line.startswith("EXPLORE_EVENT|")}
                if exploration:
                    for uid, actor in previous.units.items():
                        prefix = f"EXPLORE_EVENT|{token}|{uid}|{actor.unit_type}|"
                        observed = [event for event in ("ADDED", "STARTED", "CLEARED", "STOPPED") if prefix + event in exploration]
                        if len(observed) == 1:
                            previous.exploration_after[uid] = observed[0]
                for _, cid, item in tagged_parts(rows, "COMPLETED|"):
                    city = previous.cities.get(int(cid))
                    if city and city.owner_id == world[2] and city.currently_building == item:
                        previous.completed_after[city.city_id] = item
                relocations = engineer_relocations(rows, token, previous)
            except (OSError, TimeoutError, LuaError, ValueError):
                previous.completed_after.clear()
                previous.captured_after.clear()
                previous.plundered_after.clear()
                previous.exploration_after.clear()
                previous.combat_deaths_after.clear()
                previous.deck_removals_after.clear()
                previous.deck_notices_after.clear()
                previous.air_defense_after.clear()
                previous.cruiser_defense_after.clear()
                previous.naval_defenders_after.clear()
                previous.air_defense_results.clear()
                previous.interceptors_after.clear()
        try: message = await gs.report_turn_advance(before, after, previous)
        except (OSError, TimeoutError, LuaError, ValueError): message = f"Turn {before} -> {after}\nPost-turn report unavailable; read game state to confirm changes."
        if relocations:
            message = "\n".join([message, *relocations])
        facts = {"from_turn": before, "to_turn": after, "submitted": True}
        try:
            rows = await gs.conn.execute_read(_scoped_outcome_query())
            if _world_observation(rows) != (world, after):
                raise ValueError("Outcome scope changed")
            if (winner := lq.parse_gameover_response(rows)) is not None:
                return _game_over_result(winner, **facts)
        except (OSError, TimeoutError, LuaError, ValueError):
            return ResultText(f"Turn {before} -> {after}\nGame outcome unknown. Read state overview before further actions.",
                              kind="action", status="confirmed", data={**facts, "next_command": "state overview"})
        return ResultText(message, kind="action", status="confirmed", data={**facts, "next_command": "state decision"})

    async def _submit(self, gs: TurnContext) -> tuple[int | None, ResultText | str | None]:
        refuse = lambda msg: (None, self._outcome(msg, status="not_submitted"))
        try:
            if (gameover := await gs.check_game_over()) is not None: self.reset(); return None, _game_over_result(gameover)
            init = await read_turn_status(gs); turn_before, ready = init.observed_turn, init.ready
            if init.world is None: return refuse("Cannot end turn: current turn is unknown or native world identity unavailable. Read game state before retrying.")
            if turn_before is None: return refuse("Cannot end turn: current turn is unknown. Read game state before retrying.")
            if ready is not True: return refuse("Cannot end turn: local player is not ready or readiness is unknown. Read game state before retrying.")
            if blocked := await _check_blockers(gs, turn_before): return None, blocked
            try: self.baseline = await gs.capture_turn_snapshot()
            except (OSError, TimeoutError, LuaError, ValueError): self.baseline = None
            cur = await read_turn_status(gs)
            if cur.world != init.world: return refuse("Cannot end turn: native world identity changed or is unknown; no request was sent.")
            self.world = init.world
            if cur.observed_turn is None: return refuse("Cannot end turn: current turn cannot be confirmed. Read game state before retrying.")
            if cur.observed_turn > turn_before:
                self.pending, self.from_turn, self.submitted_at, self.journal_id = True, turn_before, None, enter_submission(external=True)
                return turn_before, None
            if cur.observed_turn != turn_before: return refuse("Cannot end turn: game turn changed during inspection. Read game state before retrying.")
            if cur.ready is not True: return refuse("Cannot end turn: local player is not ready or readiness is unknown. Read game state before retrying.")
        except (OSError, TimeoutError, LuaError, ValueError) as exc:
            return refuse(f"Cannot confirm end-turn prerequisites: {exc}. Read game state before retrying.")
        self.pending, self.from_turn, self.submitted_at, self.attempt_token = True, turn_before, time.monotonic(), uuid.uuid4().hex
        if (record := getattr(gs, "record_native_action", None)) is not None:
            from civ_mcp.actions import _ActionScope; from civ_mcp.crash_effects import NativeEffectWitness
            try: self._invalidate_witness = record(NativeEffectWitness("end_turn", (), self.attempt_token), self.attempt_token, _ActionScope(self.world[0], self.world[1], turn_before, self.world[2]))
            except (OSError, sqlite3.Error, ValueError): self.reset(); return refuse("Native end-turn witness could not be recorded; no request sent.")
        try:
            source = lq.build_end_turn(turn_before, self.world, request_token=self.attempt_token)
            self.journal_id = enter_submission(); receipt = await gs.conn.execute_write(source)
            if (reason := _native_turn_refusal(receipt)) is not None:
                if reason != "ALREADY_SENT":
                    complete_submission(self.journal_id); self.reset()
                    return refuse(f"Cannot end turn: NOT_SUBMITTED ({reason}); no end-turn request was sent. Run turn status." + "".join("\n" + d for d in tagged_values(receipt, "END_TURN_DETAIL|")))
                self.submitted_at = None
            elif receipt != ["END_TURN|SUBMITTED"]:
                return None, self._outcome(f"End-turn result unknown (from turn {turn_before}): no authoritative submission receipt. The pending request is preserved; run turn end only to confirm it.", status="unknown")
            else: self.submission_confirmed = True
        except (OSError, TimeoutError, LuaError) as exc:
            return None, self._outcome(f"End-turn result unknown (from turn {turn_before}): {exc}. The request may have executed. Run turn status, then turn end to confirm; it will not be sent again. Use explicit recovery if needed.", status="unknown")
        return turn_before, None

    async def execute(self, gs: TurnContext) -> str:
        if confirming := self.pending: observe_submission(self.journal_id)
        if self._scope_invalid: return self._scope_error()
        if gs.pending_action_summary:
            confirmation = await gs.confirm_pending_action()
            if gs.pending_action_summary:
                return self._outcome(f"ERR:OUTCOME_UNKNOWN|Cannot end turn while {gs.pending_action_summary}. {confirmation} Read the affected unit/city before continuing.",
                                     status="pending" if self.pending else "not_submitted", code="OUTCOME_UNKNOWN", blocked_by="action")
        if not self.pending:
            turn_before, early = await self._submit(gs)
            if early is not None: return early
        elif (turn_before := self.from_turn) is None:
            return self._outcome("End-turn result unknown: request has no baseline. Read game state or use explicit recovery; no request was resent.", status="unknown")
        if self.world is None:
            return self._outcome("ERR:OUTCOME_UNKNOWN|Pending end-turn has no original world identity; use explicit recovery. No request was resent.", status="unknown", code="OUTCOME_UNKNOWN")
        timing, turn_after, advance_confirmed, reads_failed = ObserverTiming(END_TURN_TIMEOUT_SECONDS), None, False, False
        early_polls = _early_poll_delays()
        recheck_congress = False
        def fail(): nonlocal reads_failed; reads_failed = True; self.read_failures += 1
        try:
            async with asyncio.timeout(END_TURN_TIMEOUT_SECONDS):
                while timing.remaining > 0:
                    if timing.due("game_over", 10.0):
                        try:
                            with watch_scope(self._invalidate_witness):
                                st = await gs.conn.execute_read(_scoped_outcome_query())
                                self._observe_rows(st)
                            if self._scope_invalid: return self._scope_error()
                            _world_observation(st)
                            if not any(l == "GAME_ACTIVE" or l.startswith("GAME_OVER|") for l in st): fail()
                            elif (gameover := lq.parse_gameover_response(st)) is not None: complete_submission(self.journal_id); self.reset(); return _game_over_result(gameover)
                        except (OSError, TimeoutError, LuaError, ValueError): fail()
                    with watch_scope(self._invalidate_witness):
                        status = await read_turn_status(gs, row_observer=self._observe_rows)
                        self.observe(status); turn_after, ready = status.observed_turn, status.ready
                    if status.errors or turn_after is None: fail()
                    if self._scope_invalid: return self._scope_error()
                    if turn_after is not None and turn_after < turn_before:
                        self.invalidate_scope()
                        return self._outcome(f"End-turn result unknown: turn changed from {turn_before} to {turn_after}. Read game state or use explicit recovery; the pending request was not resent.", status="unknown")
                    if recheck_congress and (turn_after != turn_before + 1 or status.world != self.world or status.errors):
                        return self._congress_unavailable()
                    advance_ready = turn_after is not None and turn_after > turn_before and ready is True and status.world == self.world
                    if turn_after == turn_before and status.phase == "LOCAL_ACTION_REQUIRED" and status.has_sent_turn_complete is False:
                        if confirming and self.attempt_token is not None:
                            try:
                                rows = await gs.conn.execute_write(build_turn_reopened_query(self.attempt_token, turn_before, self.world))
                                result = _reopened_outcome(rows, self.attempt_token, turn_before, self.world[2])
                                if result is not None:
                                    complete_submission(self.journal_id); self.reset()
                                    return result
                            except (OSError, TimeoutError, LuaError, ValueError): self.read_failures += 1
                        return self._outcome("Turn paused — local action required while native turn completion remains unconfirmed. " + self.describe(status) + "\nThe existing request is preserved and was not resent. Run turn status; use explicit recovery if completion cannot be confirmed.", status="pending")
                    # Readiness can precede a queued interaction. A cached clear
                    # probe from the previous turn cannot authorize completion.
                    if recheck_congress or advance_ready or timing.due("congress", CONGRESS_PROBE_SECONDS):
                        try:
                            if congress := await _check_congress_phase(gs, pending=True, expected_turn=turn_after): return self._outcome(congress, status="pending", blocked_by="congress", next_command="congress show")
                        except ValueError as exc:
                            # 两次查询间可能恰好换回合。只在原请求内重读一次，国会回包不能单独证明换回合成功。
                            if isinstance(exc, _CongressOneTurnAhead) and turn_after == turn_before:
                                recheck_congress = True
                                continue
                            return self._congress_unavailable()
                        except (OSError, TimeoutError, LuaError):
                            fail()
                            if advance_ready or recheck_congress:
                                return self._outcome("World Congress status unavailable. Run congress show, then turn end to confirm.", status="unknown")
                        recheck_congress = False
                    # A first-contact session may exist behind a stack of information popups.
                    dialogue = None
                    if advance_ready or timing.due("diplomacy", DIPLOMACY_PROBE_SECONDS):
                        try:
                            dialogue = (await _check_mid_turn_diplomacy(gs, "", turn_before))[0]
                        except (OSError, TimeoutError, LuaError, ValueError):
                            fail()
                            if advance_ready:
                                return self._outcome("Diplomacy status unavailable. Run diplomacy pending, then turn end to confirm.", status="unknown")
                    if dialogue or advance_ready or timing.due("information", INFORMATION_PROBE_SECONDS):
                        try:
                            popups = await visible_information_popups(gs.conn)
                            if popups:
                                return self._outcome(f"Turn paused — information popup visible: {', '.join(popups)} (requested from turn {turn_before}, last observed turn {turn_after}). Run popup dismiss to close it, then turn end to confirm the existing request.", status="pending", blocked_by="popup", next_command="popup dismiss")
                            if popups is None: fail()
                            elif advance_ready and not dialogue:
                                # Interaction callbacks may have changed the world, turn or
                                # readiness since the observation that started this round.
                                with watch_scope(self._invalidate_witness):
                                    final = await read_turn_status(gs, row_observer=self._observe_rows)
                                    self.observe(final)
                                if self._scope_invalid: return self._scope_error()
                                if final.world == self.world and final.observed_turn == turn_after and final.ready is True:
                                    advance_confirmed = True
                                    break
                                fail()
                        except (OSError, TimeoutError, LuaError, ValueError): fail()
                    if dialogue:
                        return self._outcome(dialogue, status="pending", blocked_by="diplomacy", next_command="diplomacy pending")
                    if (remaining := timing.remaining) > 0:
                        await asyncio.sleep(min(next(early_polls, POLL_INTERVAL_SECONDS), remaining))
        except TimeoutError: pass
        if self._scope_invalid: return self._scope_error()
        if advance_confirmed: return await self._report_advance(gs, turn_before, turn_after)
        detail = " Some game queries failed; the current turn cannot be reliably confirmed." if reads_failed else ""
        return self._outcome(f"WAITING: end-turn result unconfirmed after {END_TURN_TIMEOUT_SECONDS:g}s (requested from turn {turn_before}, last observed turn {turn_after}).{detail} {self.describe(self.last_status or TurnStatus())}. Run turn status to inspect diplomacy/popups, or use explicit recovery. The pending request is preserved; another end_turn call will only confirm it.", status="pending")
