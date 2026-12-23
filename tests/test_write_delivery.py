"""Lost write RPCs use exact journal identity and retain independently verifiable results."""

import json

import pytest

from civ_api import RuntimeJournal
from test_debug_cli import run_fake


def test_city_list_recovers_production_without_a_native_crash_probe(tmp_path):
    status, _, events, engine, evidence = run_fake(
        tmp_path, "city set-production 65536 UNIT UNIT_SCOUT\npending\ncity list\npending\nquit\n",
        scenario="production-receipt", drop_reply="set_city_production")
    assert status == "PASS" and engine["submissions"] == 2  # One production and one city list.
    original, = next(e["runtime"]["pending_requests"] for e in events if e["event"] == "pending")
    proof = json.loads((evidence.path / "transport-recovered.json").read_text())
    row, = proof["runtime_receipt"]["requests"]
    confirmation = proof["runtime_receipt"]["outcome"]["data"]["action_confirmation"]
    assert proof["lost_write"]["client_request_id"] == row["client_request_id"] == original["client_request_id"]
    assert confirmation["data"]["request_id"] == row["action_request_id"] == original["request_id"]
    assert confirmation["status"] == "confirmed"


def test_proof_write_failure_keeps_durable_delivery_and_blocks_new_gameplay(tmp_path, monkeypatch):
    from civ_api import Evidence

    write = Evidence.json
    def fail(self, name, value):
        if name == "transport-recovered":
            raise OSError("evidence disk full")
        return write(self, name, value)

    monkeypatch.setattr(Evidence, "json", fail)
    status, _, events, engine, _ = run_fake(
        tmp_path, "unit attack 2 12 20\nunit list\npending\nunit skip 2\nquit --abandon\n",
        scenario="attack-receipt", drop_reply="unit_action")
    assert status == "BLOCKED" and engine["attack_writes"] == 1
    assert RuntimeJournal(tmp_path / "runtime-journal").delivery() is not None
    assert {e.get("code") for e in events} >= {"EVIDENCE_UNAVAILABLE", "TRANSPORT_UNRESOLVED"}


@pytest.mark.parametrize(("scenario", "confirmation", "ack_fault"), [
    ("attack-immediate", "pending\n", None),
    ("attack-receipt", "unit list\npending\n", None),
    ("attack-receipt", "unit list\npending --ack 1\n", None),
    ("attack-receipt", "unit list\npending\npending\n", "before"),
    ("attack-receipt", "unit list\npending\npending\n", "after"),
])
def test_exact_lost_write_is_delivered_once_and_the_session_can_continue(tmp_path, scenario, confirmation, ack_fault):
    commands = ("unit attack 2 12 20 --execute\n" + confirmation +
                "pending\ncity set-production 65536 UNIT UNIT_SCOUT --execute\nquit\n")
    status, state, events, engine, evidence = run_fake(
        tmp_path, commands, scenario=scenario, drop_reply="unit_action", ack_fault=ack_fault)
    proof = json.loads((evidence.path / "transport-recovered.json").read_text())
    receipt = proof["runtime_receipt"]
    original, = receipt["requests"]
    assert original["client_request_id"] == proof["lost_write"]["client_request_id"]
    assert engine["attack_writes"] == 1
    assert original["session_id"] == state["runtime"]["session_id"]
    if scenario == "attack-immediate":
        assert receipt["tool"] == "unit_action" and receipt["outcome"]["status"] == "confirmed"
    else:
        observed = receipt["outcome"]["data"]["action_confirmation"]
        assert receipt["tool"] == "get_units" and observed["status"] == "confirmed"
        assert original["action_request_id"] == observed["data"]["request_id"]
    production, = [e for e in events if e["event"] == "tool_result" and e["tool"] == "set_city_production"]
    assert production["disposition"]["status"] == "confirmed"
    assert not any(e.get("code") in {"TRANSPORT_UNRESOLVED", "PENDING_ON_EXIT"} for e in events)
    if ack_fault:
        assert sum(e.get("code") == "RUNTIME_ACK_FAILED" for e in events) == 1
    assert status == "PASS" and state["exit_reason"] == "quit" and not state["context_lost"]


@pytest.mark.parametrize("fault", ["old-token", "different-session", "changed-runtime", "wrong-action", "unknown-action",
                                    "duplicate-original", "other-tool", "missing-outcome", "wrong-receipt-id"])
