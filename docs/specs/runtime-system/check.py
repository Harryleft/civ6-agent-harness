"""Offline conformance between public entry points, dispatch, SQLite and Lean."""
import argparse
import asyncio
import csv
from contextlib import closing
from itertools import product
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "src"))

from civ_mcp import decision, server
from civ_mcp.devtools import commands, debug
from civ_mcp.gate import Gate
from civ_mcp.operations import CITY_ACTIONS, OPERATIONS, UNIT_ACTIONS, operation
from civ_mcp.results import ResultText
from civ_mcp.runtime_journal import RuntimeJournal
from civ_mcp.snapshot import read_snapshot
from civ_mcp.submission import enter_submission


# Reviewed policy independent of operations._ALLOWED_PENDING.
RECOVER = {"restart_run", "restart_and_load"}
INTERRUPT = RECOVER | {"dismiss_popup"}
BALLOT = {"open_world_congress", "queue_wc_votes"}
REPLY = {"respond_to_diplomacy", "respond_to_trade", "negotiate_incoming_trade"}
POLICY = {
    "handoff": {"begin_hotseat_turn", "end_hotseat_turn"},
    "save": RECOVER, "replacement": RECOVER, "popup": INTERRUPT, "action": INTERRUPT,
    "congress": INTERRUPT | BALLOT | {"end_turn"},
    "turn": INTERRUPT | BALLOT | REPLY | {"end_turn"},
    "diplomacy": INTERRUPT | REPLY | {"end_turn", "propose_trade"},
}
SPECIAL = {"probe_runtime_action", "ack_runtime_result", "get_runtime_status"}
CONTEXT = {"get_game_snapshot", "get_decision_context"}


def reviewed_entries():
    with (HERE / "contracts.tsv").open() as stream:
        entries = [r["entry"] for r in csv.DictReader(stream, delimiter="\t")]
    assert len(entries) == len(set(entries)) == 225
    return set(entries)


def catalog():
    base = json.loads((HERE.parent / "2026-11-26-formal-verification/domain-coverage.json").read_text())
    for group, readonly in [("observations", True), ("mutations", False)]:
        names = [n for domain in base[group].values() for n in domain]
        assert sorted(names) == sorted(n for n, op in OPERATIONS.items() if op.readonly == readonly)
    assert sorted(UNIT_ACTIONS) == base["unit_actions"] and sorted(CITY_ACTIONS) == base["city_actions"]
    assert set(POLICY) == debug._PENDING_OWNERS
    hotseat = set(base["hotseat_only"])
    agent = runpy.run_path(str(ROOT / "scripts/hotseat_agent.py"))
    assert all(callable(agent[name]) for name in hotseat)
    assert not agent["GROUP_TOOLS"] & ((SPECIAL - {"get_runtime_status"}) | RECOVER | hotseat | {"run_lua", "end_turn"})
    tools = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    assert tools.keys() == OPERATIONS.keys() - hotseat
    named = {"get_public_report" if isinstance(t, tuple) else t
             for group in commands._SPECS.values() for _, t, *_ in group}
    assert named | set(debug.STATES.values()) | {"ack_runtime_result", "probe_runtime_action"} == OPERATIONS.keys()
    for name, tool in tools.items():
        assert bool(tool.annotations.readOnlyHint) == OPERATIONS[name].readonly, name
    return tools


# Independently reviewed action families. The validation table in project.py
# explores all eight presence combinations for each selector, including
# optional-pair commands and legacy calls that tolerate extra fields.
AIR = ("airlift", "paradrop", "move_jump", "deploy", "air_patrol", "return_to_base")
STRIKES = ("nuclear_strike", "thermonuclear_strike")
MODE_HERE = {"resource_inspire", "complete_district", "destroy_development", "create_random_resource",
             "oya_storm", "grant_envoy", "force_levy_military", "cause_disaster", "release_levy"}
MODE_XY = {"transform_unit", "beowulf_challenge", "restore_unit_moves", "naval_gold_raid", "soothsayer_sacrifice"}
SCENARIO_HERE = {"study", "minister", "pacify", "purge", "holy_fervor", "visit_tavern", "careening",
                 "bury_treasure", "swashbuckler_active", "unit_shield", "place_trap", "unit_cloak", "unit_rad_spread"}
