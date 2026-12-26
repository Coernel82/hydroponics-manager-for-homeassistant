"""Notifier on Home Assistant: notify services and to-do lists. Blocking; call it from an executor thread only."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.translation import async_get_translations

from ..const import DOMAIN
from ..core.status import Result
from ..core.texts import localized, note

MESSAGE_KEYS = (
    "reminder_due",
    "reminder_escalated",
    "auto_planned_sowing",
    "auto_planned_transplanting",
    "auto_first_harvest",
    "auto_confirm_start",
    "auto_tank_change",
    "auto_tank_empty",
    "auto_fertilizer_empty",
    "auto_watchdog",
    "auto_disease_watch",
    "auto_disease_high",
    "auto_season_mode",
    "auto_season_switched",
    "auto_phase_care",
    "auto_probe_calibration",
    # steps of the planting assistant's plan (stage W2-B)
    "auto_assistant_buy_frigo_plant",
    "auto_assistant_buy_young_plant",
    "auto_assistant_buy_seed",
    "auto_assistant_sow_raising",
    "auto_assistant_plant",
    "auto_assistant_sow_slot",
    "auto_assistant_support",
    "auto_assistant_care",
    "auto_assistant_harvest",
    "auto_assistant_renew",
    # stage W2-D: the nutrient solution of a circuit before its first planting
    "auto_assistant_nutrient_prepare",
    "auto_assistant_nutrient_check",
    "test_message",
    "action_done",
)


async def async_load_message_templates(hass: HomeAssistant) -> dict[str, str]:
    """Return the message templates of the integration in the language of Home Assistant (English as fallback)."""
    await hass.async_add_executor_job(localized.load)  # idempotent: the tables the values of the messages are localized from
    translations = await async_get_translations(hass, hass.config.language, "exceptions", [DOMAIN])
    return {
        key: text
        for key in MESSAGE_KEYS
        if (text := translations.get(f"component.{DOMAIN}.exceptions.{key}.message"))
    }


class HassNotifier:
    """Deliver a message to a ``todo.*`` list (``todo.add_item``) or to a notify service of the ``notify`` domain.

    The target ``mobile_app_x`` and ``notify.mobile_app_x`` both mean the service ``notify.mobile_app_x``. A message
    whose data carries ``done_action`` gets a "done" action button, but only on companion app targets
    (``mobile_app_*``); other notify services and to-do lists get the text only. Stage C2: a message whose data carries
    ``todo_marker`` puts that marker into the description of a to-do item (the caller passes it only to a list that takes
    descriptions), so a tick on that list can be matched back (``core/todo_sync.py``).
    """

    def __init__(self, hass: HomeAssistant, templates: dict[str, str]) -> None:
        """Store Home Assistant and the message templates (key to text with ``{name}`` and ``{level}``)."""
        self._hass = hass
        self._templates = templates

    def render(self, message_key: str, data: dict[str, Any]) -> str | None:
        """The text a message would have (``None`` when its template is missing or does not fit the data)."""
        template = self._templates.get(message_key)
        if template is None:
            return None
        try:
            return template.format(**data)
        except (KeyError, IndexError, ValueError):
            return None

    def notify(self, target: str, message_key: str, data: dict[str, Any]) -> Result[bool]:
        """Send the rendered message; unknown when the text, the service or the call is missing or fails."""
        template = self._templates.get(message_key)
        if template is None:
            return Result.unknown(note("misc.no_message_text", message_key=message_key))
        try:
            text = template.format(**data)
        except (KeyError, IndexError, ValueError):
            return Result.unknown(note("misc.message_text_does_not_fit", message_key=message_key))
        try:
            if target.startswith("todo."):
                item: dict[str, Any] = {"item": text}
                if data.get("todo_marker"):
                    item["description"] = str(data["todo_marker"])
                self._hass.services.call("todo", "add_item", item, blocking=True, target={"entity_id": target})
            else:
                service = target.removeprefix("notify.")
                if not self._hass.services.has_service("notify", service):
                    return Result.unknown(note(
                        "misc.notify_service_does_not_exist",
                        service=service,
                    ))
                payload: dict[str, Any] = {"message": text}
                title = self._templates.get("action_done")
                if data.get("done_action") and title and service.startswith("mobile_app_"):
                    payload["data"] = {"actions": [{"action": str(data["done_action"]), "title": title}]}
                self._hass.services.call("notify", service, payload, blocking=True)
        except HomeAssistantError as err:
            return Result.unknown(note("misc.delivery_failed", target=target, err=err))
        return Result.valid(True)
