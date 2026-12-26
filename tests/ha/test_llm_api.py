"""Stage MCP: the LLM API that Home Assistant's MCP server serves at /api/mcp/hydroponics_manager."""

import json

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.core.ai_access import API_ID, READ_ACTIONS, WRITE_ACTIONS
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import llm


def _context() -> llm.LLMContext:
    return llm.LLMContext(platform="mcp_server", context=Context(), language="en", assistant="conversation", device_id=None)


async def _instance(hass: HomeAssistant) -> llm.APIInstance:
    return await llm.async_get_api(hass, API_ID, _context())


async def _call(instance: llm.APIInstance, name: str, args: dict | None = None) -> llm.ToolResult:
    result = await instance.async_call_tool(llm.ToolInput(tool_name=name, tool_args=args or {}))
    json.dumps(result.data)  # the MCP server dumps the answer with plain json
    return result


async def test_api_registered_with_tools(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    assert API_ID in {api.id for api in llm.async_get_apis(hass)}
    instance = await _instance(hass)
    names = {tool.name for tool in instance.tools}
    assert {"list_greenhouses", "today", "supply", "tank", "plan", "list_actions", "describe_action", "query",
            "change", "demo_mode", "save_wish", "confirm_step", "record_harvest"} <= names
    assert all(tool.integration == "hydroponics_manager" for tool in instance.tools)
    assert "demo is off" in instance.api_prompt


async def test_read_tools_answer(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    instance = await _instance(hass)
    listed = await _call(instance, "list_greenhouses")
    assert listed.data["entries"][0]["entry_id"] == greenhouse.entry_id
    for name in ("today", "supply", "tank", "plan"):
        result = await _call(instance, name)
        assert isinstance(result.data, dict), name
    overview = await _call(instance, "query", {"action": "overview", "data": {"entry_id": greenhouse.entry_id}})
    assert not overview.error
    assert "result" in overview.data


async def test_catalogue_only_lists_reachable_actions(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    instance = await _instance(hass)
    actions = (await _call(instance, "list_actions")).data["actions"]
    assert {a["action"] for a in actions} <= READ_ACTIONS | WRITE_ACTIONS
    described = await _call(instance, "describe_action", {"action": "save_assistant_wish"})
    assert described.data["fields"]["crop"]["required"] is True
    refused = await _call(instance, "describe_action", {"action": "no_such_action"})
    assert refused.error


async def test_blocked_and_wrong_kind_refused(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    instance = await _instance(hass)
    assert (await _call(instance, "query", {"action": "set_household", "data": {}})).error
    assert (await _call(instance, "change", {"action": "overview", "data": {}})).error


async def test_write_through_change(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    instance = await _instance(hass)
    result = await _call(instance, "change", {"action": "set_household", "data": {"person_count": 2}})
    assert not result.error, result.data
    assert result.data["done"] is True
    invalid = await _call(instance, "change", {"action": "set_household", "data": {"person_count": "many"}})
    assert invalid.error


async def test_demo_switch_and_mark(hass: HomeAssistant, greenhouse: MockConfigEntry) -> None:
    instance = await _instance(hass)
    assert "demo" not in (await _call(instance, "plan")).data
    assert not (await _call(instance, "demo_mode", {"enabled": True})).error
    instance = await _instance(hass)
    assert "DEMO is ON" in instance.api_prompt
    assert "demo" in (await _call(instance, "plan")).data
    assert not (await _call(instance, "demo_mode", {"enabled": False})).error