SCENARIO_XY = {"capture_boat", "shore_party", "shore_party_embark", "dread_pirate_active",
               "privateer_active", "hoarder_active"}
HERE_ONLY = MODE_HERE | SCENARIO_HERE | {"concert", "evangelize_belief", "convert_barbarians",
                                         "religious_heal", "designate_park"}
STRICT_XY = MODE_XY | SCENARIO_XY | set(STRIKES)
COORDS = set(AIR) | {"move", "attack", "rebase", "religious_attack", "teleport", "trade_route", "coastal_raid",
                     "air_pillage", "priority_target", "immortal_melee", "sacrifice_to_gdr", "crippled_gdr_melee"}


def samples(name, schema):
    values = {"integer": 1, "string": "TEST", "boolean": True}
    args = {k: values[schema["properties"][k]["type"]] for k in schema.get("required", [])}
    args.update({k: v for k, v in dict(city_id=65537, unit_id=65537, votes="[]", item_type="UNIT",
                item_name="UNIT_SCOUT", assignments="0=POLICY_TEST", expected_fingerprint="a"*64).items() if k in args})
    if name == "respond_to_trade":
        args["expected_fingerprint"] = "a" * 64
    if name in {"load_save_from_menu", "restart_and_load"}:
        args["save_name"] = "TEST"
    if name in {"unit_action", "city_action"}:
        for action in UNIT_ACTIONS if name == "unit_action" else CITY_ACTIONS:
            coords = {} if action in HERE_ONLY else {"target_x": 1, "target_y": 2}
            yield dict(args, action=action, **coords,
                       **({"improvement": "IMPROVEMENT_MINE"} if action == "improve" else {}))
    elif name == "get_air_targets":
        for action in (*AIR, "rebase"):
            yield dict(args, action=action)
    elif name == "silo_strike":
        for action in STRIKES:
            yield dict(args, action=action, source_x=3, source_y=7, target_x=11, target_y=19)
    elif name == "train_formation":
        for formation, method in product(("corps", "army", "fleet", "armada"), ("production", "gold", "faith")):
            unit_type = "UNIT_WARRIOR" if formation in {"corps", "army"} else "UNIT_GALLEY"
            yield dict(args, unit_type=unit_type, formation=formation, method=method)
    elif name == "get_formation_production":
        yield dict(args, unit_type="UNIT_WARRIOR")
    elif name == "found_religion":
        yield args
        yield dict(args, custom_name="Test Faith")
    elif name == "propose_trade":
        for mode in ("test", "send"):
            yield dict(args, mode=mode, offer_gold=1)
    else:
        yield args
        if name == "send_diplomatic_action":
            yield dict(args, action="OPEN_BORDERS")


async def routes(tools):
    # Stop at the dispatcher. No native connection or launcher is constructed.
    ctx = NS(request_context=NS(lifespan_context=NS(game=NS())))
    hits = []
    async def intercept(ctx, tool, params, fn, **options):
        assert not options.get("validation_error"), (tool, options)
        hits.append((tool, params))
        return "checked"
    with patch.object(server, "_logged", intercept):
        for name in sorted(tools.keys() - SPECIAL):
            for args in samples(name, tools[name].parameters):
                before = len(hits)
                await tools[name].run(args, context=ctx)
                assert len(hits) == before + 1, (name, args)
                tool, params = hits[-1]
                expected = "propose_trade" if args.get("action") == "OPEN_BORDERS" else name
                assert operation(tool) is OPERATIONS[expected], (name, args, tool)
                if not operation(tool).readonly:
                    # Check CLI correlation under a lost RPC, independent of native eligibility.
                    row = dict(tool=tool, arguments=params, journal_id=1, session_id="s", client_request_id="a"*32)
                    receipt = dict(journal_id=1, tool=tool, requests=[row], result="refused",
                                   outcome=ResultText("", kind="action", status="not_submitted",
                                                      data={"submitted": False}).outcome)
                    lost = dict(tool=name, arguments=args, client_request_id="a"*32)
                    schema = tools[name].parameters
                    assert debug._matches_write_delivery(receipt, lost, "s", schema), (name, tool, args)
                    assert not debug._matches_write_delivery(receipt, lost, "foreign", schema)
                    assert not debug._matches_write_delivery(receipt, dict(lost, client_request_id="b"*32), "s", schema)
                    for field in params:
                        corrupted = dict(row, arguments={k: v for k, v in params.items() if k != field})
                        assert not debug._matches_write_delivery(dict(receipt, requests=[corrupted]), lost, "s", schema), (name, field)
    return hits


