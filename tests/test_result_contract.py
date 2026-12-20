"""Owner outcomes survive presentation changes and the real MCP adapter."""
import asyncio
import json
import pytest

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from civ_api import ResultText, result_tool, result_error, confirmed_advance, query_result


def response(text, **outcome):
    result = ResultText(text, **outcome)
    return CallToolResult(content=[TextContent(type="text", text=str(result))],
                          structuredContent={"result": str(result), "outcome": result.outcome})


def test_domain_status_is_independent_of_prose_and_legacy_markers():
    result = response("显示文案已更换", kind="action", status="unknown", code="OUTCOME_UNKNOWN")
    assert result_error("unit_action", result)["code"] == "OUTCOME_UNKNOWN"
    confirmed = response("ERR: this is quoted evidence", kind="action", status="confirmed")
    assert result_error("unit_action", confirmed) is None
    assert result_error("unit_action", confirmed.model_copy(update={"isError": True}))["code"] == "MCP_TOOL_ERROR"


def test_malformed_outcome_cannot_fall_back_to_successful_prose():
    result = CallToolResult(content=[TextContent(type="text", text="Turn 8 -> 9\n")],
                           structuredContent={"outcome": {"version": 1, "kind": "action",
                               "status": "confirmed", "data": {"from_turn": 8, "to_turn": 9}}})
    assert result_error("end_turn", result)["code"] == "INVALID_DOMAIN_RESULT"
    assert confirmed_advance(result.model_dump(mode="json")) is None


def test_mcp_registration_preserves_text_direct_calls_schema_and_outcome():
    mcp = FastMCP("outcome-contract")

    @result_tool(mcp)
    async def example(number: int) -> str:
        return ResultText(f"原文本 {number}", kind="action", status="confirmed", data={"number": number})

    async def scenario():
        assert await example(3) == "原文本 3"
        tools = await mcp.list_tools()
        assert tools[0].inputSchema["required"] == ["number"]
        result = await mcp.call_tool("example", {"number": 3})
        assert result.content[0].text == "原文本 3"
        assert result.structuredContent["outcome"]["data"] == {"number": 3}
    asyncio.run(scenario())


def test_disposition_explains_named_next_steps_for_blocked_queries_and_native_refusals():
    from civ_api import command_disposition

    blocked = query_result({"status": "blocked", "error": "Pending save", "next_command": "pending"})
    query = response(str(blocked), kind="query", status="blocked", data=blocked.outcome["data"])
    assert result_error("get_decision_context", query) is None
    guidance = command_disposition("get_decision_context", {}, query.model_dump(mode="json"), None, readonly=True)
    assert guidance["status"] == "blocked" and guidance["submitted"] is False
    assert guidance["message"] == "Pending save" and guidance["next_command"] == "pending"

    native = response("Error: MOVE_DEFERRED|First step is after this turn.", kind="action",
                      status="not_submitted", code="MOVE_DEFERRED")
    guidance = command_disposition("unit_action", {"unit_id": 8, "target_x": 19, "target_y": 16},
                                   native.model_dump(mode="json"), result_error("unit_action", native), readonly=False)
    assert guidance["submitted"] is False and guidance["next_command"] == "unit path 8 19 16"
    assert "first movement step" in guidance["hint"] and "or wait" in guidance["hint"]

    legacy = CallToolResult(content=[TextContent(type="text", text="Error: INVALID_RESEARCH|Unknown civic")])
    error = result_error("set_research", legacy)
    guidance = command_disposition("set_research", {"category": "civic"},
                                   legacy.model_dump(mode="json"), error, readonly=False)
    assert error["code"] == "INVALID_RESEARCH" and guidance["next_command"] == "civic status"


def test_steam_launch_failure_is_reported_as_an_error():
    from civ_api import command_disposition

    message = "FAILED: Game process not detected after launch. Check Steam."
    result = CallToolResult(content=[TextContent(type="text", text=message)])
    error = result_error("launch_game", result)
    assert error and error["message"] == message
    disposition = command_disposition("launch_game", {}, result.model_dump(mode="json"), error, readonly=False)
    assert disposition["status"] == "error"
    assert disposition["submitted"] is None


def test_envoy_balance_or_recipient_refusal_points_to_the_current_roster():
    from civ_api import command_disposition
    for tool, code in (("send_envoy", "ENVOY_REFUSED"), ("keep_envoys", "KEEP_ENVOYS_REFUSED")):
        record = response("refused", kind="action", status="not_submitted", code=code)
        result = command_disposition(tool, {}, record.model_dump(mode="json"), result_error(tool, record), readonly=False)
        assert result["submitted"] is False and result["next_command"] == "city-state list"


@pytest.mark.parametrize("tool,code,expected", [
    ("set_city_focus", "CITY_ID_CHANGED", "city list"),
    ("set_city_focus", "FOCUS_STATE_UNKNOWN", "city workforce 262147"),
    ("spy_action", "SPY_ASSIGNMENT_REFUSED", "spy list"),
    ("spy_action", "INVALID_SPY_ASSIGNMENT", "spy list"),
    ("spy_action", "ESCAPE_GATE_UNAVAILABLE", "spy list"),
    ("spy_action", "SPY_NOT_ESCAPING", "spy list"),
    ("spy_action", "ESCAPE_ROUTE_UNAVAILABLE", "spy list"),
    ("spy_action", "ESCAPE_CHOICE_CHANGED", "spy list"),
])
def test_changed_city_or_spy_state_points_to_a_fresh_observation(tool, code, expected):
    from civ_api import command_disposition
    record = response("refused", kind="action", status="not_submitted", code=code)
    d = command_disposition(tool, {"city_id": 262147}, record.model_dump(mode="json"),
                            result_error(tool, record), readonly=False)
    assert d["submitted"] is False and d["next_command"] == expected
