"""Fault cases from the Civ6 runtime and legacy test-entry audit."""

import asyncio
import json
from pathlib import Path
import runpy
import sys

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import cli, lua as lq, tuner_client
from civ_api import GameConnection
from civ_api import GameState
from civ_api import observe_end_turn_blocking
from test_action_confirmation import Engine, no_dismiss
from city_fixtures import city_row, frame as city_frame
from test_end_turn import FakeGameState, clock
from test_notification_details import NotificationConn
from test_p1_recovery import command, debug
from test_tuner_client import frame


ROOT = Path(__file__).resolve().parents[1]
CITY = city_row(42, "Capital")
INVALID_CITY = city_row(43, "Invalid")
INVALID_CITY[6] = "nan"
EMPTY_CITIES = city_frame([["CITY_COUNT", 0]])


class Replies:
    is_connected = True

    def __init__(self, *replies):
        self.replies = iter(replies)

    async def execute_write(self, query):
        assert "GAMEPLAY_FINAL" in query and query.endswith(lq.build_cities_query())
        return next(self.replies)

    async def execute_in_named_state(self, name, query):
        assert name == "InGame" and "PUBLIC_REPORT|" in query
        return next(self.replies)


@pytest.mark.parametrize("reply,status,ids", [
    ([], "unknown", []),
    (city_frame([["CITY", 123, "Capital", 10, 20]]), "unknown", []),
    (city_frame([CITY, ["CITY", 123, "New city", 10, 20], ["CITY_COUNT", 2]]), "partial", [42]),
    (city_frame([CITY, INVALID_CITY, ["CITY_COUNT", 2]]), "partial", [42]),
    (city_frame([CITY, ["CITY_COUNT", 2]]), "partial", [42]),
])
def test_city_list_retries_a_partial_read_without_certifying_absence(tmp_path, reply, status, ids):
    async def scenario():
        session, events = debug(GameState(Replies(reply, EMPTY_CITIES)), tmp_path / "evidence")
        await session.start()
        incomplete = await command(session, events, "city list")
        assert incomplete["disposition"]["submitted"] is False
        assert incomplete["disposition"]["status"] == status
        answer = incomplete["result"]["structuredContent"]["outcome"]["data"]
        assert answer["observed_city_ids"] == ids
        assert "No cities." not in incomplete["result"]["content"][0]["text"]
        assert ("Capital" in incomplete["result"]["content"][0]["text"]) is bool(ids)
        empty = await command(session, events, incomplete["disposition"]["next_command"])
        assert empty["result"]["content"][0]["text"] == "No cities."
    asyncio.run(scenario())


def test_partial_city_list_keeps_the_receipt_it_just_confirmed(tmp_path):
    class CityEngine(Engine):
        is_connected = True

        async def execute_write(self, source):
            if source.endswith(lq.build_cities_query()):
                return city_frame([CITY, ["CITY_COUNT", 2]])
            return await super().execute_write(source)

    engine = CityEngine(writes=[["OK:MOVING_TO|22,9|from:22,11"]],
                        reads=[ConnectionError("first read lost"), ["POS|22|9|moves:1|busy:false"]])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss

    async def scenario():
        session, events = debug(state, tmp_path / "evidence")
        await session.start()
        original = await command(session, events, "unit move 0 22 9")
        request_id = original["result"]["structuredContent"]["outcome"]["data"]["request_id"]
        result = await command(session, events, "city list")
        assert result["disposition"]["status"] == "partial" and result["disposition"]["submitted"] is False
        receipt = result["result"]["structuredContent"]["outcome"]["data"]["action_confirmation"]
        assert receipt["status"] == "confirmed" and receipt["data"]["submitted"] is True
        assert receipt["data"]["request_id"] == request_id
        assert len(engine.submissions) == 1
        assert not (await command(session, events, "pending"))["runtime"]["has_pending"]
    asyncio.run(scenario())


def valid_report(**overrides):
    return {"schema_version": 1, "status": "ready", "unknown_fields": [],
            "identity": {"civilization": "CIVILIZATION_SUMERIA", "player_id": 0, "turn": 12, "seed": 1},
            "data": {"gold": {"balance": 0}, "science_per_turn": 0, "culture_per_turn": 0,
                     "faith": {"balance": 0}, "favor": {"balance": 0}, "envoys_available": 0}, **overrides}


