"""Inquisitor lifecycle through public actions and executed offline Lua."""
import asyncio
import pytest
from civ_api import GameState
from test_remove_heresy import PurgeConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('corruption', ['truncated', 'extra_field', 'observed', 'conflicting_token'])
def test_incomplete_or_conflicting_purge_proof_does_not_confirm_or_replay(corruption):
    class DamagedProofConn(PurgeConn):
        damaged = True

        async def execute_write(self, source):
            rows = await super().execute_write(source)
            proof = next((row for row in rows if row.startswith('REMOVE_HERESY_CONFIRMED|')), None)
            if self.damaged and proof:
                fields = proof.split('|')
                if corruption == 'truncated':
                    rows = [row if row != proof else '|'.join(fields[:4]) for row in rows]
                elif corruption == 'extra_field':
                    rows = [row if row != proof else row + '|unexpected' for row in rows]
                elif corruption == 'observed':
                    rows.append('REMOVE_HERESY_OBSERVED|' + fields[1] + '|PRESSURE_UNAVAILABLE')
                else:
                    fields[1] = 'other-request'
                    rows.append('|'.join(fields))
            return rows

    conn = DamagedProofConn()
    state = GameState(conn)
    result = asyncio.run(state.remove_heresy(196608))
    assert 'OUTCOME_UNKNOWN' in result
    assert result.outcome['status'] == 'unknown'
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1
    conn.damaged = False
    result = asyncio.run(state.remove_heresy(196608))
    assert result.startswith('HERESY_REMOVED|unit:196608|religion:12|charges_remaining:2|')
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 1
