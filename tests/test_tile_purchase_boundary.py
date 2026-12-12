"""Regressions at the transport and SQLite boundaries of a tile purchase."""
import asyncio
from unittest.mock import AsyncMock, Mock

from civ_api import lua, server
from civ_api import GameState
from civ_api import NativePurchaseWitness
from civ_api import RuntimeJournal
from test_server import app_of, make_ctx
from test_tile_purchase_confirmation import TileConn


def test_journal_write_error_stops_tile_before_native_dispatch(tmp_path):
    ctx = make_ctx()
    app = app_of(ctx)
    conn = TileConn()
    conn.is_connected = True
    app.game = GameState(conn)
    app.journal = RuntimeJournal(tmp_path)
    app.game.record_native_action = Mock(side_effect=OSError("journal full"))
    try:
        result = asyncio.run(server.purchase_tile(ctx, 65537, 11, 10))
        assert result.outcome["status"] == "not_submitted"
        assert conn.lua.eval("#submissions") == 0
    finally:
        app.journal.close()


def test_legacy_witness_can_only_observe_matching_effect():
    token = "a" * 32
    record = {"kind": "purchase_tile", "args": [65537, 11, 10], "token": token,
              "request_id": "b" * 32, "scope": ["CIVILIZATION_SUMERIA", "719665280", "41", "0"]}
    witness = NativePurchaseWitness.decode(record)
    assert witness.command_matches("purchase_tile", {"city_id": 65537, "x": 11, "y": 10})
    assert not witness.command_matches("purchase_tile", {"city_id": 1, "x": 11, "y": 10})
    assert not witness.command_matches("purchase_tile", {"city_id": 65537.0, "x": 11, "y": 10})
    row = f"TILE_PURCHASE_CONFIRMED|{token}|65537|11|10|cost:35.25|gold:120.5->85.25"

    def confirm(rows):
        return lua.parse_tile_purchase_confirmation(rows, witness.token, *witness.args)

    assert confirm([row]) == "TILE_PURCHASED|(11,10)|city:65537|cost:35.25|gold:120.5->85.25"
    assert confirm([row, row]) is None
    assert confirm([row, f"TILE_PURCHASE_OBSERVED|{token}|CORE_BUSY_OR_UNKNOWN"]) is None
    assert confirm([row.replace("85.25", "85.5")]) is None
    assert confirm([row.replace("120.5->85.25", "5->-30.25")]) is None
    assert confirm([row.replace("65537", "1")]) is None
    assert confirm([row.replace("120.5->85.25", "1e999->1e999")]) is None
