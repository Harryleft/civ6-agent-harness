from __future__ import annotations
import asyncio, struct, sys
from dataclasses import dataclass

HEADER_FMT = "<Ii"
HEADER_SIZE = struct.calcsize(HEADER_FMT)
TAG_HANDSHAKE, TAG_COMMAND, TAG_HELP = 4, 3, 1
DEFAULT_HOST, DEFAULT_PORT = "127.0.0.1", 4318


@dataclass
class Message:
    tag: int
    payload: str


async def send_message(writer: asyncio.StreamWriter, tag: int, payload: str) -> None:
    data = payload.encode("utf-8") + b"\x00"
    writer.write(struct.pack(HEADER_FMT, len(data), tag) + data)
    await writer.drain()


async def recv_message(reader: asyncio.StreamReader) -> Message:
    return await _recv_body(reader, await reader.readexactly(HEADER_SIZE))


async def _recv_body(reader: asyncio.StreamReader, header: bytes) -> Message:
    length, tag = struct.unpack(HEADER_FMT, header)
    if length > 16 * 1024 * 1024:
        raise ConnectionError("Invalid FireTuner frame length")
    data = await reader.readexactly(length)
    try:
        payload = data.removesuffix(b"\x00").decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConnectionError("Invalid UTF-8 in FireTuner frame") from exc
    return Message(tag=tag, payload=payload)


async def recv_message_timeout(reader: asyncio.StreamReader, timeout: float = 2.0) -> Message | None:
    first = b""
    try:
        async with asyncio.timeout(timeout):
            first = await reader.readexactly(1)
            return await _recv_body(reader, first + await reader.readexactly(HEADER_SIZE - 1))
    except TimeoutError as exc:
        if first:
            raise ConnectionError("FireTuner reply timed out inside a frame; close this connection before retrying.") from exc
        return None


async def drain_messages(reader: asyncio.StreamReader, timeout: float = 0.5) -> list[Message]:
    messages = []
    while (msg := await recv_message_timeout(reader, timeout=timeout)) is not None:
        messages.append(msg)
    return messages


async def connect(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 5.0) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)


async def handshake(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> tuple[str, list[str]]:
    try: await drain_messages(reader, timeout=0.3)
    except ConnectionError as exc:
        raise ConnectionError(f"FireTuner startup frame incomplete: {exc} No game command was sent.") from exc
    await send_message(writer, TAG_HANDSHAKE, "APP:")
    if (app_msg := await recv_message_timeout(reader, timeout=5.0)) is None:
        raise ConnectionError("FireTuner APP handshake timed out")
    await send_message(writer, TAG_HANDSHAKE, "LSQ:")
    if (lsq_msg := await recv_message_timeout(reader, timeout=5.0)) is None:
        raise ConnectionError("FireTuner LSQ handshake timed out")
    raw = lsq_msg.payload
    lua_states = [s.strip() for s in raw.split("\x00") if s.strip()]
    if len(lua_states) <= 1 and "\n" in raw:
        lua_states = [s.strip() for s in raw.split("\n") if s.strip()]
    return app_msg.payload, lua_states


async def execute_lua(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, state_index: int, code: str, timeout: float = 5.0) -> str | None:
    await send_message(writer, TAG_COMMAND, f"CMD:{state_index}:{code}")
    msg = await recv_message_timeout(reader, timeout=timeout)
    return msg.payload if msg else None


async def interactive_repl(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, lua_states: list[str]) -> None:
    state_index = 0
    print(f"\nUsing Lua state {state_index}. Type 'states' to list, 'use N' to switch, 'quit' to exit.\n")
    while True:
        try: line = (await asyncio.get_running_loop().run_in_executor(None, lambda: input(f"[{state_index}]> "))).strip()
        except (EOFError, KeyboardInterrupt): break
        if not line: continue
        if line == "quit": break
        if line == "states":
            for i, s in enumerate(lua_states): print(f"  {i}: {s}")
            continue
        if line.startswith("use "):
            try: state_index = int(line.split()[1]); print(f"Switched to state {state_index}")
            except (ValueError, IndexError): print("Usage: use <number>")
            continue
        print(await execute_lua(reader, writer, state_index, line) or "(no response)")
        for msg in await drain_messages(reader, timeout=0.3): print(msg.payload)


async def main() -> None:
    host, port = (sys.argv[1] if len(sys.argv) > 1 else DEFAULT_HOST), (int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_PORT)
    print(f"Connecting to Civ 6 tuner at {host}:{port}...")
    try: reader, writer = await connect(host, port)
    except ConnectionRefusedError: print("Connection refused. Is Civ 6 running with EnableTuner=1?"); sys.exit(1)
    except OSError as e: print(f"Connection failed: {e}"); sys.exit(1)
    print("Connected! Performing handshake...\n")
    app_identity, lua_states = await handshake(reader, writer)
    print(f"Game: {app_identity}\nLua states ({len(lua_states)}):")
    for i, state in enumerate(lua_states): print(f"  {i}: {state}")
    await interactive_repl(reader, writer, lua_states)
    writer.close(); await writer.wait_closed(); print("\nDisconnected.")


if __name__ == "__main__":
    asyncio.run(main())
