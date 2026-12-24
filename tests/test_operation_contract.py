"""Shared static contracts keep CLI previews and dispatch aligned without game I/O."""
import asyncio

import pytest

from civ_api import server
from civ_api import parse_command
from civ_api import CommandError
from civ_api import OPERATIONS, OFFLINE_TOOLS, operation, tool_annotations, validate_arguments
from test_server import make_ctx, app_of


def test_every_registered_tool_declares_its_static_capabilities():
    for tool in server.mcp._tool_manager.list_tools():
        assert tool.name in OPERATIONS
        assert bool(tool.annotations and tool.annotations.readOnlyHint) == operation(tool.name).readonly
    assert {name for name, spec in OPERATIONS.items() if not spec.game_io} == OFFLINE_TOOLS
    # A name resembling a query cannot acquire a read/gate exemption by accident.
    assert not operation('get_unregistered_mutation').readonly
    assert not operation('get_unregistered_mutation').allows_pending('turn')
    with pytest.raises(KeyError):
        tool_annotations('get_unregistered_mutation')


def test_query_and_confirmation_capabilities_are_separate():
    assert operation('get_units').readonly and operation('get_units').may_confirm_pending
    assert operation('get_cities').may_confirm_pending
    assert operation('get_game_snapshot').readonly
    assert not operation('get_game_snapshot').may_confirm_pending
    assert operation('get_game_snapshot').reject_shared_pending
    assert not operation('get_runtime_status').game_io
    assert not operation('get_runtime_status').may_confirm_pending


@pytest.mark.parametrize('tool,allowed,blocked', [
    ('open_world_congress', 'turn', 'replacement'),
    ('respond_to_diplomacy', 'turn', 'congress'),
    ('propose_trade', 'diplomacy', 'turn'),
    ('dismiss_popup', 'action', 'save'),
    ('restart_and_load', 'replacement', None),
])
def test_explicit_blocker_permissions_keep_original_scope(tool, allowed, blocked):
    assert operation(tool).allows_pending(allowed)
    if blocked:
        assert not operation(tool).allows_pending(blocked)


@pytest.mark.parametrize('line,tool,args,path', [
    ('unit action 7 move --dry-run', 'unit_action', {'unit_id': 7, 'action': 'move'}, 'target_x'),
    ('unit action 7 rebase --x 3 --dry-run', 'unit_action', {'unit_id': 7, 'action': 'rebase', 'target_x': 3}, 'target_y'),
    ('unit action 7 improve --dry-run', 'unit_action', {'unit_id': 7, 'action': 'improve'}, 'improvement'),
    ('unit action 7 spread_religion --x 3 --dry-run', 'unit_action', {'unit_id': 7, 'action': 'spread_religion', 'target_x': 3}, 'target_y'),
    ('unit action 7 dance --dry-run', 'unit_action', {'unit_id': 7, 'action': 'dance'}, 'action'),
])
def test_named_parser_and_dispatch_share_static_rejections(line, tool, args, path):
    issues = validate_arguments(tool, args)
    assert issues[0]['path'] == [path]
    with pytest.raises(CommandError) as caught:
        parse_command(line)
    assert caught.value.details['issues'] == issues
    ctx = make_ctx()
    assert asyncio.run(getattr(server, tool)(ctx, **args)) == 'Error: ' + issues[0]['message']
    assert app_of(ctx).game.calls == []


def test_city_attack_refuses_missing_coordinate_without_dispatch():
    args = {'city_id': 7, 'action': 'attack', 'target_x': 3}
    assert validate_arguments('city_action', args)[0]['path'] == ['target_y']
    ctx = make_ctx()
    assert asyncio.run(server.city_action(ctx, **args)) == 'Error: attack requires target_x and target_y'
    assert app_of(ctx).game.calls == []


def test_static_validation_preserves_case_and_optional_argument_behaviour():
    assert validate_arguments('unit_action', {'action': 'MOVE', 'target_x': 0, 'target_y': 0}) == []
    assert validate_arguments('unit_action', {'action': 'spread_religion'}) == []
    assert validate_arguments('unit_action', {'action': 'skip', 'improvement': 'ignored'}) == []
    assert validate_arguments('city_action', {'action': 'ATTACK', 'target_x': 0, 'target_y': 0})


def test_invalid_action_cannot_confirm_a_pending_congress_request():
    ctx = make_ctx()
    game = app_of(ctx).game
    game.congress_pending = True
    result = asyncio.run(server.unit_action(ctx, 7, 'move'))
    assert result == 'Error: move requires target_x and target_y'
    assert result.outcome['status'] == 'not_submitted'
    assert game.calls == []


