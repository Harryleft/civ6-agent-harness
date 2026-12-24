"""Lossless foreground presentation; every observation still crosses Runtime."""
from copy import deepcopy
import json

import pytest

from civ_api import DecisionDisplay, restore_display
from civ_api import parse_command


OWNER = ("runtime-test", 42)
ARGS = {"view": "compact"}


def facts(turn=20):
    units = '\n'.join(["JSON rows: [id,name,position]", *(
        json.dumps([i, "unit name", [i, i]], ensure_ascii=False) for i in range(20))])
    cities = '\n'.join(["JSON rows: [id,name,pop]", '[65536,"Capital",10]',
                         "    Buildings: LIBRARY, UNIVERSITY", "    Districts: CAMPUS(1,2)",
                         '[131073,"Second",5]', "    Buildings: GRANARY"] * 5)
    return {"schema_version": 1, "status": "ready", "pending": dict.fromkeys(
        ("action", "turn", "diplomacy", "congress", "save", "replacement", "popup", "handoff"), False),
        "scope": "current public facts; not atomic", "identity": {
            "civilization": "sumeria", "seed": 42, "player_id": 0, "turn": turn},
        "checks": dict.fromkeys(("stable_world_turn", "overview_scope", "unit_scope", "city_scope", "victory_scope"), True),
        "collection_seconds": .2, "sections": {k: {"status": "ready", "data": v} for k, v in {
            "overview": f"Turn {turn}", "units": units, "cities": cities, "threats": [],
            "victory": "Science: 0\nCulture: unknown\n" * 20,
            "notifications": "No active notifications.", "blockers": [], "outcome": None}.items()}}


def present(display, value, since=None, args=None, owner=OWNER):
    return display.project(value, arguments=ARGS if args is None else args, owner=owner, since=since)


@pytest.mark.parametrize("change", [
    lambda b: b.update(status="unknown", error="partial native read"),
    lambda b: b["pending"].update(action=True),
    lambda b: b["checks"].update(city_scope=False),
    lambda b: b["sections"].update(units={"status": "unknown", "error": "missing native rows"}),
    lambda b: b["sections"].pop("cities"),
])
def test_partial_error_or_pending_is_full_and_invalidates_baseline(change):
    display = DecisionDisplay("test")
    first = present(display, facts())
    b = facts(21)
    change(b)
    value = present(display, b, first["presentation"]["token"])
    assert value["presentation"]["mode"] == "full"
    assert value["presentation"]["token"] is None
    assert restore_display(None, value) == b
    next_value = present(display, facts(21), first["presentation"]["token"])
    assert next_value["presentation"]["mode"] == "full"


def test_cli_changes_is_only_presentation_metadata_not_a_server_argument():
    intent = parse_command("game decision --view changes --since example --include research --city 65536")
    assert intent.arguments == {"view": "compact", "include": ["research"], "city_ids": [65536]}
    assert intent.changes and intent.since == "example"
    with pytest.raises(Exception, match="since"):
        parse_command("game decision --view compact --since example")


def test_actual_stdio_changes_reads_every_time_retains_raw_and_timing(tmp_path):
    from test_debug_cli import run_fake
    from civ_api import decision_identity

    async def driver(debug):
        await debug.execute_command("game decision --view changes")
        records = [json.loads(l) for l in (debug.evidence.path / "debug.jsonl").read_text().splitlines()]
        first = next(e for e in reversed(records) if e["event"] == "tool_result")
        first_value = json.loads(first["result"]["content"][0]["text"])
        await debug.execute_command("game decision --view changes --since " + first_value["presentation"]["token"])
        return "PASS"

    status, _, events, engine, evidence = run_fake(tmp_path, "", scenario="decision", driver=driver, compact=True)
    assert status == "PASS" and engine["submissions"] == 0
    assert engine["observed"] == ["get_decision_context", "get_decision_context"]
    results = [e for e in events if e["event"] == "tool_result"]
    first, second = [json.loads(e["result"]["content"][0]["text"]) for e in results]
    assert second["presentation"]["mode"] == "delta"
    raw = json.loads((evidence.path / f"debug-response-{results[1]['request']:06}.json").read_text())
    assert "presentation" not in json.loads(raw["content"][0]["text"])
    assert restore_display(first, second) == json.loads(raw["content"][0]["text"])
    assert results[1]["result"]["structuredContent"]["outcome"]["data"] == second
    assert decision_identity(results[1]["result"])[1] is None
    assert json.loads((evidence.path / "turn-timing.json").read_text())["rounds"][0]["turn"] == 12


def test_stdio_pending_still_refuses_before_native_query(tmp_path):
    from test_debug_cli import run_fake, MOVE
    _, _, events, engine, _ = run_fake(tmp_path, MOVE + "game decision --view changes\npending\nquit --abandon\n")
    value = json.loads(next(e for e in events if e.get("tool") == "get_decision_context" and e["event"] == "tool_result")["result"]["content"][0]["text"])
    assert value["status"] == "blocked" and value["pending"]["action"]
    assert value["presentation"]["token"] is None
    assert "get_decision_context" not in engine["observed"]
    assert engine["submissions"] == 1 and engine["has_pending"]


def test_patch_chain_and_same_turn_reads_require_the_latest_decoded_document():
    display = DecisionDisplay("test")
    full = present(display, facts())
    prior = full
    for turn in (20, 21, 22, 23):
        current = facts(turn)
        current["sections"]["units"]["data"] += f"\nunit:{turn}"
        packet = present(display, current, prior["presentation"]["token"])
        decoded = restore_display(prior, packet)
        assert decoded == current
        prior = decoded | {"presentation": packet["presentation"]}
    assert display.baseline["value"] == current


def test_unchanged_null_facts_and_empty_text_survive_full_and_delta():
    display = DecisionDisplay("test")
    a = facts()
    a["sections"]["notifications"]["data"] = ""
    first = present(display, a)
    b = deepcopy(a)
    b["identity"]["turn"] += 1
    b["sections"]["cities"]["data"] = ""
    packet = present(display, b, first["presentation"]["token"])
    assert packet["sections"]["outcome"]["data"] is None
    assert restore_display(first, packet) == b


@pytest.mark.parametrize("change", [
    lambda r: r.update(isError=True),
    lambda r: r["structuredContent"]["outcome"].update(status="unknown"),
    lambda r: r["structuredContent"]["outcome"].update(code="QUERY_UNCONFIRMED"),
])
def test_conflicting_outer_result_cannot_certify_a_new_baseline(change):
    from civ_api import project_result
    display = DecisionDisplay("test")
    first = present(display, facts())
    payload = facts(21)
    text = json.dumps(payload, ensure_ascii=False)
    result = {"content": [{"type": "text", "text": text}], "isError": False,
              "structuredContent": {"result": text, "outcome": {
                  "version": 1, "kind": "query", "status": "ready", "code": None, "data": payload}}}
    change(result)
    original = deepcopy(result)
    shown = project_result(display, result, arguments=ARGS, owner=OWNER, since=first["presentation"]["token"])
    assert shown == original and display.baseline is None
