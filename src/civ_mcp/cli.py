"""Civilization VI CLI: game operations, offline checks and an internal MCP session."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

from civ_mcp.devtools.evidence import CommandError, Evidence, find_project, now
from civ_mcp.devtools.testing import DOMAINS, run_tests


class Parser(argparse.ArgumentParser):
    machine_help = False

    def __init__(self, *args, **kwargs):
        # An abbreviated --execute or --developer must never authorize a transition.
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def help_document(self) -> dict:
        options, subcommands = [], []
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                subcommands = [{"name": name, "description": child.description,
                                "help_command": f"{child.prog} --help"}
                               for name, child in action.choices.items()]
            else:
                item = {"names": action.option_strings or [action.dest], "help": action.help,
                        "required": action.required}
                if action.choices is not None:
                    item["choices"] = list(action.choices)
                if action.default != argparse.SUPPRESS:
                    item["default"] = action.default
                options.append(item)
        return {"schema_version": 1, "kind": "help", "command": self.prog,
                "usage": self.format_usage().strip(), "description": self.description,
                "options": options, "subcommands": subcommands, "notes": self.epilog}

    def print_help(self, file=None):
        if self.machine_help:
            print(json.dumps(self.help_document(), ensure_ascii=False), file=file or sys.stdout)
        else:
            super().print_help(file)

    def configure_help(self, machine: bool):
        self.machine_help = machine
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                for child in action.choices.values():
                    child.configure_help(machine)

    def error(self, message):
        raise CommandError("INVALID_ARGUMENT", message, hint=f"Run {self.prog} --help and correct the reported argument.")


def positive(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be finite and positive")
    return number


def limit(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 1000:
        raise argparse.ArgumentTypeError("must be between 1 and 1000")
    return number


def common(parser: Parser) -> None:
    parser.add_argument("--project", default=argparse.SUPPRESS, help="Source checkout; discovered from cwd or installed source")
    parser.add_argument("--output", default=argparse.SUPPRESS, help="New evidence directory; never overwrites existing paths")
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="JSON results (default); combine with --help for a machine-readable help document")


def parser() -> Parser:
    result = Parser(prog="civ6", description=__doc__,
        epilog="Explore: civ6 COMMAND --help. Results: JSON; debug: line commands on stdin, JSONL on stdout. "
               "Exit codes: 0 PASS, 1 FAIL, 2 BLOCKED, 130 interrupted. "
               "Help does not start MCP or create evidence.")
    common(result)
    commands = result.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Check local readiness without game access",
        description="Check interpreter, dependencies, knowledge integrity and real stdio MCP discovery. No game tools are called.",
        epilog="Example: civ6 doctor --knowledge-dir civ6_knowledge. Missing optional dev dependencies are NOT_RUN.")
    common(doctor)
    doctor.add_argument("--knowledge-dir", help="Complete knowledge package; default PROJECT/civ6_knowledge")
    checkpoint = commands.add_parser("checkpoint", help="Register a trusted opening without connecting to Civ VI")
    common(checkpoint)
    registration = checkpoint.add_subparsers(dest="view", required=True).add_parser(
        "register-original", help="Pin an independently fingerprinted original save",
        description="Register an explicitly selected native opening. Run ownership begins after a verified game load.")
    common(registration)
    registration.add_argument("name", help="Exact file name in the Single save directory")
    registration.add_argument("--sha256", required=True, help="Independently obtained SHA-256 of the original")
    registration.add_argument("--civilization", required=True, help="Observed native CIVILIZATION_* identifier")
    registration.add_argument("--seed", required=True, type=int, help="Game seed from game snapshot (identity.seed)")
    registration.add_argument("--turn", required=True, type=int, help="Observed native turn of this original, including advanced-era starts")
    tuner = commands.add_parser("tuner", help="Inspect the local FireTuner socket and CLI/MCP processes; no game I/O",
        description="Read the tuner port state and local civ-mcp/CLI processes that could own the single FireTuner client slot.")
    common(tuner)
    tuner_views = tuner.add_subparsers(dest="view", required=True)
    tuner_status = tuner_views.add_parser("status", help="Report port state, socket owners and stale-session hints",
        description="Read-only diagnostics; never connects as a game client beyond a TCP probe and never sends a game command.",
        epilog="Example: civ6 tuner status. Use after a failed or replaced session before retrying a connection.")
    common(tuner_status)
    verify = commands.add_parser("verify", help="Verify knowledge offline or inspect a live game", description="Choose a feature to verify; use civ6 verify FEATURE --help for its contract.")
    common(verify)
    verification = verify.add_subparsers(dest="feature", required=True)
    knowledge = verification.add_parser("knowledge", help="Compare CLI and MCP knowledge responses",
        description="Validate the knowledge package, query writing/TECH_WRITING through CLI and MCP, and compare results. No game access.",
        epilog="Example: civ6 verify knowledge --output .scratch/my-new-proof. Input knowledge files remain unchanged.")
    common(knowledge)
    knowledge.add_argument("--knowledge-dir", help="Complete knowledge package; default PROJECT/civ6_knowledge")
    state = verification.add_parser("state", help="Verify the current real game without mutations",
        description="Use one MCP session to read native identity/overview/entities and inspect pending. No load, actions, turn advance or retries.",
        epilog="Example: civ6 verify state --expect-turn 136 --expect-civilization CIVILIZATION_SWEDEN. "
               "Requires an already running game and exclusive control; never starts or replaces it.")
    common(state)
    state.add_argument("--timeout", type=positive, default=300, help="Per-RPC timeout in seconds; default 300")
    state.add_argument("--expect-turn", type=int, help="Require this current game turn; mismatch is BLOCKED")
    state.add_argument("--expect-civilization", help="Require this native CIVILIZATION_* ID; mismatch is BLOCKED")
    test = commands.add_parser("test", help="Run a named selection of isolated tests",
        description="Discover domains with --list, then run one registered offline selection.",
        epilog="Example: civ6 test turns -- -k pending -x. After --: -q/-v/-vv/-x, -k EXPR, -m EXPR, "
               "--maxfail N, --collect-only, --disable-warnings. Paths, plugins and config overrides are rejected.")
    common(test)
    test.add_argument("domain", nargs="?", choices=DOMAINS, help="One domain; --list shows its exact test files")
    test.add_argument("--list", action="store_true", help="List domain selections without running tests")
    test.add_argument("--collect-only", action="store_true", help="Collect tests without executing test cases; does not prove they pass")
    test.add_argument("--timeout", type=positive, default=300, help="Subprocess timeout in seconds; default 300")
    debug = commands.add_parser("debug", help="Keep one foreground CLI session and its internal MCP process",
        description="One foreground CLI session owns one internal MCP process and its pending context. Input: one named command per line; output: JSONL. Startup reads server memory only.",
        epilog="Start safely: civ6 debug --offline. Discover named commands: help, help unit, unit move --help. "
               "Preview a named command by appending --dry-run. Protocol diagnostics only: help call, tools NAME. "
               "Quit may refuse while pending. "
               "No retry, restart or game load occurs automatically.")
    common(debug)
    debug.add_argument("--offline", action="store_true", help="Allow only knowledge tools and in-memory pending inspection")
    debug.add_argument("--compact", action="store_true", help="Omit exact duplicate MCP text from stdout; keep full responses in evidence")
    debug.add_argument("--timeout", type=positive, default=300, help="Per-RPC timeout; never retries or restarts")
    debug.add_argument("--developer", action="store_true", help="Explicitly expose arbitrary Lua diagnostics; not for normal gameplay")
    debug.add_argument("--hotseat-seat", type=int, choices=(0, 1), help="Bind this session to one human seat in the existing two-seat experiment")
    debug.add_argument("--hotseat-run", type=Path, help="Existing authorized hotseat run with its verified patch manifest; requires --hotseat-seat")
    logs = commands.add_parser("logs", help="Read existing action logs; never query the game", description="Choose list, show, timeline or turns. Reads existing evidence; no game queries.")
    common(logs)
    log_commands = logs.add_subparsers(dest="view", required=True)
    for view in ("list", "show", "timeline"):
        descriptions = {"list": "List action log sessions from newest file modification time.",
                        "show": "Read the last matching records in file order.",
                        "timeline": "Read the newest matching records, sorted by timestamp ascending."}
        log_parser = log_commands.add_parser(view, help=descriptions[view], description=descriptions[view],
            epilog="JSON data includes source paths and counts. " + ("Example: civ6 logs list --limit 10." if view == "list" else
            "Example: civ6 logs " + view + " --file PATH --tool get_units. Filters combine with AND; limits are 1..1000."))
        common(log_parser)
        log_parser.add_argument("--dir", help="Action log directory; default ~/.civ6-mcp/actions")
        log_parser.add_argument("--limit", type=limit, default=20 if view == "list" else 50, help="Maximum returned items (1..1000); default 20 for list, otherwise 50")
        if view != "list":
            log_parser.add_argument("session", nargs="?", help="Session ID from logs list; mutually exclusive with --file")
            log_parser.add_argument("--file", help="Read one explicit JSONL file instead of a session ID")
            log_parser.add_argument("--tool", help="Exact MCP tool name filter")
            log_parser.add_argument("--contains", help="Literal substring in result")
            log_parser.add_argument("--since", help="Inclusive ISO-8601 time with timezone")
            log_parser.add_argument("--until", help="Inclusive ISO-8601 time with timezone")
    spies = log_commands.add_parser("spies", help="Replay structured spy observations from debug.jsonl",
        description="Rebuild separate game branches from recorded decision frames. No game queries.")
    common(spies)
    spies.add_argument("--file", required=True, help="Session debug.jsonl starting at session_ready")
    spies.add_argument("--through", type=int, help="Stop at this inclusive debug sequence")
    spies.add_argument("--preferences", help="Estimate JSON file for advice at the selected ready frame")
    turns = log_commands.add_parser("turns", help="Export per-turn timing from existing CLI relay receipts",
        description="Read a fixed snapshot of CLI relay requests; export turn and command JSON in this command's evidence directory. No game queries.")
    common(turns)
    turns.add_argument("--relay", required=True, help="Existing relay evidence directory containing requests/")
    turns.add_argument("--actors", nargs="+", help="Only count these actors; default excludes setup, repair, final and offline")
    plan = commands.add_parser("plan", help="Solve an offline decision or scenario model",
        description="Bound an advisory policy from structured JSON or an explicit debug log event. No game access.")
    common(plan)
    plan.add_argument("source", type=str, help="Decision JSON, model JSON or debug.jsonl")
    plan.add_argument("--sequence", type=int, help="Exact tool_result sequence for debug.jsonl")
    plan.add_argument("--previous-sequence", type=int, help="Also show observed changes since this earlier decision in the same uninterrupted log")
    plan.add_argument("--focus", help="Compare choices in one present group, re-optimizing other groups")
    plan.add_argument("--option", action="append", help="Restrict --focus to these exact choice names (repeatable)")
    plan.add_argument("--preferences", help="Turn priorities and reserves as a JSON file")
    plan.add_argument("--nodes", type=int, default=20000, help="Policy edge limit per solve, shared across --focus alternatives")
    plan.add_argument("--compare", action="store_true", help="Also bound a policy without observations")
    return result


def execute(args: argparse.Namespace, evidence: Evidence, extra: list[str], data: dict) -> str:
    if extra and args.command != "test":
        raise CommandError("INVALID_ARGUMENT", "Arguments after -- are only accepted by test")
    if args.command == "plan":
        from civ_mcp.planning import optimize, read_pair, read_source
        from civ_mcp.devtools.debug import strict_json
        try:
            if args.previous_sequence is not None:
                source, observations = read_pair(Path(args.source), args.previous_sequence, args.sequence)
            else:
                source = read_source(Path(args.source), args.sequence)
            config = strict_json(Path(args.preferences).read_text(encoding="utf-8")) if args.preferences else None
            data.update(optimize(source, preferences=config, nodes=args.nodes, compare=args.compare,
                                 focus=args.focus, options=args.option))
            if args.previous_sequence is not None:
                data["observations"] = observations
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, OSError) as exc:
            raise CommandError("PLAN_INPUT_INVALID", str(exc)) from exc
        return "PASS"
    if args.command == "verify" and args.feature == "state":
        from civ_mcp.devtools.live import verify_live
        return verify_live(evidence, data, timeout=args.timeout, expected_turn=args.expect_turn,
                           expected_civilization=args.expect_civilization)
    if args.command in {"doctor", "verify"}:
        from civ_mcp.devtools.knowledge import doctor, knowledge_root, verify
        root = knowledge_root(evidence, args.knowledge_dir)
        data["knowledge_directory"] = str(root)
        (doctor if args.command == "doctor" else verify)(evidence, root, data)
    elif args.command == "checkpoint":
        import sqlite3

        from civ_mcp.checkpoints import register_original
        try:
            data.update(register_original(args.name, args.sha256, args.civilization, args.seed, args.turn))
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise CommandError("ORIGINAL_NOT_REGISTERED", str(exc)) from exc
    elif args.command == "tuner":
        from civ_mcp.devtools import tuner
        tuner.status(evidence, data)
    elif args.command == "debug":
        from civ_mcp.devtools.debug import run_debug
        return run_debug(evidence, data, offline=args.offline, timeout=args.timeout,
                         developer=args.developer, hotseat_seat=args.hotseat_seat, hotseat_run=args.hotseat_run,
                         compact=args.compact)
    elif args.command == "test":
        if args.list:
            if args.domain or extra or args.collect_only:
                raise CommandError("INVALID_ARGUMENT", "--list does not run or select tests")
            data["domains"] = {key: [f"tests/{name}" for name in names] for key, names in DOMAINS.items()}
        else:
            if not args.domain:
                raise CommandError("INVALID_ARGUMENT", "Choose a test domain or --list")
            options = ["--collect-only"] if args.collect_only else []
            return run_tests(evidence, args.domain, [*options, *extra], args.timeout, data)
    elif args.command == "logs" and args.view == "spies":
        from civ_mcp.devtools.debug import strict_json
        from civ_mcp.devtools.spy_history import read_spy_log
        try:
            config = strict_json(Path(args.preferences).expanduser().read_text(encoding="utf-8")) if args.preferences else None
            data.update(read_spy_log(Path(args.file).expanduser(), through=args.through, preferences=config))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, OSError) as exc:
            raise CommandError("SPY_HISTORY_INVALID", str(exc)) from exc
    elif args.command == "logs" and args.view == "turns":
        from civ_mcp.devtools.turn_timing import read_relay
        try:
            timing = read_relay(Path(args.relay).expanduser().resolve(), args.actors)
        except (ValueError, OSError) as error:
            raise CommandError("TIMING_SOURCE_INVALID", str(error)) from error
        report = timing.export(evidence.path)
        data.update(report)
        data["files"] = {key: str(evidence.path / name) for key, name in {
            "turns_json": "turn-timing.json", "commands_json": "command-timing.json"}.items()}
    else:
        from civ_mcp.devtools.logs import read_logs, sessions
        directory = Path(args.dir).expanduser().resolve() if args.dir else Path.home() / ".civ6-mcp/actions"
        if args.view == "list":
            data.update(sessions(directory, args.limit))
        else:
            if args.session and args.file:
                raise CommandError("INVALID_ARGUMENT", "Choose a session ID or --file, not both")
            data.update(read_logs(directory, args.session, args.file, limit=args.limit,
                                  tool=args.tool, contains=args.contains, since=args.since,
                                  until=args.until, timeline=args.view == "timeline"))
        evidence.json("logs", data)
    return "PASS"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    command = list(sys.argv[1:] if argv is None else argv)
    left, extra = (command[:command.index("--")], command[command.index("--") + 1:]) if "--" in command else (command, [])
    evidence = None
    data = {}
    fallback = {"schema_version": 1, "command": command, "mode": "offline", "game_verification": "not_run",
                "status": "BLOCKED", "exit_code": 2, "evidence": None, "data": {}, "errors": []}
    try:
        argument_parser = parser()
        argument_parser.configure_help("--json" in left)
        args = argument_parser.parse_args(left)
        project = find_project(getattr(args, "project", None))
        configured = getattr(args, "knowledge_dir", None)
        target = getattr(args, "output", None)
        if configured:
            candidate = Path(target).expanduser().resolve() if target else project / ".scratch/civ6"
            if candidate.is_relative_to(Path(configured).expanduser().resolve()):
                raise CommandError("INVALID_OUTPUT", "Evidence must be outside the knowledge directory")
        evidence = Evidence(project, command, getattr(args, "output", None))
        status = execute(args, evidence, extra, data)
        result = evidence.finish(status, data)
    except KeyboardInterrupt:
        error = CommandError("INTERRUPTED", "Interrupted; inspect retained evidence before retrying")
        result = evidence.finish("BLOCKED", data, error) if evidence else fallback
        if not evidence:
            result["errors"] = [error.as_dict()]
        result["exit_code"] = 130
        if evidence:
            evidence.save()
    except Exception as exc:
        error = exc if isinstance(exc, CommandError) else CommandError(
            type(exc).__name__, str(exc), "BLOCKED" if isinstance(exc, OSError) else "FAIL")
        if evidence:
            result = evidence.finish(error.status, data, error)
        else:
            result = fallback | {"status": error.status, "exit_code": 1 if error.status == "FAIL" else 2,
                                 "finished_at": now(), "errors": [error.as_dict()]}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