def test_real_stdio_named_and_compatibility_calls_share_argument_issues(tmp_path):
    from test_debug_cli import run_fake

    _, state, events, engine, _ = run_fake(tmp_path, '\n'.join([
        'unit action 7 move --dry-run',
        'call --dry-run unit_action {"unit_id":7,"action":"move"}',
        'call unit_action {"unit_id":7,"action":"move"}',
        'call --dry-run city_action {"city_id":7,"action":"attack"}',
        'quit',
    ]) + '\n')
    blocked = [row for row in events if row['event'] == 'command_blocked']
    assert len(blocked) == 4
    assert blocked[0]['details']['issues'] == blocked[1]['details']['issues'] == blocked[2]['details']['issues']
    assert blocked[3]['details']['issues'][0]['path'] == ['target_x']
    assert engine['submissions'] == 0 and state['tool_calls'] == 0


@pytest.mark.parametrize('internal,public', [
    ('diplomacy_respond', 'respond_to_diplomacy'),
    ('respond_to_deal', 'respond_to_trade'),
])
def test_internal_response_aliases_share_only_the_original_dispatch_permissions(internal, public):
    assert operation(internal) is operation(public)
    assert operation(internal).allows_pending('diplomacy')
    assert operation(internal).allows_pending('turn')
    for domain in ('congress', 'save', 'replacement', 'popup', 'action'):
        assert not operation(internal).allows_pending(domain)


def test_unrecognized_research_category_cannot_dispatch_technology():
    ctx = make_ctx()
    result = asyncio.run(server.set_research(ctx, "TECH_MINING", category="culture"))
    assert app_of(ctx).game.calls == []
    assert result.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("tool,args", [
    ("unit_action", {"unit_id": 7, "action": "move", "target_x": True, "target_y": 2}),
    ("unit_action", {"unit_id": 7, "action": "move", "target_x": 1.0, "target_y": 2}),
    ("unit_action", {"unit_id": 7, "action": "move", "target_x": "1", "target_y": 2}),
    ("unit_action", {"unit_id": 7, "action": "skip", "target_city": 12}),
    ("propose_trade", {"other_player_id": 1, "offer_gold": True}),
    ("propose_trade", {"other_player_id": 1, "offer_open_borders": 1}),
    ("respond_to_trade", {"other_player_id": 1, "accept": "yes"}),
    ("load_game_save", {"save_name": "a", "expected_sha256": "null"}),
    ("get_decision_context", {"city_ids": "[1,2]"}),
    ("get_decision_context", {"city_ids": [True]}),
    ("get_runtime_status", {"ctx": None}),
    ("ack_runtime_result", {"receipt_id": 1, "journal_id": 2}),
    ("ack_runtime_result", {"receipt_id": True}),
    ("ack_runtime_result", {"receipt_id": 1.0}),
    ("ack_runtime_result", {"receipt_id": "1"}),
    ("ack_runtime_result", {"receipt_id": 2**63}),
])
def test_mcp_rejects_reinterpreted_arguments_before_handler(monkeypatch, tool, args):
    from mcp.server.fastmcp.exceptions import ToolError
    entry = server.mcp._tool_manager.get_tool(tool)
    reached = []

    async def observe(**kwargs):
        reached.append(kwargs)
        return "entered"

    monkeypatch.setattr(entry, "fn", observe)
    with pytest.raises(ToolError):
        asyncio.run(entry.run(args, context=make_ctx()))
    assert not reached


@pytest.mark.parametrize("name", ["null", "[]", "{}", '["checkpoint"]', "罗马 01"])
def test_save_name_compared_as_text_even_if_it_spells_json(monkeypatch, name):
    ctx = make_ctx()
    calls = []

    async def recover(save_name=None):
        calls.append(save_name)
        return "offline"

    monkeypatch.setattr(app_of(ctx).game, "restart_and_load", recover, raising=False)
    entry = server.mcp._tool_manager.get_tool("restart_and_load")
    asyncio.run(entry.run({"save_name": name}, context=ctx))
    assert calls == [name]


def test_preview_and_execution_reject_undeclared_or_retyped_arguments(tmp_path):
    from test_debug_cli import run_fake

    commands = [
        'unit_action {"unit_id":7,"action":"move","target_x":1.0,"target_y":2}',
        'unit_action {"unit_id":7,"action":"skip","target_city":12}',
        'propose_trade {"other_player_id":1,"offer_gold":true}',
        'ack_runtime_result {"receipt_id":1,"journal_id":2}',
    ]
    _, state, events, engine, _ = run_fake(tmp_path, "".join(
        "call " + mode + c + "\n" for c in commands for mode in ("--dry-run ", "")) + "quit\n")
    assert [e["code"] for e in events if e["event"] == "command_blocked"] == ["INVALID_TOOL_ARGUMENT"] * 8
    assert engine["submissions"] == state["tool_calls"] == 0
