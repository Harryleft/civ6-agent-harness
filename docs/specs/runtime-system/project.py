"""Offline five-stage check. No game or network connection. Requires Python 3.12 and Lean 4."""
import argparse
import asyncio
import csv
import io
import json
import math
import os
import re
from pathlib import Path
from itertools import product
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import semantics
import branches
import guards
import language
import admission
import transport
import effects
import receipt as receipt_semantics
import storage
import signals
import skip_journal
import handoff
import keywords
import polling
import turn_cycle
import status_reads
import bridge
import settlement
import json_replay
import finalization
import delivery
import choice_effects
import choice_scope
import government_replay
import player_choices
import city_reads
import knowledge_reads
from check import COORDS, HERE_ONLY, STRICT_XY, POLICY, SPECIAL, catalog, samples
from civ_mcp import server
from civ_mcp.actions import ActionLifecycle, _ActionScope, _PendingAction, _scope_probe
from civ_mcp.lua._helpers import _LUA_ACTION_SCOPE, native_integer
from civ_mcp.lua.notifications import LUA_TURN_WORLD
from civ_mcp.operations import CITY_ACTIONS, UNIT_ACTIONS, OPERATIONS, operation, validate_arguments
from test_crash_gameplay_effects import runtime
from test_item_purchase_confirmation import PurchaseConn
from test_tile_purchase_confirmation import TileConn
from lupa.lua51 import LuaRuntime

if not __debug__:
    raise RuntimeError("Verification requires assertions")

# Public branch keys are reviewed independently of the routing tables.
VARIANTS = {
    "unit_action": set(UNIT_ACTIONS), "city_action": set(CITY_ACTIONS),
    "propose_trade": {"test", "send"}, "send_diplomatic_action": {"direct", "OPEN_BORDERS"},
    "purchase_item": {"UNIT", "BUILDING"}, "set_city_production": {"UNIT", "BUILDING", "DISTRICT", "PROJECT"},
    "set_research": {"civic", "tech"}, "respond_to_trade": {"accept", "reject"},
    "spy_action": {"travel", "escape", "mission"},
}
RECOVERY = {"restart_run", "restart_and_load"}
LOCAL = {"get_knowledge", "search_knowledge", "search_research"}
SPECIAL_CLASS = {"probe_runtime_action": "probe", "ack_runtime_result": "ack", "get_runtime_status": "status",
                 "run_lua": "external"}


def arguments(name, variant, schema):
    if name in {"get_air_targets", "silo_strike", "train_formation", "found_religion"}:
        yield from samples(name, schema)
        return
    args = next(samples(name, schema))
    if name in {"unit_action", "city_action"}:
        args = next(x for x in samples(name, schema) if x["action"] == variant)
    elif name in {"purchase_item", "set_city_production"}:
        args.update(item_type=variant, item_name=variant + "_TEST")
        if variant == "DISTRICT":
            args.update(target_x=1, target_y=1)
    elif name == "set_research":
        args["category"] = variant
    elif name == "propose_trade":
        args["mode"] = variant
    elif name == "respond_to_trade":
        args["accept"] = variant == "accept"
    elif name == "send_diplomatic_action":
        args["action"] = "DIPLOMATIC_DELEGATION" if variant == "direct" else variant
    elif name == "spy_action":
        args["action"] = {"mission": "GAIN_SOURCES", "escape": "escape:DISTRICT_HARBOR", "travel": "travel"}[variant]
    yield args
    for field, p in schema["properties"].items():
        if field in {"view", "level"}:
            for value in p.get("enum", []):
                yield dict(args, **{field: value})


