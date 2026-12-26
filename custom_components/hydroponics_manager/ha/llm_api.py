"""The integration's own LLM API, served to AI clients by Home Assistant's MCP server (stage MCP, 2026-12-03).

Home Assistant's ``mcp_server`` integration serves every registered LLM API at ``/api/mcp/<api id>`` (administrators
only, OAuth login of the MCP client); this module registers the API ``hydroponics_manager`` once per Home Assistant
start. Nothing here needs ``mcp_server``: without it the API is still offered to the conversation agents of Home
Assistant (OpenAI, Anthropic, Ollama, ...) under "Control Home Assistant".

Every tool calls the integration's own service actions (``hass.services.async_call``), so validation, the demo world,
the translated errors and the user's context are the same as in the panel. Which actions are reachable is the policy
in ``core/ai_access.py`` (default deny; owner decision 2026-12-03: the same rights as the user in the panel). Answers are JSON-normalised (dates, sets) and cut at
``MAX_RESULT_CHARS``.

Backlog "MCP-Zugang" (2026-11-03): read today, supply, tank and plan; write a wish, confirm a step, record a harvest,
after asking; demo and real data stay separate. The "no switching tools" line of that entry was dropped (owner, 2026-12-03).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import probatio as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.helpers.json import json_dumps
from homeassistant.helpers.service import async_get_all_descriptions

from ..const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_GREENHOUSE, LOGGER
from ..core.ai_access import API_ID, API_NAME, MAX_RESULT_CHARS, READ_ACTIONS, WRITE_ACTIONS, action_kind

_TEXTS_KEY = f"{DOMAIN}_llm_service_texts"
_REGISTERED_KEY = f"{DOMAIN}_llm_api_registered"

_READ = llm.ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False)
#: Some read actions fetch a forecast (Open-Meteo) or a price suggestion.
_READ_OPEN = llm.ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=True)
_WRITE = llm.ToolAnnotations(read_only=False, destructive=True, idempotent=False, open_world=False)

_ENTRY_ID = vol.Optional(
    "entry_id",
    description="Config entry id of the greenhouse (see list_greenhouses). May be left out when there is one greenhouse.",
)
_DATA = "Service data of the action as an object; field names as in describe_action."
#: MCP clients do not see the API prompt (Home Assistant serves it only as an MCP prompt the user has to pick), so the
#: rules that matter go into the tool descriptions and the demo state into every answer.
_STATUS_RULE = (
    " Answers carry a status (valid, estimated, unknown, not_implemented, contradictory): report unknown and"
    " not_implemented as such and never fill a gap with an invented number."
)
_DEMO_NOTE = (
    "ON: this answer comes from the separate demo data, not from the real greenhouse. Tell the user, ask whether the"
    " demo is intended, and offer to switch it off with the tool demo_mode."
)


@callback
def async_register_llm_api(hass: HomeAssistant) -> None:
    """Register the API once per Home Assistant run (``async_setup`` of the integration)."""
    if hass.data.get(_REGISTERED_KEY):
        return
    llm.async_register_api(hass, HydroponicsApi(hass=hass, id=API_ID, name=API_NAME))
    hass.data[_REGISTERED_KEY] = True


class HydroponicsApi(llm.API):
    """The tools of the Hydroponics Manager for AI clients."""

    async def async_get_api_instance(self, llm_context: llm.LLMContext) -> llm.APIInstance:
        """The tools and the prompt of one request (the prompt says whether the demo is on)."""
        texts = await _async_service_texts(self.hass)
        fields = (await async_get_all_descriptions(self.hass)).get(DOMAIN, {})
        catalogue = _Catalogue(texts, fields)
        tools: list[llm.Tool] = [
            ListGreenhousesTool(),
            TodayTool(),
            SupplyTool(),
            TankTool(),
            PlanTool(),
            ListActionsTool(catalogue),
            DescribeActionTool(catalogue),
            QueryTool(),
            ChangeTool(),
            DemoModeTool(),
            _FixedWriteTool("save_wish", "save_assistant_wish", "Save a harvest wish", catalogue, idempotent=True),
            _FixedWriteTool("confirm_step", "confirm_assistant_step", "Confirm a plan step", catalogue),
            _FixedWriteTool("record_harvest", "record_harvest", "Record a harvest", catalogue),
        ]
        return llm.APIInstance(api=self, api_prompt=_prompt(self.hass), llm_context=llm_context, tools=tools)


# ---- helpers ---------------------------------------------------------------------------------------------------------


async def _async_service_texts(hass: HomeAssistant) -> dict[str, Any]:
    """The English names and descriptions of the actions and their fields (``translations/en.json``), read once."""
    if (cached := hass.data.get(_TEXTS_KEY)) is not None:
        return cached
    path = Path(__file__).parent.parent / "translations" / "en.json"

    def read() -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8")).get("services", {})

    texts = await hass.async_add_executor_job(read)
    hass.data[_TEXTS_KEY] = texts
    return texts


class _Catalogue:
    """The reachable actions with their texts and fields."""

    def __init__(self, texts: dict[str, Any], fields: dict[str, Any]) -> None:
        self._texts = texts
        self._fields = fields

    def names(self) -> list[str]:
        return sorted(name for name in READ_ACTIONS | WRITE_ACTIONS if name in self._fields)

    def summary(self, action: str) -> str:
        """The first sentence of the action's description."""
        text = str(self._texts.get(action, {}).get("description", ""))
        return text.split(". ")[0].rstrip(".") + "." if text else ""

    def describe(self, action: str) -> dict[str, Any]:
        text = self._texts.get(action, {})
        field_texts = text.get("fields", {})
        fields: dict[str, Any] = {}
        for key, config in (self._fields.get(action, {}).get("fields") or {}).items():
            item: dict[str, Any] = {
                "name": field_texts.get(key, {}).get("name", key),
                "description": field_texts.get(key, {}).get("description", ""),
                "required": bool(config.get("required")),
            }
            if "example" in config:
                item["example"] = config["example"]
            if "selector" in config:
                item["selector"] = config["selector"]
            fields[key] = item
        return {
            "action": action,
            "kind": action_kind(action),
            "title": text.get("name", action),
            "description": text.get("description", ""),
            "fields": fields,
        }

    def field_line(self, action: str) -> str:
        """``crop (required), months (required), unit, ...`` for a tool description."""
        described = self.describe(action)["fields"]
        return ", ".join(f"{key} (required)" if item["required"] else key for key, item in described.items())