def test_unrelated_or_inconclusive_receipt_cannot_release_or_ack_a_write(tmp_path, fault):
    def corrupt(runtime, receipt):
        row, = receipt["requests"]
        if fault == "old-token":
            row["client_request_id"] = "0" * 32
        elif fault == "different-session":
            row["session_id"] = "old-runtime"
        elif fault == "changed-runtime":
            runtime["session_id"] = "new-runtime"
        elif fault == "wrong-action":
            row["action_request_id"] = "old-attack"
        elif fault == "unknown-action":
            receipt["outcome"]["data"]["action_confirmation"]["status"] = "unknown"
        elif fault == "duplicate-original":
            receipt["requests"].append(row)
        elif fault == "other-tool":
            row["tool"] = "spy_action"
        elif fault == "missing-outcome":
            receipt["outcome"] = None
        elif fault == "wrong-receipt-id":
            receipt["journal_id"] += 1

    status, state, events, engine, evidence = run_fake(
        tmp_path, "unit attack 2 12 20\nunit list\npending\nunit skip 2\nquit\nquit --abandon\n",
        scenario="attack-receipt", drop_reply="unit_action", corrupt_delivery=corrupt)
    assert status == "BLOCKED" and state["context_lost"] and engine["attack_writes"] == 1
    assert not (evidence.path / "transport-recovered.json").exists()
    assert RuntimeJournal(tmp_path / "runtime-journal").delivery() is not None
    assert any(e.get("code") == "TRANSPORT_UNRESOLVED" for e in events)
    assert not any(e["event"] == "tool_started" and e["arguments"].get("action") == "skip" for e in events)


@pytest.mark.parametrize("fault", ["foreign-token", "boolean-id", "duplicate-id", "wrong-head"])
@pytest.mark.parametrize("command", ["pending --ack 1", 'call ack_runtime_result {"receipt_id":1}'])
def test_manual_ack_cannot_bypass_lost_write_binding(tmp_path, fault, command):
    def corrupt(runtime, receipt):
        row, = receipt["requests"]
        if fault == "foreign-token":
            row["client_request_id"] = "0" * 32
        elif fault == "boolean-id":
            receipt["journal_id"] = True
        elif fault == "duplicate-id":
            receipt["requests"].append(dict(row, client_request_id="0" * 32))
        else:
            receipt["requests"].append(dict(row, journal_id=2, client_request_id="0" * 32))

    _, _, events, engine, _ = run_fake(
        tmp_path, f"unit attack 2 12 20\nunit list\n{command}\nquit --abandon\n",
        scenario="attack-receipt", drop_reply="unit_action", corrupt_delivery=corrupt)
    assert engine["attack_writes"] == 1
    assert RuntimeJournal(tmp_path / "runtime-journal").delivery() is not None
    assert any(event.get("code") == "RUNTIME_ACK_FAILED" for event in events)


@pytest.mark.parametrize("fault", [None, "other_player", "other_action", "ordinary_trade", "bool_player"])
def test_open_borders_lost_refusal_is_bound_to_its_diplomatic_intent(tmp_path, fault):
    import asyncio
    from pathlib import Path

    from civ_api import DebugSession, Evidence, GameState
    from test_restart_run import Client
    from test_server import make_ctx
    from test_trade_progress import OpenBordersTradeConn

    conn = OpenBordersTradeConn()
    conn.is_connected = True
    conn.setup("agreement_summaries[0]=nil")  # Native refusal after opening the session.
    journal = RuntimeJournal(tmp_path / "journal")

    class LostReply(Client):
        async def call_tool(self, name, arguments, meta=None):
            result = await super().call_tool(name, arguments, meta)
            if name == "send_diplomatic_action":
                raise TimeoutError("lost after settlement")
            if name == "get_runtime_status" and fault and journal.delivery():
                status = json.loads(result.content[0].text)
                row, = status["crash_recovery"]["receipt"]["requests"]
                row["arguments"] = {
                    "other_player": {"other_player_id": 2, "action": "open_borders"},
                    "other_action": {"other_player_id": 1, "action": "DENOUNCE"},
                    "ordinary_trade": {"other_player_id": 1, "offer_items": [], "request_items": []},
                    "bool_player": {"other_player_id": True, "action": "open_borders"},
                }[fault]
                result.content[0].text = json.dumps(status)
            return result

    async def run():
        client = LostReply(make_ctx(game=GameState(conn), journal=journal))
        evidence = Evidence(Path.cwd(), ["offline"], str(tmp_path / "proof"))
        cli = DebugSession(client, evidence, {"tool_calls": 0}, lambda _: None, False)
        await cli.start()
        await cli.command("diplomacy action 1 open_borders")
        assert cli.transport_unknown and journal.delivery()["outcome"]["status"] == "not_submitted"
        await cli.command("pending")
        assert conn.lua.globals().requests == 1
        assert (cli.transport_unknown is None) == (fault is None)
        assert (journal.delivery() is None) == (fault is None)
        assert (evidence.path / "transport-recovered.json").exists() == (fault is None)

    try:
        asyncio.run(run())
    finally:
        journal.close()
