from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import shlex
import uuid
from collections.abc import Callable
from functools import wraps

from civ_mcp import checkpoints, city_growth, city_workforce, city_yields, decision, game_launcher, game_lifecycle, lua as lq
from civ_mcp.scenario import COMMANDS as SCENARIO_COMMANDS
from civ_mcp._runtime_helpers import skip_completed
from civ_mcp.actions import (
    ActionContinuation, ActionIntent, ActionLifecycle, ActionPlan, _ActionEvidence, _ActionScope,
    _PendingAction, _action_result, _scope_probe, preparation_refusal,
)
from civ_mcp.checkpoints import CheckpointSource
from civ_mcp.congress import CongressProgress, congress_refusal
from civ_mcp.connection import GameConnection, LuaError
from civ_mcp.crash_effects import NativeEffectWitness
from civ_mcp.diplomacy import DiplomacyProgress, diplomacy_refusal
from civ_mcp import end_turn as _end_turn
from civ_mcp.end_turn import TurnProgress
from civ_mcp.gate import Gate
from civ_mcp.game_lifecycle import DiplomacyViewCleanup, PopupAttempt
from civ_mcp.lua import (
    admiral_effects, air_actions, archaeology, cities, city_decisions, city_queue, coastal_raid, combat_preview, contribution, convert_barbarians, diplomacy_close, district_purchase, espionage, formation_production,
    gdr_sacrifice, great_people, inquisition, map as map_queries, mode_actions, mode_reports, national_parks, notifications, pillage, priority_target, public_reports, rebase,
    guru, relationships, scenario_actions, religion_defense, religion_plan, religious_combat, remove_heresy, rock_band, rock_band_name, route_pillage, spread_followers,
    military_engineer, military_name, scout_cancel, spy_assignments, tile_actions, trade_origins, unit_formations, unit_promotions, unit_status, unit_tasks, unit_transforms, units, wmd_actions,
)
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua.carrier import aircraft_evidence, carrier_deck_history
from civ_mcp.lua.cities import observe_cities_response
from civ_mcp.lua.combat_evidence import CombatEvidence
from civ_mcp.lua.missile_cruiser import cruiser_defense_message, unknown_cruiser_share
from civ_mcp.lua.movement_evidence import MovementEvidence
from civ_mcp.lua.units import observe_units_response
from civ_mcp.narrate import (
    PRODUCTION_STATUS_TEXT,
    narrate_combat_estimate, narrate_move_discoveries, narrate_notification_message, narrate_notifications,
    narrate_score_comparison, narrate_settle_candidates, narrate_victory_warnings,
)
from civ_mcp.native_action_recovery import NativePurchaseWitness
from civ_mcp.operations import validate_arguments
from civ_mcp.results import ResultText
from civ_mcp.snapshot import pending_facts
from civ_mcp.runtime_journal import watch_scope
from civ_mcp.submission import audited_observation, begin_preparation, checkpoint_skips, complete_submission, current_journal_id, enter_submission

log = logging.getLogger(__name__)
LOAD_TIMEOUT, ACTION_CONFIRM_TIMEOUT, ACTION_CONFIRM_INTERVAL, VICTORY_REPORT_TIMEOUT = 180.0, 5.0, 0.15, 5.0
WMD_CONFIRM_TIMEOUT = 20.0
UNREGISTERED_CHECKPOINT_HINT = (
    "Native game autosaves (AutoSave_*) are never CLI-registered and cannot be loaded or recovered. "
    "Ordinary reload and recovery require a verified checkpoint from the current run. For an authorized historical test, use save load from the main menu with the original --source-run and --sha256."
)
_AUDITED_GAME_METHODS = frozenset({
    "scenario_unit_action", "sacrifice_to_gdr", "crippled_gdr_melee", "activate_great_person", "air_action", "add_belief", "air_pillage", "alert_unit", "appoint_governor", "assign_governor", "attack_unit", "automate_explore",
    "repair_route", "clear_contamination", "district_production", "building_production", "wonder_production", "harvest_resource", "plant_forest",
    "build_route", "cancel_explore", "cancel_unit_move", "change_government", "change_unit_formation", "choose_artifact", "choose_dedication",
    "choose_pantheon", "city_attack", "close_diplomacy_session", "coastal_raid_unit", "concert", "condemn_heretic", "convert_barbarians", "delete_unit", "designate_park", "diplomacy_respond",
    "evangelize_belief", "excavate_unit", "execute_lua", "form_alliance", "fortify_unit", "found_city", "found_religion", "heal_unit",
    "immortal_melee", "improve_tile", "kill_game", "launch_game", "launch_inquisition", "load_game_save", "load_save", "make_trade_route",
    "mode_action", "move_unit", "name_rock_band", "name_unit", "negotiate_incoming_trade", "open_world_congress", "patronize_great_person", "pillage_route", "pillage_unit", "priority_target",
    "promote_governor", "promote_unit", "propose_peace", "propose_trade", "purchase_item", "purchase_tile", "purchase_district", "edit_city_queue",
    "queue_wc_votes", "rebase_unit", "recruit_great_person", "reject_great_person", "religious_attack", "religious_heal", "review_governor_idle",
    "reload_game_save", "remove_feature", "remove_heresy", "remove_improvement", "repair_improvement",
    "resolve_city_capture", "respond_to_deal", "return_to_main_menu", "sacrifice_builder_charges",
    "send_diplomatic_action", "send_envoy", "keep_envoys", "set_city_focus", "set_city_production", "set_civic", "set_policies",
    "set_research", "skip_remaining_units", "skip_unit", "sleep_unit", "spread_religion", "spy_escape", "spy_mission",
    "spy_travel", "submit_congress", "teleport_to_city", "test_trade", "train_formation", "upgrade_unit", "vote_world_congress", "wake_unit", "wmd_strike", "silo_strike",
})


def _unregistered_checkpoint_message(save_name: str, refusal: str) -> str:
    names = checkpoints.registered_names()
    listed = ", ".join(names[-8:]) if names else "none recorded for this run"
    return (f"Error: UNREGISTERED_CHECKPOINT|{save_name} has no verified checkpoint in the current run, so its identity "
            f"cannot be verified; {refusal}. {UNREGISTERED_CHECKPOINT_HINT} Registered checkpoints for this run: {listed}.")


def _checkpoint_refusal(message: str, code: str) -> ResultText:
    return ResultText(message, kind="action", status="not_submitted", code=code, data={"submitted": False})


def _action_presentation(result: str, message: str) -> str:
    return ResultText(message, **{k: result.outcome[k] for k in ("kind", "status", "code", "data")}) if isinstance(result, ResultText) else message


def _bad_ints(*values, hi: int | None = None) -> bool:
    return any(type(v) is not int or v < 0 or (hi is not None and v > hi) for v in values)


def _delegate(owner: str, attr: str, *, rw: bool = False) -> property:
    return property(lambda self: getattr(getattr(self, owner), attr),
                    (lambda self, v: setattr(getattr(self, owner), attr, v)) if rw else None)


def _plan(
    kind: str, entity: tuple[str, int], query: str, confirm, *,
    tool: str | None = None, entrypoint: str | None = None, tag: str | None = None, noop_tag: bool = False,
    accepted: tuple[str, ...] | None = None, refused: str | None = None, context: str = "write",
    submit_context: str = "write", success: str = "", details: dict | None = None, intent: tuple | None = None,
    gamecore_query: str | None = None, continuation=None, recovery=None, **ev_kw,
) -> ActionPlan:
    tool = tool or kind
    if tag is not None:
        accepted = accepted or ((f"{tag}_REQUESTED|", f"{tag}_NOOP|") if noop_tag else (f"{tag}_REQUESTED|",))
        if noop_tag: ev_kw["noops"] = (f"OK:{tag}_NOOP",)
        refused = f"ERR:{tag}_REFUSED|" if refused is None else refused
    return ActionPlan(
        kind, entity, query, context=context, submit_context=submit_context, success=success,
        details=details or {}, intent=intent, gamecore_query=gamecore_query, continuation=continuation,
        recovery=recovery, evidence=_ActionEvidence(tool, entrypoint or tool, accepted, refused, confirm, **ev_kw),
    )


def _guard_pending_mutation(method):
    @wraps(method)
    async def guarded(self, *args, **kwargs):
        name = method.__name__
        if name == "send_diplomatic_action":
            action = kwargs.get("action", args[1] if len(args) > 1 else None)
            if isinstance(action, str) and action.upper() == "OPEN_BORDERS":
                name = "propose_trade"
        with audited_observation():
            blocked = await Gate(self).check(name, direct=True)
        if blocked:
            return blocked
        begin_preparation() if method.__name__ in _AUDITED_GAME_METHODS else enter_submission(external=True)
        return await method(self, *args, **kwargs)
    return guarded


def _spy_loss_notice(unit, before, after, notices):
    # The notification can have no native target, even with two spies on the
    # same tile. Surface corroboration without treating text as an ID receipt.
    if unit.unit_type != "UNIT_SPY" or not unit.name.strip() or after.turn != before.turn + 1:
        return None
    candidates = [n for n in notices if n.type_name in {"NOTIFICATION_SPY_KILLED", "NOTIFICATION_SPY_CAPTURED"}
                  and n.turn == after.turn and (n.x, n.y) == (unit.x, unit.y)
                  and getattr(n, "spy_unit_id", unit.unit_id) == unit.unit_id]
    if len(candidates) != 1 or min(unit.x, unit.y) < 0:
        return None
    notice, = candidates
    if hasattr(notice, "spy_unit_id"):
        return notice if unit.name in notice.summary else None
    names = [u for u in before.units.values() if u.unit_type == "UNIT_SPY"
             and u.name.strip() and u.name in notice.summary]
    if names != [unit] or any(u.unit_type == "UNIT_SPY" and u.name == unit.name for u in after.units.values()):
        return None
    return notice