def _greenhouse_entries(hass: HomeAssistant) -> list[Any]:
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED and entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_GREENHOUSE
    ]


def _demo_on(entry: Any) -> bool:
    return getattr(entry.runtime_data, "demo", None) is not None


def _entry_id(hass: HomeAssistant, args: dict[str, Any]) -> str:
    """The entry id of the call: given, or the only loaded greenhouse."""
    if args.get("entry_id"):
        return str(args["entry_id"])
    entries = _greenhouse_entries(hass)
    if len(entries) == 1:
        return entries[0].entry_id
    if not entries:
        raise _ToolError("No greenhouse is set up (or none is loaded).")
    raise _ToolError("There are several greenhouses: pass entry_id (see list_greenhouses).")


class _ToolError(Exception):
    """A refusal of the tool itself, reported to the model as an error result."""


def _jsonable(value: Any) -> Any:
    """The value as plain JSON types (dates become ISO text, sets lists), as the MCP server dumps it with ``json``."""
    return json.loads(json_dumps(value))


def _limited(data: dict[str, Any]) -> dict[str, Any]:
    """The answer, or a marked cut-off copy of it when it is longer than ``MAX_RESULT_CHARS``."""
    text = json_dumps(data)
    if len(text) <= MAX_RESULT_CHARS:
        return data
    return {
        "truncated": True,
        "chars": len(text),
        "note": "The answer was too long and is cut off; ask for less (one spot, one circuit, a shorter period).",
        "partial_json": text[:MAX_RESULT_CHARS],
    }


async def _async_call(hass: HomeAssistant, action: str, data: dict[str, Any], context: Context | None) -> Any:
    """Call one reachable action and return its response (``None`` for an action without one)."""
    if action_kind(action) is None:
        raise _ToolError(f"The action '{action}' is not available to AI clients.")
    if not hass.services.has_service(DOMAIN, action):
        raise _ToolError(f"The action '{action}' does not exist.")
    with_response = hass.services.supports_response(DOMAIN, action) is not SupportsResponse.NONE
    # the domain is a literal on purpose: tests/core/test_stage_lc.py allows this module only the integration's own actions
    response = await hass.services.async_call(
        "hydroponics_manager", action, dict(data), blocking=True, context=context, return_response=with_response
    )
    return _jsonable(response) if with_response else None


