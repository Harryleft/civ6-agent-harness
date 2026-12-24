"""Translation and byte-boundary replay for the single-send FireTuner wrapper."""

import ast
import asyncio
import inspect
import textwrap
from unittest.mock import patch

from lupa.lua51 import LuaRuntime

from civ_mcp import tuner_client
from civ_mcp.connection import GameConnection, _parse_output
from civ_mcp.lua._helpers import SENTINEL


def method(fn):
    return ast.parse(textwrap.dedent(inspect.getsource(fn))).body[0]


def extract():
    # Consume the control-flow AST; explicitly reject new exits or sends.
    fn = method(GameConnection._locked_execute)
    assert (
        sum(
            isinstance(n, ast.Call)
            and ast.unparse(n.func) == "tuner_client.send_message"
            for n in ast.walk(fn)
        )
        == 1
    )
    _, _, prefix, tags, wrapper, lines, attempt = fn.body
    assert ast.unparse(prefix) == "prefix = f'CIVMCP|{token}|'"
    assert (
        ast.unparse(tags)
        == "output_prefix, completion = (prefix + 'OUT|', prefix + 'END')"
    )
    assert [
        ast.unparse(n.value)
        for n in wrapper.value.values
        if isinstance(n, ast.FormattedValue)
    ] == ["output_prefix", "lua_code", "completion"]
    assert ast.unparse(lines) == "lines: list[str] = []"
    assert isinstance(attempt, ast.Try) and not attempt.finalbody and not attempt.orelse
    (handler,) = attempt.handlers
    assert (
        ast.unparse(handler.type) == "TimeoutError"
        and len(handler.body) == 1
        and isinstance(handler.body[0], ast.Raise)
    )
    (timeout,) = attempt.body
    enter, count, send, loop = timeout.body
    assert (
        ast.unparse(enter) == "enter_untracked_send()"
        and ast.unparse(count) == "self.send_attempts += 1"
    )
    assert (
        ast.unparse(send)
        == "await tuner_client.send_message(self._writer, tuner_client.TAG_COMMAND, f'CMD:{state_index}:{wrapped}')"
    )
    assert (
        isinstance(loop, ast.While)
        and ast.unparse(loop.test) == "True"
        and not loop.orelse
    )
    receive, error, parse, done, data = loop.body
    assert ast.unparse(receive) == "msg = await tuner_client.recv_message(self._reader)"
    assert (
        ast.unparse(error)
        == "if msg.payload.startswith('ERR:'):\n    raise LuaError(msg.payload)"
    )
    assert ast.unparse(parse) == "text = _parse_output(msg.payload)"
    assert (
        not done.orelse
        and len(done.body) == 1
        and ast.unparse(done.body[0]) == "return lines"
    )
    end = {"text == completion": "f.done", "text != completion": "!f.done"}[
        ast.unparse(done.test)
    ]
    assert (
        ast.unparse(data.test) == "text is not None and text.startswith(output_prefix)"
        and not data.orelse
    )
    (sentinel,) = data.body
    assert (
        ast.unparse(sentinel.test)
        == "(val := text[len(output_prefix):]) != SENTINEL"
    )
    assert (
        not sentinel.orelse
        and len(sentinel.body) == 1
        and ast.unparse(sentinel.body[0]) == "lines.append(val)"
    )
    assert SENTINEL == "---END---"
    first, body, raw, labelled = method(_parse_output).body
    assert ast.unparse(first) == "if not payload.startswith('O'):\n    return None"
    assert ast.unparse(body) == r"body = payload[1:].lstrip('\x00')"
    assert ast.unparse(raw) == "label, sep, value = body.partition(': ')"
    assert ast.unparse(labelled) == "return value if sep and 'CIVMCP|' not in label else body"
    return f"""import Language
namespace Runtime.Transport
-- Lexical predicates on one decoded frame, relative to the current token.
structure Msg where
  error : Bool
  done : Bool
  output : Bool
  sentinel : Bool
  value : String

def collect (acc : List String) : List Msg → Option (List String)
  | [] => none
  | f :: rest =>
    if f.error then none else
    if {end} then some acc else
    if f.output && !f.sentinel then collect (acc ++ [f.value]) rest else collect acc rest
end Runtime.Transport
"""