async def routes():
    tools = catalog()
    spec = json.loads((HERE.parent / "2026-11-26-formal-verification/domain-coverage.json").read_text())
    groups = {name: domain for group in ("mutations", "observations") for domain, names in spec[group].items() for name in names}
    readers = {name for names in spec["observations"].values() for name in names}
    rows = list(csv.DictReader((HERE / "contracts.tsv").read_text().splitlines(), delimiter="\t"))
    expected = {n + ("/" + a if a else "") for n in groups for a in VARIANTS.get(n, {""})}
    assert sorted(r["entry"] for r in rows) == sorted(expected)
    ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=SimpleNamespace(game=SimpleNamespace())))
    seen = []

    async def intercept(ctx, tool, params, call, **options):
        assert not options.get("validation_error"), (tool, params, options)
        seen.append(tool)
        return "captured before domain execution"

    audit = io.StringIO()
    write = csv.writer(audit, lineterminator="\n")
    write.writerow(("entry", "domain", "class", "route", "required", "success_obligation", "applicable_model_checks", "implementation_proof",
                    "decision_scope", "engine_dependencies", "conditional_effect", "remaining_obligation"))
    entries = []
    with patch.object(server, "_logged", intercept):
        for r in rows:
            entry = r["entry"]
            name, _, variant = entry.partition("/")
            cap = OPERATIONS[name]
            kind = SPECIAL_CLASS.get(name) or ("group" if name in spec["hotseat_only"] else
                   "recovery" if name in RECOVERY else "local" if name in LOCAL else "read" if name in readers else "write")
            assert r["class"] == kind and r["success_obligation"].strip(), entry
            required = []
            if name in tools:
                schema = tools[name].parameters
                required = sorted(schema.get("required", []))
            if kind == "group":
                required = ["actions_json"] if name == "hotseat_actions" else []
                route = "hotseat/" + name
            elif name in SPECIAL:
                route = "runtime/" + name
            else:
                route = {"propose_trade/test": "test_trade", "send_diplomatic_action/OPEN_BORDERS": "propose_trade",
                         "city_action/attack": "city_attack"}.get(entry, "resolve_city_capture" if name == "city_action" else name)
                for args in arguments(name, variant, schema):
                    before = len(seen)
                    await tools[name].run(args, context=ctx)
                    assert seen[before:] == [route], (entry, args, seen[before:])
                assert operation(route) is OPERATIONS["propose_trade" if variant == "OPEN_BORDERS" else name]
            if name in {"unit_action", "city_action"}:
                required.extend(VARIANTS_ARGS[name][variant].required)
            checks = ["catalogExact", "decisionExact", "policyTrace", "receiptTrace", "traceOrdered", "retainedAcrossEntries", "decodedTrace", "retainedDecoded",
                      "nestedExact", "parsedExact", "forwardExact", "cleanDispatch", "invalidFrame", "handoffTrace",
                      "dynamicTrace", "lossWitness", "wrongIdPreserves", "onlyOriginalAck", "selectExact", "acceptedExact", "callExact", "bindingExact",
                      "suppliedExact", "noDroppedKeyword", "integerShape", "arrayShape", "keywordCatalog", "signatureSafe", "allKeywordCalls",
                      "byteExact", "identicalExact", "projectionExact", "frameOrigin", "frameBinding", "byteLoss"]
            checks += ["hexExact", "quadExact", "decimalExact", "coefficientBound", "nearestExact", "nearestDistance",
                       "pairExact", "quoteExact", "halfEven", "integerToken", "placeValue", "exponentExact",
                       "floatToken", "nextExact", "tokensExact", "grammarRuns",
                       "driveBack", "documentExact", "textToTool", "selectorExact", "fieldOrder", "bindFields",
                       "entryDecision", "catalogEntryDecision", "passthrough", "structuredFields", "structuredReceipt"]
            if name in server._SPEC_OPTS:
                checks += ["forwardReferences", "originalOrDefault", "boundForward"]
            if name in {"get_knowledge", "search_knowledge"}:
                checks += ["externalExact", "externalMismatch"]
            if name == "search_knowledge":
                checks += ["knowledgeLiteral", "knowledgeMatches", "rankedMatches", "knowledgePage", "externalPage"]
            if name in {"get_city_growth", "get_city_workforce", "get_public_report"}:
                checks += ["worldRechecked", "reportScope"]
            if name in {"get_city_growth", "get_city_workforce"}:
                checks.append("cityNumber")
            if name == "get_city_growth":
                checks += ["firstEnumeration", "secondEnumeration", "growthRechecked", "growthRequested"]
            if name == "get_city_workforce":
                checks.append("workforceRechecked")
            if name in {"change_government", "set_research", "choose_dedication"}:
                checks += ["authenticExact", "scopeFields", "scopeScan", "scopeRead", "scopeWindow", "exactSeed", "prepareExact"]
            if name in {"change_government", "set_research"}:
                checks += ["literalRoundTrip", "pipeExact", "targetSpelling"]
            if name == "set_research":
                checks += ["researchOperation", "researchReadback"]
            if name == "choose_dedication":
                checks += ["activeIndexes", "activeMember", "dedicationReadback"]
            if name == "change_government":
                checks += ["playerChoiceRow", "governmentPair", "governmentLines", "governmentWireEffect", "receivedSample", "receivedPoll", "receivedCommit"]
                checks += ["governmentPreflight", "nativeEffects", "freshEffect", "freshCalls"]
                checks += ["firstEvidence", "evidenceStable", "observedGovernment", "startedNeverPromoted", "recordedPhase"]
                checks += ["lastReadBoundary", "governmentArgument", "governmentInput", "requestedGovernmentEffective"]
                checks += ["effectiveExact", "startedExact", "confirmedEffective", "transitionExact", "observedStatusExact", "transitionWitness"]
            if kind in {"read", "write", "recovery", "external"}:
                checks += ["unsentExact", "retireExact", "olderExact", "includeExact", "dispositionExact"]
            if kind in {"write", "external", "recovery", "probe"} or name in {"get_units", "get_cities"}:
                checks += ["advanceRowExact", "removeExact", "writeExact", "batchWrites", "deliveryAtomic", "otherKeys", "originalInReceipt"]
            if name == "change_government":
                checks += ["validTransition", "confirmationWrites", "channelExact", "exactRows", "printedDelivery",
                           "framedChoice", "commandPhase", "normalizedWindow", "nativePolling",
                           "governmentMember", "governmentAdmission", "governmentResult", "governmentPublished", "insertExact", "bindActionExact",
                           "probeDecoded", "printedScope", "transitionAtRead", "governmentStarted", "phaseRange",
                           "noDecision", "governmentCalls", "intervalValues", "sendRecorded", "untouchedRows",
                           "governmentTransaction", "governmentDeliveryExact", "encodedBody", "encodedToken",
                           "encodedField", "requestColumn", "choiceOrigin", "readDetail", "selectedPayload",
                           "completedOrigin", "decisionPayload", "deliveredBody", "governmentEvidence", "governmentFlow",
                           "confirmationDisposition", "deliveryPrepared", "governmentDispatch", "sentOnlyOnce", "issuedReply", "dispatchDelivery",
                           "frameClient", "hexTokenAllowed", "repeatTarget", "originalOwner", "governmentSession",
                           "positiveInterval", "transitionOutput", "phasePreserved", "sdkJournalAgreement",
                           "failedDeliveryRetains"]
            if kind in {"write", "external"}:
                checks += ["recoveryNames", "allFinalizations", "ownedUnknown", "enteredUncertain"]
            if name == "restart_and_load":
                checks.append("saveNameAsText")
            if kind not in {"ack", "probe", "status"} and name != "hotseat_actions":
                checks += ["gateExact"]
            if name in {"get_turn_status", "end_turn"}:
                checks += ["machineExact", "reasonExecution", "statusExecution", "advanceExecution"]
                checks += ["protectedFact", "reasonExact", "statusExact", "localReadyExact", "protectedReturns", "tacticalExact", "luaTactical", "summaryExact", "readyFromFacts"]
                checks += ["sameReadExact", "threeReads", "goodRead", "localClear", "emptyDiplomacy", "inactiveExact", "registrationOnly", "currentPhase"]
            if name in {"end_turn", "get_turn_status", "dismiss_popup"}:
                checks.append("emptyPopup")
            if name in {"end_turn", "probe_runtime_action"}:
                checks += ["invalidRemains", "noFurtherEvent", "beginAfterEnd", "exactCycle", "currentExact", "rechecked",
                           "detachedExact", "recoverRequires", "contradictoryRecovery", "cycleWitness", "detachedTrace"]
            if name == "end_turn":
                checks += ["advanceExact", "advanceRequiresEvidence", "booleanReturn", "preflightLive", "nativeSend", "nativeTactics",
                           "reopenExact", "confirmationWindow", "coherentPrefix", "matchingAdvance", "traceEvidence"]
            if kind in {"write", "external", "recovery"}:
                checks += ["allWriteBoundaries", "wrongAcksBlockWrites"]
            if kind == "ack":
                checks += ["countsExact", "leftCountExact", "inSubquery", "cleanExact", "settlementExact",
                           "wireGate", "readyExact", "rawSettlement", "targetUnique", "historyExact",
                           "acquirePreserves", "controllerAck", "ackReleasesIff", "onlyCurrentRaw"]
                checks += ["ackExact", "reportExact", "transactionExact", "lostReplyRetry", "endpointBlocks", "cleanupExact", "activeSurvives", "wrongAcks", "interleavedExact"]
            if kind == "write":
                checks += ["barrierUntilResolution", "readAckWriteExact", "conflictToGate"]
            if name in VARIANTS_ARGS:
                checks.append("argumentExact")
            if name in {"purchase_tile","purchase_item"}:
                checks.append("purchaseExact")
            if name == "probe_runtime_action":
                checks += ["probeGuardExact", "probeExact", "wholeTrace", "interleavedExact"]
            engine = admission.engine_dependencies(dict(r, domain=groups[name]))
            if "E1" in engine.split():
                checks += ["streamExact", "noCompletion", "luaToPython", "utf8Bytes", "trimExact", "packetExact",
                           "encodedPayload", "splitRebuild", "markerSafe", "outputOrigin", "taggedValue", "packetDone",
                           "packetValue", "packetClean", "packetTrace", "cutPrefix", "rawLabel", "rawValue"]
            if kind in {"write","external","recovery"} or name in {"begin_hotseat_turn","end_hotseat_turn"}:
                checks += ["cancellationExact", "attemptedRetained", "retainTrace", "caughtThenSent",
                           "cancellationDeletes", "cancellationRetains", "cutAfterSend"]
            if kind in {"ack", "write", "external", "recovery"} or name in {"begin_hotseat_turn", "end_hotseat_turn"}:
                checks += ["safeOwnersExact", "writeOwnerExact", "writeSendExact", "staleWriteRetains", "currentWriteCommits"]
            if kind == "write":
                checks += ["queueToGate", "unacknowledgedBlocks", "typedBarrier", "guardedBarrier", "replayBarrier", "malformedBarrier", "byteBarrier", "batchBlocks", "handoffBarrier"]
            if kind == "ack":
                checks += ["queueExact", "queueSuffix", "queueBarrier", "sqlToQueue", "sqlTrace", "ackImplementation"]
                checks += ["ackWireExact", "successExact", "refusalExact", "authorizedExact", "ackFromValues", "badCallsRetain"]
                checks += ["ackSingleton", "ackOneValue", "ackArguments", "ackEnvelope", "originalId", "claimExact", "lockedExact", "prepareKeeps", "rejectedRetains", "commitNeeds", "noHiddenErase",
                           "commitIff", "queueChangesIff", "lossAtStep", "suppliedObject", "rejectedNoClaim"]
            if kind in {"ack", "status"}:
                checks += ["strictObject", "boundedExact", "scanExact", "validExact", "readExact", "strictReceipt", "linkExact", "bodyExact",
                           "archiveExact", "rowPermitted", "rowProjection", "metadataExact", "checkedExact"]
            if kind == "ack" or entry == "skip_remaining_units":
                checks += ["envelopeExact", "alignedExact", "endingExact", "signedExact", "rejectedBatchRetains"]
            if kind == "ack" or name in {"get_units", "get_cities"}:
                checks += ["confirmationExact", "originalExact", "queryBindingExact", "evidenceBeforeAck", "noPrematureClear"]
            if kind in {"status", "probe"}:
                checks += ["availableExact", "candidateExact", "firstProbe", "adviceAdmitted"]
            if kind in {"status","probe","ack"}:
                checks += ["decodedColumn", "headerExact", "optionalIds", "confirmationsExact", "storedPrefix",
                           "requestExact", "fieldsExact", "storedAction"]
            if kind in {"status","probe"}:
                checks += ["cursorStep","cursorExact","distinctKeys","rowOrigin","witnessFields"]
            if kind in {"status","write","ack"}:
                checks += ["visibleBarrier", "byteStatus"]
            if kind == "status":
                checks += ["joinExact","firstRead","pinnedTrace","singleVersion","snapshotExact","ownerUpdate","exposedOnly",
                           "classifyExact","scanFailure","scanRefines","adviceRefines","failedRead","statusProjection","fromVersion",
                           "adviceEvidence","receiptPriority","malformedWitness","cursorFailure","sqlEvidence","indexUnique"]
                checks += ["journalStatusExact", "readAfterAck", "batchVisible", "handoffVisible", "guideExact"]
            if name in {"begin_hotseat_turn","end_hotseat_turn"}:
                checks += ["ownerExact", "liveRequiresEvidence", "neverResubmit", "handoffVisible", "guideExact"]
            if name == "hotseat_actions":
                checks += ["badChildStopsAll", "preflightExact", "decodedChild", "arrayPlan", "planExact", "planIdentity", "rejectedNoCalls", "callsPrefix", "originalPrefix", "flaggedRead", "batchPrefix", "batchStop", "batchComplete"]
            if name == "run_lua":
                checks += ["routeExact", "singleAttempt", "luaResponse", "printedResponse"]
            if entry in {"unit_action/attack", "city_action/attack", "unit_action/move"}:
                checks += ["idleExact"]
            if entry in {"unit_action/fortify", "unit_action/skip", "skip_remaining_units"}:
                checks += ["idleExact", "notReadyExact", "activityExact", "boundUnit", "readinessExact"]
            if entry == "skip_remaining_units":
                checks += ["rosterExact", "pinnedExact", "proceedExact", "skipComplete", "skipPrefix", "skipSafe", "skipAll", "skipPartition"]
                checks += ["skipCompletedExact", "rightUnitExact", "prefixChecked", "eligibleExact", "stepCommitted",
                           "checkpointAtomic", "cutSafe", "rollbackStops", "normalTrace"]
            if entry == "unit_action/cancel_explore":
                checks += ["oneExact", "scoutCancelExact"]
            if entry == "unit_action/cancel_move":
                checks += ["idleExact", "boundUnit", "destinationExact", "cancelExact"]
            scope, missing = effects.coverage(r)
            write.writerow((entry, groups[name], kind, route, " ".join(required), r["success_obligation"], " ".join(checks), "open",
                            admission.projection(r), engine, scope, missing))
            # Matrix encodes actual policy plus the independent intended policy.
            # OPEN_BORDERS is logged as a trade and uses its diplomacy
            # permission. Keep the normative capability separate from the
            # one resolved from the actual logged route, including aliases.
            policy_name = "propose_trade" if entry == "send_diplomatic_action/OPEN_BORDERS" else name
            actual = cap if kind in {"group", "ack", "probe", "status"} else operation(route)
            assert actual.readonly == cap.readonly and actual.game_io == cap.game_io
            allowed = sum(int(actual.allows_pending(d)) << i for i, d in enumerate(POLICY))
            wanted = sum(int(name in readers or policy_name in POLICY[d]) << i for i, d in enumerate(POLICY))
            entries.append(f'  ⟨"{entry}", .{kind}, {str(cap.readonly).lower()}, {str(cap.game_io).lower()}, {allowed}, {wanted}⟩')
    print(f"{len(groups)} operations, {len(entries)} contracts, {len(seen)} dispatch samples")
    return audit.getvalue(), ",\n".join(entries)


