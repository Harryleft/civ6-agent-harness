"""Bind FastMCP registrations to the Python keyword-only call site."""

import csv
import inspect
import json
from pathlib import Path

from branches import hotseat_module
from effects import match, method, reject_mutations
from mcp.server.fastmcp import FastMCP

from civ_mcp import server
from civ_mcp.operations import BATCH_TOOLS, OPERATIONS, tool_annotations
from civ_mcp.results import _WireMetadata, result_tool


def registrations():
    match(
        method("results.py", "call_fn_with_arg_validation").body,
        """
if extra := arguments_to_validate.keys() - self.arg_model.model_fields.keys():
    raise ValueError(f"Unexpected tool argument: {min(extra)}")
self.arg_model.model_validate(arguments_to_validate, strict=True)
return await fn(**arguments_to_validate, **(arguments_to_pass_directly or {}))
""",
    )
    decorate = method("results.py", "result_tool").body[0]
    match(
        decorate.body[-6:],
        """
mcp.tool(**options)(wire)
tool=mcp._tool_manager.get_tool(options.get("name") or fn.__name__)
if tool.fn is not wire:
    raise ValueError(f"Duplicate tool registration: {fn.__name__}")
tool.fn_metadata=_WireMetadata(**tool.fn_metadata.model_dump())
tool.parameters["additionalProperties"]=False
return fn
""",
    )
    match(method("results.py", "wire").body[:1], "result=await fn(*args,**kwargs)")
    agent = hotseat_module()
    hot = FastMCP("offline-seat")
    for fn in (agent.begin_hotseat_turn, agent.end_hotseat_turn, agent.hotseat_actions):
        result_tool(hot, annotations=tool_annotations(fn.__name__))(fn)
    tools = {}
    for runtime, module in [(server.mcp, server), (hot, agent)]:
        for tool in runtime._tool_manager.list_tools():
            assert tool.name not in tools and tool.is_async
            assert (
                tool.context_kwarg == "ctx" and type(tool.fn_metadata) is _WireMetadata
            )
            fn = getattr(module, tool.name)
            assert tool.fn.__wrapped__ is fn
            sig = inspect.signature(fn)
            assert all(
                p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
                for p in sig.parameters.values()
            )
            params = {k: p for k, p in sig.parameters.items() if k != "ctx"}
            model = tool.fn_metadata.arg_model
            assert list(model.model_fields) == list(params) and "ctx" in sig.parameters
            assert all(
                not f.alias and f.default_factory is None
                for f in model.model_fields.values()
            )
            schema = tool.parameters
            assert (
                schema["type"] == "object" and schema["additionalProperties"] is False
            )
            assert set(schema) <= {
                "type",
                "required",
                "title",
                "properties",
                "additionalProperties",
            }
            assert list(params) == list(schema["properties"])
            assert [
                k for k, p in params.items() if p.default is inspect.Parameter.empty
            ] == schema.get("required", [])
            for k, p in params.items():
                actual = schema["properties"][k].get("default", inspect.Parameter.empty)
                assert type(actual) is type(p.default) and actual == p.default
            tools[tool.name] = tool
    assert tools.keys() == OPERATIONS.keys()
    return tools


def literal(v):
    if v is None:
        return ".null"
    if type(v) is bool:
        return ".flag " + str(v).lower()
    if type(v) is int:
        return f".integer ({v})"
    if type(v) is str:
        return ".text " + json.dumps(v)
    raise ValueError(v)