class GameState:
    def __init__(self, connection: GameConnection):
        self.conn, self.record_native_action, self._pending_load = connection, None, False
        self.hotseat_handoff_journal_id: int | None = None
        self._replacement_journal_id: int | None = None
        self.reset_session()

    def _clear_world_caches(self) -> None:
        self._archaeology_history = archaeology.SessionHistory()
        self._admiral_samples = {}
        self._unit_history_scope: _ActionScope | None = None
        self._last_snapshot: lq.TurnSnapshot | None = None
        self._game_identity: tuple[str, int] | None = None
        self._local_player_id = 0

    def reset_session(self) -> None:
        self._clear_world_caches()
        self._pending_save, self._save_attempt, self._popup_unknown = False, None, None
        if hasattr(self, "_actions"):
            self._actions.pending = None
        self._actions, self._turn_progress = ActionLifecycle(self.conn), TurnProgress()
        self._diplomacy_cleanup, self._popup_attempt = DiplomacyViewCleanup(), PopupAttempt()
        self._diplomacy_progress, self._congress_progress = DiplomacyProgress(), CongressProgress()

    congress_pending = _delegate("_congress_progress", "pending")
    turn_pending = _delegate("_turn_progress", "pending")
    _pending_end_turn = _delegate("_turn_progress", "pending", rw=True)
    _pending_end_turn_from = _delegate("_turn_progress", "from_turn", rw=True)
    _pending_action = _delegate("_actions", "pending", rw=True)
    pending_action_summary = _delegate("_actions", "summary")
    pending_action_entrypoint = _delegate("_actions", "entrypoint")
    pending_action_entity = _delegate("_actions", "entity")
    pending_action_blocks_mutations = _delegate("_actions", "blocks_mutations")
    pending_action_tool = _delegate("_actions", "tool")
    pending_action_confirmation_entry = _delegate("_actions", "explicit_confirmation_entry")
    popup_pending = property(lambda self: self._popup_unknown is not None)
    diplomacy_pending = property(lambda self: self._diplomacy_progress.pending or self._diplomacy_cleanup.pending)
    pending_action_kind = property(lambda self: self._actions.view.kind if self._actions.view else None)
    handoff_pending = property(lambda self: self.hotseat_handoff_journal_id is not None)
    save_pending = property(lambda self: self._pending_save)
    replacement_pending = property(lambda self: self._pending_load)

    @property
    def last_action_confirmation(self) -> dict | None:
        return {**r.outcome, "message": str(r)} if (r := self._actions.last_confirmation) is not None else None

    @property
    def owned_journal_ids(self) -> set[int]:
        dip = self._diplomacy_progress
        owners = (self._actions.pending, self._congress_progress.request,
                  self._turn_progress if self.turn_pending else None,
                  self._popup_attempt if self.popup_pending else None,
                  self._diplomacy_cleanup if self._diplomacy_cleanup.pending else None, dip.trade, dip.incoming)
        ids = {o.journal_id for o in owners if o is not None} | {x for x in (
            dip.response_journal_id if dip.response is not None else None,
            self._save_attempt.get("journal_id") if self.save_pending and self._save_attempt is not None else None,
            self.hotseat_handoff_journal_id, self._replacement_journal_id if self.replacement_pending else None,
        ) if x is not None}
        return {i for i in ids if i is not None}

    def release_unsubmitted(self, journal_id: int) -> None:
        dip = self._diplomacy_progress
        for obj, attr in ((self._actions, "pending"), (self._congress_progress, "request"), (dip, "incoming"), (dip, "trade")):
            if (cur := getattr(obj, attr)) is not None and cur.journal_id == journal_id:
                setattr(obj, attr, None)
        if self._turn_progress.pending and self._turn_progress.journal_id == journal_id:
            self._turn_progress.reset()
        if dip.response_journal_id == journal_id:
            dip.response = None
        if self._diplomacy_cleanup.journal_id == journal_id:
            self._diplomacy_cleanup.token = None
        if self._popup_attempt.journal_id == journal_id:
            self._popup_unknown = self._popup_attempt.token = None
        if self._save_attempt is not None and self._save_attempt.get("journal_id") == journal_id:
            self._pending_save, self._save_attempt = False, None
        if self._replacement_journal_id == journal_id:
            self._pending_load = False

    async def confirm_hotseat_congress_handoff(self) -> str: return await self._congress_progress.confirm_hotseat_handoff(self.conn)

    async def congress_gate(self, *, allow_registered_turn: bool = False) -> str | None:
        if not self.congress_pending:
            return None
        result = await self._congress_progress.confirm(self.conn)
        req = self._congress_progress.request
        return result if req and not (allow_registered_turn and req.state == "REGISTERED" and not req.invalidated) else None

    def allows_incoming_trade_world(self, native_scope: str) -> bool:
        f = native_scope.split("|")
        if len(f) != 3 or not re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", f[1]) or not all(re.fullmatch(r"-?\d+", f[i]) for i in (0, 2)):
            return False
        return 0 <= int(f[0]) <= 63 and self._turn_progress.allows_diplomacy_world((f[1], int(f[2]), int(f[0])))

    @property
    def pending_recovery_facts(self) -> dict:
        details = {"replacement": {"journal_id": self._replacement_journal_id}} if self.replacement_pending else {}
        if self.hotseat_handoff_journal_id is not None:
            details["handoff"] = {"journal_id": self.hotseat_handoff_journal_id}
        if self.popup_pending:
            can_read = self._popup_attempt.token is not None and not self._popup_attempt.scope_invalid
            details["popup"] = {"request_id": self._popup_attempt.token, "journal_id": self._popup_attempt.journal_id,
                                "next_command": "popup dismiss" if can_read and not (self.replacement_pending or self.save_pending) else "save list"}
        if self.save_pending and self._save_attempt is not None:
            details["save"] = self._save_attempt
        if (a := self._actions.view) is not None:
            k, i = a.entity
            cmd = (f"unit excavate {i}" if a.kind == "excavate"
                   else f"unit action {i} designate_park" if a.kind == "designate_park"
                   else f"unit {a.intent[0].replace('_', '-')} {i}" if a.kind == "engineer_production" and a.intent
                   else f"unit choose-artifact {i} {a.intent[0]} {a.intent[1]}" if a.kind == "choose_artifact" and a.intent is not None
                   else f"unit improve {i} {shlex.quote(a.intent[1])} --x {a.intent[2]} --y {a.intent[3]}"
                   if a.kind == "tile_action" and a.intent is not None and len(a.intent) == 4
                   else "city list" if k == "city" else "unit list")
            if a.kind in ("concert", "evangelize_belief"):
                cmd = f"unit {a.kind.replace('_', '-')} {i}"
            elif a.kind == "add_belief" and a.intent:
                cmd = f"religion add-belief {shlex.quote(a.intent[0])}"
            elif a.kind == "scenario_unit_action" and a.intent:
                name, x, y = a.intent
                cmd = f"unit {name.replace('_', '-')} {i}" + (f" {x} {y}" if x is not None else "")
            elif a.kind == "sacrifice_to_gdr" and a.intent:
                cmd = f"unit sacrifice-to-gdr {i} {a.intent[0]} {a.intent[1]}"
            elif a.kind == "edit_city_queue" and a.intent:
                cmd = city_queue.command(i, *a.intent)
            elif a.kind == "purchase_district" and a.intent:
                district, x, y, currency = a.intent
                cmd = f"city district-purchase {i} {district} --x {x} --y {y} --yield {currency}"
            elif a.kind == "train_formation" and a.intent:
                cmd = f"city train-formation {i} " + " ".join(a.intent)
            elif a.kind == "set_policies" and a.intent:
                cmd = "policy set " + " ".join(shlex.quote(f"{slot}={card}") for slot, card in a.intent)
            elif a.kind == "wmd_strike" and a.intent:
                action, x, y, silo = a.intent
                cmd = (f"city silo-strike {i} {silo[0]} {silo[1]} {action} {x} {y}" if silo
                       else f"unit {action.replace('_', '-')} {i} {x} {y}")
            elif a.kind == "relationship" and a.intent:
                target, action = a.intent
                if self._actions.tool == "form_alliance":
                    cmd = f"diplomacy alliance {target} --type {action.removeprefix('ALLIANCE_')}"
                elif self._actions.tool == "propose_peace":
                    cmd = f"diplomacy peace {target}"
                else:
                    cmd = f"diplomacy action {target} {action}"
            details["action"] = {"journal_id": self._actions.pending.journal_id, "kind": a.kind, "entity": a.entity,
                                 "request_id": a.request_id, "acknowledged": a.acknowledged, "submitted": a.submitted, "next_command": cmd}
            if a.kind == "set_policies":
                details["action"]["message"] = "Use the original policy plan to confirm or continue its unstarted stage."
            elif self.pending_action_confirmation_entry is not None:
                details["action"]["message"] = "The original action is unresolved. Use the listed original command only to confirm it."
        if self._turn_progress.pending:
            last = self._turn_progress.last_status
            details["turn"] = {"journal_id": self._turn_progress.journal_id, "from_turn": self._turn_progress.from_turn,
                               "submitted": self._turn_progress.submission_confirmed, "phase": last.phase if last else "UNKNOWN"}
        if (c := self._congress_progress.request) is not None:
            details["congress"] = {"journal_id": c.journal_id, "kind": c.kind, "turn": c.turn, "phase": c.state}
        dip = self._diplomacy_progress
        if (att := dip.incoming) is not None:
            cmd = (f"trade respond {att.target} {'--accept' if att.action == 'ACCEPTED' else '--reject'}"
                   + (f" --fingerprint {att.expected_fingerprint}" if att.expected_fingerprint is not None else "")
                   if att.action in {"ACCEPTED", "REJECTED"} and not dip.scope_invalid else "trade pending")
            details["diplomacy"] = {"journal_id": att.journal_id, "kind": att.action, "player_id": att.target, "next_command": cmd, "inspect_command": "trade pending"}
        elif dip.trade is not None:
            details["diplomacy"] = {"journal_id": dip.trade.journal_id, "kind": "outgoing_trade",
                                    "player_id": dip.trade.target, "phase": dip.trade.phase, "next_command": "trade pending"}
        elif self._diplomacy_cleanup.pending and dip.response is None:
            details["diplomacy"] = {"journal_id": self._diplomacy_cleanup.journal_id, "kind": "diplomacy_cleanup",
                                    "next_command": "popup dismiss", "inspect_command": "diplomacy pending"}
        if dip.response is not None:
            details.setdefault("diplomacy", {"kind": "response", "journal_id": dip.response_journal_id})["response_journal_id"] = dip.response_journal_id
        return details

    def explicit_action_confirmation_required(self) -> str:
        pending = self._actions.unknown("repeat the identical request or explicitly confirm it; no new action submitted")
        return ResultText(f"{pending} Run pending for the exact confirmation command.", kind="action", status="not_submitted",
                          code="OUTCOME_UNKNOWN", data={"submitted": False, "blocked_by": "action", "next_command": "pending"})

    def _pending_unknown(self, reason: str = "confirmation deadline reached") -> str: return self._actions.unknown(reason, new_operation_blocked=True)

    async def confirm_pending_action(self, *, wait: bool = True) -> str:
        with audited_observation():
            return await self._actions.confirm(wait=wait, timeout=ACTION_CONFIRM_TIMEOUT, interval=ACTION_CONFIRM_INTERVAL)

    async def _execute_action(self, intent, prepare, **domain_options) -> str:
        self._actions.record_native_action = self.record_native_action
        timeout = WMD_CONFIRM_TIMEOUT if intent.kind == "wmd_strike" else ACTION_CONFIRM_TIMEOUT
        return await self._actions.execute(intent, prepare, gate=self._action_gate, known_identity=lambda: self._game_identity,
                                           timeout=timeout, interval=ACTION_CONFIRM_INTERVAL, **domain_options)

    async def _run_witness_action(self, kind: str, entity: tuple[str, int] | None, prepare, *,
                                  intent: tuple | None = None, details: dict | None = None, preflight=None, **domain_options) -> str:
        if preflight is not None and not asyncio.iscoroutinefunction(preflight):
            sync_pre = preflight
            async def preflight(): return sync_pre()
        return await self._execute_action(
            ActionIntent(kind, self.pending_action_entity if entity is None else entity, intent=intent, details=details or {}),
            prepare, preflight=preflight, **domain_options)

    async def _submit_witness(
        self, kind: str, entity: tuple[str, int] | None, *, build_query=None, build_submit=None, confirm=None, setup=None,
        intent: tuple | None = None, plan_intent=..., intent_details: dict | None = None, details=None,
        token_detail: bool = False, token: str | None = None, scoped: bool = False, gamecore_query=None,
        continuation=None, recovery=None, preflight=None, mismatch=None, present=None, scope=None, **plan_kw,
    ) -> str:
        async def prepare(s):
            tok = token or uuid.uuid4().hex
            if setup is not None:
                res = setup(s, tok)
                return await res if inspect.isawaitable(res) else res
            det = details(tok) if callable(details) else dict(details or {})
            if token_detail:
                det.setdefault("witness_token", tok)
            query = (build_query(s, tok) if scoped else build_query(tok)) if callable(build_query) else build_query
            code = build_submit(tok) if callable(build_submit) else build_submit
            confirm_fn = (lambda rows, _: confirm(rows, s, tok)) if scoped else (lambda rows, _: confirm(rows, tok))
            return _plan(
                kind, ("player", s.owner) if entity is None else entity, query, confirm_fn, details=det,
                intent=intent if plan_intent is ... else plan_intent,
                gamecore_query=gamecore_query(s, tok) if callable(gamecore_query) else gamecore_query,
                continuation=continuation(tok) if callable(continuation) else continuation,
                recovery=recovery(tok) if callable(recovery) else recovery, **plan_kw,
            ), code

        return await self._run_witness_action(kind, entity, prepare, intent=intent, details=intent_details,
                                              preflight=preflight, mismatch=mismatch, present=present, scope=scope)

    async def _dismiss_popup_preflight(self) -> str | None:
        try:
            await self.dismiss_popup()
        except (OSError, TimeoutError, LuaError):
            pass
        return self._popup_unknown if self.popup_pending else None

    async def _action_gate(self, entity: tuple[str, int] | None = None) -> str | None:
        if self.popup_pending: return self._popup_unknown
        if self._pending_load or self._pending_save: return "ERR:OUTCOME_UNKNOWN|Load or save completion is not confirmed; inspect or recover before gameplay."
        if blocked := await self.congress_gate(): return blocked
        if self._diplomacy_progress.pending: return self._diplomacy_progress.trade_summary()
        if self._diplomacy_cleanup.pending: return "ERR:OUTCOME_UNKNOWN|Native diplomacy cleanup is unconfirmed; dismiss_popup only confirms it."
        if self.turn_pending: return "ERR:OUTCOME_UNKNOWN|End-turn outcome is pending; confirm end_turn before gameplay."
        if entity is not None and entity[0] == "unit":
            entity = (entity[0], entity[1] % 65536)
        if self.pending_action_confirmation_entry is not None:
            return self.explicit_action_confirmation_required()
        pending = self._actions.view
        if pending is not None and (entity is None or entity == self.pending_action_entity
                                    or self.pending_action_blocks_mutations or pending.kind in ("pillage", "contribution")):
            await self.confirm_pending_action()
            if self._actions.view is not None:
                return self._pending_unknown("dependent action was not submitted")
        return None

    async def _query(self, lua: str, parser=None, *, context: str = "write", err_mode: str = "none"):
        lines = await (self.conn.execute_read if context == "read" else self.conn.execute_write)(lua)
        if err_mode != "none":
            for line in lines:
                if line.startswith("ERR:"):
                    if err_mode == "raise": raise ValueError(line)
                    return line
        return parser(lines) if parser is not None else lines

    async def _gameplay_rows(self, query: str, *, err_mode="none") -> tuple[list[str], bool]:
        # Capture eligibility in the report packet. A previous read (even on
        # this turn) cannot establish that the match is still playable.
        lines = await self._query(f"""do
{LUA_GAME_TERMINAL}
local known,finished=pcall(gameTerminal,Game.GetLocalPlayer())
if not known then print("GAME_OUTCOME_UNKNOWN")
elseif finished then print("GAMEPLAY_FINAL") end
end
{query}""", err_mode=err_mode)
        if "GAME_OUTCOME_UNKNOWN" in lines:
            raise LuaError("Game outcome unavailable for this report")
        final = "GAMEPLAY_FINAL" in lines
        if final:
            lines = [line for line in lines if line != "GAMEPLAY_FINAL"]
        return lines, final

    async def _maybe_confirm_before_read(self, on_confirmation: Callable[[str], None] | None) -> None:
        if self._actions.view is not None and self.pending_action_confirmation_entry is None:
            confirmation = await self.confirm_pending_action(wait=False)
            if self._actions.view is None and on_confirmation is not None:
                on_confirmation(confirmation)

    # ── Read Queries ──────────────────────────────────────────────────────────

    def _observe_unit_history(self, scope: _ActionScope) -> None:
        prior = self._unit_history_scope
        if prior and (prior.identity != scope.identity or prior.owner != scope.owner or prior.turn > scope.turn):
            self._admiral_samples.clear()
        self._unit_history_scope = scope
        self._archaeology_history.observe(scope)

    async def get_game_identity(self) -> tuple[str, int]:
        pending = self._actions.pending
        with watch_scope(pending.invalidate_witness if pending else None), watch_scope(self._turn_progress._invalidate_witness):
            return await self._read_game_identity()

    async def _read_game_identity(self) -> tuple[str, int]:
        lines = await self.conn.execute_write(_scope_probe("GAME_SCOPE", game_identity=True) + f'print("{lq.SENTINEL}")')
        if scopes := [line.split("|") for line in lines if line.startswith("GAME_SCOPE|")]:
            scope_known = self._actions.observe_scope_rows(scopes)
            self._turn_progress.observe_identity_rows(scopes)
            if len(scopes) != 1 or len(scopes[0]) != 5:
                raise ValueError("missing or ambiguous native scope")
            if scope_known:
                self._observe_unit_history(_ActionScope.from_fields(*scopes[0][1:]))
        if not (rows := [line.split("|") for line in lines if line.startswith("GAMESEED|")]):
            return ("unknown", 0)
        if len(rows) != 1 or len(rows[0]) != 3:
            raise ValueError("missing or ambiguous native identity")
        new_id = self._actions.observe_identity(*rows[0][1:])
        if self._game_identity is not None and new_id != self._game_identity:
            log.info("Game changed: %s → %s", self._game_identity, new_id)
            self._clear_world_caches()
            if self.popup_pending: self._popup_attempt.scope_invalid = True
            for owner in (self._diplomacy_cleanup, self._diplomacy_progress, self._congress_progress):
                owner.invalidate_scope()
        self._turn_progress.invalidate_scope(new_id)
        self._game_identity = new_id
        return self._game_identity

    async def get_game_overview(self, *, require_snapshot: bool = False) -> lq.GameOverview:
        await self._diplomacy_progress.ensure_observer(self.conn)
        ov = await self._query(lq.build_overview_query(), lq.parse_overview_response)
        self._local_player_id = ov.player_id
        if require_snapshot:
            self._last_snapshot = await self._take_snapshot(ov, require_complete=True)
        elif self._last_snapshot is None:
            try: self._last_snapshot = await self._take_snapshot(ov)
            except Exception: log.debug("Failed to bootstrap snapshot", exc_info=True)
        return ov

    async def check_game_over(self) -> lq.GameOverStatus | None:
        for ctx, build in (("write", lq.build_gameover_check), ("read", lq.build_gameover_check_gamecore)):
            try: return await self._query(build(), lq.parse_gameover_response, context=ctx)
            except Exception: log.debug("Game-over check failed in %s", "InGame" if ctx == "write" else "GameCore", exc_info=ctx == "read")
        raise ValueError("Game outcome unknown: both native contexts failed to confirm the outcome")

    async def get_units(self, *, on_confirmation: Callable[[str], None] | None = None) -> list[lq.UnitInfo]:
        await self._maybe_confirm_before_read(on_confirmation)
        rows, final = await self._gameplay_rows(lq.build_units_query())
        units = observe_units_response(rows).require_complete()
        if final:
            decision.close_units(units)
        return units

    async def get_cities(self, *, on_confirmation: Callable[[str], None] | None = None) -> tuple[list[lq.CityInfo], list[str]]:
        return (await self.observe_cities(on_confirmation=on_confirmation, require_count=False)).value

    async def observe_cities(self, *, on_confirmation: Callable[[str], None] | None = None, require_count: bool = True):
        await self._maybe_confirm_before_read(on_confirmation)
        rows, final = await self._gameplay_rows(lq.build_cities_query())
        observed = observe_cities_response(rows, require_count=require_count)
        if final:
            decision.close_cities(observed.value[0])
        return observed

    async def get_spies(self) -> list[lq.SpyInfo | lq.CapturedSpy]:
        lines, final = await self._gameplay_rows(lq.build_get_spies_query())
        roster = decision.parse_spies(lines)
        if final:
            decision.close_spies(roster)
        return roster

    async def _action_advice(self, query, parser, city_id=None):
        rows = await self._query(map_queries.build_advice_query(query, city_id),
                                 err_mode="raise" if city_id is None else "return")
        if isinstance(rows, str):
            return rows
        if rows[-1:] != ["ADVICE_VERIFIED"] or rows.count("ADVICE_VERIFIED") != 1:
            raise ValueError("Incomplete placement or builder advice check")
        return parser(rows[:-1])

    async def get_builder_tasks(self) -> lq.BuilderTaskReport:
        return await self._action_advice(lq.build_builder_tasks_query(), lq.parse_builder_tasks)

    async def get_threat_scan(self) -> list[lq.ThreatInfo]: return await self._query(lq.build_threat_scan_query(), lq.parse_threat_scan_response)
    async def get_decision_context(self, include=(), city_ids=(), view="brief") -> dict: return await decision.read_context(self, include, city_ids, view)
    async def get_city_yields(self, city_id=None, view="brief") -> dict: return await city_yields.read_context(self, city_id, view)
    async def get_city_growth(self, city_id=None, view="brief") -> dict: return await city_growth.read_context(self, city_id, view)
    async def get_city_workforce(self, city_id, view="brief") -> dict: return await city_workforce.read_context(self, city_id, view)
    async def get_pathing_estimate(self, unit_index: int, target_x: int, target_y: int) -> lq.PathingEstimate: return await self._query(lq.build_pathing_estimate_query(unit_index, target_x, target_y), lq.parse_pathing_estimate, err_mode="raise")
    async def get_victory_progress(self) -> lq.VictoryProgress: return await self._query(lq.build_victory_progress_query(), lq.parse_victory_progress_response)
    async def get_map_area(self, center_x: int, center_y: int, radius: int = 2) -> list[lq.TileInfo]:
        return await map_queries.read_core_map(self.conn, lambda lookup: lq.build_map_area_query(
            center_x, center_y, radius, resource_lookup=lookup), lq.parse_map_response, include_units=True)
    async def get_strategic_map(self) -> lq.StrategicMapData:
        return await map_queries.read_core_map(self.conn, lambda lookup: lq.build_strategic_map_query(
            resource_lookup=lookup), lq.parse_strategic_map_response)
    async def get_diplomacy(self) -> list[lq.CivInfo]:
        rows, final = await self._gameplay_rows(lq.build_diplomacy_query())
        civs = lq.parse_diplomacy_response(rows)
        if final:
            decision.close_diplomacy(civs)
        return civs

    async def get_tech_civics(self) -> lq.TechCivicStatus:
        rows, final = await self._gameplay_rows(lq.build_tech_civics_query())
        status = lq.parse_tech_civics_response(rows)
        if final:
            decision.close_research(status)
        return status

    async def get_deal_options(self, other_player_id: int) -> lq.DealOptions:
        if _bad_ints(other_player_id, hi=62):
            raise ValueError("Invalid trade partner")
        rows, final = await self._gameplay_rows(lq.build_deal_options_query(other_player_id), err_mode="raise")
        deal = lq.parse_deal_options_response(rows, expected_player=other_player_id)
        if final:
            deal.game_over, deal.alliance_eligible = True, False
            deal.resource_terms.clear()
            deal.our_luxuries, deal.their_luxuries, deal.our_strategics, deal.their_strategics = [], [], [], []
            deal.our_cities, deal.their_cities, deal.our_captive_offers, deal.their_captive_offers = [], [], [], []
        return deal

    async def get_policies(self, policy_type: str | None = None) -> lq.GovernmentStatus:
        rows, final = await self._gameplay_rows(lq.build_policies_query(policy_type), err_mode="raise")
        gov = lq.parse_policies_response(rows)
        if policy_type is not None and [p.policy_type for p in gov.available_policies] != [policy_type]:
            raise ValueError("POLICY_LOOKUP_MISMATCH|Requested card not confirmed")
        if final:
            gov.can_change_now, gov.change_reason, gov.available_policies = False, "GAME_OVER", []
        return gov

    async def get_governors(self, include_ineligible: bool = False) -> lq.GovernorStatus:
        rows, final = await self._gameplay_rows(lq.build_governors_query(include_ineligible))
        gov = lq.parse_governors_response(rows)
        if final:
            gov.game_over, gov.can_appoint, gov.available_to_appoint = True, False, []
            for governor in gov.appointed:
                governor.available_promotions = []
        return gov

    async def get_pantheon_status(self) -> lq.PantheonStatus: return await self._query(lq.build_pantheon_status_query(), lq.parse_pantheon_status_response)
    async def get_religion_founding_status(self) -> lq.ReligionFoundingStatus: return await self._query(lq.build_religion_beliefs_query(), lq.parse_religion_beliefs_response)
    async def get_religion_status(self) -> lq.ReligionStatus: return await self._query(lq.build_religion_status_query(), lq.parse_religion_status_response)
    async def get_trade_routes(self) -> lq.TradeRouteStatus:
        rows, final = await self._gameplay_rows(lq.build_trade_routes_query())
        status = lq.parse_trade_routes_response(rows)
        if final:
            decision.close_trade(status)
        return status

    async def get_trade_origins(self, unit_id: int) -> dict:
        return await self._guarded_report(lambda: trade_origins.build(unit_id), lambda rows: trade_origins.parse(rows, unit_id))

    async def get_trade_destinations(self, unit_index: int) -> list[lq.TradeDestination]:
        return await self._query(lq.build_trade_destinations_query(unit_index),
                                 lambda rows: lq.parse_trade_destinations_response(rows, expected_unit=unit_index))
    async def get_artifact_choices(self) -> str:
        lines = await self._query(archaeology.build_choices(_scope_probe("ARCHAEOLOGY_SCOPE")))
        scope_rows = [line for line in lines if line.startswith("ARCHAEOLOGY_SCOPE|")]
        if len(scope_rows) != 2 or scope_rows[0] != scope_rows[1]:
            return "ERR:ARTIFACT_CHOICES_UNKNOWN|Scope changed or incomplete"
        try:
            scope = _ActionScope.from_fields(*scope_rows[0].split("|")[1:])
        except (TypeError, ValueError):
            return "ERR:ARTIFACT_CHOICES_UNKNOWN|Scope unavailable"
        self._observe_unit_history(scope)
        report = []
        for line in lines:
            if line.startswith("ARCHAEOLOGY_SCOPE|"):
                continue
            if match := re.match(r"ARCHAEOLOGIST\|unit:([0-9]+)\|", line):
                line += self._archaeology_history.summary(int(match[1]))
            report.append(line)
        return "\n".join(report)

    async def get_dedications(self) -> lq.DedicationStatus: return await self._query(lq.build_dedications_query(), lq.parse_dedications_response)
    async def get_district_advisor(self, city_id: int, district_type: str) -> list[lq.DistrictPlacement] | str:
        return await self._action_advice(lq.build_district_advisor_query(city_id, district_type), lq.parse_district_advisor_response, city_id)
    async def get_wonder_advisor(self, city_id: int, wonder_name: str) -> list[lq.WonderPlacement] | lq.PlacedWonder | str:
        return await self._action_advice(lq.build_wonder_advisor_query(city_id, wonder_name), lq.parse_wonder_advisor_response, city_id)
    async def get_purchasable_tiles(self, city_id: int) -> list[lq.PurchasableTile] | str:
        return await self._action_advice(lq.build_purchasable_tiles_query(city_id), lq.parse_purchasable_tiles_response, city_id)
    async def get_great_people(self) -> list[lq.GreatPersonInfo]: return await self._query(lq.build_great_people_query(), lq.parse_great_people_response, err_mode="raise")
    async def get_great_people_report(self, individual_id=None, class_type=None): return await self._query(great_people.build_great_people_query(individual_id, class_type), great_people.parse_great_people_report, err_mode="raise")
    async def get_gp_advisor(self, unit_index: int) -> lq.GPAdvisorResult | str | None: return await self._query(lq.build_gp_advisor_query(unit_index), lq.parse_gp_advisor_response, err_mode="return")
    async def get_notifications(self) -> list[lq.GameNotification]: return (await self.observe_notifications()).value

    async def observe_notifications(self):
        rows, final = await self._gameplay_rows(lq.build_notifications_query())
        observed = notifications.observe_notifications_response(rows)
        if final:
            decision.close_notifications(observed.value)
        return observed

    async def _guarded_report(self, build_fn, parse_fn, *, state: str | None = None) -> dict:
        try: source = build_fn()
        except ValueError as error: return {"status": "error", "data": None, "error": str(error)}
        try: return parse_fn(await (self.conn.execute_in_named_state(state, source) if state else self.conn.execute_write(source)))
        except (LuaError, OSError, TimeoutError, ValueError) as error: return {"status": "unknown", "data": None, "error": str(error)}

    async def get_public_report(self, section: str, **options) -> dict:
        report = await self._guarded_report(lambda: public_reports.build(section, **options), lambda l: public_reports.parse(l, section=section), state="InGame")
        if section == "great-people-history" and report.get("data"):
            identity = report["identity"]
            self._observe_unit_history(_ActionScope(identity["civilization"], identity["seed"], identity["turn"], identity["player_id"]))
            await admiral_effects.observe(self, report)
        return report
    async def get_air_targets(self, unit_id: int, action: str) -> dict:
        return await self._guarded_report(lambda: air_actions.build_targets(unit_id, action),
                                          lambda rows: air_actions.parse_targets(rows, unit_id, action))

    async def get_wmd_status(self) -> dict:
        return await self._guarded_report(wmd_actions.build_status, wmd_actions.parse_status)

    async def get_coastal_raid_targets(self, unit_id: int) -> dict:
        return await self._guarded_report(lambda: coastal_raid.build_targets(unit_id),
                                          lambda rows: coastal_raid.parse_targets(rows, unit_id))

    async def get_heroes(self, city_id: int) -> dict:
        return await self._guarded_report(lambda: mode_reports.build_heroes(city_id),
                                          lambda rows: mode_reports.parse_heroes(rows, city_id))

    async def get_mode_actions(self, unit_id: int) -> dict:
        return await self._guarded_report(lambda: mode_reports.build_options(unit_id),
                                          lambda rows: mode_reports.parse_options(rows, unit_id))

    async def get_unit_naming(self, unit_id: int) -> dict:
        return await self._guarded_report(lambda: military_name.build_options(unit_id),
                                          lambda rows: military_name.parse_options(rows, unit_id))

    async def get_unit_formations(self, unit_id: int) -> dict: return await self._guarded_report(lambda: unit_formations.build_options(unit_id), unit_formations.parse_options)

    async def get_empire_resources(self) -> tuple[list[lq.ResourceStockpile], list[lq.OwnedResource], list[lq.NearbyResource], dict[str, int], bool | None]:
        lines = await self._query(lq.build_empire_resources_query())
        markers = [r for r in lines if r.startswith("RESOURCE_SCAN|")]
        known = {"RESOURCE_SCAN|true|true": True, "RESOURCE_SCAN|true|false": False}.get(markers[0]) if len(markers) == 1 else None
        return (*lq.parse_empire_resources_response(lines), known)

    async def get_settle_advisor(self, unit_index: int) -> str:
        lines = await self._query(lq.build_settle_advisor_query(unit_index))
        error = next((line for line in lines if line.startswith("ERR:")), None)
        if error: return "Error: " + error.removeprefix("ERR:")
        preview = map_queries.parse_founding_preview(lines[0] if lines else "", unit_index)
        candidates = lq.parse_settle_advisor_response(lines)
        terrain = (narrate_settle_candidates(candidates) if candidates else
                   "No local settlement terrain candidates confirmed within 5 tiles; use map settle-global for a separate revealed-map scan.")
        return preview + "\n" + terrain

    async def get_global_settle_scan(self, **region) -> list[lq.SettleCandidate]:
        lines = await self._query(lq.build_global_settle_scan(**region), err_mode="raise")
        return lq.parse_settle_advisor_response(lines)

    async def get_city_queue(self, city_id: int) -> dict:
        return await self._guarded_report(lambda: city_queue.options(city_id),
                                          lambda rows: city_queue.report(city_queue.parse(rows, city_id)))

    async def get_district_purchase_quote(self, city_id: int, district_type: str, x: int, y: int, yield_type: str = "YIELD_GOLD") -> dict:
        args = (city_id, district_type, x, y, yield_type)
        return await self._guarded_report(
            lambda: district_purchase.options(*args),
            lambda rows: district_purchase.parse_options(rows, *args),
        )

    async def get_formation_production(self, city_id: int, unit_type: str) -> dict:
        return await self._guarded_report(
            lambda: formation_production.options(city_id, unit_type),
            lambda rows: formation_production.parse_options(rows, city_id, unit_type),
        )

    async def list_city_production(self, city_id: int, item_type: str | None = None, item_name: str | None = None) -> list[lq.ProductionOption]:
        if (_bad_ints(city_id) or (item_type is None) != (item_name is None)
                or (item_type is not None and (item_type not in {"UNIT", "BUILDING", "DISTRICT", "PROJECT"}
                                               or not isinstance(item_name, str) or not re.fullmatch(item_type + r"_[A-Z0-9_]+", item_name)))):
            raise ValueError("Provide a full city ID; item_type UNIT/BUILDING/DISTRICT/PROJECT and item_name must be paired.")
        rows, final = await self._gameplay_rows(lq.build_city_production_query(city_id, item_type, item_name))
        options = lq.parse_city_production_response(rows, expected_city=city_id)
        if final:
            decision.close_production(options)
        if item_name is not None and (not options or (item_type != "DISTRICT" and len(options) != 1)
                                     or any((o.category, o.item_name) != (item_type, item_name) for o in options)):
            raise ValueError("Mismatched production item")
        return options

    async def get_unit_status(self, unit_id: int) -> dict:
        report = await self._guarded_report(lambda: unit_status.build(unit_id),
                                            lambda rows: unit_status.parse(rows, unit_id), state="InGame")
        data = report["data"]
        if data and data.get("unit_type") == "UNIT_BATTERING_RAM":
            await combat_preview.observe_ram_modifiers(self, report)
        if data and data.get("unit_type") == "UNIT_SCOUT":
            operation = await self._guarded_report(lambda: unit_status.build_scout_operation(data),
                                                   lambda rows: unit_status.parse_scout_operation(rows, data),
                                                   state="GameCore_Tuner")
            data["auto_exploring"] = operation.get("auto_exploring")
            if data["auto_exploring"] is None:
                report["unknown_fields"].append("auto_exploring")
                report["status"] = "partial"
        if data and (data.get("unit_type") == "UNIT_ARCHAEOLOGIST" or data.get("unit_state") == "absent"):
            self._observe_unit_history(_ActionScope(data["civ"], data["seed"], data["turn"], data["owner"]))
            if data.get("unit_state") == "absent":
                if not self._archaeology_history.confirmed_removal(unit_id):
                    return {"status": "unknown", "data": None, "error": "UNIT_ABSENT"}
                data.update(unit_type="UNIT_ARCHAEOLOGIST", unit_state="removed", can_excavate_here=False)
            data.update(self._archaeology_history.counts(unit_id))
            report["unknown_fields"].append("remaining_digs")
            report["status"] = "partial"
        return report

    async def get_unit_promotions(self, unit_id: int) -> lq.UnitPromotionStatus:
        try: return unit_promotions.parse(await self.conn.execute_in_named_state("InGame", unit_promotions.build(unit_id)), unit_id)
        except (LuaError, OSError, TimeoutError, ValueError) as error: return unit_promotions.unavailable(unit_id, str(error))

    async def get_city_states(self) -> lq.EnvoyStatus:
        if isinstance(scope := await self._actions.prepare_scope(self._game_identity), str): raise ValueError(scope)
        ui = await self._query(lq.build_city_states_query(), lq.parse_city_states_response)
        return await self.confirm_city_states(scope, ui)

    async def confirm_city_states(self, scope: _ActionScope, ui: lq.EnvoyStatus) -> lq.EnvoyStatus:
        # An empty UI cache masks every per-target permission. Only GameCore
        # can confirm whether the current balance is actually zero.
        eligibility = {c.player_id: c.can_send_envoy for c in ui.city_states} if ui.tokens_available else {}
        lines = await self._query(lq.build_city_states_observation(scope.owner, scope.civilization, scope.seed, scope.turn, eligibility), context="read")
        if any(l.startswith("ERR:") for l in lines) or sum(l.startswith("TOKENS|") for l in lines) != 1:
            raise ValueError("City-state engine observation unavailable: " + "; ".join(lines))
        # Reuse the closing scope packet to check the UI-only permissions.
        # GameCore echoes the opening flags. It cannot grant a permission.
        guard = """
local known,over=pcall(gameTerminal,me)
if not known then print("GAME_OUTCOME_UNKNOWN") elseif over then print("GAMEPLAY_FINAL") end
""" + _scope_probe("ACTION_SCOPE")
        tail, final = await self._gameplay_rows(lq.build_city_states_query(after=guard))
        if not tail or tail[-1] != f"ACTION_SCOPE|{scope.civilization}|{scope.seed}|{scope.turn}|{scope.owner}":
            raise ValueError("City-state local world/player/turn changed during observation")
        closing = lq.parse_city_states_response(tail[:-1])
        status = lq.parse_city_states_response(lines)
        if any(city.player_id == scope.owner for city in status.city_states):
            raise ValueError("Local player cannot be an envoy recipient")
        status.game_over = ui.game_over or final or closing.game_over
        stable_balance = ui.tokens_available == status.tokens_available == closing.tokens_available
        if status.game_over or not status.tokens_available:
            status.can_keep_envoys = False
        elif stable_balance and ui.can_keep_envoys is closing.can_keep_envoys:
            status.can_keep_envoys = ui.can_keep_envoys
        else:
            status.can_keep_envoys = None
        opening_by_id = {c.player_id: c for c in ui.city_states}
        closing_by_id = {c.player_id: c for c in closing.city_states}
        for city in status.city_states:
            first, last = opening_by_id.get(city.player_id), closing_by_id.get(city.player_id)
            same_target = (first is not None and last is not None and first.name == city.name == last.name
                           and first.city_state_type == city.city_state_type == last.city_state_type)
            # Envoys can still be sent during a war. Read the two properties independently.
            if not same_target or not (first.is_at_war is city.is_at_war is last.is_at_war):
                city.is_at_war = None
            if (not same_target or str(scope.owner) in (city.known_rival_envoys or {})
                    or not (first.known_rival_envoys == city.known_rival_envoys == last.known_rival_envoys)):
                city.known_rival_envoys = None
            if status.game_over or not status.tokens_available:
                city.can_send_envoy = False
                continue
            if first is None or last is None or not stable_balance:
                city.can_send_envoy = None
                continue
            # Compare every revealed capital: a hidden middle sample must
            # not mask a switch between the opening and closing UI reads.
            samples = (first, city, last)
            capitals = {c.capital_city_id for c in samples if c.capital_city_id is not None}
            facts = {(c.name, c.city_state_type, c.effective_envoys, c.suzerain_id, c.suzerain_name,
                      c.can_send_envoy) for c in samples}
            if len(capitals) > 1 or len(facts) != 1:
                city.can_send_envoy = None
        return status

    async def get_religion_defense(self) -> religion_defense.ReligionDefense:
        report = religion_defense.ReligionDefense()
        for label, ctx, q in (("InGame", "write", religion_defense.build_query), ("GameCore", "read", religion_defense.build_core_query),
                              ("InGame:final", "write", religion_defense.build_final_scope_query)):
            try: report.add(await self._query(q(), context=ctx))
            except (LuaError, OSError, asyncio.IncompleteReadError) as exc: report.unavailable.append(f"{label}: {type(exc).__name__}")
        return report

    def parse_congress(self, lines: list[str]) -> lq.WorldCongressStatus:
        requests = {q.token: q for q in self._congress_progress.vote_requests if not q.invalidated}
        return lq.parse_world_congress_response(lines, vote_tokens=set(requests), vote_requests=requests)

    async def get_world_congress(self) -> lq.WorldCongressStatus:
        lines, final = await self._gameplay_rows(lq.build_world_congress_query())
        if not any(line.startswith(("WC_STATUS|", "ERR:NO_WORLD_CONGRESS|")) for line in lines):
            raise LuaError("World Congress status is unknown")
        status = self.parse_congress(lines)
        if final:
            decision.close_congress(status)
        return status

    async def get_combat_preview(self, unit_id: int, target_x: int, target_y: int, *, immortal_melee: bool = False) -> str:
        result = {
            "status": "unknown", "source": "InGame CombatManager native simulation",
            "strength_source": "Native COMBAT_STRENGTH + STRENGTH_MODIFIER; no base-unit fallback",
            "damage_source": "Native DAMAGE_TO for each side",
            "eligibility_source": "Runtime current-turn preflight from native movement, ZOC, path and CanStartOperation if reached; refusal alone is not an engine rule",
            "request": {"unit_id": unit_id, "target_x": target_x, "target_y": target_y},
            "eligibility": "unknown", "estimate": None,
            "limitations": "Current native estimate only; does not guarantee actual damage, survival, or next-turn state. No attack submitted.",
        }
        if immortal_melee:
            result["request"]["immortal_melee"] = True
        response = lambda reason: json.dumps(result | {"reason": reason}, ensure_ascii=False, allow_nan=False)
        if any(pending_facts(self).values()): return response("Pending operation exists; confirm its original request first. Preview did not read, confirm or clear it.")
        if _bad_ints(unit_id, target_x, target_y): return response("Expected original full unit ID and nonnegative integer target coordinates.")
        if isinstance(scope := await self._actions.prepare_scope(self._game_identity), str): return response(scope)
        if any(pending_facts(self).values()): return response("Pending operation appeared during the scope read; preview not queried.")
        token, scope_info = uuid.uuid4().hex, {"civilization": scope.civilization, "seed": scope.seed, "turn": scope.turn, "owner": scope.owner}
        try:
            rows = [l for r in await self._query(lq.build_combat_estimate_query(
                unit_id, target_x, target_y, immortal_melee=immortal_melee, preview_scope=(scope.civilization, scope.seed, scope.turn, scope.owner), preview_token=token))
                for l in r.splitlines()]
            if any(pending_facts(self).values()): return response("Pending operation appeared during preview; estimate discarded without confirmation.")
            refused, estimates = [r for r in rows if r.startswith("COMBAT_PREVIEW_INELIGIBLE|")], [r for r in rows if r.startswith("NATIVE_ESTIMATE|")]
            binding = combat_preview.parse_binding(rows, token, unit_id, target_x, target_y, scope.owner)
            if binding is None or len(rows) != 2 or (len(estimates), len(refused)) not in {(1, 0), (0, 1)}:
                return response("; ".join(r for r in rows if r.startswith(("ESTIMATE_UNKNOWN|", "ERR:"))) or "Native preview receipts conflict or binding is unavailable or ambiguous.")
            if refused:
                if (reason := combat_preview.parse_refusal(refused[0], token)) is None:
                    return response("Native refusal identity or reason is unavailable or malformed.")
                result.update(binding, eligibility="current_turn_preflight_refused", scope=scope_info)
                return response(reason)
            est = lq.parse_combat_estimate(estimates, 0, 0, allow_fractional=True)
            if est is None or (est.attacker_hp, est.defender_hp) != (binding["attacker"]["hp"], binding["target"]["hp"]):
                return response("Native estimate or bound actor/target HP is unavailable or inconsistent.")
            if est.is_ranged != (binding["mode"] in {"RANGED", "BOMBARD"}):
                return response("Native mode and estimate disagree.")
            binding["attacker"].update(type=est.attacker_type, hp=est.attacker_hp, strength=est.attacker_cs)
            binding["target"].update(type=est.defender_type, hp=est.defender_hp, strength=est.defender_cs)
            result.update(binding, status="estimated", eligibility="current_turn_preflight_passed", scope=scope_info,
                          damage_to_attacker=est.est_damage_to_attacker, damage_to_target=est.est_damage_to_defender)
            result.pop("estimate")
            return json.dumps(result, ensure_ascii=False, allow_nan=False)
        except (OSError, TimeoutError, LuaError, ValueError):
            return response("Native combat preview unavailable; no substitute strengths or damage calculated.")

    # ── Spy, Movement, Combat, Settlement, Readiness ──────────────────────────

    async def _assign_spy(self, unit_id: int, mission: str, x: int, y: int, entrypoint: str) -> str:
        mission = mission.upper() if isinstance(mission, str) else mission

        def preflight():
            if _bad_ints(unit_id, x, y) or not isinstance(mission, str) or mission not in spy_assignments.OPERATIONS:
                return ResultText("Error: INVALID_SPY_ASSIGNMENT|Expected unit ID, target coordinates and a supported mission",
                                  kind="action", status="not_submitted", code="INVALID_SPY_ASSIGNMENT", data={"submitted": False})

        return await self._submit_witness(
            "spy_assignment", ("unit", unit_id), tag="SPY_ASSIGNMENT", noop_tag=True, tool="spy_action", entrypoint=entrypoint, intent=(mission, x, y),
            preflight=preflight,
            scoped=True, build_query=lambda s, t: spy_assignments.build_spy_assignment_query(unit_id, mission, x, y, t),
            build_submit=lambda t: spy_assignments.build_spy_assignment(unit_id, mission, x, y, t),
            confirm=lambda r, s, t: spy_assignments.parse_spy_assignment(r, unit_id, mission, t, x, y, s.owner, s.turn),
            guidance="Repeat the original spy assignment to confirm its start only. ",
        )

    @_guard_pending_mutation
    async def spy_travel(self, unit_index: int, target_x: int, target_y: int) -> str: return await self._assign_spy(unit_index, "TRAVEL", target_x, target_y, "spy_travel")
    @_guard_pending_mutation
    async def spy_mission(self, unit_index: int, mission_type: str, target_x: int, target_y: int) -> str: return await self._assign_spy(unit_index, mission_type, target_x, target_y, "spy_mission")

    @_guard_pending_mutation
    async def spy_escape(self, unit_id: int, district_type: str) -> str:
        if _bad_ints(unit_id): raise ValueError("A full native spy identity is required")
        route, token = district_type.strip().upper(), uuid.uuid4().hex
        return await self._submit_witness(
            "spy_escape", ("unit", unit_id), tool="spy_action", entrypoint="spy_escape", accepted=("SPY_ESCAPE_REQUESTED|",),
            token=token, intent_details={"item": route}, details={"item": route, "witness_token": token, "full_id": unit_id},
            build_query=lambda t: lq.build_verify_spy_escape(unit_id, route, t),
            build_submit=lq.build_spy_escape_route(unit_id, route, witness_token=token),
            confirm=lambda r, t: espionage.confirm_spy_escape(r, unit_id, route, t),
        )

    @_guard_pending_mutation
    async def move_unit(self, unit_index: int, target_x: int, target_y: int) -> str:
        details, movement_scope = {"target": (target_x, target_y), "witness_token": uuid.uuid4().hex}, None

        revealed_before: set[tuple[int, int]] | None = None

        def setup(scope, _tok):
            nonlocal movement_scope
            movement_scope, token = scope, details["witness_token"]
            evidence = MovementEvidence(unit_index, scope.owner, scope.identity, scope.turn, token, details["target"])
            def remember(_receipt, rows):
                nonlocal revealed_before
                try: revealed_before = map_queries.parse_revealed_tiles_seed(rows)
                except ValueError: log.debug("Pre-move visibility baseline unavailable", exc_info=True)
            return _plan(
                "move", ("unit", unit_index), lq.build_unit_position_query(unit_index, move_target_x=target_x, move_target_y=target_y, witness_token=token),
                evidence.confirm, tool="unit_action", entrypoint="move_unit", accepted=("MOVING_TO|", "CAPTURE_MOVE|"),
                details=details, success=f"MOVING_TO|{target_x},{target_y}", recovery=NativeEffectWitness("move", (unit_index, target_x, target_y), token),
                invalidates_scope=evidence.invalidates_scope, prepare_confirmation=remember,
            ), lq.build_move_unit(unit_index, target_x, target_y, witness_token=token, seed_visibility=True)

        async def present(result):
            if (isinstance(result, ResultText) and result.outcome["status"] == "confirmed" and "|BLOCKED" not in result
                    and revealed_before is not None and movement_scope is not None):
                try:
                    if pos := re.search(r"now_at:(\d+),(\d+)", result):
                        x, y = map(int, pos.groups())
                        tiles = await map_queries.read_core_map(self.conn, lambda lookup: movement_scope.guard(
                            lq.build_post_move_visibility_query(x, y, resource_lookup=lookup)), lq.parse_post_move_visibility, include_units=True)
                        if newly := {(tx, ty) for tx, ty, _ in tiles} - revealed_before:
                            result = _action_presentation(result, result + "\n" + narrate_move_discoveries(
                                [(tx, ty, meta) for tx, ty, meta in tiles if (tx, ty) in newly], len(newly)))
                except (OSError, TimeoutError, LuaError, ValueError):
                    log.debug("Post-move visibility unavailable", exc_info=True)
            return result

        return await self._submit_witness("move", ("unit", unit_index), setup=setup, intent_details={"target": details["target"]},
                                          preflight=self._dismiss_popup_preflight, present=present)

    @_guard_pending_mutation
    async def air_action(self, unit_id: int, action: str, target_x: int, target_y: int) -> str:
        if not isinstance(action, str) or action not in air_actions.AIR_ACTIONS or _bad_ints(unit_id, target_x, target_y, hi=2147483647):
            return "Error: INVALID_AIR_ACTION|Expected an air action, full unit ID and nonnegative integer coordinates."
        args = (unit_id, action, target_x, target_y)
        return await self._submit_witness(
            action, ("unit", unit_id), tag="AIR_ACTION", tool="unit_action", entrypoint="air_action",
            intent=(target_x, target_y), details={"target": (target_x, target_y)}, token_detail=True,
            explicit_confirmation=True, tool_action=action,
            build_query=lambda t: air_actions.build_query(*args, t),
            build_submit=lambda t: air_actions.build_submit(*args, t),
            confirm=lambda rows, t: air_actions.parse_confirmation(rows, *args, t),
            guidance=f"Repeat {action} with the original unit and destination to confirm only. ",
        )

    @_guard_pending_mutation
    async def wmd_strike(self, unit_id: int, action: str, target_x: int, target_y: int) -> str:
        return await self._wmd_strike(unit_id, action, target_x, target_y)

    @_guard_pending_mutation
    async def silo_strike(self, city_id: int, source_x: int, source_y: int, action: str, target_x: int, target_y: int) -> str:
        return await self._wmd_strike(city_id, action, target_x, target_y, (source_x, source_y))

    async def _wmd_strike(self, actor_id, action, x, y, silo=None) -> str:
        try:
            strike = wmd_actions.Strike(actor_id, action, x, y, silo)
        except ValueError as exc:
            return preparation_refusal([f"ERR:INVALID_WMD_INTENT|{exc}"])
        return await self._submit_witness(
            "wmd_strike", ("city" if silo else "unit", actor_id), tag="WMD",
            tool="silo_strike" if silo else "unit_action", entrypoint="silo_strike" if silo else "wmd_strike",
            intent=strike.intent, details={"action": action, "target": (x, y), "silo": silo},
            explicit_confirmation=True, tool_action=action, token_detail=True,
            build_submit=strike.submit, build_query=strike.query, confirm=strike.confirm,
            guidance="Repeat the exact original strike while pending to confirm only. ",
        )

    @_guard_pending_mutation
    async def coastal_raid_unit(self, unit_id: int, target_x: int, target_y: int) -> str:
        if _bad_ints(unit_id, target_x, target_y, hi=0xFFFFFFFF):
            return "Error: INVALID_RAID_INTENT|Expected a full unit ID and nonnegative integer coordinates."
        target = (target_x, target_y)
        return await self._submit_witness(
            "coastal_raid", ("unit", unit_id), tag="COASTAL_RAID", tool="unit_action", entrypoint="coastal_raid_unit",
            intent=target, details={"target": target}, token_detail=True, scoped=True,
            build_query=lambda _, t: coastal_raid.build_query(unit_id, *target, t),
            build_submit=lambda t: coastal_raid.build_submit(unit_id, *target, t),
            confirm=lambda rows, s, t: coastal_raid.confirm(rows, s.owner, unit_id, target, t),
            guidance="Repeat the original coastal raid with the same unit and target to confirm only. ",
        )

    @_guard_pending_mutation
    async def air_pillage(self, unit_id: int, target_x: int, target_y: int) -> str:
        from civ_mcp.lua import air_pillage

        if _bad_ints(unit_id, target_x, target_y):
            return "Error: INVALID_AIR_PILLAGE_INTENT|Expected original aircraft ID and nonnegative plot coordinates."
        target = (target_x, target_y)
        return await self._submit_witness(
            "air_pillage", ("unit", unit_id), tag="AIR_PILLAGE", tool="unit_action", entrypoint="air_pillage",
            intent=target, details={"target": target}, token_detail=True, scoped=True,
            build_query=lambda _, t: air_pillage.build_air_pillage_query(unit_id, *target, t),
            build_submit=lambda t: air_pillage.build_air_pillage(unit_id, *target, t),
            confirm=lambda rows, scope, t: air_pillage.confirm(rows, scope.owner, unit_id, *target, t),
            guidance="Repeat the original air_pillage request to confirm only. ",
        )

    @_guard_pending_mutation
    async def mode_action(self, unit_id: int, action: str, target_x: int | None = None, target_y: int | None = None) -> str:
        if (not isinstance(action, str) or action not in mode_actions.HANDLERS or _bad_ints(unit_id, hi=2147483647)
                or validate_arguments("unit_action", locals())):
            return "Error: INVALID_MODE_ACTION|Expected the original unit ID, mode action and matching target."
        handler, tag = mode_actions.HANDLERS[action]
        target = None if target_x is None else (target_x, target_y)

        def prepare(scope, token):
            request = mode_actions.Request(unit_id, action, target, scope.owner, token)
            return _plan(
                action, ("unit", unit_id), handler.build_query(request), lambda rows, _: handler.confirm(rows, request),
                tag=tag, tool="unit_action", entrypoint="mode_action", intent=target or (),
                details={"witness_token": token, "target": target}, explicit_confirmation=True, tool_action=action,
                guidance=f"Repeat {action} with the original unit and target to confirm only. ",
            ), handler.build_submit(request)

        return await self._submit_witness(action, ("unit", unit_id), intent=target or (), setup=prepare)

    @_guard_pending_mutation
    async def rebase_unit(self, unit_id: int, target_x: int, target_y: int) -> str:
        if _bad_ints(unit_id, target_x, target_y):
            return "Error: INVALID_REBASE_INTENT|Expected the original unit ID and nonnegative integer base coordinates."
        return await self._submit_witness(
            "rebase", ("unit", unit_id), tag="REBASE", tool="unit_action", entrypoint="rebase_unit",
            intent=(target_x, target_y), details={"target": (target_x, target_y)}, token_detail=True,
            build_query=lambda t: rebase.build_rebase_query(unit_id, target_x, target_y, t),
            build_submit=lambda t: rebase.build_rebase(unit_id, target_x, target_y, t),
            confirm=lambda r, t: rebase.parse_rebase_confirmation(r, unit_id, target_x, target_y, t),
            guidance="Repeat the original unit rebase and destination to confirm only. ",
        )

    @_guard_pending_mutation
    async def attack_unit(self, unit_index: int, target_x: int, target_y: int) -> str: return await self._attack_and_confirm(("unit", unit_index), target_x, target_y)
    @_guard_pending_mutation
    async def immortal_melee(self, unit_index: int, target_x: int, target_y: int) -> str:
        return await self._attack_and_confirm(("unit", unit_index), target_x, target_y, immortal_melee=True)

    @_guard_pending_mutation
    async def crippled_gdr_melee(self, unit_id: int, target_x: int, target_y: int) -> str:
        if _bad_ints(unit_id, target_x, target_y):
            return "Error: INVALID_GDR_MELEE|Expected a unit ID and nonnegative integer coordinates."
        return await self._attack_and_confirm(("unit", unit_id), target_x, target_y, gdr_melee=True)

    @_guard_pending_mutation
    async def city_attack(self, city_id: int, target_x: int, target_y: int) -> str: return await self._attack_and_confirm(("city", city_id), target_x, target_y)

    async def _attack_and_confirm(self, entity: tuple[str, int], target_x: int, target_y: int, *, immortal_melee: bool = False, gdr_melee: bool = False) -> str:
        order = "immortal_melee" if immortal_melee else "crippled_gdr_melee" if gdr_melee else "attack"
        intent = {"target": (target_x, target_y), "order": order}
        kind = "crippled_gdr_melee" if gdr_melee else "attack"
        unknown_est = "Combat estimate unknown (native preview unavailable; conditional modifiers uncomputed).\n"
        estimate, estimate_str = None, ""

        async def preflight():
            nonlocal estimate, estimate_str
            estimate, estimate_str = None, ""
            if entity[0] == "unit":
                estimate_str = unknown_est
                if blocked := await self._dismiss_popup_preflight(): return blocked
                try:
                    preview = lq.build_combat_estimate_query(entity[1], target_x, target_y, immortal_melee=immortal_melee, gdr_melee=gdr_melee)
                    if estimate := lq.parse_combat_estimate(await self._query(preview), 0, 0):
                        estimate_str = narrate_combat_estimate(estimate) + "\n"
                except (OSError, TimeoutError, LuaError, ValueError):
                    log.debug("Combat estimate unavailable", exc_info=True)

        def setup(scope, tok):
            city_tok, siege_tok = (tok, None) if entity[0] == "city" else (None, tok)
            evidence = CombatEvidence(entity, scope.owner, scope.identity, scope.turn, (target_x, target_y), city_tok, siege_tok)
            query = lq.build_city_attack_followup(entity[1], target_x, target_y, city_tok) if city_tok else lq.build_attack_followup_query(target_x, target_y, entity[1], siege_token=siege_tok)
            plan = _plan(
                kind, entity, query, evidence.confirm, tool="city_action" if city_tok else "unit_action",
                entrypoint="city_attack" if city_tok else "attack_unit" if order == "attack" else order,
                accepted=("RANGE_ATTACK", "MELEE_ATTACK", "AIR_ATTACK", "CITY_RANGE_ATTACK", "UNIT_CITY_ATTACK_REQUESTED|"),
                probe_without_ack=False, success=f"CITY_RANGE_ATTACK|city:{entity[1]} -> {target_x},{target_y}" if city_tok else "",
                details={**intent, "city_witness_token": city_tok, "siege_witness_token": siege_tok},
                recovery=NativeEffectWitness("city_attack" if city_tok else order, (entity[1], target_x, target_y), tok),
            )
            if city_tok:
                return plan, lq.build_city_attack(entity[1], target_x, target_y, witness_token=city_tok)
            return plan, lq.build_attack_unit(entity[1], target_x, target_y, siege_token=siege_tok, gdr_melee=gdr_melee, immortal_melee=immortal_melee)

        async def present(result):
            nonlocal estimate_str
            if result.startswith(("RANGE_ATTACK", "MELEE_ATTACK", "AIR_ATTACK", "CITY_RANGE_ATTACK", "UNIT_CITY_ATTACK_CONFIRMED", "UNIT_DISTRICT_ATTACK_CONFIRMED")):
                if estimate and (result.startswith("AIR_ATTACK") or estimate.is_ranged != result.startswith("RANGE_ATTACK")):
                    estimate_str = unknown_est
                return _action_presentation(result, estimate_str + result)
            if isinstance(result, ResultText) and result.outcome["status"] == "unknown" and result.outcome["data"].get("acknowledged") and estimate_str:
                return _action_presentation(result, result + "\n" + estimate_str)
            return result

        return await self._submit_witness(kind, entity, setup=setup, intent_details=intent,
                                          preflight=preflight, present=present)

    @_guard_pending_mutation
    async def resolve_city_capture(self, city_id: int, action: str) -> str:
        return await self._submit_witness(
            "city_decision", ("city", city_id), tag="CITY_DECISION", tool="resolve_city_capture", intent=(action,),
            preflight=lambda: ("Error: INVALID_CITY_DECISION|Expected the pending city ID and a supported decision"
                               if _bad_ints(city_id) or not isinstance(action, str) or action not in city_decisions.DIRECTIVES else None),
            build_query=lambda t: city_decisions.build_city_decision_query(city_id, action, t),
            build_submit=lambda t: city_decisions.build_city_decision(city_id, action, t),
            confirm=lambda r, t: city_decisions.parse_city_decision(r, city_id, action, t),
            guidance="Repeat the same decision for the original city to confirm only. ",
        )

    @_guard_pending_mutation
    async def found_city(self, unit_index: int) -> str:
        async def present(result):
            if isinstance(result, ResultText) and result.outcome["code"] == "CANNOT_FOUND":
                try: return _action_presentation(result, result + "\n\n" + await self.get_settle_advisor(unit_index))
                except (OSError, TimeoutError, LuaError, ValueError): log.debug("Settle advisor failed", exc_info=True)
            return result

        return await self._submit_witness(
            "found", ("unit", unit_index), preflight=self._dismiss_popup_preflight, present=present,
            setup=lambda scope, _t: (_plan(
                "found", ("unit", unit_index), lq.build_unit_position_query(unit_index),
                lambda rows, receipt: map_queries.confirm_founded_city(rows, receipt, scope.owner),
                context="read", tool="unit_action", entrypoint="found_city", accepted=("FOUND_REQUESTED|",),
                prepare_confirmation=lambda receipt, _: map_queries.founded_city_query(receipt, unit_index), probe_without_ack=False,
            ), lq.build_found_city(unit_index)),
        )

    @_guard_pending_mutation
    async def fortify_unit(self, unit_index: int) -> str: return await self._set_unit_readiness(unit_index, "fortify")
    @_guard_pending_mutation
    async def skip_unit(self, unit_index: int) -> str: return await self._set_unit_readiness(unit_index, "skip")

    @_guard_pending_mutation
    async def cancel_unit_move(self, unit_index: int) -> str:
        return await self._submit_witness(
            "cancel_move", ("unit", unit_index), tool="unit_action", entrypoint="cancel_unit_move",
            accepted=("CANCEL_MOVE_REQUESTED|",), noops=("OK:NO_QUEUED_MOVE",), scoped=True, token_detail=True,
            build_query=lambda _, t: lq.build_cancel_unit_move_query(unit_index, t),
            build_submit=lambda t: lq.build_cancel_unit_move(unit_index, t),
            confirm=lambda r, s, t: units.confirm_cancel_move(r, unit_index, s.owner, t),
        )

    @_guard_pending_mutation
    async def cancel_explore(self, unit_id: int) -> str:
        if _bad_ints(unit_id, hi=2147483647):
            return preparation_refusal(["ERR:INVALID_UNIT_ID|Expected a full native unit ID"])
        entity = ("unit", unit_id)

        async def setup(scope, token):
            rows = await self._query(scope.guard(scout_cancel.prepare(unit_id, token)))
            data = scout_cancel.prepared(rows, scope, unit_id, token)
            if data is None:
                return preparation_refusal(rows)
            core = unit_status.build_scout_operation(data)
            try:
                observed = unit_status.parse_scout_operation(await self._query(core, context="read"), data)
                if observed["auto_exploring"] and observed["has_pending_operations"]:
                    return _plan(
                        "cancel_explore", entity, scout_cancel.query(unit_id, token),
                        lambda lines, _: scout_cancel.confirm(lines, data, token), tool="unit_action",
                        entrypoint="cancel_explore", tag="CANCEL_EXPLORE", gamecore_query=core,
                        details={"witness_token": token},
                    ), scout_cancel.submit(unit_id, token)
                reason = "ERR:NOT_EXPLORING|Current operation is not auto-exploration"
            except (OSError, LuaError, ValueError):
                reason = "ERR:EXPLORATION_UNKNOWN|Could not verify current Scout operation"
            await self._query(scout_cancel.release(token))
            return preparation_refusal([reason])

        return await self._submit_witness("cancel_explore", entity, setup=setup)

    async def _prepared_unit_action(self, kind: str, entrypoint: str, unit_id: int, preflight_lua: str, prefix: str, ncols: int, accepted: str, build_plan) -> str:
        async def setup(scope, token):
            lines = await self._query(preflight_lua)
            rows = [r.split("|") for r in lines if r.startswith(prefix)]
            if len(rows) != 1 or len(rows[0]) != ncols:
                return preparation_refusal(lines)
            built = build_plan(scope, token, rows[0][1:])
            if isinstance(built, str):
                return built
            query, confirm, details, submit_lua = built
            return _plan(kind, ("unit", unit_id), query, confirm, tool="unit_action", entrypoint=entrypoint, accepted=(accepted,), details=details), submit_lua

        return await self._submit_witness(kind, ("unit", unit_id), setup=setup)

    @_guard_pending_mutation
    async def pillage_unit(self, unit_id: int) -> str:
        def build(scope, token, fields):
            full_id, x, y, fp = fields
            if not all(re.fullmatch(r"\d+", v) for v in (full_id, x, y)) or not re.fullmatch(r"[-\d,]+(?:;(?:improvement|district|building):\d+:(?:true|false))+", fp):
                return "Error: PILLAGE_TARGET_UNKNOWN|No action submitted."
            fid, pos = int(full_id), (int(x), int(y))
            return (lq.build_pillage_query(fid, token), lambda r, _: pillage.confirm_pillage(r, scope.owner, fid, token, pos, fp),
                    {"witness_token": token, "full_id": fid, "target": pos, "fingerprint": fp}, lq.build_pillage_unit(fid, *pos, fp, token))

        return await self._prepared_unit_action("pillage", "pillage_unit", unit_id, lq.build_pillage_preflight(unit_id),
                                                "PILLAGE_PREPARED|", 5, "PILLAGE_REQUESTED|", build)

    @_guard_pending_mutation
    async def pillage_route(self, unit_id: int) -> str:
        return await self._submit_witness(
            "pillage_route", ("unit", unit_id), tag="PILLAGE_ROUTE", tool="unit_action",
            entrypoint="pillage_route", scoped=True, token_detail=True,
            preflight=lambda: "Error: INVALID_UNIT_ID" if _bad_ints(unit_id, hi=0xFFFFFFFF) else None,
            build_submit=lambda t: route_pillage.build_submit(unit_id, t),
            build_query=lambda _, t: route_pillage.build_query(unit_id, t),
            confirm=lambda rows, s, t: route_pillage.confirm(rows, unit_id, s.owner, t),
        )

    async def _set_unit_readiness(self, unit_index: int, kind: str, *, scope: _ActionScope | None = None) -> str:
        return await self._submit_witness(
            kind, ("unit", unit_index), tool="unit_action", entrypoint="skip_unit" if kind == "skip" else "fortify_unit",
            accepted=("READINESS_REQUESTED|",), scoped=True, scope=scope, token_detail=True, completes_journal_request=scope is None,
            noops=("OK:NOT_READY", "OK:ALREADY_WAITING"), legacy_terminal=("OK:SKIPPED",) if kind == "skip" else ("OK:FORTIFIED", "OK:SLEEPING"),
            build_query=lambda _, t: lq.build_unit_readiness_query(unit_index, kind, t),
            build_submit=lambda t: (lq.build_skip_unit(unit_index, t, exact_id=scope is not None)
                                    if kind == "skip" else lq.build_fortify_unit(unit_index, t)),
            confirm=lambda r, s, t: units.confirm_unit_readiness(r, kind, unit_index, s.owner, t),
        )

    @_guard_pending_mutation
    async def skip_remaining_units(self) -> str:
        if blocked := await self._action_gate(): return blocked
        if isinstance(scope := await self._actions.prepare_scope(self._game_identity), str): return scope
        try: lines = await self._query(scope.guard(lq.build_skip_remaining_units()))
        except (OSError, TimeoutError, LuaError) as exc: return f"Error: READINESS_UNKNOWN|Candidate query failed: {exc}; no units submitted"
        # Check the complete native roster before the first irreversible skip.
        # Per-unit readiness is checked again because it can change in between.
        if not lines or not lines[-1].startswith("OK:READY_UNITS|"):
            return preparation_refusal(lines)
        candidates = []
        for line in lines[:-1]:
            if not (match := re.fullmatch(r"READY_UNIT\|(0|[1-9][0-9]{0,9})", line)):
                return preparation_refusal(lines)
            candidates.append(int(match[1]))
        if (any(uid > 0xFFFFFFFF for uid in candidates)
                or len(candidates) != len({uid % 65536 for uid in candidates})
                or lines[-1] != "OK:READY_UNITS|" + ",".join(map(str, candidates))):
            return preparation_refusal(["ERR:READINESS_UNKNOWN|Malformed candidate list; no units submitted"])
        results, outcomes, completed = [], [], []
        candidates.sort()
        checkpoint_skips(candidates, outcomes)
        for uid in candidates:
            result = await self._set_unit_readiness(uid, "skip", scope=scope)
            results.append(f"unit:{uid}|{result}")
            outcome = result.outcome if isinstance(result, ResultText) else None
            outcomes.append({"unit_id": uid, "outcome": outcome})
            complete = skip_completed(uid, outcome)
            if self._actions.view is not None or not complete:
                uncertain = self._actions.view is not None or (outcome is not None and outcome.get("status") != "not_submitted")
                return ResultText("SKIP_BATCH_STOPPED|" + "\n".join(results), kind="action",
                                  status="unknown" if uncertain else "stopped",
                                  data={"action": "skip_remaining_units", "completed_units": completed, "stopped_unit": uid, "results": outcomes})
            completed.append(uid)
            # No later child may enter until the preceding prefix is durable.
            checkpoint_skips(candidates, outcomes)
        complete_submission(current_journal_id())
        return ResultText(f"SKIPPED|{len(candidates)} candidates checked" + ("\n" + "\n".join(results) if results else ""),
                          kind="action", status="confirmed", data={"action": "skip_remaining_units", "completed_units": completed, "results": outcomes})

    # ── Unit Tasks, Transforms, Formations, Tile Actions ──────────────────────

    async def _set_unit_task(self, unit_id: int, kind: str, entrypoint: str) -> str:
        return await self._submit_witness(
            "unit_task", ("unit", unit_id), tag="UNIT_TASK", noop_tag=True, tool="unit_action", entrypoint=entrypoint, intent=(kind,),
            preflight=lambda: "Error: INVALID_UNIT_ID|Expected a nonnegative integer" if _bad_ints(unit_id) else None,
            build_query=lambda t: unit_tasks.build_task_query(unit_id, kind, t), build_submit=lambda t: unit_tasks.build_task(unit_id, kind, t),
            confirm=lambda r, t: unit_tasks.parse_task_confirmation(r, unit_id, kind, t),
            guidance=f"Repeat {kind} for the original unit to confirm only. ",
        )

    @_guard_pending_mutation
    async def automate_explore(self, unit_index: int) -> str: return await self._set_unit_task(unit_index, "automate", "automate_explore")
    @_guard_pending_mutation
    async def sacrifice_to_gdr(self, unit_id: int, target_x: int, target_y: int) -> str:
        if _bad_ints(unit_id, target_x, target_y):
            return "Error: INVALID_GDR_TARGET|Expected a donor unit ID and the friendly GDR tile."
        return await self._submit_witness(
            "sacrifice_to_gdr", ("unit", unit_id), tag="GDR_SACRIFICE", tool="unit_action", entrypoint="sacrifice_to_gdr",
            explicit_confirmation=True, tool_action="sacrifice_to_gdr",
            intent=(target_x, target_y), details={"target": (target_x, target_y)},
            preflight=lambda: "Error: INVALID_GDR_SACRIFICE" if _bad_ints(unit_id, target_x, target_y) else None,
            build_submit=lambda t: gdr_sacrifice.build_sacrifice(unit_id, target_x, target_y, t),
            build_query=lambda t: gdr_sacrifice.build_query(unit_id, target_x, target_y, t),
            confirm=lambda rows, t: gdr_sacrifice.confirm(rows, unit_id, t),
            recovery=lambda t: NativeEffectWitness("sacrifice_to_gdr", (unit_id, target_x, target_y), t),
            guidance="Repeat sacrifice_to_gdr with the original donor and GDR tile to confirm only. ",
        )

    @_guard_pending_mutation
    async def heal_unit(self, unit_index: int) -> str: return await self._set_unit_task(unit_index, "heal", "heal_unit")
    @_guard_pending_mutation
    async def alert_unit(self, unit_index: int) -> str: return await self._set_unit_task(unit_index, "alert", "alert_unit")
    @_guard_pending_mutation
    async def sleep_unit(self, unit_index: int) -> str: return await self._set_unit_task(unit_index, "sleep", "sleep_unit")

    @_guard_pending_mutation
    async def wake_unit(self, unit_index: int) -> str: return await self._set_unit_task(unit_index, "wake", "wake_unit")

    async def _unit_transform(self, kind: str, tag: str, verb: str, unit_id: int, guidance: str, *,
                              intent: tuple = (), tool: str | None = None, promotion: str | None = None, preflight=None) -> str:
        if promotion is None:
            q_fn, s_fn = getattr(unit_transforms, f"build_{kind.removesuffix('_unit')}_query"), getattr(unit_transforms, f"build_{kind.removesuffix('_unit')}")
            build_q, build_s = (lambda t: q_fn(unit_id, t)), (lambda t: s_fn(unit_id, t))
        else:
            build_q, build_s = (lambda t: unit_transforms.build_promote_query(unit_id, promotion, t)), (lambda t: unit_transforms.build_promote(unit_id, promotion, t))
        return await self._submit_witness(
            kind, ("unit", unit_id), tag=tag, tool=tool or kind, entrypoint=kind, intent=intent,
            preflight=preflight or (lambda: "Error: INVALID_UNIT_ID|Expected a nonnegative integer" if _bad_ints(unit_id) else None),
            build_query=build_q, build_submit=build_s, confirm=lambda r, t: unit_transforms.parse_confirmation(r, t, unit_id, verb, promotion), guidance=guidance,
        )

    @_guard_pending_mutation
    async def delete_unit(self, unit_index: int) -> str: return await self._unit_transform("delete_unit", "UNIT_DELETE", "DELETED", unit_index, "Repeat delete for the original unit to confirm only. ", tool="unit_action")
    @_guard_pending_mutation
    async def name_rock_band(self, unit_id: int, band_name: str) -> str:
        def preflight():
            errors = validate_arguments("name_rock_band", {"unit_id": unit_id, "band_name": band_name})
            if errors:
                return preparation_refusal(["ERR:INVALID_BAND_NAME_ARGUMENT|" + errors[0]["message"]])

        return await self._submit_witness(
            "name_rock_band", ("unit", unit_id), intent=(band_name,), tag="BAND_NAME", noop_tag=True,
            mismatch=lambda prev: self._pending_unknown("confirm the original band and name before renaming again")
            if prev.kind == "name_rock_band" else None,
            preflight=preflight, build_submit=lambda t: rock_band_name.build_submit(unit_id, band_name, t),
            build_query=lambda t: rock_band_name.build_query(unit_id, band_name, t),
            confirm=lambda rows, t: rock_band_name.confirm(rows, unit_id, t),
            guidance="Repeat name_rock_band with the original full ID and name to confirm only. ",
        )

    @_guard_pending_mutation
    async def name_unit(self, unit_id: int, name: str) -> str:
        def preflight():
            errors = validate_arguments("name_unit", {"unit_id": unit_id, "name": name})
            if errors:
                return preparation_refusal(["ERR:INVALID_UNIT_NAME_ARGUMENT|" + errors[0]["message"]])

        return await self._submit_witness(
            "name_unit", ("unit", unit_id), intent=(name,), tag="UNIT_NAME", noop_tag=True,
            mismatch=lambda prev: self._pending_unknown("confirm the original unit and name before renaming again")
            if prev.kind == "name_unit" else None,
            preflight=preflight, build_submit=lambda t: military_name.build_submit(unit_id, name, t),
            build_query=lambda t: military_name.build_query(unit_id, name, t),
            confirm=lambda rows, t: military_name.confirm(rows, unit_id, t, name),
            guidance="Repeat name_unit with the original full ID and name to confirm only. ",
        )

    @_guard_pending_mutation
    async def promote_unit(self, unit_id: int, promotion_type: str) -> str:
        return await self._unit_transform("promote_unit", "UNIT_PROMOTION", "PROMOTED", unit_id, "Repeat promote_unit with the original promotion to confirm only. ",
                                          intent=(promotion_type,), promotion=promotion_type,
                                          preflight=lambda: "Error: INVALID_PROMOTION_INTENT|Expected a unit ID and promotion type" if _bad_ints(unit_id) or not isinstance(promotion_type, str) else None)
    @_guard_pending_mutation
    async def upgrade_unit(self, unit_id: int) -> str: return await self._unit_transform("upgrade_unit", "UNIT_UPGRADE", "UPGRADED", unit_id, "Repeat upgrade_unit with the original unit to confirm only. ")

    @_guard_pending_mutation
    async def change_unit_formation(self, unit_id: int, action: str, target_unit_id: int | None = None) -> str:
        token = source = query = None
        def preflight():
            nonlocal token, source, query
            token = uuid.uuid4().hex
            try: source, query = unit_formations.build_submit(unit_id, action, target_unit_id, token), unit_formations.build_confirmation(unit_id, action, target_unit_id, token)
            except ValueError as error: return f"Error: INVALID_FORMATION_ARGUMENT|{error}"

        return await self._submit_witness(
            "unit_formation", ("unit", unit_id), tag="UNIT_FORMATION", tool="set_unit_formation", entrypoint="change_unit_formation",
            intent=(action, target_unit_id), preflight=preflight, build_query=lambda _: query, build_submit=lambda _: source,
            confirm=lambda r, _: unit_formations.parse_confirmation(r, unit_id, action, target_unit_id, token),
            guidance="Repeat set_unit_formation with the original actor, action and target to confirm only. ",
        )

    async def _change_unit_tile(self, unit_id: int, kind: str, entrypoint: str, improvement: str = "", *, target_x: int | None = None, target_y: int | None = None) -> str:
        coords = (target_x, target_y) if target_x is not None or target_y is not None else None
        def preflight():
            if _bad_ints(unit_id) or not isinstance(improvement, str): return "Error: INVALID_TILE_ACTION|Expected a unit ID and improvement name"
            if coords is not None and _bad_ints(*coords): return "Error: INVALID_TILE_ACTION|Expected both target coordinates as nonnegative integers"

        return await self._submit_witness(
            "tile_action", ("unit", unit_id), tag="TILE_ACTION", noop_tag=True, tool="unit_action", entrypoint=entrypoint,
            intent=(kind, improvement, *coords) if coords is not None else (kind, improvement),
            preflight=preflight, explicit_confirmation=coords is not None, tool_action=kind,
            build_query=lambda t: tile_actions.build_tile_action_query(unit_id, kind, improvement, t, coords),
            build_submit=lambda t: tile_actions.build_tile_action(unit_id, kind, improvement, t, coords),
            confirm=lambda r, t: tile_actions.parse_tile_action(r, unit_id, kind, t, coords),
            guidance=f"Run turn status to inspect active popups. Repeat {kind} with the original unit and parameters to confirm only. ",
        )

    @_guard_pending_mutation
    async def improve_tile(self, unit_index: int, improvement_name: str, *, target_x: int | None = None, target_y: int | None = None) -> str: return await self._change_unit_tile(unit_index, "improve", "improve_tile", improvement_name, target_x=target_x, target_y=target_y)
    @_guard_pending_mutation
    async def remove_feature(self, unit_index: int) -> str: return await self._change_unit_tile(unit_index, "remove_feature", "remove_feature")
    @_guard_pending_mutation
    async def repair_improvement(self, unit_index: int) -> str: return await self._change_unit_tile(unit_index, "repair", "repair_improvement")
    @_guard_pending_mutation
    async def remove_improvement(self, unit_index: int) -> str: return await self._change_unit_tile(unit_index, "remove_improvement", "remove_improvement")
    @_guard_pending_mutation
    async def designate_park(self, unit_id: int) -> str:
        if _bad_ints(unit_id, hi=0xFFFFFFFF):
            raise ValueError("A full native unit ID is required")
        return await self._submit_witness(
            "designate_park", ("unit", unit_id), tag="PARK", tool="unit_action", entrypoint="designate_park",
            intent=(), token_detail=True, explicit_confirmation=True, tool_action="designate_park",
            build_query=lambda t: national_parks.build_confirm(unit_id, t),
            build_submit=lambda t: national_parks.build_submit(unit_id, t),
            confirm=lambda rows, t: national_parks.parse_confirmation(rows, unit_id, t),
            guidance="Repeat designate_park with the original unit ID to confirm only. ",
        )

    @_guard_pending_mutation
    async def build_route(self, unit_index: int) -> str: return await self._change_unit_tile(unit_index, "build_route", "build_route")

    @_guard_pending_mutation
    async def repair_route(self, unit_id: int) -> str:
        return await self._change_unit_tile(unit_id, "repair_route", "repair_route")

    @_guard_pending_mutation
    async def clear_contamination(self, unit_id: int) -> str:
        return await self._change_unit_tile(unit_id, "clear_contamination", "clear_contamination")

    @_guard_pending_mutation
    async def harvest_resource(self, unit_id: int) -> str:
        return await self._change_unit_tile(unit_id, "harvest_resource", "harvest_resource")

    @_guard_pending_mutation
    async def plant_forest(self, unit_id: int) -> str:
        return await self._change_unit_tile(unit_id, "plant_forest", "plant_forest")

    @_guard_pending_mutation
    async def wonder_production(self, unit_id: int) -> str:
        return await self._engineer_production(unit_id, "wonder_production")

    async def _engineer_production(self, unit_id: int, action: str) -> str:
        return await self._submit_witness(
            "engineer_production", ("unit", unit_id), tag="ENGINEER", tool="unit_action",
            entrypoint=action, tool_action=action, intent=(action,), explicit_confirmation=True,
            preflight=lambda: "Error: INVALID_UNIT_ID|Expected a full native ID" if _bad_ints(unit_id) else None,
            build_submit=lambda t: military_engineer.build_submit(unit_id, action, t),
            build_query=lambda t: military_engineer.build_query(unit_id, action, t),
            confirm=lambda rows, t: military_engineer.confirm(rows, unit_id, action, t),
            guidance=f"Repeat {action} for the same unit to confirm only. ",
        )

    @_guard_pending_mutation
    async def district_production(self, unit_id: int) -> str:
        return await self._engineer_production(unit_id, "district_production")

    @_guard_pending_mutation
    async def building_production(self, unit_id: int) -> str:
        return await self._engineer_production(unit_id, "building_production")

    @_guard_pending_mutation
    async def sacrifice_builder_charges(self, unit_id: int) -> str:
        if _bad_ints(unit_id): raise ValueError("A full native builder identity is required")
        def build(_scope, token, fields):
            if not re.fullmatch(r"[-\d.,]+", fp := fields[0]):
                return "Error: CONTRIBUTION_TARGET_UNKNOWN|No command submitted."
            return (lq.build_contribution_query(unit_id, fp, token), lambda r, _: contribution.confirm_contribution(r, unit_id, token, fp),
                    {"witness_token": token, "fingerprint": fp}, lq.build_sacrifice_builder_charges(unit_id, fp, token))

        return await self._prepared_unit_action("contribution", "sacrifice_builder_charges", unit_id, lq.build_contribution_preflight(unit_id),
                                                "CONTRIBUTION_PREPARED|", 2, "CONTRIBUTION_REQUESTED|", build)

    # ── City Production, Purchases, Focus ─────────────────────────────────────

    @_guard_pending_mutation
    async def set_city_production(self, city_id: int, item_type: str, item_name: str, target_x: int | None = None, target_y: int | None = None) -> str:
        if issues := validate_arguments("set_city_production", locals()):
            return ResultText("Error: " + issues[0]["message"], kind="action", status="not_submitted",
                              code="INVALID_TOOL_ARGUMENT", data={"submitted": False})
        kind = item_type.upper()
        target = (target_x, target_y) if kind in {"BUILDING", "DISTRICT"} and target_x is not None and target_y is not None else None
        def setup(_scope, token):
            query = lq.build_verify_production(city_id, kind, item_name, target, token)
            def confirm(rows, _):
                return cities.confirm_production(rows, item_name, token,
                                                 placed_building=kind == "BUILDING" and target is not None)
            return _plan("production", ("city", city_id), query, confirm, success=f"PRODUCING|{item_name}",
                         details=details, tool="set_city_production", accepted=(f"PRODUCING|{item_name}|",)), lq.build_produce_item(
                             city_id, kind, item_name, target_x, target_y, token=token)

        details = {"item": item_name, "target": target, "item_type": kind}
        return await self._submit_witness("production", ("city", city_id), setup=setup, intent_details=details)

    @_guard_pending_mutation
    async def train_formation(self, city_id: int, unit_type: str, formation: str, method: str) -> str:
        if (not formation_production.valid_item(city_id, unit_type) or formation not in ("corps", "army", "fleet", "armada")
                or method not in ("production", "gold", "faith")):
            return ResultText("Error: INVALID_FORMATION_ORDER|Expected city, UNIT_*, formation and method.",
                              kind="action", status="not_submitted", code="INVALID_FORMATION_ORDER", data={"submitted": False})
        args = (city_id, unit_type, formation, method)
        return await self._submit_witness(
            "train_formation", ("city", city_id), tag="FORMATION_ORDER", intent=args[1:], explicit_confirmation=True,
            build_query=lambda t: formation_production.confirmation(*args, t),
            build_submit=lambda t: formation_production.submit(*args, t),
            confirm=lambda rows, t: formation_production.confirm(rows, *args, t),
            guidance="Repeat train_formation with the original city, unit, formation and method to confirm only. ",
        )

    @_guard_pending_mutation
    async def edit_city_queue(self, city_id: int, action: str, expected: str, item_name: str | None = None,
                              position: int | None = None, destination: int | None = None,
                              target_x: int | None = None, target_y: int | None = None) -> str:
        args = (item_name, position, destination, target_x, target_y)
        intent = (action, expected, *args)
        if not city_queue.valid(city_id, *intent):
            return ResultText("Error: INVALID_QUEUE_EDIT|Check the queue revision, positions, item and coordinates.",
                              kind="action", status="not_submitted", code="INVALID_QUEUE_EDIT", data={"submitted": False})
        entity = ("city", city_id)

        async def setup(_, token):
            prior = city_queue.parse(await self.conn.execute_write(city_queue.options(city_id)), city_id)
            if city_queue.revision(prior) != expected:
                return ResultText("Error: STALE_QUEUE|Read the queue again before choosing an order.",
                                  kind="action", status="not_submitted", code="STALE_QUEUE",
                                  data={"submitted": False, "next_command": f"city queue {city_id}"})
            return _plan(
                "edit_city_queue", entity, city_queue.confirmation(city_id, token),
                lambda rows, _: city_queue.confirm(rows, city_id, action, token),
                tag="QUEUE_EDIT", intent=intent, explicit_confirmation=True, tool_action=action,
                guidance="Repeat the original edit with the same revision to confirm only. ",
            ), city_queue.submit(prior, token, action, *args)

        return await self._submit_witness("edit_city_queue", entity, setup=setup, intent=intent)

    @_guard_pending_mutation
    async def purchase_district(self, city_id: int, district_type: str, x: int, y: int, yield_type: str = "YIELD_GOLD") -> str:
        args = (city_id, district_type, x, y, yield_type)
        if not district_purchase.valid(*args):
            return ResultText("Error: INVALID_DISTRICT_PURCHASE|Expected a city, DISTRICT_* type, plot and gold or faith.",
                              kind="action", status="not_submitted", code="INVALID_DISTRICT_PURCHASE", data={"submitted": False})
        return await self._submit_witness(
            "purchase_district", ("city", city_id), tag="DISTRICT_PURCHASE", intent=args[1:], explicit_confirmation=True,
            details={"item": district_type, "target": (x, y), "currency": yield_type}, token_detail=True,
            recovery=lambda t: NativePurchaseWitness("purchase_district", args, t),
            build_query=lambda t: district_purchase.confirmation(*args, t),
            build_submit=lambda t: district_purchase.submit(*args, t),
            confirm=lambda rows, t: district_purchase.confirm(rows, *args, t),
            guidance="Repeat purchase_district with the original city, district, plot and currency to confirm only. ",
        )

    @_guard_pending_mutation
    async def purchase_item(self, city_id: int, item_type: str, item_name: str, yield_type: str = "YIELD_GOLD") -> str:
        if _bad_ints(city_id, hi=0xFFFFFFFF) or not all(isinstance(v, str) for v in (item_type, item_name, yield_type)):
            return "Error: INVALID_PURCHASE|Expected a full city ID and UNIT/BUILDING item with GOLD/FAITH currency."
        item_type, item_name, yield_type = item_type.upper(), item_name.upper(), yield_type.upper()
        if item_type not in {"UNIT", "BUILDING"} or yield_type not in {"YIELD_GOLD", "YIELD_FAITH"} or not re.fullmatch(r"[A-Z][A-Z0-9_]*", item_name):
            return "Error: INVALID_PURCHASE|Only UNIT/BUILDING and YIELD_GOLD/YIELD_FAITH are supported."
        return await self._submit_witness(
            "purchase_item", ("city", city_id), tag="ITEM_PURCHASE", intent=(item_type, item_name, yield_type),
            details={"item": item_name, "currency": yield_type}, token_detail=True,
            recovery=lambda t: NativePurchaseWitness("purchase_item", (city_id, item_type, item_name, yield_type), t),
            build_query=lambda t: lq.build_item_purchase_query(city_id, item_type, item_name, yield_type, t),
            build_submit=lambda t: lq.build_purchase_item(city_id, item_type, item_name, yield_type, t),
            confirm=lambda r, t: lq.parse_item_purchase_confirmation(r, t, city_id, item_type, item_name, yield_type),
            guidance="Repeat purchase_item with the original city, product and currency to confirm only. ",
        )

    @_guard_pending_mutation
    async def purchase_tile(self, city_id: int, x: int, y: int, *, journal_id: int | None = None) -> str:
        if _bad_ints(city_id, x, y, hi=0xFFFFFFFF):
            return "Error: INVALID_TILE_PURCHASE|Expected a full city ID and nonnegative integer coordinates."
        return await self._submit_witness(
            "purchase_tile", ("city", city_id), tag="TILE_PURCHASE", intent=(x, y), details={"target": (x, y)}, token_detail=True,
            recovery=lambda t: NativePurchaseWitness("purchase_tile", (city_id, x, y), t, journal_id),
            build_query=lambda t: lq.build_tile_purchase_query(city_id, x, y, t), build_submit=lambda t: lq.build_purchase_tile(city_id, x, y, t),
            confirm=lambda r, t: lq.parse_tile_purchase_confirmation(r, t, city_id, x, y),
            guidance="Repeat purchase_tile with the original city and coordinates to confirm only. ",
        )

    @_guard_pending_mutation
    async def set_city_focus(self, city_id: int, focus: str) -> str:
        if _bad_ints(city_id, hi=0xFFFFFFFF) or city_id < 65536 or not isinstance(focus, str):
            return preparation_refusal(["ERR:FOCUS_INVALID|A full city ID and yield name are required."])
        name = focus.upper()
        name = name if name == "DEFAULT" or name.startswith("YIELD_") else "YIELD_" + name
        if name != "DEFAULT" and not re.fullmatch(r"YIELD_[A-Z0-9_]+", name):
            return preparation_refusal(["ERR:FOCUS_INVALID|Invalid yield name."])

        async def setup(scope, token):
            try:
                rows = await self._query(scope.guard(lq.build_city_yield_focus_query(city_id, name)))
                if rows in (["ERR:CITY_NOT_FOUND"], ["ERR:CITY_ID_CHANGED"]):
                    return preparation_refusal(rows)
                facts = cities._focus_preparation(rows, city_id, scope.owner, name)
            except (OSError, TimeoutError, LuaError, ValueError):
                return preparation_refusal(["ERR:FOCUS_STATE_UNKNOWN|Native city or complete preferences unavailable."])
            if facts["CURRENT"] == facts["GOAL"]:
                return ResultText(f"NO_CHANGE|city:{city_id}|focus:{name}|Native Citizens already match the target.",
                                  kind="action", status="confirmed", data={"submitted": False, "noop": True,
                                  "action": "city_focus", "entity": ["city", city_id], "focus": name})
            city_label = facts["CITY"].split(",")[0]
            return _plan(
                "city_focus", ("city", city_id), lq.build_city_yield_focus_query(city_id, name, witness_token=token, expected_city=facts["CITY"], expected_goal=facts["GOAL"]),
                lambda r, _: cities.confirm_city_focus(r, city_label, name, token, facts["GOAL"]), tool="set_city_focus", accepted=("CITY_FOCUS_REQUESTED|",),
                details={"item": name, "witness_token": token, "city": city_label, "goal": facts["GOAL"]},
            ), lq.build_set_yield_focus(city_id, name, expected_city=facts["CITY"], expected_current=facts["CURRENT"], expected_goal=facts["GOAL"], witness_token=token)

        return await self._submit_witness("city_focus", ("city", city_id), setup=setup, intent_details={"item": name})

    # ── Player Choices, Policies, Governors, Envoys, Religion ─────────────────

    async def _player_choice(self, operation: str, target: str | int) -> str:
        def prepare(scope, token):
            plan = _plan(
                operation, ("player", scope.owner), lq.build_player_choice_confirmation(operation, target, token),
                lambda rows, _: lq.parse_player_choice_confirmation(rows, operation, target, token),
                tag="CHOICE", tool="set_research" if operation == "set_civic" else operation,
                entrypoint=operation, intent=(target,), details={"target": target},
                guidance=f"Repeat {operation} with the original target to confirm only. ",
            )
            submit = lq.build_player_choice(operation, target, token, scope_guard=scope.guard(""))
            return plan, submit

        return await self._submit_witness(operation, None, setup=prepare, intent=(target,))

    @_guard_pending_mutation
    async def set_research(self, tech_name: str) -> str: return await self._player_choice("set_research", tech_name)
    @_guard_pending_mutation
    async def set_civic(self, civic_name: str) -> str: return await self._player_choice("set_civic", civic_name)
    @_guard_pending_mutation
    async def choose_dedication(self, dedication_index: int) -> str: return await self._player_choice("choose_dedication", dedication_index)
    @_guard_pending_mutation
    async def change_government(self, government_type: str) -> str: return await self._player_choice("change_government", government_type)

    @_guard_pending_mutation
    async def set_policies(self, assignments: dict[int, str]) -> str:
        intent = tuple(sorted((slot, "NONE" if policy.upper() == "NONE" else policy) for slot, policy in assignments.items()))
        return await self._submit_witness(
            "set_policies", None, tag="POLICY_PLAN", intent=intent, ack_proves_submission=False, token_detail=True,
            details={"assignments": intent}, build_query=lq.build_policy_confirmation,
            build_submit=lambda t: lq.build_policy_plan(dict(intent), t), confirm=lq.parse_policy_confirmation,
            continuation=lambda t: ActionContinuation(ready=lambda rows: lq.policy_plan_ready(rows, t), code=lq.build_policy_continuation(t), steps=1, label="policy"),
            guidance="Repeat set_policies with the original assignments to confirm or continue its unstarted stage. ",
        )

    @_guard_pending_mutation
    async def review_governor_idle(self, expected_titles: int | None = None) -> str:
        if expected_titles is not None and (_bad_ints(expected_titles) or not expected_titles):
            return preparation_refusal(["ERR:GOVERNOR_IDLE_REFUSED|Expected a positive balance from governor list."])
        return await self._submit_witness(
            "review_governor_idle", None, tag="GOVERNOR_IDLE", scoped=True, token_detail=True,
            intent=(expected_titles,), details={"expected_titles": expected_titles},
            mismatch=lambda prev: self._pending_unknown("confirm the original governor reminder and title balance")
            if prev.kind == "review_governor_idle" else None,
            build_submit=lambda t: lq.build_governor_idle_review(t, expected_titles),
            build_query=lambda _, t: lq.build_governor_idle_query(t, expected_titles),
            confirm=lambda rows, scope, t: lq.confirm_governor_idle(rows, scope.owner, t, expected_titles),
            guidance="Repeat review_governor_idle with the original arguments to confirm only. ",
        )

    async def _governor_action(self, operation: str, governor_type: str, *, promotion_type: str | None = None,
                               city_id: int | None = None, target_owner: int | None = None) -> str:
        if operation == "assign_governor":
            if _bad_ints(city_id): return "Error: INVALID_CITY_ID|Expected a nonnegative full city ID"
            if target_owner is not None and _bad_ints(target_owner, hi=63): return "Error: INVALID_TARGET_OWNER|Expected a player ID from 0 to 63"
            if target_owner is None and self._actions.view is not None: target_owner = self._actions.view.owner

        def mismatch(prev):
            if prev.kind == operation == "assign_governor":
                return self._pending_unknown("governor target changed; confirm the original request before a new assignment")

        def setup(scope, token):
            owner = scope.owner if operation == "assign_governor" and target_owner is None else target_owner
            opts = {"promotion_type": promotion_type, "city_id": city_id, "target_owner": owner}
            return _plan(
                operation, ("player", scope.owner), lq.build_governor_confirmation(operation, governor_type, token, **opts),
                lambda r, _: lq.parse_governor_confirmation(r, operation, governor_type, token, **opts), tag="GOVERNOR",
                intent=(governor_type, promotion_type, city_id, owner),
                details={"governor": governor_type, "promotion": promotion_type, "city": city_id, "target_owner": owner},
                guidance=f"Repeat {operation} with the original governor and target to confirm only. ",
            ), lq.build_governor_action(operation, governor_type, token, **opts)

        return await self._submit_witness(operation, None, intent=(governor_type, promotion_type, city_id, target_owner), setup=setup, mismatch=mismatch)

    @_guard_pending_mutation
    async def appoint_governor(self, governor_type: str) -> str: return await self._governor_action("appoint_governor", governor_type)
    @_guard_pending_mutation
    async def assign_governor(self, governor_type: str, city_id: int, target_owner: int | None = None) -> str: return await self._governor_action("assign_governor", governor_type, city_id=city_id, target_owner=target_owner)
    @_guard_pending_mutation
    async def promote_governor(self, governor_type: str, promotion_type: str) -> str: return await self._governor_action("promote_governor", governor_type, promotion_type=promotion_type)

    @_guard_pending_mutation
    async def keep_envoys(self, expected_tokens: int) -> str:
        if _bad_ints(expected_tokens) or not expected_tokens:
            return preparation_refusal(["ERR:KEEP_ENVOYS_REFUSED|Expected a positive balance from city-state list."])

        async def setup(scope, token):
            query = lq.build_keep_envoys_balance(scope.owner, scope.civilization, scope.seed, scope.turn, token)
            args = token, scope.owner, expected_tokens
            try:
                before = await self._query(query, context="read")
            except (OSError, TimeoutError, LuaError, ValueError) as error:
                return preparation_refusal([f"ERR:KEEP_ENVOYS_REFUSED|{error}"])
            if not lq.keep_envoys_verified(before, *args, before=True):
                return preparation_refusal(["ERR:KEEP_ENVOYS_REFUSED|Balance or turn changed. Check city-state list."])
            return _plan(
                "keep_envoys", ("player", scope.owner), lq.build_keep_envoys_query(token),
                lambda rows, _: f"ENVOYS_KEPT|remaining:{expected_tokens}|spent:0" if lq.keep_envoys_verified(rows, *args) else None,
                tag="KEEP_ENVOYS", intent=(expected_tokens,), details={"witness_token": token},
                gamecore_query=query, guidance="Repeat keep_envoys with the original balance to confirm only. ",
            ), lq.build_keep_envoys(expected_tokens, token)

        return await self._submit_witness("keep_envoys", None, intent=(expected_tokens,), setup=setup)

    @_guard_pending_mutation
    async def send_envoy(self, city_state_player_id: int) -> str:
        if _bad_ints(city_state_player_id, hi=62): return preparation_refusal(["ERR:INVALID_CITY_STATE|Expected a city-state player ID from get_city_states."])
        entity = ("player", city_state_player_id)

        async def setup(scope, token):
            try:
                rows = await self._query(lq.build_envoy_preparation(scope.owner, city_state_player_id, scope.civilization, scope.seed, scope.turn, token), context="read")
                baseline = lq.parse_envoy_preparation(rows, token, scope.owner, city_state_player_id)
            except (OSError, TimeoutError, LuaError, ValueError) as error:
                reason = str(error).removeprefix("ERR:ENVOY_REFUSED|")
                return preparation_refusal([f"ERR:ENVOY_REFUSED|{reason}"])
            return _plan(
                "envoy", entity, lq.build_envoy_query(city_state_player_id, token, baseline),
                lambda r, _: lq.parse_envoy_confirmation(r, token, scope.owner, city_state_player_id, baseline),
                tag="ENVOY", tool="send_envoy", intent=(), details={"witness_token": token},
                gamecore_query=lq.build_envoy_core_query(city_state_player_id, token, baseline),
                guidance="Repeat send_envoy for the same player ID to confirm only; use get_city_states to inspect. ",
            ), lq.build_send_envoy(city_state_player_id, token, *baseline)

        return await self._submit_witness("envoy", entity, setup=setup)

    @_guard_pending_mutation
    async def choose_pantheon(self, belief_type: str) -> str:
        return await self._submit_witness(
            "choose_pantheon", None, tag="RELIGION_PLAN", intent=(belief_type,), ack_proves_submission=False,
            details={"belief": belief_type}, token_detail=True, build_query=lq.build_religion_confirmation,
            build_submit=lambda t: lq.build_pantheon_plan(belief_type, t), confirm=lambda r, t: lq.parse_religion_confirmation(r, "choose_pantheon", t, expected=(belief_type,)),
            guidance="Repeat the original pantheon choice to confirm only. ",
        )

    @_guard_pending_mutation
    async def add_belief(self, belief_type: str) -> str:
        if not isinstance(belief_type, str) or not re.fullmatch(r"BELIEF_[A-Z0-9_]+", belief_type):
            return "Error: INVALID_BELIEF|Use a full belief type from religion beliefs."
        return await self._submit_witness(
            "add_belief", None, tag="ADD_BELIEF", intent=(belief_type,), ack_proves_submission=False,
            details={"belief": belief_type}, token_detail=True, explicit_confirmation=True,
            build_query=religion_plan.build_add_belief_query,
            build_submit=lambda t: religion_plan.build_add_belief(belief_type, t),
            confirm=lambda rows, t: religion_plan.parse_add_belief(rows, belief_type, t),
            guidance="Repeat add_belief with the original choice to confirm only. ",
        )

    @_guard_pending_mutation
    async def found_religion(self, religion_type: str, follower_belief: str, founder_belief: str, custom_name: str | None = None) -> str:
        # ReligionScreen.xml limits the religion name edit box to 32 characters.
        if custom_name is not None and (not isinstance(custom_name, str) or not custom_name.strip()
                                        or not custom_name.isprintable() or len(custom_name) > 32):
            return "Error: INVALID_RELIGION_NAME|Use a nonblank name of up to 32 printable characters."
        choices = (religion_type, follower_belief, founder_belief)
        intent = choices if custom_name is None else (*choices, custom_name)
        return await self._submit_witness(
            "found_religion", None, tag="RELIGION_PLAN", intent=intent, ack_proves_submission=False,
            details={"religion": intent}, token_detail=True, build_query=lq.build_religion_confirmation,
            build_submit=lambda t: lq.build_religion_plan(*choices, t, custom_name=custom_name), confirm=lambda r, t: lq.parse_religion_confirmation(r, "found_religion", t, expected=intent),
            continuation=lambda t: ActionContinuation(ready=lambda rows: lq.religion_plan_ready(rows, t), code=lq.build_religion_continuation(t), steps=2, label="religion"),
            guidance="Repeat found_religion with the original religion, name if supplied, and both beliefs to confirm or continue only its unstarted stage. ",
        )

    # ── Diplomacy & Trade ─────────────────────────────────────────────────────

    async def _read_diplomacy_context(self) -> lq.DiplomacyContext:
        lua = lq.build_diplomacy_session_query()
        if "CONTEXT_COMPLETE" not in (lines := await self._query(lua)):
            raise LuaError("Diplomacy session status is unknown")
        context = lq.parse_diplomacy_sessions(lines)
        execute = getattr(self.conn, "execute_in_named_state", None)
        if context.status == "UNKNOWN" and context.reason == "MULTIPLE_SESSIONS" and execute is not None:
            try:
                if "CONTEXT_COMPLETE" in (rows := await execute("DiplomacyActionView", lua)):
                    return lq.parse_diplomacy_sessions(rows)
            except (OSError, TimeoutError, LuaError):
                pass
        return context

    async def get_diplomacy_sessions(self) -> lq.DiplomacyContext:
        await self._diplomacy_progress.ensure_observer(self.conn)
        context = await self._read_diplomacy_context()
        for session in context.sessions:
            choices, _ = await self._diplomacy_progress.choices(self.conn, session.session_id, session.other_player_id)
            session.choice_status, session.choices = ("KNOWN" if choices is not None else "UNKNOWN"), choices or []
        await self._diplomacy_progress.describe_incoming(self.conn, context)
        return context

    async def get_pending_deals(self) -> lq.DiplomacyContext:
        context = await self._read_diplomacy_context()
        context.outgoing_summary = await self._diplomacy_progress.outgoing_report(self.conn)
        await self._diplomacy_progress.describe_incoming(self.conn, context)
        return context

    @_guard_pending_mutation
    async def diplomacy_respond(self, other_player_id: int, response: str) -> str:
        try: sessions = await self.get_diplomacy_sessions()
        except (OSError, LuaError) as exc:
            if self._diplomacy_progress.response is not None: return self._diplomacy_progress.trade_summary()
            return diplomacy_refusal(f"Current dialogue could not be read: {exc}; no response submitted.", next_command="diplomacy pending")
        if self._diplomacy_progress.response is not None:
            return await self._diplomacy_progress.confirm_response(self.conn, confirmation_only=True)
        candidates = [item for item in sessions.sessions if item.other_player_id == other_player_id]
        if sessions.status != "DIALOGUE" or len(candidates) != 1:
            return diplomacy_refusal(
                f"No verified current dialogue with player {other_player_id} ({sessions.status}: {sessions.reason}); no response submitted.",
                code="NO_DIALOGUE" if sessions.status == "NONE" else "DIALOGUE_TARGET_UNKNOWN", next_command="diplomacy pending")
        return await self._diplomacy_progress.respond(self.conn, candidates[0].session_id, other_player_id, response)

    async def _relationship_action(self, entrypoint: str, target: int, action: str) -> str:
        if _bad_ints(target, hi=62):
            return diplomacy_refusal("Expected a player ID from diplomacy list.",
                                      code="INVALID_PLAYER_ID", next_command="diplomacy list")
        if not relationships.supported(action):
            return diplomacy_refusal(f"{action} is not supported. Check diplomacy list for the exact action.",
                                      code="UNSUPPORTED_DIPLOMATIC_ACTION", next_command="diplomacy list")
        return await self._submit_witness(
            "relationship", ("player", target), tag="RELATIONSHIP", tool=entrypoint, intent=(target, action),
            details={"target": target, "action": action}, scoped=True,
            build_query=lambda s, t: relationships.build_confirmation(target, action, t, s),
            build_submit=lambda t: relationships.build_request(target, action, t),
            confirm=lambda r, s, t: relationships.parse_confirmation(r, t, action, s.owner, target),
            guidance=f"Run turn status to check for blocking popups. Repeat {entrypoint} with the original request to confirm only; get_diplomacy remains readable. ",
        )

    @_guard_pending_mutation
    async def send_diplomatic_action(self, other_player_id: int, action: str) -> str:
        if action.upper() == "OPEN_BORDERS":
            item = [{"type": "AGREEMENT", "subtype": "OPEN_BORDERS"}]
            return await self.propose_trade(other_player_id, offer_items=item, request_items=list(item))
        return await self._relationship_action("send_diplomatic_action", other_player_id, action.upper())

    @_guard_pending_mutation
    async def propose_peace(self, other_player_id: int) -> str: return await self._relationship_action("propose_peace", other_player_id, "MAKE_PEACE")
    @_guard_pending_mutation
    async def form_alliance(self, other_player_id: int, alliance_type: str) -> str: return await self._relationship_action("form_alliance", other_player_id, "ALLIANCE_" + alliance_type.upper())

    @_guard_pending_mutation
    async def close_diplomacy_session(self, other_player_id: int) -> str:
        if _bad_ints(other_player_id, hi=62): return "Error: INVALID_PLAYER_ID|Expected a verified diplomacy participant."
        return await self._submit_witness(
            "close_diplomacy_session", ("player", other_player_id), tag="DIPLOMACY_CLOSE", plan_intent=(), token_detail=True,
            build_query=lambda t: diplomacy_close.build_query(other_player_id, t),
            build_submit=lambda t: diplomacy_close.build_close(other_player_id, t),
            confirm=lambda r, t: diplomacy_close.parse_confirmation(r, other_player_id, t),
            guidance="Repeat close_diplomacy_session for the same player to confirm only. ",
        )

    @_guard_pending_mutation
    async def respond_to_deal(self, other_player_id: int, accept: bool, expected_fingerprint: str | None = None) -> str:
        owned = await self._diplomacy_progress.respond_counter(self, other_player_id, accept, expected_fingerprint)
        return owned if owned is not None else await self._diplomacy_progress.respond_incoming(self, other_player_id, accept, expected_fingerprint)

    @_guard_pending_mutation
    async def negotiate_incoming_trade(self, other_player_id: int, expected_fingerprint: str, *, our_gold: int | None = None,
                                       their_gold: int | None = None, our_gpt: int | None = None, their_gpt: int | None = None, mode: str = "inspect") -> str:
        edits = {k: v for k, v in {"our_gold": our_gold, "their_gold": their_gold, "our_gpt": our_gpt, "their_gpt": their_gpt}.items() if v is not None}
        return await self._diplomacy_progress.negotiate_incoming(self, other_player_id, expected_fingerprint, edits, mode)

    @_guard_pending_mutation
    async def propose_trade(self, other_player_id: int, offer_items: list[dict], request_items: list[dict]) -> str: return await self._diplomacy_progress.run_trade(self, other_player_id, offer_items, request_items, preview=False)
    @_guard_pending_mutation
    async def test_trade(self, other_player_id: int, offer_items: list[dict], request_items: list[dict]) -> str: return await self._diplomacy_progress.run_trade(self, other_player_id, offer_items, request_items, preview=True)

    # ── Great People, Archaeology, Religious Units, Traders, Congress ─────────

    async def _great_person_pool_action(self, kind: str, individual: int, currency: str = "GP_POINTS") -> str:
        if _bad_ints(individual): return "Error: INVALID_GREAT_PERSON|Expected a nonnegative individual ID."
        if kind == "patronize_great_person" and currency not in {"YIELD_GOLD", "YIELD_FAITH"}: return "Error: INVALID_CURRENCY|Expected YIELD_GOLD or YIELD_FAITH."
        return await self._submit_witness(
            kind, ("great_person", individual), tag="GP_POOL", intent=(currency,), details={"currency": currency}, token_detail=True,
            build_query=lambda t: lq.build_great_person_pool_query(kind, individual, currency, t),
            build_submit=lambda t: lq.build_great_person_pool_action(kind, individual, currency, t),
            confirm=lambda r, t: lq.parse_great_person_pool_confirmation(r, t, kind, individual, currency),
            guidance="Repeat the original Great Person action, individual and currency to confirm only. ",
        )

    @_guard_pending_mutation
    async def recruit_great_person(self, individual_id: int) -> str: return await self._great_person_pool_action("recruit_great_person", individual_id)
    @_guard_pending_mutation
    async def patronize_great_person(self, individual_id: int, yield_type: str = "YIELD_GOLD") -> str: return await self._great_person_pool_action("patronize_great_person", individual_id, yield_type)
    @_guard_pending_mutation
    async def reject_great_person(self, individual_id: int) -> str: return await self._great_person_pool_action("reject_great_person", individual_id)

    async def _archaeology_action(self, kind: str, unit_id: int, artifact_index: int = -1, player_id: int = -1) -> str:
        if _bad_ints(unit_id): return "Error: INVALID_UNIT_ID|Expected the original full unit ID."
        is_excavate = kind == "excavate"
        return await self._submit_witness(
            kind, ("unit", unit_id), tag="ARCHAEOLOGY", tool="unit_action" if is_excavate else "choose_artifact",
            entrypoint="excavate_unit" if is_excavate else "choose_artifact", intent=(artifact_index, player_id),
            token_detail=True, explicit_confirmation=True, tool_action="excavate" if is_excavate else None,
            scoped=True, build_query=lambda scope, t: archaeology.build_confirm(kind, unit_id, t),
            build_submit=lambda t: archaeology.build_submit(kind, unit_id, t, artifact_index, player_id),
            confirm=lambda r, scope, t: self._archaeology_history.confirm(
                scope, r, kind, unit_id, t, artifact_index, player_id),
            guidance="Repeat the identical excavation or artifact choice only to confirm; never resubmit an unknown request. ",
        )

    @_guard_pending_mutation
    async def excavate_unit(self, unit_id: int) -> str: return await self._archaeology_action("excavate", unit_id)
    @_guard_pending_mutation
    async def choose_artifact(self, unit_id: int, artifact_index: int, player_id: int) -> str:
        if _bad_ints(artifact_index) or _bad_ints(player_id, hi=63): return "Error: INVALID_ARTIFACT_CHOICE|Use the current native artifact index and player ID."
        return await self._archaeology_action("choose_artifact", unit_id, artifact_index, player_id)

    async def _unit_effect(self, kind: str, unit_id: int, target_x: int | None = None, target_y: int | None = None) -> str:
        if _bad_ints(unit_id): return "Error: INVALID_UNIT_ID|Expected the original full unit ID."
        target = None
        if target_x is not None or target_y is not None:
            if kind != "spread_religion" or _bad_ints(target_x, target_y):
                return "Error: INVALID_SPREAD_TARGET|Supply both nonnegative integer city coordinates or neither; no action submitted."
            target = (target_x, target_y)
        entity, intent = ("unit", unit_id), target or ()

        def mismatch(prev):
            if kind == "spread_religion" and prev.kind == kind:
                return (f"ERR:PENDING_SPREAD_MISMATCH|Existing spread for unit {prev.entity[1]}, target={prev.intent}; new request not submitted. "
                        "Repeat the original unit ID and coordinates (or original omission) to confirm only.")

        async def setup(scope, token):
            core_religion = core_followers = core_query = None
            if kind == "spread_religion":
                try:
                    rows = await self._query(scope.guard(spread_followers.build_preflight(unit_id, token, scope.owner, scope.civilization, scope.seed, scope.turn, target=target)), context="read")
                    if (core_followers := spread_followers.parse_preflight(rows, unit_id, token, scope.owner)) is not None:
                        core_query = spread_followers.build_query(unit_id, token)
                except (OSError, TimeoutError, LuaError, ValueError):
                    pass
            elif kind == "launch_inquisition":
                try:
                    rows = await self._query(scope.guard(inquisition.build_core_preflight(unit_id, token, scope.owner, scope.civilization, scope.seed, scope.turn)), context="read")
                    if (core_religion := inquisition.parse_core_preflight(rows, unit_id, token, scope.owner, scope.civilization, scope.seed, scope.turn)) is None:
                        return "Error: UNIT_EFFECT_REFUSED|GAMECORE_PREFLIGHT_UNCONFIRMED|" + "; ".join(rows)
                    core_query = inquisition.build_core_query(unit_id, token, core_religion)
                except (OSError, TimeoutError, LuaError, ValueError) as exc:
                    return f"Error: UNIT_EFFECT_REFUSED|GAMECORE_PREFLIGHT_UNAVAILABLE|{exc}; no action submitted."
            return _plan(
                kind, entity, lq.build_unit_effect_query(kind, unit_id, token),
                lambda r, _: lq.parse_unit_effect_confirmation(r, kind, unit_id, token), tag="UNIT_EFFECT", tool="unit_action",
                entrypoint=kind, intent=intent, gamecore_query=core_query, details={"witness_token": token, **({"target": target} if target is not None else {})},
                guidance="Repeat the original unit effect" + (" with the same target" if target is not None else "") + " to confirm only; rewards beyond reported evidence remain unmeasured. ",
            ), lq.build_unit_effect(kind, unit_id, token, core_religion=core_religion, core_followers=core_followers, target=target)

        return await self._submit_witness(kind, entity, intent=intent, setup=setup, mismatch=mismatch)

    @_guard_pending_mutation
    async def activate_great_person(self, unit_index: int) -> str: return await self._unit_effect("activate_great_person", unit_index)
    @_guard_pending_mutation
    async def spread_religion(self, unit_index: int, target_x: int | None = None, target_y: int | None = None) -> str: return await self._unit_effect("spread_religion", unit_index, target_x, target_y)
    @_guard_pending_mutation
    async def condemn_heretic(self, unit_index: int) -> str: return await self._unit_effect("condemn_heretic", unit_index)
    @_guard_pending_mutation
    async def launch_inquisition(self, unit_index: int) -> str: return await self._unit_effect("launch_inquisition", unit_index)

    async def get_rock_band_status(self, unit_id: int) -> str:
        if _bad_ints(unit_id, hi=0xFFFFFFFF):
            return rock_band.parse_status([], unit_id)
        return await self._query(rock_band.build_status(unit_id), lambda rows: rock_band.parse_status(rows, unit_id))

    @_guard_pending_mutation
    async def concert(self, unit_id: int) -> str:
        if _bad_ints(unit_id, hi=0xFFFFFFFF): return "Error: INVALID_UNIT_ID|Expected the original full unit ID."
        return await self._submit_witness(
            "concert", ("unit", unit_id), tag="CONCERT", tool="unit_action", entrypoint="concert",
            explicit_confirmation=True, tool_action="concert",
            intent=(), token_detail=True, build_query=lambda t: rock_band.build_concert_query(unit_id, t),
            build_submit=lambda t: rock_band.build_concert(unit_id, t),
            confirm=lambda rows, t: rock_band.parse_concert(rows, unit_id, t),
            guidance="Repeat concert with the original unit ID to confirm only. ",
        )

    @_guard_pending_mutation
    async def evangelize_belief(self, unit_id: int) -> str:
        if _bad_ints(unit_id, hi=0xFFFFFFFF): return "Error: INVALID_UNIT_ID|Expected the original full unit ID."
        return await self._submit_witness(
            "evangelize_belief", ("unit", unit_id), tag="EVANGELIZE", tool="unit_action", entrypoint="evangelize_belief",
            explicit_confirmation=True, tool_action="evangelize_belief",
            intent=(), token_detail=True, build_query=lambda t: religion_plan.build_evangelize_query(unit_id, t),
            build_submit=lambda t: religion_plan.build_evangelize(unit_id, t),
            confirm=lambda rows, t: religion_plan.parse_evangelize(rows, unit_id, t),
            guidance="Repeat evangelize_belief with the original apostle ID to confirm only. ",
        )

    @_guard_pending_mutation
    async def convert_barbarians(self, unit_id: int) -> str:
        if _bad_ints(unit_id): return "Error: INVALID_UNIT_ID|Expected the original full unit ID."
        return await self._submit_witness(
            "convert_barbarians", ("unit", unit_id), tag="CONVERT_BARBARIANS", tool="unit_action",
            entrypoint="convert_barbarians", intent=(), token_detail=True,
            build_query=lambda t: convert_barbarians.build_query(unit_id, t),
            build_submit=lambda t: convert_barbarians.build_submit(unit_id, t),
            confirm=lambda r, t: convert_barbarians.parse_confirmation(r, unit_id, t),
            guidance="Repeat convert_barbarians with the original Apostle ID to confirm only. ",
        )

    async def get_scenario_unit_actions(self, unit_id: int) -> str:
        if _bad_ints(unit_id, hi=0xFFFFFFFF): return scenario_actions.parse_menu([], unit_id)
        return await self._query(scenario_actions.build_menu(unit_id), lambda rows: scenario_actions.parse_menu(rows, unit_id))

    @_guard_pending_mutation
    async def scenario_unit_action(self, unit_id: int, action: str, x: int | None = None, y: int | None = None) -> str:
        if _bad_ints(unit_id, hi=0xFFFFFFFF) or not isinstance(action, str) or action not in SCENARIO_COMMANDS:
            return "Error: INVALID_SCENARIO_ACTION|Use a native scenario action and full unit ID."
        if (_bad_ints(x, y, hi=0x7FFFFFFF) if SCENARIO_COMMANDS[action].targeted else x is not None or y is not None):
            return "Error: INVALID_SCENARIO_TARGET|Check unit scenario-actions."
        return await self._submit_witness(
            "scenario_unit_action", ("unit", unit_id), tag="SCENARIO", tool="unit_action", entrypoint="scenario_unit_action",
            intent=(action, x, y), explicit_confirmation=True, tool_action=action, token_detail=True,
            build_submit=lambda t: scenario_actions.build_action(unit_id, action, x, y, t),
            build_query=lambda t: scenario_actions.build_query(unit_id, action, t, x, y),
            recovery=lambda t: NativeEffectWitness(action, (unit_id,) if x is None else (unit_id, x, y), t),
            confirm=lambda rows, t: scenario_actions.parse_confirmation(rows, unit_id, action, t),
            guidance="Repeat only the identical scenario action, unit ID and target to confirm. ",
        )

    @_guard_pending_mutation
    async def remove_heresy(self, unit_index: int) -> str:
        if _bad_ints(unit_index): return "Error: INVALID_UNIT_ID|Expected the original full unit ID."
        return await self._submit_witness(
            "remove_heresy", ("unit", unit_index), tag="REMOVE_HERESY", tool="unit_action", entrypoint="remove_heresy",
            intent=(), token_detail=True, build_query=lambda t: remove_heresy.build_remove_heresy_query(unit_index, t),
            build_submit=lambda t: remove_heresy.build_remove_heresy(unit_index, t),
            confirm=lambda r, t: remove_heresy.parse_remove_heresy_confirmation(r, unit_index, t),
            guidance="Repeat the original remove_heresy action to confirm only; do not spend another charge. ",
        )

    @_guard_pending_mutation
    async def religious_heal(self, unit_id: int) -> str:
        if _bad_ints(unit_id, hi=0xFFFFFFFF): return "Error: INVALID_UNIT_ID|Expected the full Guru ID."
        return await self._submit_witness(
            "religious_heal", ("unit", unit_id), tag="GURU_HEAL", tool="unit_action", entrypoint="religious_heal",
            intent=(), token_detail=True, build_query=lambda t: guru.build_heal_query(unit_id, t),
            build_submit=lambda t: guru.build_heal(unit_id, t), confirm=lambda r, t: guru.parse_heal(r, unit_id, t),
            guidance="While pending, repeat religious_heal with the original Guru ID to confirm only. ",
        )

    @_guard_pending_mutation
    async def priority_target(self, unit_id: int, target_x: int, target_y: int) -> str:
        if _bad_ints(unit_id, target_x, target_y):
            return "Error: INVALID_PRIORITY_TARGET|Expected full unit ID and nonnegative coordinates."
        return await self._submit_witness(
            "priority_target", ("unit", unit_id), tag="PRIORITY_TARGET", tool="unit_action", entrypoint="priority_target",
            intent=(target_x, target_y), details={"target": (target_x, target_y)}, token_detail=True,
            build_query=lambda t: priority_target.build_query(unit_id, target_x, target_y, t),
            build_submit=lambda t: priority_target.build_submit(unit_id, target_x, target_y, t),
            confirm=lambda rows, t: priority_target.confirm(rows, unit_id, target_x, target_y, t),
            guidance="Repeat the original priority_target with the same coordinates to confirm only. ",
        )

    @_guard_pending_mutation
    async def religious_attack(self, unit_id: int, target_x: int, target_y: int) -> str:
        if _bad_ints(unit_id, target_x, target_y): return "Error: INVALID_RELIGIOUS_ATTACK|Expected full unit ID and nonnegative integer coordinates."
        return await self._submit_witness(
            "religious_attack", ("unit", unit_id), tag="RELIGIOUS_ATTACK", tool="unit_action", entrypoint="religious_attack",
            intent=(target_x, target_y), token_detail=True, build_query=lambda t: religious_combat.build_religious_attack_query(unit_id, t),
            build_submit=lambda t: religious_combat.build_religious_attack(unit_id, target_x, target_y, t),
            confirm=lambda r, t: religious_combat.parse_religious_attack(r, unit_id, t),
            guidance="Repeat the same religious_attack to confirm only; no automatic resubmission. ",
        )

    async def _trader_action(self, kind: str, entrypoint: str, unit_id: int, x: int, y: int) -> str:
        if _bad_ints(unit_id, x, y): return "Error: INVALID_TRADER_INTENT|Expected a full unit ID and nonnegative integer target coordinates."
        return await self._submit_witness(
            kind, ("unit", unit_id), tag="TRADER", tool="unit_action", entrypoint=entrypoint, intent=(x, y),
            details={"target": (x, y)}, token_detail=True, scoped=True, build_query=lambda s, t: lq.build_trader_action_query(kind, unit_id, x, y, t),
            build_submit=lambda t: lq.build_trader_action(kind, unit_id, x, y, t),
            confirm=lambda r, s, t: lq.parse_trader_confirmation(r, t, kind, unit_id, x, y, owner_id=s.owner),
            guidance=("Repeat the original action and destination to confirm only. Inspect " + ("get_units." if kind == "teleport" else "get_trade_routes.")),
        )

    @_guard_pending_mutation
    async def make_trade_route(self, unit_index: int, target_x: int, target_y: int) -> str: return await self._trader_action("trade_route", "make_trade_route", unit_index, target_x, target_y)
    @_guard_pending_mutation
    async def teleport_to_city(self, unit_index: int, target_x: int, target_y: int) -> str: return await self._trader_action("teleport", "teleport_to_city", unit_index, target_x, target_y)
    @_guard_pending_mutation
    async def vote_world_congress(self, resolution_hash: int, option: int, target_index: int, num_votes: int) -> str: return congress_refusal("ERR:WC_EXPLICIT_PLAN_REQUIRED|Use queue_wc_votes with the complete explicit native-stage plan.")
    @_guard_pending_mutation
    async def submit_congress(self) -> str: return congress_refusal("ERR:WC_EXPLICIT_PLAN_REQUIRED|Use queue_wc_votes with the complete explicit native-stage plan.")

    @_guard_pending_mutation
    async def open_world_congress(self) -> str:
        if self._pending_load or self._pending_save: return "ERR:OUTCOME_UNKNOWN|Load/save must be confirmed before opening Congress."
        if self._actions.view is not None:
            await self.confirm_pending_action()
            if self._actions.view is not None: return self._pending_unknown("Congress was not opened")
        return await self._congress_progress.submit(self.conn, "open", allows_world=self._turn_progress.allows_diplomacy_world)

    @_guard_pending_mutation
    async def queue_wc_votes(self, votes: list[dict]) -> str:
        if self._pending_load or self._pending_save: return "ERR:OUTCOME_UNKNOWN|Load/save must be confirmed before Congress voting."
        return await self._congress_progress.submit(self.conn, "votes", votes, allows_world=self._turn_progress.allows_diplomacy_world)

    # ── Turn Snapshots, Diffs, Turn Lifecycle ─────────────────────────────────

    async def _take_snapshot(self, overview: lq.GameOverview | None = None, *, require_complete: bool = False) -> lq.TurnSnapshot:
        overview = overview or lq.parse_overview_response(await self.conn.execute_write(lq.build_overview_query()))
        units_list = observe_units_response(await self.conn.execute_write(lq.build_units_query())).require_complete()
        cities_list, _ = observe_cities_response(await self.conn.execute_write(lq.build_cities_query())).require_complete()
        if len(cities_list) != overview.num_cities:
            raise ValueError(f"City count mismatch: overview {overview.num_cities}, snapshot {len(cities_list)}")
        try: stockpiles = lq.parse_stockpile_response(await self.conn.execute_write(lq.build_stockpile_query()))
        except Exception:
            if require_complete: raise
            log.debug("Stockpile query failed", exc_info=True)
            stockpiles = []
        return lq.TurnSnapshot(
            turn=overview.turn, local_player_id=overview.player_id, units={u.unit_id: u for u in units_list},
            cities={c.city_id: lq.CitySnapshot(
                city_id=c.city_id, name=c.name, population=c.population, currently_building=c.currently_building, x=c.x, y=c.y,
                owner_id=c.owner_id, game_identity=c.game_identity,
                buildings=["BUILDING_" + b for b in c.buildings] if c.game_identity is not None and c.buildings is not None else None,
                pillaged_buildings=c.pillaged_buildings if c.building_damage_known else None, project_conversion=c.project_conversion,
                completed_districts=c.completed_districts, damaged_district_sites=c.damaged_district_sites,
                food_surplus=c.food_surplus, turns_to_grow=c.turns_to_grow, loyalty=c.loyalty, loyalty_per_turn=c.loyalty_per_turn,
            ) for c in cities_list},
            current_research=overview.current_research, current_civic=overview.current_civic, stockpiles=stockpiles,
        )

    @staticmethod
    def _diff_snapshots(before: lq.TurnSnapshot, after: lq.TurnSnapshot, notices=()) -> list[lq.TurnEvent]:
        events: list[lq.TurnEvent] = []
        add = lambda p, cat, msg: events.append(lq.TurnEvent(priority=p, category=cat, message=msg))
        for uid, x, y, device, delivery, damage, fighter in before.sam_interceptions:
            battery = f"Your {before.units[uid].name} (UNIT_MOBILE_SAM, id:{uid})"
            location = f"at ({x},{y}) ({device}, {delivery})"
            if fighter == 0:
                outcome = "stopped an air-delivered WMD" if delivery == "AIR" else "intercepted an ICBM"
                add(1, "combat", f"{battery} {outcome} {location}.")
            else:
                other = fighter if fighter is not None else "unknown"
                add(1, "combat", f"WMD delivery failed {location}. {battery} participated in defense "
                                  f"(anti_air_damage:{damage}, interceptor_damage:{other}).")
        if before.icbm_notice_after:
            detail = "No unit ID in message." if before.sam_interceptions else "Intercepting unit unknown."
            add(2, "combat", f"Combat message: ICBM intercepted and destroyed. {detail}")
        for x, y in before.visible_wmd_after:
            add(1, "combat", f"Visible WMD detonation at ({x},{y}).")
        for uid, ub in before.units.items():
            for total, damage in before.cruiser_defense_after.get(uid, ()):
                add(2, "unit", cruiser_defense_message(ub, total, damage))
            if uid in before.air_defense_after:
                message = f"Your {ub.name} ({ub.unit_type}, id:{uid}) participated in anti-air defense."
                for ship in sorted(before.naval_defenders_after.get(uid, ())):
                    if ship == uid:
                        message += " This ship was also the defender."
                    else:
                        message += f" It covered {before.units[ship].unit_type} (id:{ship})."
                details = []
                for raid in before.air_defense_results.get(uid, []):
                    damage = "damage unknown"
                    if raid.old_damage is not None and raid.new_damage is not None:
                        delta = raid.new_damage - raid.old_damage
                        source = "source unknown"
                        if raid.anti_air_damage is not None or raid.interceptor_damage is not None:
                            aa = raid.anti_air_damage if raid.anti_air_damage is not None else "unknown"
                            fighter = raid.interceptor_damage if raid.interceptor_damage is not None else "unknown"
                            source = f"anti_air_damage:{aa}, interceptor_damage:{fighter}"
                        if raid.defender_id is not None:
                            defender = before.units[raid.defender_id]
                            source += f", defender_damage:{raid.defender_damage} by {defender.unit_type} (id:{raid.defender_id})"
                        damage = f"took {delta} damage during playback ({raid.old_damage} to {raid.new_damage}, {source})"
                    kill = "shot down by this unit" if raid.shot_down else "kill unconfirmed"
                    details.append(f"Incoming aircraft (player {raid.owner}, id:{raid.aircraft_id}) {damage}, {kill}.")
                    if ub.unit_type == "UNIT_MISSILE_CRUISER" and raid.anti_air_damage is None:
                        details.append(unknown_cruiser_share("ANTI_AIR"))
                evidence = " ".join(details) or "Resulting damage unknown."
                if not details and ub.unit_type == "UNIT_MISSILE_CRUISER":
                    evidence += " " + unknown_cruiser_share("ANTI_AIR")
                add(2, "unit", f"{message} {evidence}")
            if uid in before.interceptors_after:
                add(2, "unit", f"Your {ub.name} ({ub.unit_type}, id:{uid}) participated in air interception.")
            ua = after.units.get(uid)
            if ua and ua.unit_type == ub.unit_type and after.turn == before.turn + 1:
                event = before.exploration_after.get(uid)
                actor = f"{ub.name} ({ub.unit_type}, id:{uid})"
                position = ""
                if ub.unit_type == "UNIT_SCOUT" and (ua.x, ua.y) != (ub.x, ub.y) and min(ub.x, ub.y, ua.x, ua.y) >= 0:
                    ready = {True: "ready", False: "not ready", None: "readiness unknown"}[ua.ready_to_move]
                    position = f" Position changed ({ub.x},{ub.y}) -> ({ua.x},{ua.y}), {ready}."
                if event == "STOPPED" and ua.ready_to_move is True:
                    add(2, "unit", f"Auto-exploration stopped for {actor}. Cause unknown.{position}")
                elif event == "CLEARED" and ua.ready_to_move is False:
                    detail = position or " Unit not ready."
                    add(2, "unit", f"Auto-exploration deactivated and orders cleared for {actor}.{detail} Current operation unknown.")
                elif event in ("ADDED", "STARTED"):
                    add(2, "unit", f"Auto-exploration {event.lower()} for {actor} between turns.{position} Current operation unknown.")
                elif position:
                    add(3, "unit", f"{actor}.{position} Current operation unknown.")
            if ua is None:
                captured, plundered = uid in before.captured_after, uid in before.plundered_after
                killed = uid in before.combat_deaths_after
                evidence = sum((captured, plundered, killed))
                ship, air_notice = aircraft_evidence(before, after, uid, notices) if ub.air_status is not None else (None, None)
                if not evidence and (notice := _spy_loss_notice(ub, before, after, notices)):
                    identity = "unit ID verified" if hasattr(notice, "spy_unit_id") else "unit ID unverified"
                    message = (f"Your {ub.name} ({ub.unit_type}, id:{uid}) no longer appears in the unit snapshot. "
                               f"Same name and location in {notice.type_name} ({identity}): {notice.summary}")
                elif not evidence and ship is not None:
                    message = f"Your {ub.name} ({ub.unit_type}, id:{uid}) was removed with carrier {ship} in the same battle."
                elif not evidence and air_notice == "NOTIFICATION_AIRCRAFT_BASE_OVERRUN":
                    message = f"Your {ub.name} ({ub.unit_type}, id:{uid}) is absent. Base overrun notice reports destruction."
                elif evidence != 1:
                    message = f"Your {ub.name} ({ub.unit_type}, id:{uid}) no longer appears in the unit snapshot; cause unknown."
                elif killed:
                    message = f"Your {ub.name} ({ub.unit_type}, id:{uid}) was killed in combat."
                elif plundered:
                    message = f"Your trade route was plundered: {ub.name} ({ub.unit_type}, id:{uid})."
                else:
                    captor = before.captured_after[uid]
                    label = "Barbarians" if captor == 63 else f"Player {captor}"
                    message = f"{label} captured your {ub.name} ({ub.unit_type}, id:{uid})."
                history = carrier_deck_history(ub, before, after, notices) if ub.unit_type == "UNIT_AIRCRAFT_CARRIER" else ""
                add(1, "unit", f"{message} Last seen at ({ub.x},{ub.y}).{history}")
            elif (dmg := ub.health - ua.health) > 0:
                add(2, "unit", f"Your {ua.name} ({ua.unit_type}) took {dmg} damage! HP: {ua.health}/{ua.max_health} at ({ua.x},{ua.y}).")
            elif dmg < 0:
                add(3, "unit", f"Your {ua.name} ({ua.unit_type}) healed {-dmg} HP. HP: {ua.health}/{ua.max_health}.")
        for uid, ua in after.units.items():
            if uid not in before.units:
                add(3, "unit", f"Appeared in your unit list: {ua.name} ({ua.unit_type}, id:{uid}) at ({ua.x},{ua.y}).")
        for cid, cb in before.cities.items():
            if (ca := after.cities.get(cid)) is None:
                add(1, "city", f"City {cb.name} was lost!"); continue
            same = (cb.game_identity is not None and cb.game_identity == ca.game_identity and cb.owner_id is not None
                    and cb.owner_id == ca.owner_id and cb.x is not None and cb.y is not None and (cb.x, cb.y) == (ca.x, ca.y))
            if same and ca.population < cb.population:
                add(2, "city", f"{ca.name} population fell from {cb.population} to {ca.population}.")
            if same and ca.population > cb.population: add(3, "city", f"{ca.name} grew to population {ca.population}.")
            item = cb.currently_building
            witnessed = same and before.completed_after.get(cid) == item
            if item not in PRODUCTION_STATUS_TEXT and (ca.currently_building != item or witnessed):
                now = PRODUCTION_STATUS_TEXT.get(ca.currently_building, ca.currently_building)
                if same and item.startswith("DISTRICT_") and ca.damaged_district_sites is not None:
                    repaired = [site for site in cb.damaged_district_sites or ()
                                if site.startswith(item + "@") and site in (cb.completed_districts or ())
                                and site in (ca.completed_districts or ()) and site not in ca.damaged_district_sites]
                    if len(repaired) == 1:
                        add(2, "city", f"{ca.name} repaired {repaired[0]}. Now: {now}.")
                        continue
                if (same and item in (cb.pillaged_buildings or ()) and item in (ca.buildings or ())
                        and ca.pillaged_buildings is not None and item not in ca.pillaged_buildings):
                    add(2, "city", f"{ca.name} repaired {item}. Now: {now}.")
                    continue
                if same and cb.project_conversion and cb.buildings is not None and ca.buildings is not None:
                    source, target = cb.project_conversion
                    if source in cb.buildings and source not in ca.buildings and target not in cb.buildings and target in ca.buildings:
                        add(2, "city", f"{ca.name} converted {source} to {target} ({item}). Now: {now}.")
                        continue
                completed = bool(same and (
                    (item.startswith("DISTRICT_") and cb.completed_districts is not None and ca.completed_districts is not None
                     and any(d.split("@", 1)[0] == item for d in set(ca.completed_districts) - set(cb.completed_districts)))
                    or (item.startswith("BUILDING_") and cb.buildings is not None and ca.buildings is not None and item in set(ca.buildings) - set(cb.buildings))
                    or witnessed
                    or (item.startswith("UNIT_") and any(uid not in before.units and u.unit_type == item and (u.x, u.y) == (ca.x, ca.y) for uid, u in after.units.items()))
                ))
                hint = ""
                if (same and item in (cb.pillaged_buildings or ()) and item in (ca.pillaged_buildings or ())
                        and item in (ca.buildings or ())):
                    hint = f" Still damaged. Check city production {cid} --item-type BUILDING --item {item}"
                add(2, "city", f"{ca.name} finished building {item}. Now: {now}." if completed
                    else f"{ca.name} production queue changed from {item}; completion unconfirmed. Now: {now}.{hint}")
        for cid, ca in after.cities.items():
            if cid not in before.cities: add(2, "city", f"Newly in your city list: {ca.name} (id:{cid}).")
        for cat, label, prev, curr in (("research", "Research", before.current_research, after.current_research),
                                       ("civic", "Civic", before.current_civic, after.current_civic)):
            if prev != "None" and curr != prev: add(2, cat, f"{label} complete: {prev}! Now: {curr}.")
        before_stk = {s.name: s for s in before.stockpiles}
        for sa in after.stockpiles:
            if (sb := before_stk.get(sa.name)) and sb.amount > 0 and sa.amount == 0:
                add(2, "resources", f"DEPLETED: {sa.name} stockpile hit 0 ({sa.per_turn - sa.demand:+d}/t) [income {sa.per_turn}, demand {sa.demand}].")
        events.sort(key=lambda e: e.priority)
        return events

    @staticmethod
    def _build_turn_report(turn_before: int, turn_after: int, events: list[lq.TurnEvent], notifications: list[lq.GameNotification],
                           stockpiles: list[lq.ResourceStockpile] | None = None, score: int | None = None) -> str:
        lines = [f"Turn {turn_before} -> {turn_after}" + (f" | Score: {score}" if score is not None else "")]
        if stockpiles and (visible := [s for s in stockpiles if s.amount > 0 or s.per_turn > 0 or s.demand > 0 or s.reserved]):
            lines.append("Resources: " + ", ".join(f"{s.name} {s.amount}/{s.cap} ({s.per_turn - s.demand:+d}/t)" + (f" [reserved {s.reserved}]" if s.reserved else "") for s in visible))
        if events:
            lines.extend(["", "== Events ==", *(f"  {({1: '!!!', 2: '>>'}.get(e.priority, '--'))} {e.message}" for e in events)])
        if action_req := [n for n in notifications if n.is_action_required]:
            lines.extend(["", "== Action Required ==", *(f"  * {narrate_notification_message(n)}" + (f"  -> Use: {n.resolution_hint}" if n.resolution_hint else "") for n in action_req)])
        if info_notifs := [n for n in notifications if not n.is_action_required and n.turn >= (turn_after or 0) - 2]:
            lines.extend(["", narrate_notifications(info_notifs)])
        return "\n".join(lines)

    async def capture_turn_snapshot(self) -> lq.TurnSnapshot:
        self._last_snapshot = await self._take_snapshot()
        return self._last_snapshot

    async def report_turn_advance(self, before: int, after: int, baseline: lq.TurnSnapshot | None) -> str:
        current, limited = None, []
        try:
            current = await self.capture_turn_snapshot()
            if current.turn != after: current = None; raise ValueError("Snapshot turn does not match confirmed turn")
        except (ConnectionError, TimeoutError, LuaError, ValueError):
            limited.append("Post-turn snapshot unavailable; read game state to confirm changes.")
        if baseline is not None and baseline.turn != before:
            baseline = None; limited.append("Pre-turn snapshot unavailable; changes cannot be compared.")
        notifs, verified_notices = [], []
        try:
            lines = await self.conn.execute_write(lq.build_notifications_query())
            observed = notifications.observe_notifications_response(lines)
            notifs = observed.value
            if observed.complete:
                verified_notices = notifs
            else:
                limited.append("Notifications incomplete. Check notifications show before acting.")
        except (ConnectionError, TimeoutError, LuaError, ValueError):
            limited.append("Notifications unavailable.")
        events = self._diff_snapshots(baseline, current, verified_notices) if baseline and current else []
        report = self._build_turn_report(before, after, events, notifs, stockpiles=current.stockpiles if current else None)
        try:
            victory = lq.parse_victory_progress_response(await asyncio.wait_for(self.conn.execute_write(lq.build_victory_proximity_query()), timeout=VICTORY_REPORT_TIMEOUT))
            if victory.turn != after or victory.local_player_id != self._local_player_id: raise ValueError("Victory observations do not match confirmed turn/player")
            if warning := narrate_victory_warnings(victory): limited.append(warning)
        except (OSError, TimeoutError, LuaError, ValueError):
            limited.append("Victory warnings unavailable; use get_victory_progress.")
        return "\n".join([report, *limited])

    async def get_turn_status(self) -> str:
        result = await self._turn_progress.get_status(self)
        parts = [str(result)]
        if self._diplomacy_progress.pending:
            parts.append(self._diplomacy_progress.trade_summary())
            if diagnostic := await self._diplomacy_progress.diagnostics(self.conn): parts.append(diagnostic)
        if self._diplomacy_cleanup.pending:
            parts.append("diplomacy_cleanup: native callback outcome unknown. Run popup dismiss to confirm the original receipt.")
        if self.popup_pending:
            parts.append("popup_cleanup: " + self._popup_unknown)
        message = "\n".join(parts)
        if not isinstance(result, ResultText): return message
        facts = self.pending_recovery_facts
        native_cmd = result.outcome["data"]["next_command"]
        next_cmd = (facts["popup"]["next_command"] if self.popup_pending
                    else "pending" if (self.save_pending or self.replacement_pending)
                    else facts.get("diplomacy", {}).get("next_command", "pending") if self.diplomacy_pending
                    else native_cmd if native_cmd == "popup dismiss"
                    else facts.get("action", {}).get("next_command", native_cmd))
        return ResultText(message, kind="query", status=result.outcome["status"], code=result.outcome["code"],
                          data=result.outcome["data"] | {"next_command": next_cmd})

    async def end_turn(self) -> str:
        begin_preparation()
        if self.popup_pending: return self._popup_unknown
        if getattr(self, "pending_action_confirmation_entry", None) is not None: return self.explicit_action_confirmation_required()
        if getattr(self, "congress_pending", False) and (blocked := await self.congress_gate(allow_registered_turn=True)): return blocked
        if self.save_pending or getattr(self, "replacement_pending", False): return "ERR:OUTCOME_UNKNOWN|Load or save completion is not confirmed; inspect or recover before advancing."
        if (progress := getattr(self, "_diplomacy_progress", None)) is not None:
            if progress.incoming is not None or (progress.pending and not self.turn_pending): return progress.trade_summary()
            if self._diplomacy_cleanup.pending and not self.turn_pending: return "ERR:OUTCOME_UNKNOWN|Native diplomacy cleanup is unconfirmed; dismiss_popup only confirms it."
            await progress.ensure_observer(self.conn)
        return await self._turn_progress.execute(self)

    # ── Popups, Saves, Session Replacement, Lifecycle ─────────────────────────

    async def dismiss_popup(self) -> str:
        begin_preparation()
        if self.replacement_pending or self.save_pending: return "ERR:OUTCOME_UNKNOWN|Load or save completion is not confirmed; inspect or recover before dismissal."
        if self.popup_pending:
            receipt = await self._popup_attempt.confirm(self.conn)
            if receipt is None or receipt["status"] in {"callback_returned", "batch_waiting", "batch_returned"}:
                msg = ("The original close was submitted; its popup is still visible or visibility is unavailable."
                       if receipt and receipt["submitted"] is True else "The original popup submission and close are still unverified.")
                return ResultText(f"ERR:OUTCOME_UNKNOWN|{msg} This check submitted zero popup actions. Run save list to inspect recovery options.",
                                  kind="action", status="pending", code="OUTCOME_UNKNOWN",
                                  data={"submitted": False, "original_submitted": receipt["submitted"] if receipt else None,
                                        "next_command": "save list", "request_id": self._popup_attempt.token, "popup_confirmation": receipt})
            complete_submission(self._popup_attempt.journal_id)
            self._popup_unknown = None
            cmd = "turn end" if self.turn_pending else "state overview"
            return ResultText(f"Original popup phase verified in {receipt['context']} ({receipt['status']}). No popup action was submitted by this check. Run {cmd}.",
                              kind="action", status="confirmed", data={"submitted": False, "popup_confirmation": receipt, "next_command": cmd})
        if self._diplomacy_progress.incoming is not None: return self._diplomacy_progress.trade_summary()
        if self._diplomacy_progress.trade is not None: return await self._diplomacy_progress.explicit_cleanup(self)
        if self._diplomacy_cleanup.pending:
            cleanup = await self._diplomacy_cleanup.close(self.conn)
            return "Dismissed: DiplomacyActionView (native Close)" if cleanup.status == "confirmed" else "ERR:OUTCOME_UNKNOWN|" + cleanup.message
        self._popup_attempt.token = self._popup_attempt.journal_id = None
        self._popup_unknown = "ERR:OUTCOME_UNKNOWN|Popup dismissal completion is unconfirmed; the original submission is unverified."
        try:
            result = await game_lifecycle.dismiss_popup_result(self.conn, self._diplomacy_cleanup, self._popup_attempt)
        except asyncio.CancelledError:
            if self._diplomacy_cleanup.pending: self._popup_unknown = None
            raise
        except (OSError, TimeoutError, LuaError) as exc:
            self._popup_unknown += f" Original failure: {exc}"
        else:
            if result.status != "unknown":
                complete_submission(self._popup_attempt.journal_id); self._popup_unknown = None; return result.message
            if self._diplomacy_cleanup.pending:
                self._popup_unknown = None; return "ERR:OUTCOME_UNKNOWN|" + result.message
            self._popup_unknown += f" Original result: {result.message}"
        guidance = self.pending_recovery_facts["popup"]
        return ResultText(f"{self._popup_unknown} Run {guidance['next_command']}.", kind="action", status="unknown",
                          code="OUTCOME_UNKNOWN", data={"submitted": None, **guidance})

    async def list_saves(self) -> str:
        listing = await game_lifecycle.list_saves(self.conn)
        names = [n for n in checkpoints.registered_names() if checkpoints.expected_checkpoint(n) is not None]
        run = checkpoints.current_run()
        if run and run.source_name and checkpoints.recovery_checkpoint(run.source_name):
            names.insert(0, run.source_name)
            listing += f"\nVerified branch origin (recovery only): game recover {shlex.quote(run.source_name)}"
        if not (self.save_pending or self.popup_pending):
            return ResultText(listing, kind="query", status="observed", data={"submitted": False, "verified_checkpoints": names})
        cmd = f"game recover {shlex.quote(names[-1])}" if names else None
        guidance = f"Verified recovery checkpoint: {names[-1]}. If recovery is authorized, run {cmd}." if cmd else "No verified current-run checkpoint is available for recovery."
        return ResultText(f"{listing}\n{guidance}", kind="query", status="observed", data={"submitted": False, "verified_checkpoints": names, "next_command": cmd})

    async def save_game(self, save_name: str) -> str:
        begin_preparation()
        if error := game_lifecycle._validate_save_name(save_name): return _checkpoint_refusal(error, "INVALID_TOOL_ARGUMENT")
        if blocked := await self._action_gate(): return blocked
        if self.turn_pending: return "Error: End-turn outcome is pending; confirm it before saving."
        try:
            if await self.check_game_over() is not None:
                return _checkpoint_refusal("Error: GAME_OVER|Saving is unavailable at the confirmed terminal boundary; no save submitted. Keep the last confirmed checkpoint and terminal evidence.", "GAME_OVER")
            identity, before = await self.get_game_identity(), await self.get_game_overview()
        except (OSError, LuaError, ValueError, IndexError, TypeError) as exc:
            return _checkpoint_refusal(f"Error: Saved-turn preflight failed: {exc}; no save submitted.", "SAVE_STATE_UNAVAILABLE")
        if identity == ("unknown", 0) or before.turn <= 0:
            return _checkpoint_refusal("Error: Current game identity and turn must be confirmed before saving.", "SAVE_STATE_UNAVAILABLE")
        if (run_id := checkpoints.current_run_for(identity)) is None:
            return _checkpoint_refusal("Error: Current game does not match a verified baseline run; no save submitted.", "CHECKPOINT_RUN_MISMATCH")
        self._pending_save, self._save_attempt = True, {"name": save_name, "submitted": None, "journal_id": current_journal_id()}
        saved = await game_lifecycle.save_game_result(self.conn, save_name)
        self._save_attempt["submitted"] = True if saved.status == "confirmed" else saved.submitted
        result = saved.message
        if saved.status != "confirmed":
            if saved.status == "not_submitted":
                self._pending_save = False; complete_submission(self._save_attempt["journal_id"]); self._save_attempt = None
            return ResultText(result, kind="action", status=saved.status, code=saved.code,
                              data={"name": save_name, "submitted": saved.submitted,
                                    "next_command": "popup dismiss" if saved.code == "SAVE_POPUP_BLOCKED" else "save list"}) if saved.code else result
        try:
            after_id, after = await self.get_game_identity(), await self.get_game_overview()
        except (OSError, TimeoutError, LuaError, ValueError) as exc:
            error = f"Saved-turn verification failed: {exc}."
        else:
            error = ("Game or turn changed during saving." if after_id != identity or after.turn != before.turn
                     else checkpoints.record_checkpoint(save_name, identity, after.turn, checkpoints.score_evidence(before), expected_run_id=run_id))
        if error:
            return ResultText(f"ERR:OUTCOME_UNKNOWN|{result} {error.removeprefix('ERR:OUTCOME_UNKNOWN|')} Run save list for verified recovery choices.",
                              kind="action", status="unknown", code="OUTCOME_UNKNOWN", data={"name": save_name, "submitted": True, "next_command": "save list"})
        self._pending_save = False; complete_submission(self._save_attempt["journal_id"]); self._save_attempt = None
        return ResultText(f"{result} Civilization {identity[0]}, seed {identity[1]}, turn {after.turn}.", kind="action", status="confirmed",
                          data={"name": save_name, "submitted": True, "civilization": identity[0], "seed": identity[1], "turn": after.turn})

    @_guard_pending_mutation
    async def load_save(self, save_index: int) -> str:
        if (name := game_lifecycle.listed_save_name(save_index)) is None:
            return "Error: No matching cached save index; call list_saves or use load_game_save with an explicit confirmed name."
        return await self.load_game_save(name)

    @_guard_pending_mutation
    async def load_game_save(self, save_name: str, *, source_run_id: str | None = None, expected_sha256: str | None = None) -> str: return await self._replace_save(save_name, source_run_id=source_run_id, expected_sha256=expected_sha256)
    @_guard_pending_mutation
    async def reload_game_save(self, save_name: str) -> str: return await self._replace_save(save_name, return_to_menu=True)
    @_guard_pending_mutation
    async def launch_game(self) -> str: enter_submission(external=True); return (await game_launcher.start_game()).message
    @_guard_pending_mutation
    async def execute_lua(self, code: str, context: str = "gamecore") -> str: return await game_lifecycle.execute_lua(self.conn, code, context)

    @_guard_pending_mutation
    async def kill_game(self) -> str:
        self._replacement_journal_id, self._pending_load = enter_submission(external=True), True
        await self.conn.disconnect()
        if (result := await game_launcher.stop_game()).confirmed:
            self.reset_session(); game_lifecycle.clear_save_listing(); complete_submission(self._replacement_journal_id); self._pending_load = False
        return result.message

    @_guard_pending_mutation
    async def return_to_main_menu(self) -> str:
        self._replacement_journal_id, self._pending_load = current_journal_id(), True
        result = await game_lifecycle.return_to_main_menu_result(self.conn)
        if result.status in {"confirmed", "not_submitted"}:
            if result.status == "confirmed": self.reset_session(); game_lifecycle.clear_save_listing()
            complete_submission(self._replacement_journal_id); self._pending_load = False
            if result.status == "confirmed":
                return ResultText("MAIN_MENU|Native main menu confirmed; no save or load was submitted.",
                                  kind="action", status="confirmed", data={"submitted": result.submitted})
            return ResultText(result.message, kind="action", status="not_submitted", data={"submitted": False})
        self._pending_load = True
        message = result.message if result.message.startswith("ERR:") else f"ERR:OUTCOME_UNKNOWN|{result.message}"
        return ResultText(message, kind="action", status="unknown", code="OUTCOME_UNKNOWN", data={"submitted": result.submitted})

    async def restart_and_load(self, save_name: str | None = None) -> str:
        begin_preparation()
        if not save_name: return _checkpoint_refusal("Error: Provide an explicit confirmed checkpoint save_name; autosave guessing is disabled.", "INVALID_TOOL_ARGUMENT")
        if error := game_lifecycle._validate_save_name(save_name): return _checkpoint_refusal(error, "INVALID_TOOL_ARGUMENT")
        source, run = checkpoints.recovery_checkpoint(save_name), checkpoints.current_run()
        if source is None or run is None or not source.run_id or source.run_id != run.run_id:
            msg = _unregistered_checkpoint_message(save_name, "no restart performed")
            if checkpoints.is_original_baseline_name(save_name): msg += " To abandon this run, obtain explicit authorization and use game restart-run BASELINE --execute."
            return _checkpoint_refusal(msg, "UNREGISTERED_CHECKPOINT")
        return await self._cold_load(save_name, source, restart_run=False)

    async def restart_run(self, baseline: str, *, abandon_current_run: bool) -> str:
        begin_preparation()
        if abandon_current_run is not True: return _checkpoint_refusal("Error: Explicit authorization to abandon the current run is required.", "ABANDON_RUN_REQUIRED")
        if error := game_lifecycle._validate_save_name(baseline): return _checkpoint_refusal(error, "INVALID_TOOL_ARGUMENT")
        source = checkpoints.verified_checkpoint(baseline)
        if source is None or source.run_id is not None: return _checkpoint_refusal("Error: restart-run requires a verified original baseline; no restart performed.", "UNVERIFIED_BASELINE")
        return await self._cold_load(baseline, source, restart_run=True)

    async def _cold_load(self, save_name: str, source: CheckpointSource, *, restart_run: bool) -> str:
        self._replacement_journal_id, self._pending_load = enter_submission(external=True), True
        await self.conn.disconnect()
        if not (stopped := await game_launcher.stop_game()).confirmed:
            return f"Error: Restart stopped because Civ6 shutdown was not confirmed: {stopped.message}"
        self.reset_session(); game_lifecycle.clear_save_listing()
        if not (started := await game_launcher.start_game()).confirmed:
            return f"Error: {stopped.message} | {started.message}"
        loaded = await self._replace_save(save_name, recovering=True, recovery_source=source, restart_run=restart_run)
        suffix = f" | {stopped.message} | {started.message}"
        return loaded.append(suffix) if isinstance(loaded, ResultText) else f"{loaded}{suffix}"

    async def _replace_save(
        self, save_name: str, *, return_to_menu: bool = False, recovering: bool = False,
        source_run_id: str | None = None, expected_sha256: str | None = None,
        recovery_source: CheckpointSource | None = None, restart_run: bool = False,
    ) -> str:
        if error := game_lifecycle._validate_save_name(save_name): return error
        if self._pending_load and not recovering: return "ERR:OUTCOME_UNKNOWN|An earlier load is unconfirmed; inspect state or use explicit recovery, not another load."
        if not recovering and (self._pending_save or self._pending_end_turn or self.diplomacy_pending or self.congress_pending or self.pending_action_entity is not None):
            return "ERR:OUTCOME_UNKNOWN|An action/save/end-turn is pending; confirm it or use explicit restart_and_load before replacing the session."
        historical = source_run_id is not None or expected_sha256 is not None
        if historical and (not source_run_id or not expected_sha256):
            return "Error: Historical loading requires both source_run_id and expected_sha256; no load sent."

        def target_checkpoint():
            if recovering and not restart_run: return checkpoints.recovery_checkpoint(save_name)
            if not historical: return checkpoints.verified_checkpoint(save_name, allow_baseline=restart_run or not (return_to_menu or recovering))
            record = checkpoints.archived_checkpoint(save_name, source_run_id, expected_sha256)
            return None if record is None else CheckpointSource.from_record(record)

        source_record = checkpoints.archived_checkpoint(save_name, source_run_id, expected_sha256) if historical else None
        expected_source = (CheckpointSource.from_record(source_record) if source_record else None) if historical else recovery_source or target_checkpoint()
        if expected_source is None:
            if historical: return "Error: HISTORICAL_CHECKPOINT_UNVERIFIED|Source run, registered identity or SHA-256 does not match; no load sent. Preserve the source and inspect its original checkpoint record."
            if return_to_menu and checkpoints.is_original_baseline_name(save_name):
                return _checkpoint_refusal(
                    f"Error: This name belongs to a registered original. To start from it, return to the main menu "
                    f"and use save load {shlex.quote(save_name)}. No load was submitted.", "ORIGINAL_REQUIRES_MENU")
            return _checkpoint_refusal(_unregistered_checkpoint_message(save_name, "no load sent"), "UNREGISTERED_CHECKPOINT")
        expected, saved_score = expected_source.identity, (source_record["score"] if historical else checkpoints.expected_score(save_name))
        if expected_source.origin_run_id:
            origin = checkpoints.archived_checkpoint(save_name, expected_source.origin_run_id, expected_source.sha256)
            if origin is None: return "ERR:OUTCOME_UNKNOWN|Branch origin changed during recovery."
            saved_score = origin["score"]
        submitted, replacing = False, recovering
        fail_or_unknown = lambda msg, code: f"ERR:OUTCOME_UNKNOWN|{msg}" if replacing else _checkpoint_refusal(f"Error: {msg}", code)

        try:
            async with asyncio.timeout(LOAD_TIMEOUT):
                if return_to_menu:
                    self._replacement_journal_id, self._pending_load, replacing = current_journal_id(), True, True
                    if (menu := await game_lifecycle.return_to_main_menu_result(self.conn)).status != "confirmed":
                        if menu.status == "not_submitted": self._pending_load, replacing = False, recovering
                        return menu.message
                    self.reset_session(); game_lifecycle.clear_save_listing()
                while True:
                    try:
                        if (frontend := await game_lifecycle.is_in_frontend(self.conn)) is False:
                            return fail_or_unknown("A game is loaded; return to the main menu first.", "MAIN_MENU_REQUIRED")
                        if frontend is True and "MainMenu" in self.conn.lua_states.values(): break
                    except (OSError, LuaError, ValueError): pass
                    await asyncio.sleep(2)
                if target_checkpoint() != expected_source:
                    return fail_or_unknown("Checkpoint file changed before load; no load sent.", "CHECKPOINT_CHANGED")
                self._replacement_journal_id, self._pending_load, submitted = current_journal_id(), True, True
                result = await game_lifecycle.load_save_from_frontend_result(self.conn, save_name, verify_target=lambda: target_checkpoint() == expected_source)
                if not (submitted := result.status in {"submitted", "unknown"}):
                    self._pending_load = replacing
                    return "ERR:OUTCOME_UNKNOWN|Main menu reached but replacement is not verified. " + result.message if replacing else result.message
                self.reset_session(); game_lifecycle.clear_save_listing()
                while True:
                    try:
                        await self.conn.reconnect()
                        if self.conn.gamecore_index is not None and self.conn.ingame_index is not None:
                            turn, ready = await _end_turn.read_turn_state(self)
                            if ready is True:
                                identity, ov = await self.get_game_identity(), await self.get_game_overview(require_snapshot=True)
                                if (actual := (*identity, ov.turn)) != expected or turn != ov.turn:
                                    return f"ERR:OUTCOME_UNKNOWN|Loaded state mismatch: expected {expected}, observed {actual}, active turn {turn}. No load replayed."
                                final_id, (final_turn, final_ready) = await self.get_game_identity(), await _end_turn.read_turn_state(self)
                                if final_id != identity or final_turn != ov.turn or final_ready is not True:
                                    raise ValueError("Loaded state changed or became unreadable during snapshot confirmation")
                                if target_checkpoint() != expected_source:
                                    return "ERR:OUTCOME_UNKNOWN|Checkpoint file changed during load; recovery not verified."
                                result_data = {"checkpoint_verified": True, "save_name": save_name, "turn": ov.turn}
                                if historical:
                                    if err := checkpoints.begin_archived_run(save_name, source_run_id, expected_sha256): return err
                                elif checkpoints.is_original_baseline_name(save_name):
                                    if err := checkpoints.begin_baseline_run(save_name): return err
                                    if restart_run:
                                        run = checkpoints.current_run()
                                        if run is None or run.baseline_sha256 != expected_source.sha256 or run.identity != identity:
                                            return "ERR:OUTCOME_UNKNOWN|The new run marker could not be verified."
                                        result_data = {"run_restarted": True, "run_id": run.run_id, "save_name": save_name, "turn": ov.turn, "baseline_sha256": run.baseline_sha256}
                                complete_submission(self._replacement_journal_id); self._pending_load = False
                                return ResultText(f"Loaded {save_name}: {identity[0]}, seed {identity[1]}, turn {ov.turn}.\n{narrate_score_comparison(saved_score, checkpoints.score_evidence(ov))}",
                                                  kind="action", status="confirmed", data=result_data)
                    except (OSError, LuaError, ValueError):
                        self._pending_load = True
                    await asyncio.sleep(2)
        except asyncio.CancelledError:
            if replacing or submitted: self._pending_load = True
            raise
        except TimeoutError:
            if replacing or submitted: self._pending_load = True
            await self.conn.disconnect()
            if not submitted and not replacing:
                return _checkpoint_refusal(f"Error: MainMenu was not ready within {LOAD_TIMEOUT:g} seconds; no load command was sent.", "MAIN_MENU_UNAVAILABLE")
            return "ERR:OUTCOME_UNKNOWN|Session replacement was not confirmed within 180 seconds. Use explicit restart_and_load for fault recovery."