VARIANTS_ARGS = {"unit_action": UNIT_ACTIONS, "city_action": CITY_ACTIONS}


def argument_cases():
    # Compare all combinations of field presence, independent of their actual values.
    cases = set()
    count = 0
    for name, actions in VARIANTS_ARGS.items():
        for action in actions:
            kind = ("coords" if action in COORDS else "coordsOnly" if action in STRICT_XY else
                    "noTarget" if action in HERE_ONLY else "optionalPair" if action == "recruit_followers" else
                    "improve" if action == "improve" else "spread" if action == "spread_religion" else "free")
            for present in product([False, True], repeat=3):
                params = {k:v for k, v, yes in zip(("target_x", "target_y", "improvement"), (0, 0, "IMPROVEMENT_FARM"), present) if yes}
                ok = not validate_arguments(name, {"action":action, **params})
                cases.add((kind, *present, ok))
                count += 1
    assert len(cases) == 7 * 8
    print(count, "action argument presence cases")
    return "\n".join("  | ." + k + ", " + ", ".join(str(x).lower() for x in flags) + " => " + str(ok).lower()
                     for k,*flags,ok in sorted(cases))


def wire():
    # Exercise actual printed fields, including invalid values and exceptions.
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute('''
    Game={GetLocalPlayer=function()return 0 end,GetCurrentGameTurn=function()return 41 end}
    GameConfiguration={GetValue=function()if throws then error("read") end; return seed end}
    PlayerConfigurations={[0]={GetCivilizationTypeName=function()return "CIVILIZATION_SUMERIA" end}}
    print=function(row)result=row end''')
    observe = lua.execute(_LUA_ACTION_SCOPE + LUA_TURN_WORLD + '''
    return function()
     local r={owner=0,turn=41,civ="CIVILIZATION_SUMERIA",seed=719665280}
     local ok=sameScope(r)
     return ok,r.invalid or false,(turnWorld())
    end''')
    probe = lua.execute("return function() " + _scope_probe("ACTION_IDENTITY") + " return result end")
    ints = {0, 719665280}
    for base, limit in [(2, 53), (10, 15)]:
        for i, off, sign in product(range(limit + 1), (-1, 0, 1), (-1, 1)):
            v = sign * (base**i + off)
            if abs(v) <= 2**53:
                ints.add(v)
    invalid = [None, True, False, "", "719665280", 1.5, math.inf, -math.inf, math.nan, "throw"]
    for seed in [*sorted(ints), *invalid]:
        lua.globals().seed = seed
        lua.globals().throws = seed == "throw"
        line = probe()
        direct, bad, world = observe()
        field = line.split("|")[2]
        if type(seed) is int:
            assert native_integer(field) == seed and native_integer(world.split("|")[1]) == seed
            assert direct == (seed == 719665280) and bad == (not direct)
        else:
            assert field == "" and world is None and not direct and not bad
        life = ActionLifecycle(None)
        p = life.pending = _PendingAction("purchase_tile", ("city", 65537), "", identity=("sumeria",719665280),
                                        turn=41, owner=0, observed=[line])
        life._confirmed_action(p)
        assert (direct, bad) == (p.scope_confirmable, p.details.get("scope_invalid", False)), (seed, line)
    print(len(ints), "exact seed values and", len(invalid), "malformed/unavailable inputs, Lua 5.1 and Python")