def shape(field):
    f = {k: v for k, v in field.items() if k not in ("title", "description", "default")}
    if "anyOf" in f:
        inner, other = f.pop("anyOf")
        assert not f and other == {"type": "null"}
        return ".nullable (" + shape(inner) + ")"
    typ = f.pop("type")
    if typ == "integer":
        if "exclusiveMinimum" in f:
            f["minimum"] = f.pop("exclusiveMinimum") + 1

        def bound(k):
            return f"(some ({f.pop(k)}))" if k in f else "none"

        rule = ".integer " + bound("minimum") + " " + bound("maximum")
    elif typ == "array":
        rule = ".array (" + shape(f.pop("items")) + ")"
    elif typ == "boolean":
        rule = ".flag"
    elif typ == "string":
        if "enum" in f:
            rule = ".choice " + json.dumps(f.pop("enum"))
        elif "pattern" in f:
            rule = {
                r"^UNIT_[A-Z0-9_]+$": '.symbol "UNIT_"',
                r"^POLICY_[A-Z0-9_]+$": '.symbol "POLICY_"',
                r"^GREAT_PERSON_CLASS_[A-Z0-9_]+$": '.symbol "GREAT_PERSON_CLASS_"',
                r"^[0-9a-f]{32}$": ".hex 32",
                r"^[0-9a-f]{64}$": ".hex 64",
            }[f.pop("pattern")]
        else:
            rule = ".text " + str(f.pop("minLength", 0))
    else:
        raise ValueError(typ)
    assert not f, f
    return rule


def check_preflight():
    match(
        method("operations.py", "_argument_validator").body[:],
        r"""
from jsonschema import Draft202012Validator, validators
types = Draft202012Validator.TYPE_CHECKER.redefine('integer', lambda _, x: type(x) is int)

def pattern(validator, regex, value, schema):
    if regex.startswith('^') and regex.endswith('$') and isinstance(value, str) and value.endswith('\n'):
        from jsonschema.exceptions import ValidationError
        yield ValidationError(f'Unexpected trailing newline for {regex!r}')
    else:
        yield from Draft202012Validator.VALIDATORS['pattern'](validator, regex, value, schema)
return validators.extend(Draft202012Validator, {'pattern': pattern}, type_checker=types)
""",
    )
    match(
        method("operations.py", "wire_issues").body[:],
        r"""
from referencing import Registry
errors = _argument_validator()(schema, registry=Registry()).iter_errors(arguments)
return [{'path': list(e.absolute_path), 'rule': e.validator, 'message': e.message} for e in errors] or validate_arguments(tool, arguments)
""",
    )
    match(
        method("operations.py", "checked_batch").body[1:],
        r"""
commands = loads_strict(value)
if not isinstance(commands, list) or not 1 <= len(commands) <= 20:
    raise ValueError('Expected 1..20 explicit tool calls')
for index, command in enumerate(commands, 1):
    if not isinstance(command, dict) or command.keys() - {'tool', 'arguments'}:
        raise ValueError(f'Invalid command fields at step {index}')
    name, args = (command.get('tool'), command.get('arguments', {}))
    if not isinstance(name, str) or name not in BATCH_TOOLS or name not in schemas or (not isinstance(args, dict)):
        raise ValueError(f'Unavailable tool or invalid arguments at step {index}')
    if (issues := wire_issues(name, args, schemas[name])):
        raise ValueError(f"Invalid arguments at step {index} ({name}): {issues[0]['message']}")
return commands
""",
    )
    match(
        method("devtools/debug.py", "_validate_call").body[-3:],
        r"""
issues = wire_issues(tool, arguments, self.tools[tool].inputSchema)
if not issues and tool == 'hotseat_actions':
    try:
        checked_batch(arguments.get('actions_json'), {k: t.inputSchema for k, t in self.tools.items()})
    except ValueError as exc:
        issues = [{'path': ['actions_json'], 'rule': 'batch', 'message': str(exc)}]
if issues:
    raise CommandError('INVALID_TOOL_ARGUMENT', f"{tool}: {issues[0]['message']}", details={'tool': tool, 'issues': issues}, hint=f'No game action was submitted. Run {help_command}; correct the fields in details.issues and preview again.')
""",
    )


