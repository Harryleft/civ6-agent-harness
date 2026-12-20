from __future__ import annotations

import json
import uuid
from collections import deque
from dataclasses import dataclass

from civ_mcp.actions import _action_result
from civ_mcp.connection import LuaError
from civ_mcp.pending import latch_scope_invalidation, scope_conflicts, world_identity
from civ_mcp.results import ResultText
from civ_mcp.submission import complete_submission, enter_submission, observe_submission
from civ_mcp.lua._helpers import native_integer
from civ_mcp.lua.congress import build_congress_receipt, build_congress_scope_guard, build_open_world_congress, build_register_wc_voter, build_hotseat_congress_handoff, _parse_vote_allocation


_FOLLOWING_STAGES = {"STAGE1": {"STAGE2", "RESOLUTION", "NONE"}, "STAGE2": {"RESOLUTION", "NONE"}}
_STAGES = _FOLLOWING_STAGES.keys() | {"NONE", "RESOLUTION", "UNKNOWN"}


@dataclass
class CongressRequest:
    kind: str
    token: str
    intent: str
    world: tuple[str, str, str]
    turn: int
    stage: str
    state: str = "UNKNOWN"
    invalidated: bool = False
    world_invalidated: bool = False
    journal_id: int | None = None
    allocation: str | None = None

    def observe_scope(self, row: str) -> None:
        # A malformed neighbour must not hide evidence of a world change.
        # Hotseat can change player and civilization while keeping seed and turn.
        fields = row.split("|")
        if len(fields) != 6:
            return
        _, player, civ, seed, turn, _ = fields
        expected = (self.world[1], int(self.world[2]), int(self.world[0]))
        conflicts = scope_conflicts(expected, civ, seed, player, turn=turn, baseline=self.turn)
        self.invalidated |= bool(conflicts)
        self.world_invalidated |= bool(conflicts & {"seed", "turn"})


def _matches_allocation(intent: str, allocation: str) -> bool:
    # Order determines which items get the remaining favor after mandatory votes.
    plan = json.loads(intent)
    choices = _parse_vote_allocation(allocation)
    if len(plan) != len(choices):
        return False
    for vote, (key, (option, count)) in zip(plan, choices.items(), strict=True):
        expected = "proposal:" + vote["proposal_key"] if "proposal_key" in vote else f"resolution:{vote['hash']}"
        if key != expected or option != vote["option"] or count > vote["votes"]:
            return False
    return True


def _finished(q: CongressRequest, stage: str, *, submitted: bool, cached: bool = False) -> ResultText:
    allocation = _parse_vote_allocation(q.allocation)
    reductions = [
        {"key": key, "requested": vote["votes"], "allocated": count}
        for vote, (key, (_, count)) in zip(json.loads(q.intent), allocation.items(), strict=True)
        if count < vote["votes"]
    ]
    note = ", ".join(f"{r['key']} {r['requested']} -> {r['allocated']}" for r in reductions)
    text = f"WC_STAGE_FINISHED|stage:{stage}|allocation:{q.allocation}"
    if reductions:
        text += "|reduced votes (requested -> allocated):" + note
    if cached:
        text += "|Cached stage receipt. No new votes submitted."
    elif not submitted:
        text += "|Original request confirmed. No new votes submitted."
    text += "|Native stage advanced; voting outcomes require review."
    return ResultText(text, kind="action", status="confirmed", data={
        "stage": stage, "turn": q.turn, "submitted": submitted, "cached": cached,
        "allocation": q.allocation, "reductions": reductions, "next_command": "congress show"})


def congress_refusal(message: str) -> ResultText:
    code = message.removeprefix("ERR:").removeprefix("Error: ").partition("|")[0]
    return ResultText(message, kind="action", status="not_submitted", code=code,
                      data={"submitted": False, "next_command": "congress show"})


