from __future__ import annotations
import asyncio, logging, uuid

from civ_mcp import tuner_client
from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.submission import enter_untracked_send

log = logging.getLogger(__name__)


class LuaError(Exception): pass
class LuaStateUnavailable(ConnectionError): pass


class GameConnection:
    def __init__(self, host: str = "127.0.0.1", port: int = 4318):
        self.host, self.port = host, port
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self.lua_states: dict[int, str] = {}
        self.gamecore_index: int | None = None
        self.ingame_index: int | None = None
        self.send_attempts = 0
        self.controller_epoch: int | None = None
        self._wire_sequence = 0

    @property
    def is_connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def connect(self) -> None:
        try:
            self._reader, self._writer = await tuner_client.connect(self.host, self.port)
            app_identity, raw_states = await tuner_client.handshake(self._reader, self._writer)
            self.lua_states, self.gamecore_index, self.ingame_index = {}, None, None
            i = 0
            while i + 1 < len(raw_states):
                try: index = int(raw_states[i])
                except ValueError: i += 1; continue
                name, i = raw_states[i + 1], i + 2
                if (prev := self.lua_states.get(index)) is not None and prev != name:
                    raise ConnectionError(f"conflicting Lua context names for index {index}: {prev!r}, {name!r}")
                self.lua_states[index] = name
                if name == "GameCore_Tuner":
                    if self.gamecore_index not in (None, index):
                        raise ConnectionError("ambiguous GameCore_Tuner context")
                    self.gamecore_index = index
                if name == "InGame":
                    if self.ingame_index not in (None, index):
                        raise ConnectionError("ambiguous InGame context")
                    self.ingame_index = index
            log.info("Connected: %s, GameCore=%s, InGame=%s", app_identity, self.gamecore_index, self.ingame_index)
        except (OSError, asyncio.IncompleteReadError) as exc:
            await self.disconnect()
            raise ConnectionError(
                f"Cannot connect to Civ 6 at {self.host}:{self.port}: {exc}. "
                "FireTuner did not submit a game command during connection setup. "
                "Make sure Civ 6 is running with EnableTuner enabled. "
                "A world change can temporarily remove the tuner port. Keep the current controller, "
                "inspect civ6 tuner status, and retry a read after loading finishes. "
                "If a different controller already owns the game connection, use its session. "
                "At the native main menu use save load with a verified save to resume a game."
            ) from exc

        except asyncio.CancelledError:
            await self.disconnect()
            raise

    async def disconnect(self) -> None:
        writer = self._writer
        self._writer = self._reader = self.gamecore_index = self.ingame_index = None
        self.lua_states = {}
        if writer and not writer.is_closing():
            writer.close()
            try: await writer.wait_closed()
            except OSError: pass

    async def ensure_connected(self) -> None:
        if not self.is_connected:
            log.info("Connecting to Civ 6...")
            await self.connect()

    async def reconnect(self) -> None:
        await self.disconnect()
        await self.connect()

    async def rediscover_states(self, timeout: float = 5.0) -> None:
        async with asyncio.timeout(timeout), self._lock:
            try: await self.reconnect()
            except (OSError, LuaError, asyncio.IncompleteReadError, asyncio.CancelledError):
                await self.disconnect(); raise

    async def _ensure_game_states(self) -> None:
        await self.ensure_connected()
        if self.gamecore_index is None or self.ingame_index is None:
            log.info("Game states not found, reconnecting to re-discover...")
            await self.reconnect()
        if self.gamecore_index is None or self.ingame_index is None:
            raise ConnectionError("GameCore_Tuner/InGame states not found. Make sure a game is in progress (not at the main menu).")

    async def execute_read(self, lua_code: str, timeout: float = 5.0) -> list[str]:
        return await self._execute_and_collect("GameCore_Tuner", lua_code, timeout)

    async def execute_write(self, lua_code: str, timeout: float = 5.0) -> list[str]:
        return await self._execute_and_collect("InGame", lua_code, timeout)

    async def execute_in_state(self, state_index: int, lua_code: str, timeout: float = 5.0) -> list[str]:
        return await self._execute_and_collect(state_index, lua_code, timeout)

    async def execute_in_named_state(self, name: str, lua_code: str, timeout: float = 5.0) -> list[str]:
        return await self._execute_and_collect(name, lua_code, timeout)

    async def _execute_and_collect(self, state_index: int | str, lua_code: str, timeout: float) -> list[str]:
        async with self._lock:
            try:
                await self.ensure_connected()
                if isinstance(state_index, str):
                    if state_index in ("GameCore_Tuner", "InGame"):
                        await self._ensure_game_states()
                        index = self.gamecore_index if state_index == "GameCore_Tuner" else self.ingame_index
                    else:
                        indexes = [idx for idx, n in self.lua_states.items() if n == state_index]
                        if not indexes:
                            await self.reconnect()
                            indexes = [idx for idx, n in self.lua_states.items() if n == state_index]
                        if len(indexes) != 1:
                            raise LuaStateUnavailable(f"Exact native context {state_index} unavailable or ambiguous; no command submitted")
                        index = indexes[0]
                else:
                    index = state_index
                return await self._locked_execute(index, lua_code, timeout)
            except (OSError, LuaError, asyncio.IncompleteReadError, asyncio.CancelledError):
                await self.disconnect(); raise

    async def _locked_execute(self, state_index: int, lua_code: str, timeout: float) -> list[str]:
        assert self._reader is not None and self._writer is not None
        if self.controller_epoch is None:
            token = uuid.uuid4().hex
        else:
            self._wire_sequence += 1
            if self._wire_sequence >= 2**64:
                raise LuaError("FireTuner request sequence exhausted")
            token = f"D{self.controller_epoch:016x}{self._wire_sequence:016x}"
        prefix = f"CIVMCP|{token}|"
        output_prefix, completion = prefix + "OUT|", prefix + "END"
        wrapped = (f'do\nlocal native_print = print\nlocal function print(...)\n'
                   f'    local values = {{}}\n    for i = 1, select("#", ...) do values[i] = tostring(select(i, ...)) end\n'
                   f'    native_print("{output_prefix}" .. table.concat(values, "\\t"))\nend\n'
                   f'(function()\n{lua_code}\nend)()\nnative_print("{completion}")\nend')
        lines: list[str] = []
        try:
            async with asyncio.timeout(timeout):
                enter_untracked_send()
                self.send_attempts += 1
                await tuner_client.send_message(self._writer, tuner_client.TAG_COMMAND, f"CMD:{state_index}:{wrapped}")
                while True:
                    msg = await tuner_client.recv_message(self._reader)
                    if msg.payload.startswith("ERR:"): raise LuaError(msg.payload)
                    text = _parse_output(msg.payload)
                    if text == completion: return lines
                    if text is not None and text.startswith(output_prefix):
                        if (val := text[len(output_prefix):]) != SENTINEL: lines.append(val)
        except TimeoutError as exc:
            raise TimeoutError(f"Incomplete response from Civ 6 within {timeout:.1f}s (Lua state {state_index}); command outcome is unknown.") from exc


def _parse_output(payload: str) -> str | None:
    if not payload.startswith("O"): return None
    # A token anywhere before the first separator belongs to the body.
    # Treating the apparent label as context could promote a stale line's
    # quoted END or OUT to a response. Completion must match exactly.
    body = payload[1:].lstrip("\x00")
    label, sep, value = body.partition(": ")
    return value if sep and "CIVMCP|" not in label else body
