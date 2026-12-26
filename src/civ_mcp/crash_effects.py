from dataclasses import dataclass

from civ_mcp._runtime_helpers import is_hex32, is_int, tagged_parts
from civ_mcp.lua import crash_effects as native
from civ_mcp.lua._helpers import native_integer
from civ_mcp.native_action_recovery import ScopeConflict, read_scoped
from civ_mcp.pending import scope_conflicts
from civ_mcp.results import ResultText
from civ_mcp.scenario import COMMANDS as SCENARIO_COMMANDS

UNIT_EFFECT_INTENTS = frozenset({"move", "attack", "immortal_melee", "crippled_gdr_melee", "sacrifice_to_gdr", *SCENARIO_COMMANDS})


@dataclass(frozen=True)
class NativeEffectWitness:
    kind: str
    args: tuple
    token: str

    def command_matches(self, tool: str, arguments: dict) -> bool:
        if not isinstance(arguments, dict):
            return False
        if self.kind in UNIT_EFFECT_INTENTS:
            action = arguments.get("action")
            values = tuple(arguments.get(k) for k in ("unit_id", "target_x", "target_y"))
            if self.kind in SCENARIO_COMMANDS and not SCENARIO_COMMANDS[self.kind].targeted:
                if values[1:] != (None, None):
                    return False
                values = values[:1]
            return tool == "unit_action" and isinstance(action, str) and action.lower() == self.kind and all(type(v) is int for v in values) and self.args == values
        if self.kind == "city_attack":
            values = tuple(arguments.get(k) for k in ("city_id", "x", "y"))
            return tool == self.kind and all(type(v) is int for v in values) and self.args == values
        return self.kind == "end_turn" and tool == self.kind and self.args == () and arguments == {}


def _witness_value(rows, tag, token, args):
    records = tagged_parts(rows, tag + "|")
    if len(records) != 1 or len(records[0]) != 6:
        return None
    _, observed, actor, x, y, value = records[0]
    if observed != token or (actor, x, y) != tuple(map(str, args)):
        return None
    return native_integer(value, minimum=0 if tag == "DETACHED_MOVE" else 1, maximum=4294967295)


def _interrupted_move(rows, token, args):
    if len(rows) != 1:
        return None
    fields = rows[0].split("|")
    if len(fields) != 8 or fields[:5] != ["DETACHED_INTERRUPTED", token, *map(str, args)]:
        return None
    return tuple(native_integer(f, minimum=0, maximum=4294967295) for f in fields[5:])


async def confirm_original_effect(game, record, intent):
    from civ_mcp.actions import _ActionScope
    from civ_mcp.end_turn import read_turn_status
    from civ_mcp.game_lifecycle import visible_information_popups
    from civ_mcp.lua.siege import parse_city_attack
    from civ_mcp.lua.slinger import slinger_kill
    from civ_mcp.lua.carrier import carrier_loss

    if not isinstance(record, dict) or not isinstance(record.get("args"), list):
        return None
    token, request = record.get("token"), record.get("request_id")
    if not (is_hex32(token) and is_hex32(request)):
        return None
    kind, args = record.get("kind"), tuple(record["args"])
    if not NativeEffectWitness(kind, args, token).command_matches(intent["tool"], intent["arguments"]):
        return None
    scope, conn = _ActionScope.from_fields(*record["scope"]), game.conn
    data = {"submitted": True, "probe_submitted": False, "request_id": request,
            "journal_id": intent["journal_id"], "action": kind, "native_effect": "observed"}
    if kind == "end_turn":
        world, before, after = (scope.civilization, scope.seed, scope.owner), scope.turn, scope.turn + 1
        query, expected = native.turn_receipt(token, world, before), [f"DETACHED_TURN|{token}|{before}|{after}"]
        if await read_scoped(conn, scope, query, advance=True) != expected:
            return None

        def observe(rows):
            for row in rows:
                fields = row.split("|")
                if len(fields) == 5 and fields[0] in {"TURN_WORLD", "TURN_WORLD_SEEN"}:
                    _, civ, seed, player, turn = fields
                    if scope_conflicts(world, civ, seed, player, turn=turn, baseline=before):
                        raise ScopeConflict

        status = await read_turn_status(game, row_observer=observe)
        if (status.world != world or status.observed_turn != after or status.ready is not True or status.errors
                or any(seen != world for seen in status.world_observations)
                or await visible_information_popups(conn) != [] or await read_scoped(conn, scope, query, advance=True) != expected):
            return None
        data.update(from_turn=before, to_turn=after)
        message = f"TURN_ADVANCED|{before}|{after}|original native turn lifecycle verified"
    elif kind in SCENARIO_COMMANDS:
        from civ_mcp.lua import scenario_actions
        if not all(is_int(v, 0, 4294967295) for v in args):
            return None
        rows = await read_scoped(conn, scope, scenario_actions.build_query(args[0], kind, token, *args[1:]))
        message = scenario_actions.parse_confirmation(rows, args[0], kind, token)
        if message is None:
            return None
    else:
        if len(args) != 3 or not all(is_int(v, 0, 4294967295) for v in args):
            return None
        actor, x, y = args
        if kind == "sacrifice_to_gdr":
            from civ_mcp.lua import gdr_sacrifice
            rows = await read_scoped(conn, scope, gdr_sacrifice.build_query(actor, x, y, token))
            message = gdr_sacrifice.confirm(rows, actor, token)
            if message is None:
                return None
        elif kind == "move":
            rows = await read_scoped(conn, scope, native.move_receipt(actor, x, y, token))
            observed, position = _witness_value(rows, "DETACHED_MOVE", token, args), (x, y)
            if observed is None:
                rows = await read_scoped(conn, scope, native.interrupted_move_receipt(actor, x, y, token))
                if (partial := _interrupted_move(rows, token, args)) is None:
                    return None
                observed, *position = partial
            if observed % 65536 != actor % 65536 or (actor >= 65536 and observed != actor):
                return None
            interrupted = tuple(position) != (x, y)
            data.update(unit_id=observed, x=position[0], y=position[1], interrupted=interrupted)
            message = f"{'MOVE_INTERRUPTED' if interrupted else 'MOVE_CONFIRMED'}|unit:{observed}|now_at:{position[0]},{position[1]}"
        else:
            message = parse_city_attack(await read_scoped(conn, scope, native.siege_receipt(actor, x, y, token)), actor, token) if kind in {"attack", "immortal_melee", "crippled_gdr_melee"} else None
            if message is None:
                rows = await read_scoped(conn, scope, native.attack_receipt(kind, actor, x, y, token))
                kill = slinger_kill(rows, token, scope.owner, actor, (x, y)) if kind == "attack" and len(rows) == 1 else None
                loss = carrier_loss(rows, token, scope.owner, actor, (x, y)) if kind == "attack" and len(rows) == 1 else None
                if loss:
                    data["carrier_sunk"] = True
                    message = f"COMBAT_CONFIRMED|source:{actor}|target:{x},{y}|{loss}"
                elif kill:
                    data["target_killed"] = True
                    message = f"COMBAT_CONFIRMED|source:{actor}|target:{x},{y}|{kill}"
                elif (damage := _witness_value(rows, "DETACHED_DAMAGE", token, args)) is not None:
                    data["damage"] = damage
                    message = f"COMBAT_CONFIRMED|source:{actor}|target:{x},{y}|damage:{damage}"
                else:
                    return None
    return ResultText(message, kind="action", status="confirmed", data=data)