async def purchases():
    # One original submission per product. Run the unmodified receipt query
    # and parser on fresh native tables for every input tuple.
    values = {}
    count = 0
    token = "a" * 32
    from civ_mcp import lua
    from civ_mcp.native_action_recovery import NativePurchaseWitness, ScopeConflict
    scope = _ActionScope("CIVILIZATION_SUMERIA", 719665280, 41, 0)
    for kind, currency in [("tile","gold"), *product(("UNIT","BUILDING"), ("gold","faith"))]:
        tile = kind == "tile"
        args = (65537,11,10) if tile else (65537,kind,"UNIT_WARRIOR" if kind=="UNIT" else "BUILDING_MONUMENT","YIELD_"+currency.upper())
        witness = NativePurchaseWitness("purchase_tile" if tile else "purchase_item", args, token)
        build = lua.build_purchase_tile if tile else lua.build_purchase_item
        for bits in product((False, True),repeat=6):
            identity, receipt, returned, idle, effect, paid = bits
            conn = TileConn() if tile else PurchaseConn()
            await conn.execute_write(build(*args,token))
            assert conn.lua.eval("#submissions") == 1, (args,conn.rows)
            r = "__civmcpTilePurchase" if tile else "__civmcpItemPurchase"
            if not identity: conn.lua.execute("seed=123")
            if not receipt: conn.lua.execute(r+".token=string.rep('b',32)")
            if not returned: conn.lua.execute(r+".returned=false")
            if not idle: conn.lua.execute("busy=true")
            if not effect: conn.lua.execute({"tile":"plots[11].owner=-1","UNIT":"units[262144]=nil","BUILDING":"built[21]=false"}[kind])
            if not paid:
                money = "balance" if tile else currency
                conn.lua.execute(money+"="+money+"+1")
            try:
                ok = (await witness.read_effect(conn,scope)) is not None
            except ScopeConflict:
                assert not identity
                ok = False
            assert conn.lua.eval("#submissions") == 1
            assert ok == values.setdefault(bits,ok), (kind,currency,bits)
            count += 1
    print(count, "native receipt paths, tile / unit / building with applicable currencies")
    return "\n".join("  | "+", ".join(str(v).lower() for v in bits)+" => "+str(ok).lower() for bits,ok in values.items())