class Frozen:
    """No fresh evidence. The action owner requires exact excavation confirmation."""
    pending_action_tool = pending_action_entrypoint = "unit_action"
    pending_action_kind = "excavate"
    pending_action_blocks_mutations = True

    def __init__(self, owners):
        for name in POLICY:
            setattr(self, name + "_pending", name in owners)
        self.pending_action_entity = ("unit", 7) if self.action_pending else None
        self.pending_action_summary = "pending" if self.action_pending else None
        self.pending_action_confirmation_entry = ("unit_action", "excavate") if self.action_pending else None

    async def congress_gate(self):
        return "pending"

    def explicit_action_confirmation_required(self):
        return "pending"


def allowed(owners, name, args):
    return operation(name).readonly or name == "ack_runtime_result" or all(
        name in POLICY[d] or (name == "test_trade" and "propose_trade" in POLICY[d])
        or (d == "action" and name == "unit_action" and args.get("action") == "excavate")
        for d in owners)


async def gates():
    count = 0
    for flags in product((False, True), repeat=len(POLICY)):
        owners = {k for k, active in zip(POLICY, flags) if active}
        gate = Gate(Frozen(owners))
        for name in OPERATIONS:
            passed = await gate.check(name, {}) is None
            assert allowed(owners, name, {}) == passed, (name, owners, passed)
            count += 1
    return count


async def noop(*args):
    pass


async def barriers(work, hits):
    """Run the real locked dispatcher with SQLite, replacing just the domain callback."""
    count = 0
    for index, (detached, delivered, *flags) in enumerate(product((False, True), repeat=2+len(POLICY))):
        owners = {k for k, active in zip(POLICY, flags) if active}
        with closing(RuntimeJournal(work / f"gate-{index}")) as j:
            j.claim()
            if detached:
                j.record("dead", "end_turn", {})
                j.close()
                j.claim()
            if delivered:
                old = j.record("s", "dismiss_popup", {})
                j.submitting(old)
                j.deliver("dismiss_popup", "ok", {old})
            game = Frozen(owners)
            game.conn = NS(send_attempts=0, is_connected=False)
            game.owned_journal_ids = set()
            for owner in sorted(owners):
                n = j.record("s", owner, {})
                j.submitting(n)
                j.unknown(n)
                game.owned_journal_ids.add(n)
            app = server.AppContext(game, NS(log_tool_call=noop), journal=j, session_id="s")
            ctx = NS(request_context=NS(lifespan_context=app))
            for name, params in hits:
                cap = operation(name)
                active, receipt = j.requests(), j.delivery()
                calls = []
                async def domain():
                    calls.append(name)
                    assert app.lock.locked()
                    if owners and name in CONTEXT:
                        read = read_snapshot if name == "get_game_snapshot" else decision.read_context
                        return server.query_result(await read(game))
                    if not cap.readonly:
                        current = j.requests()[-1]
                        assert current["state"] == "recorded" and current["tool"] == name
                        assert enter_submission() == current["journal_id"]
                        assert j.requests()[-1]["state"] == "submitting"
                    return ResultText("ok", kind="query" if cap.readonly else "action",
                                      status="observed" if cap.readonly else "confirmed")

                result = await server._logged(ctx, name, params, domain)
                expected = (not (detached and name in CONTEXT) if cap.readonly
                            else not delivered and (not detached or name in RECOVER) and allowed(owners, name, params))
                assert calls == ([name] if expected else []), (name, owners, detached, delivered, result)
                if name in CONTEXT and (owners or detached):
                    assert result.outcome["status"] == "blocked" and result.outcome["data"]["submitted"] is False
                if expected and not cap.readonly:
                    assert not j.acknowledge(result.runtime_receipt + 1)
                    assert j.acknowledge(result.runtime_receipt)
                assert (active, receipt) == (j.requests(), j.delivery())
                count += 1
    return count