def extract():
    check_preflight()
    tools = registrations()
    definitions = []
    for name, tool in sorted(tools.items()):
        params = []
        for key, f in tool.parameters["properties"].items():
            default = (
                "some (" + literal(f["default"]) + ")" if "default" in f else "none"
            )
            params.append(f'⟨"{key}", {shape(f)}, {default}⟩')
        definitions.append(
            f"def spec_{name} : List Param := [" + ", ".join(params) + "]"
        )
    with Path(__file__).with_name("contracts.tsv").open() as file:
        entries = [r["entry"] for r in csv.DictReader(file, delimiter="\t")]
    assert {k.partition("/")[0] for k in entries} == tools.keys()
    table = ",\n".join(f'  ("{k}", spec_{k.partition("/")[0]})' for k in entries)
    names = ",\n".join(f'  ("{k}", spec_{k})' for k in sorted(tools))
    print(
        len(tools),
        "strict signatures,",
        sum(len(t.parameters["properties"]) for t in tools.values()),
        "formal parameters,",
        len(BATCH_TOOLS),
        "eligible batch tools",
    )
    return (
        """-- Generated by keywords.py from the registered schema and function signatures.
import Ingress
namespace Runtime.Keywords
open Runtime.Data

inductive Shape where
  | integer (lo hi : Option Int)
  | flag
  | text (minLength : Nat)
  | choice (options : List String)
  | hex (size : Nat)
  | symbol (start : String)
  | nullable (inner : Shape)
  | array (inner : Shape)

def tokenChar (c : Char) := c.isUpper || c.isDigit || c == '_'

def Shape.accepts : Shape → Value → Bool
  | .nullable inner, v => v.isNull || inner.accepts v
  | .array inner, v => v.isArray && v.items.all inner.accepts
  | .integer lo hi, .integer i =>
      lo.all (fun a => decide (a ≤ i)) && hi.all (fun b => decide (i ≤ b))
  | .flag, .flag _ => true
  | .text n, .text s => decide (n ≤ s.length)
  | .choice opts, .text s => opts.contains s
  | .hex n, .text s => s.length == n && s.toList.all hexDigit
  | .symbol start, .text s =>
      s.startsWith start && decide (start.length < s.length) && s.toList.all tokenChar
  | _, _ => false

structure Param where
  key : String
  shape : Shape
  fallback : Option Value

abbrev Args := List (String × Value)

def select (p : Param) (xs : Args) : Option Value :=
  (xs.lookup p.key).orElse fun _ => p.fallback

def accepted (ps : List Param) (xs : Args) : Bool :=
  (decodePairs [] xs).isSome &&
  xs.all (fun x => (ps.map Param.key).contains x.1) &&
  ps.all (fun p => (select p xs).any p.shape.accepts)

def bind (ps : List Param) (xs : Args) : Option Args :=
  if accepted ps xs then
    some (ps.map (fun p => (p.key,(select p xs).getD .null)))
  else none

def fields : Value → Args
  | .object xs => xs
  | _ => []

def validArgs (ps : List Param) (v : Value) := v.isObject && accepted ps (fields v)

"""
        + "\n".join(definitions)
        + """

def signatures : List (String × List Param) := [
"""
        + names
        + """
]

def formalsByEntry : List (String × List Param) := [
"""
        + table
        + """
]

def permittedChildren : List String := """
        + json.dumps(sorted(BATCH_TOOLS))
        + """

-- The tool list is filtered by the active server. Domain validation may
-- reject a well-typed command. Neither can authorize a schema violation.
structure Child where
  name : String
  args : Args
  envelope : Bool
  installed : Bool
  domain : Bool

def childOK (c : Child) :=
  c.envelope && permittedChildren.contains c.name && c.installed &&
    (signatures.lookup c.name).any (fun ps => accepted ps c.args) && c.domain

def preflight (cs : List Child) :=
  if decide (1 ≤ cs.length ∧ cs.length ≤ 20) && cs.all childOK then cs else []

end Runtime.Keywords
"""
    )


def mutations(work, lean, generated):
    reject_mutations(
        work,
        lean,
        "Keywords",
        "Formals",
        generated,
        [
            ("xs.lookup p.key", 'xs.lookup "wrong"', "selectExact"),
            ("xs.all (fun x =>", "xs.any (fun x =>", "acceptedExact"),
            ("ps.map (fun p => (p.key,", 'ps.map (fun p => ("wrong",', "bindingExact"),
            ("lo.all (fun a =>", "lo.any (fun a =>", "integerShape"),
            ("cs.all childOK", "cs.any childOK", "badChildStopsAll"),
            ("cs.length ≤ 20", "cs.length ≤ 21", "preflightExact"),
            (
                'def spec_ack_runtime_result : List Param := [⟨"receipt_id", .integer (some (1))',
                'def spec_ack_runtime_result : List Param := [⟨"receipt_id", .integer (some (0))',
                "ackOneValue",
            ),
        ],
    )