@pytest.mark.parametrize("rows", [
    [], ["PUBLIC_REPORT|[]"], ["PUBLIC_REPORT|{}"], ["PUBLIC_REPORT|{broken"],
    ["PUBLIC_REPORT|" + json.dumps(valid_report(data={"science_per_turn": 0}))],
    ["PUBLIC_REPORT|" + json.dumps(valid_report(data={"gold": {"balance": 0}}))],
    ["PUBLIC_REPORT|" + json.dumps(valid_report(unexpected=float("nan")))],
])
def test_public_report_bad_envelope_gives_an_executable_read_retry(tmp_path, rows):
    async def scenario():
        good = ["PUBLIC_REPORT|" + json.dumps(valid_report())]
        session, events = debug(GameState(Replies(rows, good)), tmp_path / "evidence")
        await session.start()
        invalid = await command(session, events, "empire show")
        assert invalid["disposition"]["submitted"] is False
        assert invalid["disposition"]["status"] == "unknown"
        assert invalid["protocol_is_error"] is False
        data = invalid["result"]["structuredContent"]["outcome"]["data"]
        assert data["section"] == "empire" and data["error"]
        recovered = await command(session, events, invalid["disposition"]["next_command"])
        assert recovered["disposition"]["status"] == "ready"
        assert recovered["result"]["structuredContent"]["outcome"]["data"]["data"]["gold"]["balance"] == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("native,expected_complete,known", [
    ("{}", True, []), ("nil", False, []), ("{17}", False, []),
    ("{17, 18}", False, [("ENDTURN_BLOCKING_PRODUCTION", "Choose production")]),
    ("{[2] = 18}", False, []),
])
def test_native_blockers_distinguish_empty_and_missing_entries(native, expected_complete, known, clock):
    vm = LuaRuntime()
    rows = []
    vm.globals().print = rows.append
    vm.execute(f"""
Game = {{GetLocalPlayer = function() return 0 end}}
EndTurnBlockingTypes = {{NO_ENDTURN_BLOCKING = 0, ENDTURN_BLOCKING_PRODUCTION = 7}}
NotificationManager = {{
    GetList = function() return {native} end,
    Find = function(_, id)
        if id == 18 then
            return {{IsDismissed = function() return false end,
                     GetEndTurnBlocking = function() return 7 end,
                     GetMessage = function() return "Choose production" end}}
        end
    end
}}
""")
    vm.execute(lq.build_end_turn_blocking_query())
    assert rows.pop() == lq.SENTINEL
    observation = observe_end_turn_blocking(rows)
    assert observation.complete is expected_complete and observation.value == known
    if expected_complete:
        assert rows == ["NONE"]
    else:
        fake = FakeGameState()
        fake.conn.blocking = rows
        refused = asyncio.run(fake.end_turn())
        assert refused.outcome["data"]["submitted"] is False
        assert refused.outcome["data"]["next_command"] == "turn status"
        assert [(row["type"], row["message"]) for row in refused.outcome["data"]["blockers"]] == known
        assert fake.conn.requests == []


def test_notification_list_nil_remains_unknown_at_the_named_cli(tmp_path):
    class Connection(NotificationConn):
        is_connected = True

        async def execute_write(self, source):
            rows = await super().execute_write(source)
            return [row for row in rows if row != lq.SENTINEL]

    connection = Connection()
    connection.lua.execute("NotificationManager.GetList = function() return nil end")

    async def scenario():
        session, events = debug(GameState(connection), tmp_path / "evidence")
        await session.start()
        unavailable = await command(session, events, "notifications show")
        assert unavailable["disposition"]["status"] == "unknown"
        assert unavailable["disposition"]["submitted"] is False
        connection.lua.execute("NotificationManager.GetList = function() return {} end")
        empty = await command(session, events, unavailable["disposition"]["next_command"])
        assert empty["disposition"]["status"] == "observed"
        assert "No active notifications" in empty["result"]["content"][0]["text"]
    asyncio.run(scenario())


class Writer:
    def __init__(self):
        self.closed = False
        self.sent = []

    def is_closing(self):
        return self.closed

    def close(self):
        self.closed = True

    async def wait_closed(self):
        pass

    def write(self, data):
        self.sent.append(data)

    async def drain(self):
        pass


@pytest.mark.parametrize("split_at", [1, tuner_client.HEADER_SIZE, tuner_client.HEADER_SIZE + 1])
def test_startup_partial_frame_closes_connection_before_app_or_game_commands(monkeypatch, split_at):
    async def scenario():
        body = frame(tuner_client.TAG_HANDSHAKE, "文明")
        reader, writer = asyncio.StreamReader(), Writer()
        reader.feed_data(body[:split_at])

        async def fake_connect(host, port):
            return reader, writer

        monkeypatch.setattr(tuner_client, "connect", fake_connect)
        conn = GameConnection()
        with pytest.raises(ConnectionError, match="startup frame incomplete.*No game command was sent"):
            await conn.connect()
        reader.feed_data(body[split_at:])
        assert writer.closed and not writer.sent and not conn.is_connected
    asyncio.run(scenario())


@pytest.mark.parametrize("name", ["test_queries.py", "test_game_state.py"])
def test_legacy_state_script_imports_without_io_and_delegates_explicitly(monkeypatch, name):
    called = []

    def verify(argv):
        called.append(argv)
        return 2

    monkeypatch.setattr(cli, "main", verify)
    path = ROOT / "scripts" / name
    monkeypatch.setattr(sys, "argv", [str(path), "--expect-turn", "50"])
    runpy.run_path(str(path))
    assert called == []
    with pytest.raises(SystemExit) as exit_status:
        runpy.run_path(str(path), run_name="__main__")
    assert exit_status.value.code == 2 and called == [["verify", "state", "--expect-turn", "50"]]


def test_legacy_connection_diagnostic_names_lsq_failure_and_closes(monkeypatch, capsys):
    diagnose = runpy.run_path(str(ROOT / "scripts" / "test_connection.py"))
    check = diagnose["check_connection"]
    writer = Writer()

    async def connect(host, port):
        return None, writer

    async def lost_lsq(reader, stream):
        raise ConnectionError("FireTuner LSQ handshake timed out")

    monkeypatch.setitem(check.__globals__, "connect", connect)
    monkeypatch.setitem(check.__globals__, "handshake", lost_lsq)
    assert asyncio.run(check("127.0.0.1", 4318)) == 1
    assert writer.closed and writer.sent == []
    assert "LSQ handshake timed out" in capsys.readouterr().err