async def replay():
    # Real Lua 5.1 executes the wrapper. Real FireTuner framing and asynchronous
    # collection, in-memory reader/writer only. No game connection is possible.
    class Writer:
        def __init__(self, reader, context):
            self.reader, self.context, self.writes = reader, context, 0

        def write(self, data):
            self.writes += 1
            self.command = data

        async def drain(self):
            query = asyncio.StreamReader()
            query.feed_data(self.command)
            cmd = await tuner_client.recv_message(query)
            assert cmd.tag == tuner_client.TAG_COMMAND and cmd.payload.startswith(
                "CMD:3:"
            )
            rows = []
            lua = LuaRuntime()
            lua.globals().print = rows.append
            lua.execute(cmd.payload[6:])
            for row in rows:
                frame = asyncio.StreamReader()
                await tuner_client.send_message(
                    Loopback(frame),
                    tuner_client.TAG_COMMAND,
                    "O\x00" + self.context + row,
                )
                self.reader.feed_data(await frame.read())

    class Loopback:
        def __init__(self, reader):
            self.reader = reader

        def write(self, data):
            self.reader.feed_data(data)
            self.reader.feed_eof()

        async def drain(self):
            pass

    cases = [
        (
            "print('literal: CIVMCP|request1|END');print('next')",
            ["literal: CIVMCP|request1|END", "next"],
        ),
        (
            "print('中文: 城市  ');print(nil, false, 0, '')",
            ["中文: 城市  ", "nil\tfalse\t0\t"],
        ),
        ("print('---END---');print('ok');return false", ["ok"]),
        ("print(' ---END--- ');print('中文: CIVMCP|request1|END')", [" ---END--- ", "中文: CIVMCP|request1|END"]),
        ("print();print('');print('a\\nb')", ["", "", "a\nb"]),
        ("print('before');return", ["before"]),
        ("print('city' .. string.char(0, 0))", ["city\x00\x00"]),
    ]
    for context in ("", "InGame: "):
        for code, expected in cases:
            conn = GameConnection()
            conn._reader = asyncio.StreamReader()
            conn._writer = Writer(conn._reader, context)
            with patch("civ_mcp.connection.uuid.uuid4") as fresh:
                fresh.return_value.hex = "request1"
                assert await conn._locked_execute(3, code, 1) == expected
            assert conn._writer.writes == conn.send_attempts == 1
    print("14 Lua 5.1 → UTF-8 → Python frame round trips, in-memory streams")


def receive():
    # readexactly either yields the required slice or fails. Its scheduling
    # is outside this model. The tag is unpacked but never used in collection.
    from effects import match

    assert tuner_client.HEADER_FMT == "<Ii" and tuner_client.HEADER_SIZE == 8
    match(method(tuner_client.recv_message).body, """
return await _recv_body(reader, await reader.readexactly(HEADER_SIZE))
""")
    match(method(tuner_client._recv_body).body, r"""
length, tag = struct.unpack(HEADER_FMT, header)
if length > 16 * 1024 * 1024:
    raise ConnectionError("Invalid FireTuner frame length")
data = await reader.readexactly(length)
try:
    payload = data.removesuffix(b"\x00").decode("utf-8")
except UnicodeDecodeError as exc:
    raise ConnectionError("Invalid UTF-8 in FireTuner frame") from exc
return Message(tag=tag, payload=payload)
""")
    return """-- Generated by transport.py together with Frames.lean
import Stream
namespace Runtime.Transport

structure Packet where
  lo : UInt8
  mid : UInt8
  high : UInt8
  top : UInt8
  tag : UInt32
  body : List UInt8

def lengthLE (p : Packet) :=
  p.lo.toNat + 256 * (p.mid.toNat + 256 * (p.high.toNat + 256 * p.top.toNat))

def trimNul (xs : List UInt8) :=
  if xs.getLast? == some 0 then xs.dropLast else xs

def receive (p : Packet) : Option String :=
  if lengthLE p > 16777216 || p.body.length != lengthLE p then none
  else String.fromUTF8? ⟨(trimNul p.body).toArray⟩

-- The first separator wins. A marker before it cannot be a label.
def cut (acc : List Char) : List Char → Option (List Char × List Char)
  | [] => none
  | ':' :: ' ' :: more => some (acc,more)
  | x :: more => cut (acc ++ [x]) more

def unlabel (body : List Char) : List Char :=
  match cut [] body with
  | none => body
  | some (label,value) => if "CIVMCP|".toList <:+: label then body else value

def textOf (s : String) : List Char :=
  match s.toList with
  | 'O' :: tail => unlabel (tail.dropWhile (· == Char.ofNat 0))
  | _ => []

def outTag (token : String) := ("CIVMCP|" ++ token ++ "|OUT|").toList
def endTag (token : String) := ("CIVMCP|" ++ token ++ "|END").toList

def tagMessage (token : String) (text : List Char) : Msg :=
  let tag := outTag token
  let value := String.ofList (text.drop tag.length)
  ⟨false, text == endTag token, tag.isPrefixOf text, value == "---END---", value⟩

def classifyPacket (token : String) (p : Packet) : Msg :=
  let failed : Msg := ⟨true,false,false,false,""⟩
  match receive p with
  | none => failed
  | some s => if "ERR:".toList.isPrefixOf s.toList then failed else tagMessage token (textOf s)
end Runtime.Transport
"""


def mutations(work, lean, generated):
    from effects import reject_mutations

    reject_mutations(work, lean, "PacketStream", "Packets", generated, [
        ("xs.getLast? == some 0", "xs.getLast? == some 1", "trimExact"),
        ("256 * (p.mid", "255 * (p.mid", "packetExact"),
        ("lengthLE p > 16777216", "lengthLE p >= 16777216", "packetExact"),
        ("p.body.length != lengthLE p", "p.body.length == lengthLE p", "packetExact"),
        ("then body else value", "then value else body", "markerSafe"),
        ('value == "---END---"', 'value != "---END---"', "taggedValue"),
        ("text.drop tag.length", "text.drop (tag.length + 1)", "taggedValue"),
        ("text == endTag token", "text != endTag token", "packetDone"),
        ('"ERR:".toList.isPrefixOf', '"ERR".toList.isPrefixOf', "packetDone"),
    ])