class CongressProgress:
    def __init__(self):
        self.request: CongressRequest | None = None
        self.completed: tuple[CongressRequest, str] | None = None
        self.vote_requests: deque[CongressRequest] = deque(maxlen=8)

    @property
    def pending(self) -> bool:
        return self.request is not None

    def invalidate_scope(self) -> None:
        self.completed = None
        if self.request:
            self.request.invalidated = latch_scope_invalidation(self.request.invalidated, self.pending)
            self.request.world_invalidated = self.request.world_invalidated or self.request.invalidated

    def unknown(self) -> str:
        q = self.request
        return (f"ERR:OUTCOME_UNKNOWN|Congress {q.kind if q else ''} original request remains pending; "
                f"state:{q.state if q else 'UNKNOWN'}; plan:{q.intent if q else ''}. "
                "Repeat the original Congress call to inspect; no native request is replayed.")

    @staticmethod
    def scope(rows):
        scopes = [row.split('|') for row in rows if row.startswith('WC_SCOPE|')]
        if len(rows) != 1 or len(scopes) != 1 or len(scopes[0]) != 6:
            raise ValueError('Congress world scope unavailable')
        _, owner, civ, seed, turn, stage = scopes[0]
        if stage not in _STAGES:
            raise ValueError('Congress stage unavailable')
        civ, seed_number, player = world_identity(civ, seed, owner)
        return (str(player), civ, str(seed_number)), native_integer(turn, minimum=0), stage

    async def confirm(self, conn, *, submitted=False) -> str:
        q = self.request
        if q is None:
            return "NO_CHANGE|No pending Congress request."
        observe_submission(q.journal_id)
        if q.invalidated:
            return self.unknown()
        q.state = 'UNKNOWN'
        try:
            try:
                votes = json.loads(q.intent) if q.kind == "votes" else None
                query = build_congress_receipt(q.kind, q.token, votes)
            except ValueError:
                # Even an unreadable local plan must latch a foreign world observation.
                votes = None
                query = build_congress_receipt(q.kind, q.token)
            rows = await conn.execute_write(query)
            scopes = [row for row in rows if row.startswith('WC_SCOPE|')]
            for row in scopes:
                q.observe_scope(row)
            if q.invalidated or (q.kind == "votes" and votes is None):
                return self.unknown()
            _, now, current_stage = self.scope(scopes)
            receipts = [row.split('|') for row in rows if row.startswith('WC_RECEIPT|')]
            if len(rows) != 2 or len(receipts) != 1 or len(receipts[0]) != 6 or receipts[0][1] != q.token:
                return self.unknown()
            _, _, state, stage, turn, allocation = receipts[0]
            if native_integer(turn, minimum=0) != q.turn:
                q.invalidated = True
                return self.unknown()
            if stage != q.stage and not (q.kind == 'votes' and q.stage == 'NONE' and stage in _FOLLOWING_STAGES):
                return self.unknown()
            if state in ('OPENED', 'ALREADY_OPEN') and (q.kind != 'open' or stage != current_stage or now != q.turn):
                return self.unknown()
            if state == 'FINISHED' and (q.kind != 'votes' or now > q.turn + 1
                                        or current_stage not in _FOLLOWING_STAGES.get(stage, ())):
                return self.unknown()
            if state == 'REGISTERED' and (q.kind != 'votes' or now != q.turn
                                          or (stage != 'NONE' and stage != current_stage)):
                return self.unknown()
            if state in {"VOTES_REQUESTED", "SUBMIT_REQUESTED", "CONTINUE_REQUESTED", "FINISHED"}:
                if q.kind != "votes" or not _matches_allocation(q.intent, allocation):
                    return self.unknown()
                if q.allocation is not None and allocation != q.allocation:
                    return self.unknown()
                q.allocation = allocation
                if q.stage == "NONE" and stage in _FOLLOWING_STAGES:
                    q.stage = stage
            elif state in {"OPENED", "ALREADY_OPEN", "FAILED", "REGISTERED"} and (allocation or q.allocation is not None):
                return self.unknown()
            q.state = state
            if state == 'STALE':
                q.invalidated = True
            elif state in ('OPENED', 'ALREADY_OPEN', 'FINISHED', 'FAILED'):
                complete_submission(q.journal_id)
                self.request = None
                if state in ("OPENED", "ALREADY_OPEN"):
                    sent = state == "OPENED"
                    label = "WC_VOTING_OPEN" if sent else "WC_VOTING_ALREADY_OPEN"
                    return ResultText(f"{label}|stage:{stage}|turn:{turn}", kind="action", status="confirmed",
                                      data={"submitted": sent, "stage": stage, "next_command": "congress show"})
                if state == 'FAILED':
                    if q.kind == 'open':
                        return congress_refusal('ERR:WC_OPEN_REFUSED|Original start failed before entry; no start event submitted.')
                    return congress_refusal('ERR:WC_VOTE_PREFERENCES|Original plan failed before any vote; no votes submitted.')
                result = _finished(q, stage, submitted=submitted)
                self.completed = (q, result)
                return result
            return f"{self.unknown()} WC_REQUEST|{state}|stage:{stage}|allocation:{allocation}"
        except (OSError, TimeoutError, LuaError, ValueError):
            return self.unknown()

    async def confirm_hotseat_handoff(self, conn) -> str:
        q = self.request
        if q is None:
            return "NO_CHANGE|No pending Congress request."
        observe_submission(q.journal_id)
        if q.world_invalidated or q.kind != 'votes':
            return self.unknown()
        try:
            query = build_hotseat_congress_handoff(q.token, q.world, q.turn, q.stage, json.loads(q.intent))
            rows = await conn.execute_write(query)
            allocations = [row.removeprefix("WC_HANDOFF_ALLOCATION|") for row in rows
                           if row.startswith("WC_HANDOFF_ALLOCATION|")]
            if (len(allocations) != 1 or not _matches_allocation(q.intent, allocations[0])
                    or (q.allocation is not None and q.allocation != allocations[0])):
                return self.unknown()
            receipts = [row for row in rows if row.startswith('HS_HANDOFF|')]
            if len(receipts) == 1:
                fields = receipts[0].split('|')
                if (len(fields) not in (7, 8) or fields[1] != f'from:{q.world[0]}'
                        or not fields[2].startswith('to:') or not fields[3].startswith('turn:')
                        or fields[4:7] != ['both_human:true', 'via:WORLD_CONGRESS', f'token:{q.token}']
                        or fields[7:] not in ([], ['stage_finished:true'])):
                    return self.unknown()
                recipient = native_integer(fields[2][3:], minimum=0, maximum=63)
                turn = native_integer(fields[3][5:], minimum=0)
                if recipient == int(q.world[0]) or turn != q.turn + int(len(fields) == 8):
                    return self.unknown()
                complete_submission(q.journal_id)
                self.request = None
                self.completed = (q, receipts[0])
                return receipts[0]
        except (OSError, TimeoutError, LuaError, ValueError):
            pass
        return self.unknown()

    async def submit(self, conn, kind: str, votes=None, *, allows_world=None) -> str:
        token = uuid.uuid4().hex
        code = build_open_world_congress(token=token) if kind == 'open' else build_register_wc_voter(votes, token=token)
        intent = 'open' if kind == 'open' else json.dumps(votes, sort_keys=True, separators=(',', ':'))
        if self.request:
            same = self.request.kind == kind and self.request.intent == intent
            result = await self.confirm(conn)
            if same or self.pending:
                return result
        try:
            world, turn, stage = self.scope(await conn.execute_write(build_congress_receipt(kind, token)))
        except (OSError, TimeoutError, LuaError, ValueError):
            return ResultText("ERR:OUTCOME_UNKNOWN|Congress scope unavailable; no request submitted.",
                              kind="action", status="not_submitted", code="OUTCOME_UNKNOWN",
                              data={"submitted": False, "next_command": "congress show"})
        if self.completed:
            previous, result = self.completed
            if (previous.kind == kind and previous.intent == intent
                    and previous.world == world and stage == 'NONE'
                    and previous.turn <= turn <= previous.turn + 1):
                if result.startswith("WC_STAGE_FINISHED|"):
                    return _finished(previous, previous.stage, submitted=False, cached=True)
                return result
        if allows_world is not None and not allows_world((world[1], int(world[2]), int(world[0]))):
            return ResultText("ERR:OUTCOME_UNKNOWN|Congress cannot resolve a pending end-turn from another or unknown world; no request submitted.",
                              kind="action", status="not_submitted", code="OUTCOME_UNKNOWN",
                              data={"submitted": False, "next_command": "congress show"})
        guard = build_congress_scope_guard(world, turn, stage)
        self.request = CongressRequest(kind, token, intent, world, turn, stage, journal_id=enter_submission())
        if kind == 'votes':
            self.vote_requests.append(self.request)
        try:
            rows = await conn.execute_write(guard + code)
        except (OSError, TimeoutError, LuaError):
            return self.unknown()
        refusals = ('ERR:WC_SCOPE_REFUSED|', 'ERR:WC_OPEN_REFUSED|', 'ERR:WC_OPEN_UNAVAILABLE|', 'ERR:WC_CHOICES_UNKNOWN|',
                    'ERR:WC_NO_CHOICES|', 'ERR:WC_PHASE_UNKNOWN|', 'ERR:WC_PAUSED|', 'ERR:WC_VOTE_PREFERENCES|')
        if len(rows) == 1 and rows[0].startswith(refusals):
            if kind == "votes":
                self.vote_requests.pop()
            complete_submission(self.request.journal_id)
            self.request = None
            return congress_refusal(_action_result(rows))
        result = await self.confirm(conn, submitted=True)
        if self.pending:
            return result + '\n' + _action_result(rows)
        return result
