"""Compare the executable Lean decoder with the application's actual Python decoder."""
from itertools import product
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys

from civ_mcp._runtime_helpers import loads_strict


def codepoints(s):
    return ",".join(str(ord(c)) for c in s)


def represent(value):
    if value is None:
        return "n"
    if type(value) is bool:
        return "t" if value else "f"
    if type(value) is int:
        return "i" + str(value)
    if type(value) is float:
        return "d" + str(int.from_bytes(struct.pack(">d", value)))
    if type(value) is str:
        return "s(" + codepoints(value) + ")"
    if type(value) is list:
        return "[" + "".join(represent(v) + ";" for v in value) + "]"
    assert type(value) is dict
    return "{" + "".join(codepoints(k) + ":" + represent(v) + ";" for k, v in value.items()) + "}"


def corpus(examples):
    for index, (entry, args, *_) in enumerate(json.loads(examples)):
        yield json.dumps({"jsonrpc": "2.0", "id": index, "method": "tools/call",
                          "params": {"name": entry.partition("/")[0], "arguments": args}}) + "\n"
    yield from [
        "", " \r\n\t", "\ufeff1", "null ", "true false", "false", " True", "NaN", "Infinity",
        "-Infinity", "{}", "[1,]", "[,1]", "{1:2}", '{"a":1,}', '{"a" "b"}', "[[]{}]", "1[]",
        r'{"a":[{"b":2,"\u0062":3}]}', r'{"🎲":1,"\ud83c\udfb2":2}', r'"\u0000"',
        r'"\udfff"', r'"\ud800\u0000"', r'"\ud800\ud800"', r'"\uD800\uDC00"', r'"\udbff\udfff"',
        r'"\uDG00"', r'"\\ud800"', r'"\u00"', r'"\u"', r'"\uD800"','"游戏 🎲"',
        r'{"id":-0.0,"k":[null,true,false,-1234,1e-3,"a\/b"]}', "1e1000000", "-1e-1000000",
        "2.2250738585072014e-308", "1.7976931348623157e308", "1.7976931348623159e308",
        "4.9406564584124654e-324", "2.4703282292062327e-324", "2.4703282292062328e-324",
        "9007199254740993.0", "-9007199254740995.0", "[" * 90 + "true" + "]" * 90,
    ]
    cap = sys.get_int_max_str_digits()
    if 0 < cap < 10000:
        yield "7" * cap
        yield "7" * (cap+1)
    for i in range(128):
        yield '"' + chr(i) + '"'
        yield '"\\' + chr(i) + '"'
    for parts in product(("", "+", "-"), ("0", "1", "01", "", "32"), ("", ".", ".4", ".00"),
                         ("", "e", "E1", "e-1", "e+0", "e+-2", "e01")):
        yield "".join(parts)
    rng = random.Random(4121)
    for _ in range(1500):
        yield f"{rng.randrange(-10**30, 10**30)}e{rng.randrange(-370, 300)}"
    for text in ('{"id":1,"a":[true,null,{"x":"🎲"}]}', r'["\uD800\uDC00",1.2e+7]'):
        for i in range(len(text)):
            yield text[:i]
            for ch in ' \n,:"[]{}':
                yield text[:i] + ch + text[i+1:]


def replay(work, lean, examples):
    cases = list(dict.fromkeys(corpus(examples)))
    runner = Path(__file__).with_name("JsonReplay.lean")
    run = subprocess.run([lean, "-DwarningAsError=true", "--run", runner, str(sys.get_int_max_str_digits())],
                         env={**os.environ, "LEAN_PATH": str(work)}, text=True,
                         input="".join(codepoints(x) + "\n" for x in cases), capture_output=True)
    if run.returncode:
        raise RuntimeError((run.stdout + run.stderr)[-1500:])
    accepted = 0
    for s, result in zip(cases, run.stdout.splitlines(), strict=True):
        try:
            value = loads_strict(s)
        except ValueError:
            expected = "-"
        else:
            expected = represent(value)
            accepted += 1
        if result != expected:
            raise AssertionError((s[:160], expected[:160], result[:160]))
    print(f"JSON Lean/Python: {len(cases)} texts, {accepted} accepted, {len(cases)-accepted} rejected")


def entry_replay(work, lean, examples):
    """Exercise public tool names and selectors. Never send internal variant labels as MCP names."""
    packets = []
    expected = []
    for i, (entry, args, _, _) in enumerate(json.loads(examples)):
        tool = entry.partition("/")[0]
        params = {"name": tool, "arguments": args}
        frame = {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": params}
        packets.append(frame)
        expected.append(entry)
        packets.append(frame | {"params": params | {"arguments": args | {"extra_for_check": 1}}})
        expected.append("-")
        if entry != tool:
            packets.append(frame | {"params": params | {"name": entry}})
            expected.append("-")
    runner = Path(__file__).with_name("EntryReplay.lean")
    run = subprocess.run([lean, "-DwarningAsError=true", "--run", runner, str(sys.get_int_max_str_digits())],
                         env={**os.environ, "LEAN_PATH": str(work)}, text=True,
                         input="".join(json.dumps(f) + "\n" for f in packets), capture_output=True)
    if run.returncode:
        raise RuntimeError((run.stdout + run.stderr)[-1500:])
    for frame, want, got in zip(packets, expected, run.stdout.splitlines(), strict=True):
        if want != got:
            raise AssertionError((frame, want, got))
    from check import reviewed_entries
    entries = set(expected) - {"-"}
    assert entries == reviewed_entries()
    print("Lean public route replay:", len(entries), "entries,", len(expected) - expected.count("-"), "selected,",
          expected.count("-"), "rejected")