def _error(error: Exception) -> llm.ToolResult:
    data: dict[str, Any] = {"error": str(error) or type(error).__name__}
    key = getattr(error, "translation_key", None)
    if key:
        data["error_key"] = key
        data["error_details"] = _jsonable(getattr(error, "translation_placeholders", None) or {})
    return llm.ToolResult(data=data, error=True)


async def _async_safe(hass: HomeAssistant, action: str, data: dict[str, Any], context: Context | None) -> tuple[Any, bool]:
    """``(answer, True)`` or ``(error data, False)``: one failing part of a combined tool does not hide the others."""
    try:
        return await _async_call(hass, action, data, context), True
    except (_ToolError, HomeAssistantError, vol.Invalid) as error:
        return _error(error).data, False


async def _async_run_calls(
    hass: HomeAssistant, calls: dict[str, tuple[str, dict[str, Any]]], context: Context | None
) -> llm.ToolResult:
    """Run several actions; each answer or error goes under its own key."""
    out: dict[str, Any] = {}
    failed = 0
    for key, (action, data) in calls.items():
        out[key], ok = await _async_safe(hass, action, data, context)
        failed += not ok
    return llm.ToolResult(data=_limited(out), error=failed == len(calls))


def _prompt(hass: HomeAssistant) -> str:
    demo = [entry.title for entry in _greenhouse_entries(hass) if _demo_on(entry)]
    if demo:
        demo_line = (
            f"The DEMO is ON for: {', '.join(demo)}. Every call (reads and writes) uses the separate demo data, not the"
            " real greenhouse. Tell the user so, ask whether the demo is intended and offer to switch it off (tool"
            " demo_mode)."
        )
    else:
        demo_line = "The demo is off: calls use the real data."
    return "\n".join([
        "You are connected to the Hydroponics Manager, a Home Assistant integration that plans and runs a hydroponic"
        " greenhouse: plantings, the planting assistant (wishes, plan, steps), nutrient circuits and tanks, light,"
        " heat, reminders, the household's self-sufficiency and the finances.",
        "- Start with list_greenhouses; most actions need the entry_id of a greenhouse (or of a heat system).",
        "- Common questions: today, supply, tank, plan. Everything else: list_actions, then describe_action, then"
        " query (read) or change (write).",
        "- Before every change (change, save_wish, confirm_step, record_harvest): tell the user what will be stored,"
        " with the values, and wait for an explicit yes. Never guess crops, amounts, dates or ids; ask or look them up.",
        "- Results carry a status (valid, estimated, unknown, not_implemented, contradictory). Report unknown and"
        " not_implemented as such and never fill a gap with an invented number.",
        "- You have the same rights as the user in the panel (also approvals for control, the maintenance lock, actuators"
        " and the demo switch); changes that switch devices or release a control deserve an extra clear question.",
        f"- {demo_line}",
        f"- Answer in the user's language (Home Assistant is set to '{hass.config.language}').",
    ])


# ---- tools -----------------------------------------------------------------------------------------------------------


class _Tool(llm.Tool):
    integration = DOMAIN
    annotations = _READ

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> llm.ToolResult:
        try:
            result = await self._async_run(hass, tool_input.tool_args, llm_context.context)
        except (_ToolError, HomeAssistantError, vol.Invalid) as error:
            result = _error(error)
        if any(_demo_on(entry) for entry in _greenhouse_entries(hass)):
            result.data["demo"] = _DEMO_NOTE
        return result

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        raise NotImplementedError


class ListGreenhousesTool(_Tool):
    name = "list_greenhouses"
    title = "List greenhouses"
    description = (
        "Lists the greenhouse and heat-system entries with their entry_id, title, whether they are loaded and whether the"
        " demo is on. Call it first: most actions need an entry_id."
    )

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        entries = [
            {
                "entry_id": entry.entry_id,
                "title": entry.title,
                "type": entry.data.get(CONF_ENTRY_TYPE),
                "loaded": entry.state is ConfigEntryState.LOADED,
                "demo": entry.state is ConfigEntryState.LOADED and _demo_on(entry),
            }
            for entry in hass.config_entries.async_entries(DOMAIN)
        ]
        return llm.ToolResult(data={"entries": entries})