async def takeover(work):
    """Two controllers, one process lock, uncertain write, recovery, lost ACK, next write."""
    confirmed = ResultText("done", kind="action", status="confirmed", data={"submitted": True})
    for failure in ("none", "disk", "before_ack", "after_ack"):
        directory = work / failure
        with closing(RuntimeJournal(directory)) as a, closing(RuntimeJournal(directory)) as b:
            def controller(j):
                game = server.GameState(NS(send_attempts=0, is_connected=False))
                app = server.AppContext(game, NS(log_tool_call=noop), journal=j)
                return NS(request_context=NS(lifespan_context=app))
            first, second = controller(a), controller(b)
            calls = []
            async def submit():
                calls.append(enter_submission(external=True))
                await asyncio.sleep(0)
                return confirmed

            async def lost():
                calls.append(enter_submission(external=True))
                raise TimeoutError("ambiguous send")

            async def forbidden():
                raise AssertionError("new effect admitted before recovery and delivery")

            async def write(ctx, callback):
                return await server._logged(ctx, "end_turn", {}, callback)

            async def status():
                return json.loads(await server.get_runtime_status(second))

            await write(first, lost)
            old, = calls
            assert phase(a, old) == "unknown"
            blocked = await write(second, forbidden)
            assert blocked.outcome["data"]["submitted"] is False and b.epoch is None
            epoch = a.epoch
            a.close()
            await write(second, forbidden)
            assert b.epoch > epoch and phase(b, old) == "detached"
            assert not b.acknowledge(old)
            assert (await server.get_game_snapshot(second)).outcome["status"] == "blocked"

            token = "a" * 32
            second.request_context.meta = NS(**{"civ6/requestId": token})
            async def recover():
                calls.append(enter_submission(external=True))
                return ResultText("verified", kind="action", status="confirmed", data={"checkpoint_verified": True})

            # Native verification is a premise here. The real loader has its own fault matrix.
            reply = await server._logged(second, "restart_and_load", {"save_name": "test"}, recover)
            second.request_context.meta = None
            rid = reply.runtime_receipt
            assert [row["journal_id"] for row in b.delivery()["requests"]] == [old, rid]
            assert b.delivery()["retirement_reason"] == "verified_checkpoint"
            assert calls == [old, rid] and not b.acknowledge(old)
            await write(second, forbidden)
            await server._logged(second, "restart_run", {}, forbidden)
            proofs = []
            def save(name, proof):
                if fail == "disk":
                    raise OSError("simulated disk full")
                assert name == "transport-recovered" and proof["runtime_receipt"] == b.delivery()
                proofs.append(proof)

            async def ack(number):
                assert proofs and number == rid
                if fail != "before_ack":
                    result = await server.ack_runtime_result(second, number)
                    assert result.outcome["data"]["acknowledged"] == rid
                if fail in ("before_ack", "after_ack"):
                    raise TimeoutError("ack unavailable")

            cli = debug.DebugSession(None, NS(summary={"run_id": "test"}, json=save), {}, lambda _: None, True)
            cli.tools["restart_and_load"] = NS(inputSchema=server.mcp._tool_manager.get_tool("restart_and_load").parameters)
            cli.transport_unknown = {"tool": "restart_and_load", "arguments": {"save_name": "test"}, "client_request_id": token}
            cli.acknowledge_runtime_result = ack
            fail = failure
            if fail != "none":
                try:
                    await cli.recover_write_delivery(await status())
                except (TimeoutError, debug.CommandError) as e:
                    if fail == "disk":
                        assert isinstance(e, debug.CommandError) and e.code == "EVIDENCE_UNAVAILABLE"
                    else:
                        assert isinstance(e, TimeoutError)
                else:
                    raise AssertionError(fail)
                assert cli.transport_unknown and (b.delivery() is None) == (fail == "after_ack")
                fail = "none"
            assert await cli.recover_write_delivery(await status())
            assert not cli.transport_unknown and not b.requests() and b.delivery() is None
            assert not b.acknowledge(rid)
            # Both clients below address the same controller. Exactly one
            # callback can run before the resulting receipt stops the other.
            results = await asyncio.gather(write(second, submit), write(second, submit))
            assert len(calls) == 3 and calls[-1] > rid
            assert sum(hasattr(r, "runtime_receipt") for r in results) == 1
            assert b.acknowledge(calls[-1])


