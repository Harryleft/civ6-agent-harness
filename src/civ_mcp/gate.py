from collections.abc import Mapping
from typing import Protocol

from civ_mcp.operations import Operation, operation
from civ_mcp.results import ResultText
from civ_mcp.snapshot import pending_requests


class GateState(Protocol):
    handoff_pending: bool
    popup_pending: bool
    replacement_pending: bool
    save_pending: bool
    diplomacy_pending: bool
    turn_pending: bool
    congress_pending: bool
    pending_action_entity: tuple[str, int] | None
    pending_action_confirmation_entry: tuple[str, str | None] | None
    pending_action_tool: str | None
    pending_action_kind: str | None
    pending_action_blocks_mutations: bool
    pending_action_entrypoint: str | None
    _popup_unknown: str | None

    async def congress_gate(self) -> str | None: ...
    async def confirm_pending_action(self) -> str: ...
    def explicit_action_confirmation_required(self) -> str: ...
    async def _action_gate(self) -> str | None: ...


_DIRECT_GUIDANCE = {
    "handoff": "An unresolved hotseat transition still owns the current seat.",
    "replacement": "Load or save completion is not confirmed; inspect or recover before gameplay.",
    "save": "Load or save completion is not confirmed; inspect or recover before gameplay.",
    "diplomacy": "Native diplomacy attempt is pending; confirm its original request or use explicit recovery.",
    "turn": "End-turn outcome is pending; confirm end_turn before gameplay.",
}


class Gate:
    def __init__(self, game: GateState):
        self.game = game

    def _blocked(self, domain: str, direct: bool, detail: str | None = None) -> str:
        if direct:
            if domain == "popup":
                return self.game._popup_unknown or "ERR:OUTCOME_UNKNOWN|Popup dismissal remains unconfirmed."
            return detail or "ERR:OUTCOME_UNKNOWN|" + _DIRECT_GUIDANCE[domain]
        request, = pending_requests(self.game, {domain: True})
        message = (detail or request["message"]).removeprefix("ERR:OUTCOME_UNKNOWN|")
        command = request["next_command"]
        return ResultText(
            f"ERR:OUTCOME_UNKNOWN|{message} The requested new operation was not submitted. Run {command}.",
            kind="action", status="not_submitted", code="OUTCOME_UNKNOWN",
            data={"submitted": False, "blocked_by": domain, "next_command": command, "pending_request": request},
        )

    async def check(self, name: str, params: Mapping[str, object] | None = None, *, direct: bool = False) -> str | None:
        game, capability = self.game, operation(name)
        if capability.readonly or not capability.game_io:
            return None
        for domain in ("handoff", "popup", "replacement", "save"):
            if getattr(game, f"{domain}_pending") and not capability.allows_pending(domain):
                return self._blocked(domain, direct)
        for domain in (("diplomacy", "turn", "congress") if direct else ("congress", "diplomacy", "turn")):
            if capability.allows_pending(domain):
                continue
            if domain == "congress":
                if game.congress_pending is True and not (game.replacement_pending or game.save_pending or game.popup_pending):
                    if result := await game.congress_gate():
                        return self._blocked(domain, direct, result) if game.congress_pending is True else result
            elif getattr(game, f"{domain}_pending"):
                return self._blocked(domain, direct)
        if direct:
            return await game._action_gate() if game.pending_action_entity is not None and game.pending_action_entrypoint != name else None
        return await self._check_action(name, capability, params or {})

    async def _check_action(self, name: str, capability: Operation, params: Mapping[str, object]) -> str | None:
        game, entity, entry = self.game, self.game.pending_action_entity, self.game.pending_action_confirmation_entry
        action = params.get("action")
        subcommand = action.lower() if isinstance(action, str) else action
        if isinstance(entry, tuple) and not capability.allows_pending("action") and entry != (name, subcommand):
            return game.explicit_action_confirmation_required()
        if not isinstance(entity, tuple):
            return None
        unit = entity[0] == "unit"
        if name in (game.pending_action_tool, "set_city_production") or (name == "unit_action" and unit):
            return None
        unit_id, kind = params.get("unit_id"), game.pending_action_kind
        dependent = (
            ((game.pending_action_blocks_mutations is True or kind == "contribution") and not capability.allows_pending("action"))
            or (unit and isinstance(unit_id, int) and (entity[1] == unit_id % 65536 or kind in ("pillage", "contribution")))
            or (entity[0] == "city" and entity[1] == params.get("city_id"))
            or name == "run_lua" or (unit and name == "skip_remaining_units")
        )
        if dependent:
            confirmation = await game.confirm_pending_action()
            if game.pending_action_entity == entity:
                return self._blocked("action", False, confirmation)
        return None
