"""Offline stdio fixture: real server/GameState with a scripted engine boundary."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from civ_api import game_state, server
from civ_api import GameState
from mcp.server.fastmcp import Context
from test_action_confirmation import Engine, no_dismiss


parser = argparse.ArgumentParser()
parser.add_argument("--receipt", type=Path, required=True)
parser.add_argument("--snapshot", choices=("ready", "pending", "changed-turn", "read-error", "slow-read",
                                          "popup-unknown", "decision", "attack-receipt", "attack-receipt-delayed",
                                          "attack-immediate", "purchase-confirm", "production-receipt"))
args = parser.parse_args()
game_state.ACTION_CONFIRM_TIMEOUT = .05
game_state.ACTION_CONFIRM_INTERVAL = .001
engine = Engine(writes=[["OK:MOVING_TO|22,9|from:22,11"]],
                reads=[ConnectionError("lost response"), ["POS|22|9|moves:1|busy:false"]])
engine.is_connected = False
game = GameState(engine)
game.dismiss_popup = no_dismiss
observed = []
popup_writes = 0


async def units(*, on_confirmation=None):
    observed.append("get_units")
    return []


game.get_units = units


async def auxiliary_query():
    return None


game.get_threat_scan = auxiliary_query
game.get_trade_routes = auxiliary_query


if args.snapshot:
    from civ_api import GameOverview
    overview_reads = 0

    async def identity():
        return ("rome", 4242)

    async def overview(**kwargs):
        global overview_reads
        overview_reads += 1
        if args.snapshot == "slow-read" and overview_reads == 1:
            await asyncio.sleep(3)
        if args.snapshot == "read-error":
            raise ConnectionError("scripted transport unavailable")
        return GameOverview(turn=13 if args.snapshot == "changed-turn" and overview_reads >= 3 else 12,
            player_id=0, civ_name="Rome", leader_name="Trajan", gold=100, gold_per_turn=5,
            science_yield=10, culture_yield=8, faith=3, current_research="TECH_POTTERY",
            current_civic="CIVIC_CODE_OF_LAWS", num_cities=0, num_units=0,
            civilization_type="CIVILIZATION_ROME", leader_type="LEADER_TRAJAN")

    async def cities():
        return [], []

    game.get_game_identity = identity
    game.get_game_overview = overview
    game.get_cities = cities
    game.check_game_over = auxiliary_query
    if args.snapshot == "pending":
        game._pending_save = True
    if args.snapshot == "popup-unknown":
        # 只替换引擎边界，保留真实弹窗入口、门禁和 CLI 错误分类。
        async def lost_popup_reply(source, timeout=5):
            global popup_writes
            if "POPUP_RECEIPT_READ" in source:
                return []
            popup_writes += 1
            raise TimeoutError("scripted popup write reply lost")

        engine.execute_write = lost_popup_reply
        game.dismiss_popup = GameState.dismiss_popup.__get__(game, GameState)


if args.snapshot == "decision":
    from test_decision_context import response
    from test_server import _json_frame
    original_write = engine.execute_write

    async def decision_write(code, **kwargs):
        if "DECISION_BEGIN|" in code:
            observed.append("get_decision_context")
            if "DECISION_BEGIN|spies" in code and "DECISION_BEGIN|research" not in code:
                return response({"spies": _json_frame("SPY_JSON", [
                    ["SPY_OWNER", 0], ["CAPTIVE", 0, 1, "Femi", 24, 1], ["CAPTIVE_COUNT", 1],
                ])})
            if "DECISION_BEGIN|research" in code:
                return response({"research": _json_frame("TECH_JSON", [
                    ["CURRENT", "None", -1, "None", -1, None, "unknown"],
                    ["TECH", "Mining", "TECH_MINING", 30, 0, 3, False, "", "", "", "ERA_ANCIENT"],
                    ["TECH", "Pottery", "TECH_POTTERY", 40, 0, 4, False, "", "", "", "ERA_ANCIENT"],
                    ["COMPLETED", 0, 0],
                ])})
            return response()
        return await original_write(code, **kwargs)

    engine.execute_write = decision_write


if args.snapshot == "production-receipt":
    engine.writes = [["OK:PRODUCING|UNIT_SCOUT|REQUESTED"], ["CITY_COUNT|0"]]
    engine.reads = [ConnectionError("production readback unavailable"), ["PRODUCTION|$token"]]


if args.snapshot == "purchase-confirm":
    from test_tile_purchase_confirmation import TileConn
    tiles = TileConn()
    tiles.lose_reply = True
    engine.execute_write = tiles.execute_write
    engine.execute_read = tiles.execute_read


if args.snapshot in {"attack-receipt", "attack-receipt-delayed", "attack-immediate"}:
    from civ_api import lua as lq

    engine.writes = [
        [],
        ["OK:RANGE_ATTACK|pre_hp:80/100|target_owner:63|target_id:123|attacks_before:1"],
        ConnectionError("original attack observation unavailable"),
        ["UNIT|UNIT_SCOUT|55/100|owner:63|id:123", "CORE_BUSY|false"],
    ]
    if args.snapshot == "attack-receipt-delayed":
        engine.writes.insert(3, ConnectionError("first entity query cannot confirm the attack yet"))
    if args.snapshot == "attack-immediate":
        engine.writes.pop(2)
    engine.writes.append(["OK:PRODUCING|UNIT_SCOUT|REQUESTED"])
    engine.reads = [["PRODUCTION|$token"]]
    game.get_units = GameState.get_units.__get__(game)
    original_write = engine.execute_write

    async def attack_write(code):
        if code.endswith(lq.build_units_query()):
            observed.append("get_units")
            return ["UNITS_JSON|" + json.dumps({"schema_version": 1, "rows": []})]
        return await original_write(code)

    engine.execute_write = attack_write


class Logger:
    async def log_tool_call(self, *arguments):
        persist("running")


def persist(phase):
    path = args.receipt.with_suffix('.tmp')
    path.write_text(json.dumps({"process_id": os.getpid(), "phase": phase,
        "submissions": len(engine.submissions), "remaining_reads": len(engine.reads),
        "observed": observed, "has_pending": game.pending_action_summary is not None,
        "popup_writes": popup_writes,
        "purchases": tiles.lua.eval("#submissions") if args.snapshot == "purchase-confirm" else 0,
        "attack_writes": sum("RequestOperation" in code and "ERR:ATTACK_CAPABILITY_UNKNOWN" in code
                              for code in engine.submissions)}), encoding='utf-8')
    path.replace(args.receipt)


async def disconnect():
    persist("closed")


# Keep the production lifespan and MCP dispatcher; replace only their external
# engine boundary and logger. No test path can construct a real connection.
engine.disconnect = disconnect
server.GameConnection = lambda: engine
server.GameState = lambda connection: game
server.GameLogger = Logger
server.runtime_directory = lambda: args.receipt.resolve().parent / "runtime-journal"
persist("started")


@server.mcp.tool()
async def test_slow(ctx: Context):
    await server.unit_action(ctx, 0, "move", 22, 9)
    # Windows SDK shutdown terminates the process tree without running finally.
    # Persist the real submitted/observed facts before sleeping, not at shutdown.
    persist("waiting")
    await asyncio.sleep(10)
    return "returned"


@server.mcp.tool()
async def test_change_session(ctx: Context):
    ctx.request_context.lifespan_context.session_id = uuid4().hex
    return "changed"


@server.mcp.tool(annotations={"readOnlyHint": True})
async def test_slow_read():
    await asyncio.sleep(10)
    return "read"


@server.mcp.tool(annotations={"readOnlyHint": True})
async def test_exit():
    async def die():
        await asyncio.sleep(.1)
        os._exit(7)
    asyncio.create_task(die())
    return "will exit"


@server.mcp.tool(annotations={"readOnlyHint": True})
async def test_legacy_error():
    return "Error: ERR:NO_TILES|No valid placement tiles found"


@server.mcp.tool(annotations={"readOnlyHint": True})
async def test_unknown_error():
    return "ERR:OUTCOME_UNKNOWN|Preserve original request"


server.main()