def phase(j, number):
    receipt = j.delivery()
    if receipt and any(r["journal_id"] == number for r in receipt["requests"]):
        assert all(r["journal_id"] != number for r in j.requests())
        return "delivered"
    row = next((r for r in j.requests() if r["journal_id"] == number), None)
    if not row:
        return "closed"
    if row["controller_epoch"] != j.epoch:
        assert row["state"] == "unknown"
        return "detached"
    return row["state"]


def journal_edge(j, start, event):
    j.claim()
    n = j.record("s", "end_turn", {})
    if start != "recorded":
        j.submitting(n)
    if start in {"unknown", "detached"}:
        j.unknown(n)
    if start == "detached":
        j.close()
        j.claim()
    if start in {"delivered", "closed"}:
        j.deliver("end_turn", "ok", {n})
        if start == "closed":
            assert j.acknowledge(n)
    assert phase(j, n) == start
    try:
        if event == "enter":
            j.submitting(n)
        elif event == "timeout":
            j.unknown(n)
        elif event == "normalize":
            j.requests_before_dispatch()
        elif event == "crash":
            j.close()
            j.claim()
        elif event in {"discard", "zero"}:
            j.discard(n, zero_sends=event == "zero")
        elif event in {"settle", "probe"}:
            j.deliver("end_turn", "ok", {n}, probe=event == "probe")
        elif event == "refuse":
            if start == "recorded":
                j.deliver("end_turn", "not submitted", {n}, discard_id=n)
            else:
                raise AssertionError("unsent refusal requires a recorded request")
        elif event == "retire":
            r = j.record("new", "restart_and_load", {})
            j.submitting(r)
            recovery = ResultText("verified", kind="action", status="confirmed", data={"checkpoint_verified": True})
            j.deliver("restart_and_load", recovery, {n, r}, retirement_reason="verified_checkpoint")
            assert j.delivery()["journal_id"] == r and not j.acknowledge(n)
            assert j._db.execute("SELECT state FROM pending WHERE id=?", (n,)).fetchone() == ("retired",)
        elif event in {"ack", "wrongAck"}:
            assert j.acknowledge(n if event == "ack" else n+1) == (start == "delivered" and event == "ack")
        else:
            raise AssertionError(event)
    except ValueError:
        # SQL preconditions reject illegal edges. Lean checks their resulting state too.
        assert phase(j, n) == start
    return phase(j, n)


def check_lean(work, lean):
    starts = "recorded submitting unknown detached delivered closed".split()
    events = "enter timeout normalize crash discard zero settle probe ack wrongAck".split()
    pairs = list(product(starts, events)) + [("recorded", "refuse"), ("unknown", "retire"), ("detached", "retire")]
    source = (HERE / "System.lean").read_text() + "\nopen Runtime\n"
    for i, (start, event) in enumerate(pairs):
        with closing(RuntimeJournal(work / f"edge-{i}")) as j:
            end = journal_edge(j, start, event)
        source += f"example : step .{start} .{event} = .{end} := by decide\n"
    observed = work / "Observed.lean"
    observed.write_text(source)
    subprocess.run([lean, "-DwarningAsError=true", str(observed)], check=True)
    print(f"Lean verified {len(pairs)} SQLite transitions")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean", default="lean")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O so conformance checks are enabled")
    tools = catalog()
    hits = await routes(tools)
    print(f"{len(OPERATIONS)} operations, {len(tools)} MCP tools, {len(hits)} dispatch cases")
    print(f"{await gates()} gate cases")
    with TemporaryDirectory() as path, patch.object(server.log, "disabled", True):
        work = Path(path)
        print(f"{await barriers(work, hits)} dispatch barrier cases", flush=True)
        await takeover(work)
        print("4 controller handoff and delivery traces", flush=True)
        check_lean(work, args.lean)


if __name__ == "__main__":
    asyncio.run(main())