async def probe_table(base):
    """Each edge reopens real SQLite. Build source states via production transitions."""
    edges = []
    states = ("ready","interrupted","conflict","delivered")
    events = ("missing","busy","foreignId","mismatch","lost","storage","positive")
    for prior, event in product(states, events):
        directory = base / (prior+"-"+event)
        conn = TileConn()
        conn.is_connected = conn.lose_reply = True
        ctx, app = runtime(directory, conn)
        try:
            assert (await server.purchase_tile(ctx,65537,11,10)).outcome["status"] == "unknown"
            original, = app.journal.requests()
            n = original["journal_id"]

            async def attempt(op):
                nonlocal ctx,app
                app.journal.close()
                ctx,app = runtime(directory,conn)
                conn.lua.execute("seed=719665280;busy=false")
                if op == "missing": conn.lua.execute("seed=nil")
                if op == "busy": conn.lua.execute("busy=true")
                if op in ("mismatch","storage"): conn.lua.execute("seed=123")
                if op == "lost":
                    async def drop(code):
                        raise OSError("interrupted native read")
                    with patch.object(conn, "execute_write", drop):
                        return await server.probe_runtime_action(ctx,n)
                if op == "storage":
                    with patch.object(app.journal,"invalidate_native_action", side_effect=OSError("lost commit")):
                        return await server.probe_runtime_action(ctx,n)
                return await server.probe_runtime_action(ctx, n + (op == "foreignId"))

            def state():
                if app.journal.delivery():
                    assert app.journal.requests() == [] and app.journal.delivery()["journal_id"] == n
                    return "delivered"
                assert app.journal.requests() == [original]
                w = app.journal.native_action(n)
                return "conflict" if w.get("scope_invalid") else "interrupted" if w.get("probe_open") else "ready"

            if prior != "ready":
                await attempt(dict(interrupted="storage",conflict="mismatch",delivered="positive")[prior])
            assert state() == prior
            result = await attempt(event)
            after = state()
            assert (result.outcome["status"] == "confirmed") == (prior != "delivered" and after == "delivered")
            assert conn.lua.eval("#submissions") == 1
            edges.append(f"  | .{prior}, .{event} => .{after}")
        finally:
            app.journal.close()
    print(len(edges), "durable probe edges including interrupted reads, failed invalidation, repeated restarts")
    return "\n".join(edges)


