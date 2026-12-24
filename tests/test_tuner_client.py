"""Unit tests for the FireTuner wire protocol (`civ_mcp.tuner_client`).

These run entirely against in-memory streams — no socket, no live game. They pin
the framing contract (what actually goes on the wire), the response-read
primitives, and the two behaviours that dominate per-command latency.
"""

from __future__ import annotations

import pytest

from civ_api import tuner_client
from fake_tuner import FakeWriter, frame, make_reader, run


class TestDrainMessages:
    def test_returns_everything_queued_then_stops(self):
        async def go():
            r = make_reader(
                frame(tuner_client.TAG_COMMAND, "a"),
                frame(tuner_client.TAG_COMMAND, "b"),
            )
            return await tuner_client.drain_messages(r, timeout=0.02)

        assert [m.payload for m in run(go())] == ["a", "b"]


# ---------------------------------------------------------------------------
# handshake
# ---------------------------------------------------------------------------


async def _noop(reader, timeout=0.5):
    return []


class TestHandshake:
    """Handshake's own parsing, with the transport primitives scripted.

    The leading drain would otherwise eat the replies this test pre-queues, so the
    drain is silenced and `recv_message_timeout` is fed in order.
    """

    def _script(self, monkeypatch, replies):
        sent: list[tuple[int, str]] = []

        async def fake_send(writer, tag, payload):
            sent.append((tag, payload))

        queue = list(replies)

        async def fake_recv(reader, timeout=2.0):
            if not queue:
                return None
            payload = queue.pop(0)
            if payload is None:
                return None
            return tuner_client.Message(tag=tuner_client.TAG_HANDSHAKE, payload=payload)

        monkeypatch.setattr(tuner_client, "send_message", fake_send)
        monkeypatch.setattr(tuner_client, "recv_message_timeout", fake_recv)
        monkeypatch.setattr(tuner_client, "drain_messages", _noop)
        return sent

    def test_falls_back_to_newline_separated_state_list(self, monkeypatch):
        """Some builds return the list newline-separated; a single entry signals that."""
        self._script(monkeypatch, ["APP:Civ6", "0\nGameCore_Tuner\n1\nInGame"])

        async def go():
            return await tuner_client.handshake(make_reader(), FakeWriter())

        _, states = run(go())
        assert states == ["0", "GameCore_Tuner", "1", "InGame"]

    def test_missing_identity_rejects_an_incomplete_handshake(self, monkeypatch):
        self._script(monkeypatch, [None])

        async def go():
            return await tuner_client.handshake(make_reader(), FakeWriter())

        with pytest.raises(ConnectionError, match="APP handshake timed out"):
            run(go())


def test_corrupt_utf8_is_not_an_observation():
    async def go():
        payload = frame(tuner_client.TAG_COMMAND, "Ocity").replace(b"city", b"cit\xff")
        with pytest.raises(ConnectionError, match="UTF-8"):
            await tuner_client.recv_message(make_reader(payload))
    run(go())


def test_only_protocol_terminator_removed():
    async def go():
        raw = "Ocity\x00\x00"
        msg = await tuner_client.recv_message(make_reader(frame(tuner_client.TAG_COMMAND, raw)))
        assert msg.payload == raw
    run(go())
