#!/usr/bin/env python3
"""Experimental fixed-seat MCP entrypoint for the native-hotseat live test.

Uses the existing server/GameState/action lifecycle. A shared file lock covers
each complete tool, and each invocation releases its FireTuner connection.
Only native PlayerChange/ENDTURN performs handoff; no local-player switching.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import time
import uuid

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult
from civ_mcp import server
from civ_mcp._runtime_helpers import is_int, loads_strict
from civ_mcp.file_lock import acquire
from civ_mcp.operations import BATCH_TOOLS, HOTSEAT_EXCLUDED, checked_batch, operation
from civ_mcp.results import JournaledText, explicit_outcome
from civ_mcp.end_turn import _check_blockers
from civ_mcp.submission import begin_preparation, complete_submission, enter_submission, observe_submission

ALLOWED = {tool.name for tool in server.mcp._tool_manager.list_tools() if tool.name not in HOTSEAT_EXCLUDED}
GROUP_TOOLS = ALLOWED & BATCH_TOOLS
original_logged = server._logged
seat = 0
run = Path()
session_id = uuid.uuid4().hex
serial = asyncio.Lock()


async def wait_for_congress_handoff(game, *, timeout=8.0, interval=0.1):
    """Bounded original-token confirmation while native handoff settles."""
    deadline = time.monotonic() + timeout
    while True:
        result = await game.confirm_hotseat_congress_handoff()
        if result.startswith("HS_HANDOFF|") or not game.congress_pending:
            return result
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return result
        await asyncio.sleep(min(interval, remaining))


# Check native type and integrality before formatting. Lua 5.1 tostring
# can silently round a fractional value to the expected world identifier.
_SEED_QUERY = """
local seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
local seedField=type(seed)=="number" and seed%1==0 and string.format("%.0f",seed) or ""
"""


async def match_status(conn) -> dict:
    """Read official global victory separately from a local player's defeat.

    GameCore survives end screens. Do not infer global victory from scores,
    the configured turn limit, or one human's elimination.
    """
    code = _SEED_QUERY + '''
local ok,team,selector=pcall(Game.GetWinningTeam)
-- Stock WorldInput.IsGameOver uses GetWinningTeam() ~= nil. The native
-- active-game result is nil, not an absent/failed query or a winning team.
assert(ok and (team==nil or (type(team)=="number" and team==math.floor(team))))
if team==nil then team=-1 end
local victory="Unknown"
if team>=0 and selector~=nil then
 local row=GameInfo.Victories[selector]
 if row then victory=row.VictoryType end
end
-- IsHotseat is UI-only; active operation guards independently verify it via
-- phase(). Core remains readable when an end screen removes that UI context.
print("MATCH|"..Game.GetCurrentGameTurn().."|"..Game.GetLocalPlayer().."|"..
 seedField.."|"..
 PlayerConfigurations[0]:GetCivilizationTypeName().."|"..PlayerConfigurations[1]:GetCivilizationTypeName().."|"..
 tostring(Players[0]:IsHuman()).."|"..tostring(Players[1]:IsHuman()).."|"..
 tostring(Players[0]:IsAlive()).."|"..tostring(Players[1]:IsAlive()).."|"..team.."|"..victory)
if team>=0 then
 for id=0,62 do
  local p=Players[id]
  if p and p:IsMajor() and p:GetTeam()==team then
   print("WINNER|"..id.."|"..PlayerConfigurations[id]:GetCivilizationTypeName())
  end
 end
end
'''
    deadline = time.monotonic() + 8
    while True:
        try:
            rows = await conn.execute_in_named_state("GameCore_Tuner", code)
            break
        except (OSError, TimeoutError):
            if time.monotonic() >= deadline:
                raise
            await asyncio.sleep(.2)
    facts = [row.split("|") for row in rows if row.startswith("MATCH|")]
    if len(facts) != 1 or len(facts[0]) != 12:
        raise ValueError("Native match outcome is incomplete")
    f = facts[0]
    if (f[3:8] != ["-1896272000", "CIVILIZATION_SUMERIA", "CIVILIZATION_SWEDEN", "true", "true"]
            or any(value not in {"true", "false"} for value in f[8:10])):
        raise ValueError("Unexpected hotseat world or human seats")
    winners = [{"id": int(v[1]), "civilization": v[2]} for row in rows
               if row.startswith("WINNER|") for v in [row.split("|")]]
    return {"turn": int(f[1]), "local": int(f[2]), "alive": [v == "true" for v in f[8:10]],
            "winner_team": int(f[10]), "victory_type": f[11], "terminal": int(f[10]) >= 0,
            "winners": winners}


def terminal_receipt(status: dict) -> str:
    return (f"HS_GAME_OVER|turn:{status['turn']}|winner_team:{status['winner_team']}|"
            f"victory:{status['victory_type']}|winners:" + json.dumps(status['winners'], ensure_ascii=False))


def phase_code() -> str:
    return _SEED_QUERY + '''
print("HS|"..tostring(GameConfiguration.IsHotseat()).."|"..tostring(Game.GetLocalPlayer()).."|"..
 tostring(Game.GetCurrentGameTurn()).."|"..tostring(GameConfiguration.IsPaused()).."|"..
 tostring(Players[0]:IsHuman()).."|"..tostring(Players[1]:IsHuman()).."|"..
 tostring(Players[Game.GetLocalPlayer()]:IsTurnActive()).."|"..
 seedField.."|"..
 PlayerConfigurations[0]:GetCivilizationTypeName().."|"..PlayerConfigurations[1]:GetCivilizationTypeName())
'''


async def phase(conn) -> list[str]:
    # The native single-client listener rearms asynchronously after disconnect.
    # Only this read-only preflight/confirmation may wait and reconnect.
    deadline = time.monotonic() + 8
    while True:
        try:
            rows = await conn.execute_write(phase_code())
            break
        except (OSError, TimeoutError):
            if time.monotonic() >= deadline:
                raise
            await asyncio.sleep(.2)
    facts = [r.split("|") for r in rows if r.startswith("HS|")]
    if len(facts) != 1 or len(facts[0]) != 11:
        raise ValueError("Native hotseat identity is incomplete")
    f = facts[0]
    if (f[1] != "true" or f[5:7] != ["true", "true"] or f[8] != "-1896272000"
            or f[9:] != ["CIVILIZATION_SUMERIA", "CIVILIZATION_SWEDEN"]):
        raise ValueError("Expected original four-leaf game with two human seats")
    return f


def pending_path() -> Path:
    return run / "evidence" / "shared-pending.json"


def write_pending(record: dict) -> None:
    path = pending_path()
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def pending_domains(game) -> list[str]:
    """Consume public owner facts; the broker does not retire domain requests."""
    domains = ["action"] if game.pending_action_summary is not None else []
    for name in ("save", "replacement", "turn", "diplomacy", "congress", "popup"):
        if getattr(game, name + "_pending", False) is True:
            domains.append(name)
    return domains


def permits_followup(old: dict, tool: str, game) -> bool:
    domains = pending_domains(game)
    if tool == "dismiss_popup" and domains:
        return True
    if old.get("outcome_unknown", True):
        return False
    if "diplomacy" in domains and old["tool"] in {
        "propose_trade", "propose_peace", "test_trade", "negotiate_incoming_trade",
        "respond_to_trade", "respond_to_diplomacy", "send_diplomatic_action",
    }:
        return tool in {"respond_to_diplomacy", "respond_to_trade", "negotiate_incoming_trade"}
    return "congress" in domains and old["tool"] == "queue_wc_votes" and tool == "open_world_congress"


def owns_handoff(app, name: str, pending: dict) -> bool:
    journal = getattr(app, "journal", None)
    owner = getattr(app.game, "hotseat_handoff_journal_id", None)
    if journal is None or owner is None:
        return False
    # A shared file may be stale or replaced. Cross-check the original
    # operation in the controller's journal before a read-only continuation.
    return (name in {"begin_hotseat_turn", "end_hotseat_turn"}
            and is_int(pending.get("epoch"), 1) and pending["epoch"] == journal.epoch
            and is_int(pending.get("journal_id"), 1) and pending["journal_id"] == owner
            and is_int(pending.get("seat"), 0, 1) and pending["seat"] == seat
            and pending.get("tool") == name and pending.get("session") == session_id
            and pending.get("phase") == "submitted"
            and any(r["journal_id"] == owner and r["tool"] == name and r["session_id"] == app.session_id
                    and r["controller_epoch"] == journal.epoch for r in journal.requests()))


def read_pending() -> dict:
    pending = loads_strict(pending_path().read_text(encoding="utf-8"))
    if not isinstance(pending, dict):
        raise ValueError("Expected a shared request")
    return pending


def submit_handoff(game, pending: dict) -> None:
    if getattr(game, "hotseat_handoff_journal_id", None) is not None:
        raise ValueError("Cannot submit over an unconfirmed handoff")
    owner = enter_submission(external=True)
    if owner is not None:
        game.hotseat_handoff_journal_id = owner
        pending.update(journal_id=owner, epoch=game.conn.controller_epoch)
    pending["phase"] = "submitted"
    write_pending(pending)


def complete_handoff(game) -> None:
    complete_submission(getattr(game, "hotseat_handoff_journal_id", None))
    game.hotseat_handoff_journal_id = None


async def guarded_logged(ctx: Context, tool_name, params, fn, **dispatch_options):
    if dispatch_options.get("validation_error") is not None:
        # Static refusals must not acquire either seat's native or shared-file ownership.
        return await original_logged(ctx, tool_name, params, fn, **dispatch_options)
    app = ctx.request_context.lifespan_context
    if tool_name == "unit_action" and params.get("action", "").lower() in {"teleport", "automate"}:
        return "REFUSED|The long test keeps unit decisions with the model; no teleport/automation"
    capability = operation(tool_name)
    read_only = capability.readonly
    async with serial:
        with (run / "evidence" / "control.lock").open("a+b") as lock:
            deadline = time.monotonic() + 15
            while True:
                try:
                    acquire(lock)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        return "WAIT|Another seat owns the control channel"
                    await asyncio.sleep(.1)
            record = {"session": session_id, "seat": seat, "tool": tool_name,
                      "params": params, "time": time.time()}
            timeline = run / "evidence" / "current-timeline.json"
            record["timeline"] = json.loads(timeline.read_text(encoding="utf-8"))["timeline"] if timeline.exists() else 0
            admitted = False
            try:
                # A handoff can already have activated the *other* human. Only
                # this live controller's exact submitted intent may read that
                # transition without satisfying a new action's seat checks.
                observing_handoff = False
                if tool_name in {"begin_hotseat_turn", "end_hotseat_turn"}:
                    handoff = read_pending() if pending_path().exists() else {}
                    observing_handoff = owns_handoff(app, tool_name, handoff)
                    live = getattr(app.game, "hotseat_handoff_journal_id", None) is not None
                    if (live or (getattr(app, "journal", None) is not None and handoff.get("phase") == "submitted")) and not observing_handoff:
                        return "ERR:OUTCOME_UNKNOWN|The original handoff has no matching live controller."
                if not read_only and not observing_handoff:
                    outcome = await match_status(app.game.conn)
                    if outcome["terminal"]:
                        record["result"] = "GAME_OVER|No new action submitted|" + terminal_receipt(outcome)
                        return record["result"]
                if capability.game_io:
                    f = await phase(app.game.conn)
                    record["before"] = f
                    if not observing_handoff and int(f[2]) != seat:
                        return f"WAIT|Seat {seat}; native current seat {f[2]}, turn {f[3]}"
                    if not read_only and not observing_handoff and tool_name != "begin_hotseat_turn" and (f[4] != "false" or f[7] != "true"):
                        return "WAIT|Native handoff is paused or seat is inactive"
                if not read_only:
                    if pending_path().exists():
                        old = read_pending()
                        if any(old.get(k) != record[k] for k in ("session", "seat")):
                            return "ERR:OUTCOME_UNKNOWN|An earlier shared request remains unresolved; no action sent"
                        if any(old.get(k) != record[k] for k in ("tool", "params")):
                            if permits_followup(old, tool_name, app.game):
                                # A response/cleanup is an explicit child intent.
                                # Preserve the parent until its domain confirms it;
                                # an unknown child can only resume its own intent.
                                write_pending(record | {"phase": "registered", "parent": old})
                            else:
                                prefix = "ERR:OUTCOME_UNKNOWN|" if old.get("outcome_unknown", True) else "BLOCKED|"
                                return (prefix + "Original request still owns the native flow. This new action was not submitted. "
                                        + "Confirm " + old["tool"] + " with the exact original parameters: "
                                        + json.dumps(old["params"], ensure_ascii=False))
                    else:
                        write_pending(record | {"phase": "registered"})
                    admitted = True
                result = await original_logged(ctx, tool_name, params, fn, **dispatch_options)
                if tool_name == "queue_wc_votes" and app.game.congress_pending:
                    # A vote continuation can natively transfer the hotseat in
                    # this very call. Confirm its exact request before dispatch.
                    handoff = await wait_for_congress_handoff(app.game)
                    if handoff.startswith("HS_HANDOFF|"):
                        result = handoff
                if tool_name in {"begin_hotseat_turn", "end_hotseat_turn"} and not str(result).startswith(("HS_READY|", "HS_HANDOFF|", "HS_GAME_OVER|", "BLOCKED|")):
                    result = "ERR:OUTCOME_UNKNOWN|" + str(result)
                record["result"] = str(result)
                domains = pending_domains(app.game)
                if not read_only:
                    unknown = "OUTCOME_UNKNOWN" in str(result)
                    if not domains and not unknown:
                        pending_path().unlink(missing_ok=True)
                    else:
                        active = read_pending()
                        if not unknown and "parent" in active:
                            active = active["parent"] | {"last_child_receipt": str(result)}
                        else:
                            active["outcome_unknown"] = unknown
                        write_pending(active | {"domains": domains})
                return result
            except Exception as exc:
                record["error"] = str(exc)
                if read_only:
                    return "ERR:READ_FAILED|" + str(exc)
                return ("ERR:OUTCOME_UNKNOWN|" if admitted else "ERR:NOT_SUBMITTED|") + str(exc)
            finally:
                await app.game.conn.disconnect()
                with (run / "evidence" / "agent-tools.jsonl").open("a") as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")


async def begin_hotseat_turn(ctx: Context) -> str:
    """Confirm native PlayerChange once; return readiness plus fresh units/cities/research."""
    async def action():
        begin_preparation()
        game = server._get_game(ctx)
        conn = game.conn
        pending = read_pending()
        observe_submission(getattr(game, "hotseat_handoff_journal_id", None))
        if pending["phase"] == "registered":
            submit_handoff(game, pending)
            await conn.execute_in_named_state("PlayerChange", f'''
assert(GameConfiguration.IsHotseat() and Players[0]:IsHuman() and Players[1]:IsHuman())
assert(Game.GetLocalPlayer()=={seat})
if not ContextPtr:IsHidden() then assert(PlayerConfigurations[{seat}]:GetHotseatPassword()=="");OnOk();print("HS_BEGIN_SENT")
else print("HS_BEGIN_ALREADY_HIDDEN") end
''')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            f = await phase(conn)
            if int(f[2]) == seat and f[4] == "false" and f[7] == "true":
                complete_handoff(game)
                return (f"HS_READY|seat:{seat}|turn:{f[3]}|both_human:true\n"
                        "For efficiency, use hotseat_actions for explicit independent queries/actions "
                        "with already-known IDs and prerequisites. Inspect receipts before dependent decisions.")
            await asyncio.sleep(.1)
        return "ERR:OUTCOME_UNKNOWN|Begin requested once; readiness unconfirmed"
    result = await guarded_logged(ctx, "begin_hotseat_turn", {}, action)
    if result.startswith("HS_READY|"):
        receipt = getattr(result, "runtime_receipt", None)
        # These are ordinary guarded reads after the begin intent has completed.
        # A read failure must not turn an already-confirmed handoff into unknown.
        for name in ("get_units", "get_cities", "get_tech_civics"):
            try:
                facts = await server.mcp._tool_manager.call_tool(name, {}, context=ctx)
                result += f"\n=== Fresh {name} ===\n{facts}"
            except Exception as exc:
                result += f"\n{name}: read failed: {exc}"
        result += "\nThese facts are current; repeat a query only after a relevant change or missing detail."
        if receipt is not None:
            result = JournaledText(result)
            result.runtime_receipt = receipt
    return result


async def end_hotseat_turn(ctx: Context) -> str:
    """End only this bound seat once; confirm native handoff, not a global turn increment."""
    async def action():
        begin_preparation()
        game = server._get_game(ctx)
        conn = game.conn
        pending = read_pending()
        observe_submission(getattr(game, "hotseat_handoff_journal_id", None))
        if pending["phase"] == "registered":
            f = await phase(conn)
            blockers = await _check_blockers(server._get_game(ctx), int(f[3]))
            if blockers:
                return "BLOCKED|" + blockers
            rows = await conn.execute_write('print("CAN_END|"..tostring(UI.CanEndTurn()))')
            if rows != ["CAN_END|true"]:
                return "BLOCKED|Native UI cannot end this seat; resolve its pending choices"
            submit_handoff(game, pending)
            await conn.execute_write(f'''
assert(GameConfiguration.IsHotseat() and Players[0]:IsHuman() and Players[1]:IsHuman())
assert(Game.GetLocalPlayer()=={seat} and Players[{seat}]:IsTurnActive() and not GameConfiguration.IsPaused())
assert(UI.CanEndTurn())
UI.RequestAction(ActionTypes.ACTION_ENDTURN)
print("HS_END_SENT")
''')
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            outcome = await match_status(conn)
            if outcome["terminal"]:
                complete_handoff(game)
                return terminal_receipt(outcome)
            f = await phase(conn)
            if f[7] == "true" and (int(f[2]) != seat or (
                    int(f[3]) > int(pending["before"][3]) and not outcome["alive"][1-seat])):
                complete_handoff(game)
                return f"HS_HANDOFF|from:{seat}|to:{f[2]}|turn:{f[3]}|both_human:true"
            await asyncio.sleep(.2)
        return "ERR:OUTCOME_UNKNOWN|End requested once; native handoff unconfirmed"
    return await guarded_logged(ctx, "end_hotseat_turn", {}, action)


def _unresolved_read(result: str) -> bool:
    if not isinstance(result, str) or not result.strip():
        return True
    if not result.lstrip().startswith("{"):
        return False
    try:
        data = loads_strict(result)
    except (ValueError, RecursionError):
        return True
    return (data.get("status", "observed") not in ("ready", "observed", "confirmed")
            or data.get("has_pending", False) is not False or data.get("crash_recovery") is not None
            or data.get("error") is not None)


async def hotseat_actions(actions_json: str, ctx: Context) -> str:
    """Execute an explicit JSON list of independent model-selected tool calls.

    Format: [{"tool":"unit_action","arguments":{...}}, ...], at most 20.
    Each call uses its normal seat/lifecycle guards and returns its own receipt.
    Stops at an error, unknown outcome or durable receipt requiring CLI delivery.
    No begin/end, loads, Lua, acknowledgement, or recursion.
    Only group actions whose IDs/coordinates and prerequisites are already known;
    inspect results before planning dependent actions.
    """
    try:
        commands = checked_batch(actions_json, {t.name: t.parameters for t in server.mcp._tool_manager.list_tools()})
    except ValueError as exc:
        return f"REFUSED|{exc}"
    results = []
    for command in commands:
        name = command["tool"]
        try:
            result = await server.mcp._tool_manager.call_tool(name, command.get("arguments", {}), context=ctx)
        except Exception as exc:
            results.append({"tool": name, "error": str(exc)})
            break
        if isinstance(result, CallToolResult):
            payload = result.model_dump(mode="json")
            results.append({"tool": name, "result": payload})
            receipt = (result.structuredContent or {}).get("runtime_receipt")
            if receipt is not None:
                # Only the CLI can save evidence and acknowledge this child.
                response = JournaledText(json.dumps(results, ensure_ascii=False))
                response.runtime_receipt = receipt
                return response
            outcome = explicit_outcome(payload)
            if (result.isError or not outcome or outcome["code"] is not None
                    or outcome["status"] not in {"ready", "observed", "confirmed"}
                    or (not operation(name).readonly and (outcome["kind"] != "action" or outcome["status"] != "confirmed"))):
                break
        else:
            results.append({"tool": name, "result": result})
            # Plain text carries no positive acknowledgement for a mutation.
            if not operation(name).readonly or _unresolved_read(result):
                break
        if any(tag in str(result) for tag in ("OUTCOME_UNKNOWN", "ERR:", "WAIT|", "BLOCKED|", "REFUSED|", "Error:", "FAILED|", "FAILED:", "UNKNOWN|", "INVALID|")):
            break
    return json.dumps(results, ensure_ascii=False)


def main():
    global seat, run
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seat", required=True, type=int, choices=[0, 1])
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args()
    seat, run = args.seat, args.run.resolve()
    if not (run / "evidence" / "patch-manifest.json").exists():
        parser.error("Use a run with its verified experimental patch manifest")
    server._logged = guarded_logged
    from civ_mcp.operations import tool_annotations
    from civ_mcp.results import result_tool

    for tool in (begin_hotseat_turn, end_hotseat_turn, hotseat_actions):
        result_tool(server.mcp, annotations=tool_annotations(tool.__name__))(tool)
    allowed = ALLOWED | {"begin_hotseat_turn", "end_hotseat_turn", "hotseat_actions"}
    for tool in server.mcp._tool_manager.list_tools():
        if tool.name not in allowed:
            server.mcp._tool_manager.remove_tool(tool.name)
    asyncio.run(server.run_stdio())


if __name__ == "__main__":
    main()
