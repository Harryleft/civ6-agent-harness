"""MCP dependency gates; all game behavior is isolated in a scripted stand-in."""

import asyncio
from types import SimpleNamespace

import pytest

from civ_api import server


class PendingGame:
    handoff_pending = False
    popup_pending = False
    congress_pending = False
    pending_action_confirmation_entry = None
    pending_action_tool = None
    pending_action_kind = None
    pending_action_blocks_mutations = False
    replacement_pending = False
    save_pending = False
    diplomacy_pending = False
    turn_pending = False
    pending_action_entity = ("unit", 7)

    def __init__(self, confirmation):
        self.confirmation = confirmation
        self.actions = []

    async def confirm_pending_action(self):
        if self.confirmation.startswith("CONFIRMED|"):
            self.pending_action_entity = None
        return self.confirmation

    async def fortify_unit(self, unit_index):
        self.actions.append(("fortify", unit_index))
        return "FORTIFIED"

    async def skip_unit(self, unit_index):
        self.actions.append(("skip", unit_index))
        return "SKIPPED"

    async def get_units(self, *, on_confirmation=None):
        return []

    async def restart_and_load(self, save_name=None):
        self.actions.append(("recover", save_name))
        return "RECOVERY_REQUESTED"

    async def upgrade_unit(self, unit_id):
        self.actions.append(("upgrade", unit_id))
        return "UPGRADED"


class Logger:
    async def log_tool_call(self, *_args):
        pass


def context(game):
    return SimpleNamespace(request_context=SimpleNamespace(
        lifespan_context=server.AppContext(game=game, logger=Logger()),
    ))


def test_resolved_unit_action_allows_next_mcp_command():
    game = PendingGame("CONFIRMED|move reached destination")
    result = asyncio.run(server.unit_action(context(game), 65536 + 7, "fortify"))
    assert result == "FORTIFIED"
    assert game.actions == [("fortify", 65536 + 7)]


@pytest.mark.parametrize("pending_flag", ["handoff_pending", "replacement_pending", "save_pending", "diplomacy_pending", "turn_pending"])
def test_pending_operation_still_allows_read_only_unit_query(pending_flag):
    game = PendingGame("CONFIRMED|unused")
    setattr(game, pending_flag, True)
    result = asyncio.run(server.get_units(context(game)))
    assert "OUTCOME_UNKNOWN" not in result
    assert game.actions == []


def test_separate_upgrade_tool_cannot_bypass_pending_unit():
    game = PendingGame("ERR:OUTCOME_UNKNOWN|move unit 7 is unconfirmed")
    result = asyncio.run(server.upgrade_unit(context(game), 65536 + 7))
    assert "OUTCOME_UNKNOWN" in result
    assert game.actions == []


def test_pending_handoff_blocks_unrelated_write_before_action_confirmation():
    game = PendingGame("CONFIRMED|prior action")
    game.handoff_pending = True
    result = asyncio.run(server.upgrade_unit(context(game), 65536 + 7))
    assert result.outcome["data"]["blocked_by"] == "handoff"
    assert game.pending_action_entity == ("unit", 7)
    assert game.actions == []