class TodayTool(_Tool):
    name = "today"
    title = "What is due today"
    description = (
        "What is to do in a greenhouse: due reminders, the next reminders and planned planting steps, and the steps of"
        " the planting assistant's plan with their status (done, due, open)."
        + _STATUS_RULE
    )
    parameters = vol.Schema({_ENTRY_ID: str})

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        entry = {"entry_id": _entry_id(hass, args)}
        return await _async_run_calls(hass, {
            "due_reminders": ("due_reminders", entry),
            "upcoming_tasks": ("upcoming_tasks", entry),
            "plan_steps": ("assistant_plan_steps", {}),
        }, context)


class SupplyTool(_Tool):
    name = "supply"
    title = "Self-sufficiency"
    description = (
        "How well the greenhouse supplies the household: expected harvest of planned and active plantings against the"
        " household demand, and the months in which the harvest stays below the demand."
        + _STATUS_RULE
    )
    parameters = vol.Schema({_ENTRY_ID: str})

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        entry = {"entry_id": _entry_id(hass, args)}
        return await _async_run_calls(hass, {
            "forecast": ("forecast_self_sufficiency", entry),
            "gaps": ("supply_gaps", entry),
        }, context)


class TankTool(_Tool):
    name = "tank"
    title = "Tanks and nutrient solution"
    description = (
        "Per circuit: whether its tank should be changed (days since the last change against the interval) and, with"
        " window_days, the days until each tank is empty, extrapolated from that many days of level history. Also the"
        " remaining stock of every fertilizer. Without circuit: every circuit of the greenhouse."
        + _STATUS_RULE
    )
    parameters = vol.Schema({
        _ENTRY_ID: str,
        vol.Optional("circuit", description="Id or name of one circuit (see list_inventory); empty: all."): str,
        vol.Optional("window_days", description="Days of level history for the empty forecast."): vol.All(int, vol.Range(min=1)),
    })

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        entry_id = _entry_id(hass, args)
        inventory = await _async_call(hass, "list_inventory", {"entry_id": entry_id}, context) or {}
        circuits = [c for c in inventory.get("circuits", []) if not args.get("circuit") or args["circuit"] in (c.get("id"), c.get("name"))]
        if args.get("circuit") and not circuits:
            raise _ToolError(f"No circuit '{args['circuit']}' in this greenhouse.")
        out: dict[str, Any] = {"circuits": [], "fertilizers": []}
        for circuit in circuits:
            row: dict[str, Any] = {"id": circuit.get("id"), "name": circuit.get("name")}
            data = {"entry_id": entry_id, "circuit": circuit.get("id")}
            row["tank_change"], _ok = await _async_safe(hass, "advise_tank_change", data, context)
            if args.get("window_days"):
                row["empty_forecast"], _ok = await _async_safe(hass, "tank_forecast", {**data, "window_days": args["window_days"]}, context)
            out["circuits"].append(row)
        for fertilizer in inventory.get("fertilizers", []):
            stock, _ok = await _async_safe(hass, "fertilizer_stock", {"entry_id": entry_id, "fertilizer": fertilizer.get("id")}, context)
            out["fertilizers"].append({"id": fertilizer.get("id"), "name": fertilizer.get("name"), "stock": stock})
        if not circuits:
            out["note"] = "The greenhouse has no circuit yet."
        return llm.ToolResult(data=_limited(out))


class PlanTool(_Tool):
    name = "plan"
    title = "The planting plan"
    description = "The active wishes, the accepted plan of the planting assistant and its steps with date and status." + _STATUS_RULE

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        return await _async_run_calls(hass, {"plan": ("assistant_plan_steps", {})}, context)


class ListActionsTool(_Tool):
    name = "list_actions"
    title = "List actions"
    description = (
        "Lists every action of the integration an AI may use, with kind (read or write) and a one-line summary."
        " Use describe_action for the fields of one action."
    )
    parameters = vol.Schema({
        vol.Optional("kind", description="Only read or only write actions."): vol.In(["read", "write"]),
        vol.Optional("search", description="Only actions whose name or summary contains this text."): str,
    })

    def __init__(self, catalogue: _Catalogue) -> None:
        self._catalogue = catalogue

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        search = str(args.get("search") or "").lower()
        actions = []
        for name in self._catalogue.names():
            kind = action_kind(name)
            summary = self._catalogue.summary(name)
            if args.get("kind") and kind != args["kind"]:
                continue
            if search and search not in name and search not in summary.lower():
                continue
            actions.append({"action": name, "kind": kind, "summary": summary})
        return llm.ToolResult(data={"actions": actions})