async def extension_example(path):
    # User-supplied Lua runs in an offline VM. A single invocation does not
    # imply a single effect inside the payload.
    conn = TileConn()
    conn.is_connected = True
    conn.lua.execute("count=0;function localEffect() count=count+1 end")
    ctx, app = runtime(path, conn)
    try:
        await server.run_lua(ctx, "localEffect();localEffect()", "ingame")
        receipt = app.journal.delivery()
        assert receipt["tool"] == "run_lua" and len(receipt["requests"]) == 1
        count = conn.lua.eval("count")
        assert count == 2
        print("Open extension boundary: one journal request, two simulated effects")
        return count
    finally:
        app.journal.close()


async def extract(work):
    matrix, entries = await routes()
    wire()
    args = argument_cases()
    native = await purchases()
    with patch.object(server.log, "info"):
        extracted = ("-- Generated by semantics.py. Do not edit.\nimport System\nnamespace Runtime\n"
                     + semantics.admission() + semantics.scope_guards() + await semantics.observations()
                     + await semantics.fork_trace(work) + "\nend Runtime\n")
        edges = await probe_table(work)
        count = await extension_example(work / "extension")
    return matrix, extracted, f"""-- Generated from live offline observations by project.py.
import Refinement
namespace Runtime.Project
inductive Kind where
  | read | write | localQuery | recovery | external | group | probe | ack | status
  deriving DecidableEq

structure Contract where
  name : String
  kind : Kind
  readOnly : Bool
  gameIO : Bool
  allowed : Nat
  expected : Nat

def entries : List Contract := [
{entries.replace('.local,', '.localQuery,')}]

inductive Arg where | free | spread | coords | improve | noTarget | coordsOnly | optionalPair deriving DecidableEq
def observedArgs : Arg → Bool → Bool → Bool → Bool
{args}

def observedPurchase : Bool → Bool → Bool → Bool → Bool → Bool → Bool
{native}

inductive State where | ready | interrupted | conflict | delivered deriving DecidableEq
inductive Probe where | missing | busy | foreignId | mismatch | lost | storage | positive deriving DecidableEq

def observedNext : State → Probe → State
{edges}

def extensionCount : Nat := {count}
end Runtime.Project
"""


def audit_source(source):
    """Ask Lean for every local theorem's transitive dependencies, including private helpers."""
    theorem = re.compile(r"^(?:private )?theorem (\w+)\b", re.M)
    if not theorem.search(source):
        return source, set()
    expected = set()
    def instrument(block):
        body = block[1]
        names = theorem.findall(body)
        expected.update(names)
        printed = set(re.findall(r"^#print axioms (\w+)$", body, re.M))
        additions = "".join(f"#print axioms {name}\n" for name in names if name not in printed)
        return body + additions + block[3]
    result = re.sub(r"(?ms)(^namespace (Runtime[.\w]*)\n.*?)(^end \2$)", instrument, source)
    if len(expected) != len(theorem.findall(source)):
        raise ValueError("Theorem missing a unique name or unsupported namespace")
    return result, expected