class DescribeActionTool(_Tool):
    name = "describe_action"
    title = "Describe an action"
    description = "The description and the fields (required, selector with allowed values, example) of one action."
    parameters = vol.Schema({vol.Required("action", description="Name of the action (see list_actions)."): str})

    def __init__(self, catalogue: _Catalogue) -> None:
        self._catalogue = catalogue

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        action = str(args["action"])
        if action_kind(action) is None or action not in self._catalogue.names():
            raise _ToolError(f"The action '{action}' is not available to AI clients.")
        return llm.ToolResult(data=self._catalogue.describe(action))


class QueryTool(_Tool):
    name = "query"
    title = "Run a read action"
    description = "Runs one read action (kind read in list_actions) and returns its answer. Stores and switches nothing." + _STATUS_RULE
    annotations = _READ_OPEN
    parameters = vol.Schema({
        vol.Required("action", description="Name of a read action."): str,
        vol.Optional("data", description=_DATA): dict,
    })

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        action = str(args["action"])
        if action_kind(action) != "read":
            raise _ToolError(f"'{action}' is not a read action; use change for write actions (after asking the user).")
        return llm.ToolResult(data=_limited({"result": await _async_call(hass, action, args.get("data") or {}, context)}))


class ChangeTool(_Tool):
    name = "change"
    title = "Run a write action"
    description = (
        "Runs one write action (kind write in list_actions): it changes the stored data of the integration. Only after"
        " the user agreed to exactly this change. It can do everything the user can do in the panel, also switching,"
        " control approvals and the maintenance lock."
    )
    annotations = _WRITE
    parameters = vol.Schema({
        vol.Required("action", description="Name of a write action."): str,
        vol.Optional("data", description=_DATA): dict,
    })

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        action = str(args["action"])
        if action_kind(action) != "write":
            raise _ToolError(f"'{action}' is not a write action available to AI clients.")
        result = await _async_call(hass, action, args.get("data") or {}, context)
        return llm.ToolResult(data=_limited({"done": True, "result": result}))


class DemoModeTool(_Tool):
    name = "demo_mode"
    title = "Demo on or off"
    description = (
        "Switches the demo of a greenhouse on or off, or reports its state when enabled is left out. The demo is a"
        " separate world of example data; while it is on, every tool works on the demo data, never on the real"
        " greenhouse. Switch only after the user agreed."
    )
    annotations = llm.ToolAnnotations(read_only=False, destructive=False, idempotent=True, open_world=False)
    parameters = vol.Schema({
        _ENTRY_ID: str,
        vol.Optional("enabled", description="true: demo on, false: demo off (back to the real data)."): bool,
    })

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        data: dict[str, Any] = {"entry_id": _entry_id(hass, args)}
        if "enabled" in args:
            data["enabled"] = bool(args["enabled"])
        return llm.ToolResult(data=_limited({"result": await _async_call(hass, "set_demo_mode", data, context)}))


class _FixedWriteTool(_Tool):
    """A write tool for one action of the backlog list (wish, step, harvest); its fields are named in the description."""

    def __init__(self, name: str, action: str, title: str, catalogue: _Catalogue, *, idempotent: bool = False) -> None:
        self.name = name
        self.title = title
        self._action = action
        described = catalogue.describe(action)
        self.description = (
            f"{described['description']} Fields of data: {catalogue.field_line(action) or 'none'}."
            " Only after the user agreed to exactly this change."
        )
        self.annotations = llm.ToolAnnotations(read_only=False, destructive=False, idempotent=idempotent, open_world=False)
        self.parameters = vol.Schema({vol.Required("data", description=_DATA): dict})

    async def _async_run(self, hass: HomeAssistant, args: dict[str, Any], context: Context | None) -> llm.ToolResult:
        result = await _async_call(hass, self._action, args.get("data") or {}, context)
        return llm.ToolResult(data=_limited({"done": True, "result": result}))