def audit_dependencies(output, expected):
    names = set()
    for name, deps in re.findall(r"'(?:_private\.\w+\.\d+\.)?Runtime(?:\.\w+)*\.(\w+)' (?:depends on axioms: \[([^\]]*)\]|does not depend on any axioms)", output):
        extra = set(deps.replace(",", " ").split()) - {"propext", "Quot.sound", "Classical.choice"}
        if extra:
            raise ValueError((name, "unexpected axiom dependencies", sorted(extra)))
        names.add(name)
    if expected - names:
        raise ValueError(("missing kernel dependency output", sorted(expected - names)))
    return names


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--lean", type=Path)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--require-complete", action="store_true",
                        help="Fail if any contract still lacks a full implementation proof")
    args = parser.parse_args()
    if args.require_complete and not args.lean:
        parser.error("--require-complete requires --lean")
    if not args.lean and (args.refresh or args.negative):
        parser.error("Refreshing a proof or injecting faults requires --lean")
    with TemporaryDirectory() as temp:
        work = Path(temp)
        matrix, extracted, code = asyncio.run(extract(work))
        matrix, bound, examples = asyncio.run(branches.binding_inputs(arguments,matrix))
        wire_code = guards.extract()
        language.replay()
        terms = language.extraction()
        programs = language.programs(terms)
        counts = settlement.extract()
        finish = finalization.extract()
        writes = delivery.extract()
        choices = asyncio.run(choice_effects.extract(work))
        players = player_choices.extract()
        probes = choice_scope.extract()
        asyncio.run(government_replay.replay(work))
        cities = city_reads.extract()
        knowledge = knowledge_reads.extract()
        gates = admission.extraction()
        frames = transport.extract()
        packets = transport.receive()
        control = effects.extract()
        decoded = receipt_semantics.extract()
        guarded = storage.extract()
        signals.replay()
        emitted = signals.extract()
        checkpoint = skip_journal.extract()
        seat = handoff.extract()
        formals = keywords.extract()
        poll = polling.extract()
        cycle = turn_cycle.extract()
        columns = status_reads.columns()
        reads = status_reads.extract()
        projected = bridge.extract()
        asyncio.run(bridge.replay(examples))
        asyncio.run(transport.replay())
        with patch.object(server.log, "info"):
            semantics.detached_checks(work)
        artifacts = [("Observed.lean",code),("Extracted.lean",extracted),("obligations.csv",matrix),
                     ("Bound.lean", bound), ("Wire.lean", wire_code), ("calls.json", examples),
                     ("Terms.lean",terms),("Programs.lean",programs),("Counts.lean",counts),
                     ("FinishPlan.lean",finish),("Writes.lean",writes),("ChoiceReads.lean",choices),("PlayerReads.lean",players),("Probes.lean",probes),("CityReads.lean",cities),("KnowledgeReads.lean",knowledge), ("Gates.lean",gates),("Frames.lean",frames),("Packets.lean",packets),("Control.lean",control),
                     ("Decoded.lean",decoded),("Guarded.lean",guarded),("Signals.lean",emitted),("Checkpoints.lean",checkpoint),("Handoff.lean",seat),("Formals.lean",formals),("Polling.lean",poll),("Lifecycle.lean",cycle),
                     ("Rows.lean",columns),("StatusReads.lean",reads),("Checked.lean",projected)]
        if args.lean:
            lean = args.lean.resolve()
            checked = set()
            def compile_source(mod, source):
                source, expected = audit_source(source)
                (work / (mod + ".lean")).write_text(source)
                run = subprocess.run([lean, "-DwarningAsError=true", "-Dpp.fullNames=true", "-o", mod+".olean", mod+".lean"],
                       cwd=work, env={**os.environ,"LEAN_PATH":temp}, text=True, capture_output=True)
                if run.returncode or "sorryAx" in run.stdout:
                    raise RuntimeError((run.stdout + run.stderr)[:2500])
                if expected:
                    names = audit_dependencies(run.stdout, expected)
                    if names & checked:
                        raise ValueError(("ambiguous proof names", sorted(names & checked)))
                    checked.update(names)
                    print(run.stdout.strip())
            for name in ("System","Extracted","Refinement","Observed","Project","Bound","Wire","Business",
                         "Language","Terms","Turn","Polling","Poll","Lifecycle","Cycle","Gates","Composition","Frames","Stream","Packets","PacketStream","Control","Effects","PythonData","Decoded","Receipt",
                         "Ingress","Formals","Keywords","ForwardArgs","BatchInput","Guarded","Journal","JournalTrace","Signals","Units","Checkpoints","Skip","Handoff","Seat",
                         "Rows","Columns","ReadMachine","StatusReads","Status","Checked","Bridge",
                         "Lexemes","Decimal","JsonText","JsonTree","Entry","Counts","Settlement","AckRun","AckController",
                         "Machine","Programs","Execution","FinishPlan","Finalization","Writes","Delivery","ChoiceReads","Government","PlayerReads","Selections","ChoiceText","Observation","GovernmentWire","CityReads","CityScope","KnowledgeReads","KnowledgeScope",
                         "Channel","ChoiceOutput","Probes","ScopeTrace","ScopeWire","GovernmentRun","GovernmentReceipt","GovernmentDecision","GovernmentLedger","JournalText",
                         "JournalStages","GovernmentReply","GovernmentFlow","Interrupted","ScopeSetup","GovernmentDispatch","GovernmentSession",
                         "WireEnvelope","GovernmentOutput"):
                source = {"Observed":code, "Extracted":extracted, "Bound":bound, "Wire":wire_code,
                          "Terms":terms,"Programs":programs,"Counts":counts,"FinishPlan":finish,"Writes":writes,"ChoiceReads":choices,"PlayerReads":players,"Probes":probes,"CityReads":cities,"KnowledgeReads":knowledge,"Gates":gates,"Frames":frames,"Packets":packets,"Control":control,"Decoded":decoded,"Guarded":guarded,"Signals":emitted,"Checkpoints":checkpoint,"Handoff":seat,"Formals":formals,"Polling":poll,"Lifecycle":cycle,
                          "Rows":columns,"StatusReads":reads,"Checked":projected}.get(name)
                compile_source(name, source or (HERE / (name+".lean")).read_text())
            json_replay.replay(work, lean, examples)
            json_replay.entry_replay(work, lean, examples)
            settlement.replay(work, lean)
            print(len(checked), "Lean theorems with checked axiom dependencies")
            # Resolve every cited proof against this run, including conditional
            # projections. A stale label cannot be shipped as checked evidence.
            rows = list(csv.DictReader(matrix.splitlines()))
            for row in rows:
                evidence = [row["applicable_model_checks"], row["conditional_effect"],
                            row["projection"].replace("static Lua reference", "")]
                missing = set(" ".join(evidence).split()) - checked
                if missing:
                    raise RuntimeError((row["entry"], "missing Lean proof", sorted(missing)))
            print(len(rows), "contracts with checked theorem references")
            artifacts.append(("sources.csv", semantics.inventory()))
            if args.negative:
                # A local axiom with the same short name as a core axiom
                # must fail even when reached only through a private helper.
                try:
                    compile_source("Untrusted", """namespace Runtime.Untrusted
axiom propext : False
private theorem helper : False := propext
theorem fabricated : 2 = 1 := False.elim helper
end Runtime.Untrusted
""")
                except ValueError as exc:
                    if "Runtime.Untrusted.propext" not in str(exc):
                        raise
                    print("Expected dependency rejection:", exc)
                else:
                    raise RuntimeError("Accepted an unsupported axiom")
                effects.mutations(work,lean,control)
                receipt_semantics.mutations(work, lean, decoded)
                storage.mutations(work, lean, guarded)
                settlement.mutations(work, lean, counts)
                finalization.mutations(work, lean, finish)
                delivery.mutations(work, lean, writes)
                choice_effects.mutations(work, lean, choices)
                player_choices.mutations(work, lean, players)
                choice_scope.mutations(work, lean, probes)
                effects.reject_mutations(work, lean, "JournalText", "GovernmentLedger",
                                         (HERE / "GovernmentLedger.lean").read_text(), [
                    ('government_type', 'government_id', 'requestColumn'),
                ])
                effects.reject_mutations(work, lean, "GovernmentFlow", "GovernmentReply",
                                         (HERE / "GovernmentReply.lean").read_text(), [
                    ('("status",.text "started")', '("status",.text "confirmed")', 'governmentFlow'),
                ])
                city_reads.mutations(work, lean, cities)
                knowledge_reads.mutations(work, lean, knowledge)
                effects.reject_mutations(work, lean, "Execution", "Programs", programs, [
                    ("(.lit (later before after))", "(.lit (.flag true))", "advanceExecution"),
                ])
                signals.mutations(work, lean, emitted)
                skip_journal.mutations(work, lean, checkpoint)
                handoff.mutations(work, lean, seat)
                keywords.mutations(work, lean, formals)
                polling.mutations(work, lean, poll)
                turn_cycle.mutations(work, lean, cycle)
                status_reads.column_mutations(work, lean, columns)
                status_reads.mutations(work, lean, reads)
                bridge.mutations(work, lean, projected)
                transport.mutations(work, lean, packets)
                language.mutations(work,lean)
                guards.mutations(work,lean,wire_code)
                semantics.mutations(work,lean,extracted)
                verification = (HERE / "Project.lean").read_text()
                for old,new,theorem in [
                    (".interrupted, .positive => .interrupted",".interrupted, .positive => .delivered","probeExact"),
                    ("true, true, true, true, true, false => false","true, true, true, true, true, false => true","purchaseExact"),
                    ('"purchase_tile", .write, false','"purchase_tile", .write, true',"catalogExact"),
                ]:
                    assert code.count(old)==1, old
                    compile_source("Observed",code.replace(old,new))
                    failed_line = verification[:verification.index("theorem "+theorem+" ")].count("\n")+1
                    end = verification.index("\n\n", verification.index("theorem "+theorem+" "))
                    failure = subprocess.run([lean,"Project.lean"],cwd=work,env={**os.environ,"LEAN_PATH":temp},text=True,capture_output=True)
                    lines = [int(i) for i in re.findall(r"Project.lean:(\d+):\d+: error",failure.stdout)]
                    assert failure.returncode == 1 and lines and failed_line <= min(lines) <= verification[:end].count("\n")+1, failure.stdout[:500]
                    print("Expected proof rejection:",theorem)
        for name,text in artifacts:
            if args.refresh:
                (HERE/name).write_text(text)
            elif name == "sources.csv":
                semantics.verify_inventory(text)
            elif (HERE/name).read_text() != text:
                raise RuntimeError(name+" changed, inspect the evidence before updating")
        print("Observation replay passed.", "Lean checked." if args.lean else "Lean not requested.")
        if args.lean:
            # A checked projection is not a proof of the whole operation. Report
            # the two counts separately even in the normal replay workflow.
            pending = [row for row in rows if row["remaining_obligation"]
                       or row["implementation_proof"] not in checked]
            print(f"Full implementation equivalence: {len(rows) - len(pending)}/{len(rows)}")
            if args.require_complete and pending:
                raise SystemExit(f"{len(pending)} open contracts; see obligations.csv (remaining_obligation)")


if __name__ == "__main__":
    main()
