"""Reminders and automatic delivery: reminders, due list, delivery, phase tasks (module F), automation settings."""

from collections.abc import Iterable

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...const import ENTRY_TYPE_GREENHOUSE
from ...core.interfaces import Interfaces
from ...core.model.crops import Crop
from ...core.model.lighting import GrowLight
from ...core.model.planting import Planting
from ...core.model.reminder import EscalationStep, Reminder, ReminderTrigger, TriggerKind
from ...core.modules import ALL_MODULES, ModuleContext
from ...core.modules.f_reminders import edited_reminder
from ..data import HydroponicsConfigEntry
from ..notifier import HassNotifier, async_load_message_templates
from .common import (
    _DATETIME,
    _DAYS,
    _POSITIVE,
    _FLOAT,
    _NAME,
    ATTR_AFTER_DAYS,
    ATTR_AT,
    ATTR_BREAK_QUIET,
    ATTR_CLEAR,
    ATTR_ESCALATION,
    ATTR_CARE_RULE,
    ATTR_CROP,
    ATTR_DEFAULT_CHANNELS,
    ATTR_ENABLED,
    ATTR_ENTRY_ID,
    ATTR_FIRST_DUE,
    ATTR_GROW_LIGHT,
    ATTR_HOURS_THRESHOLD,
    ATTR_INTERVAL_DAYS,
    ATTR_KINDS,
    ATTR_NAME,
    ATTR_NOTIFY_TARGET,
    ATTR_PHASE,
    ATTR_PLANTING_ID,
    ATTR_QUIET_END,
    ATTR_QUIET_START,
    ATTR_REMINDER,
    ATTR_TARGET,
    ATTR_TODO_ENTITY,
    _commit,
    _crop_names,
    _crop_phases,
    _get_active,
    _get_entry,
    _global,
    _module_response,
    _resolve,
    _resolve_phase,
    _service_error,
)

#: One escalation step (stage PR): after this many days overdue the reminder also goes to this notify target / to-do list.
#: The level of a step is its position (1, 2, ...); the steps must ascend. No default steps are invented.
_ESCALATION_STEP = vol.Schema(
    {vol.Required(ATTR_AFTER_DAYS): vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=3650)), vol.Required(ATTR_NOTIFY_TARGET): _NAME}
)
_ESCALATION = vol.All(cv.ensure_list, [_ESCALATION_STEP])

CREATE_REMINDER_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required(ATTR_ENTRY_ID): cv.string,
            vol.Required(ATTR_NAME): _NAME,
            vol.Optional(ATTR_INTERVAL_DAYS): _DAYS,
            vol.Optional(ATTR_FIRST_DUE): _DATETIME,
            vol.Optional(ATTR_CROP): _NAME,
            vol.Optional(ATTR_PHASE): cv.string,
            vol.Optional(ATTR_CARE_RULE): cv.string,
            # stage LR: due when the grow light ran this many hours since the last done (both or neither)
            vol.Inclusive(ATTR_HOURS_THRESHOLD, "hours"): _POSITIVE,
            vol.Inclusive(ATTR_GROW_LIGHT, "hours"): _NAME,
            vol.Optional(ATTR_NOTIFY_TARGET): cv.string,
            vol.Optional(ATTR_TODO_ENTITY): cv.entity_id,
            vol.Optional(ATTR_ESCALATION): _ESCALATION,
        }
    ),
    cv.has_at_least_one_key(ATTR_INTERVAL_DAYS, ATTR_CARE_RULE, ATTR_HOURS_THRESHOLD),
)

_UPDATE_CLEAR = ["notify_target", "todo_entity_id", "next_due", "escalation"]
UPDATE_REMINDER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_REMINDER): _NAME,
        vol.Optional(ATTR_NAME): _NAME,
        vol.Optional(ATTR_INTERVAL_DAYS): _DAYS,
        vol.Optional(ATTR_HOURS_THRESHOLD): _POSITIVE,
        vol.Optional(ATTR_PHASE): cv.string,
        vol.Optional(ATTR_CARE_RULE): cv.string,
        vol.Optional(ATTR_FIRST_DUE): _DATETIME,
        vol.Optional(ATTR_NOTIFY_TARGET): cv.string,
        vol.Optional(ATTR_TODO_ENTITY): cv.entity_id,
        # the complete new list of steps; an empty list removes them
        vol.Optional(ATTR_ESCALATION): _ESCALATION,
        vol.Optional(ATTR_CLEAR, default=list): vol.All(cv.ensure_list, [vol.In(_UPDATE_CLEAR)]),
    }
)

DUE_REMINDERS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

DELIVER_REMINDER_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_REMINDER): _NAME})

DELIVER_DUE_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})

MARK_REMINDER_DONE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_REMINDER): _NAME,
        vol.Optional(ATTR_AT): _DATETIME,
    }
)

PHASE_TASKS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_PLANTING_ID): cv.string,
    }
)

GET_AUTOMATION_SETTINGS_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})
_CHANNELS = vol.All(cv.ensure_list, [cv.string])
_KIND_SETTING = vol.Schema(
    {
        vol.Optional(ATTR_ENABLED, default=True): cv.boolean,
        # Omitted: the developer default lead time applies.
        vol.Optional("lead_days"): vol.All(_FLOAT, vol.Range(min=0, max=365)),
        # Omitted or empty: the default channels apply.
        vol.Optional("channels", default=list): _CHANNELS,
        # Own quiet hours of the kind (both or neither; omitted: the quiet hours of the greenhouse apply).
        vol.Inclusive(ATTR_QUIET_START, "kind_quiet"): cv.string,
        vol.Inclusive(ATTR_QUIET_END, "kind_quiet"): cv.string,
        # Deliver in any quiet hours (omitted: developer default, decision 29: only the irrigation watchdog breaks through).
        vol.Optional(ATTR_BREAK_QUIET): cv.boolean,
    }
)
SET_AUTOMATION_SETTINGS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_ENABLED): cv.boolean,
        vol.Optional(ATTR_DEFAULT_CHANNELS, default=list): _CHANNELS,
        # Omitted: the developer default quiet hours apply; equal start and end = no quiet hours.
        vol.Optional(ATTR_QUIET_START): cv.string,
        vol.Optional(ATTR_QUIET_END): cv.string,
        # Omitted kinds keep their defaults (on, developer-default lead time, default channels).
        vol.Optional(ATTR_KINDS, default=dict): {cv.string: _KIND_SETTING},
    }
)
AUTOMATION_PREVIEW_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string})
SEND_TEST_NOTIFICATION_SCHEMA = vol.Schema({vol.Required(ATTR_ENTRY_ID): cv.string, vol.Required(ATTR_TARGET): _NAME})


async def _async_create_reminder(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = call.data
    if sum(key in data for key in (ATTR_INTERVAL_DAYS, ATTR_CARE_RULE, ATTR_HOURS_THRESHOLD)) > 1:
        raise _service_error("reminder_one_trigger")
    subject_id = None
    if ATTR_CARE_RULE in data:
        crop = _resolve(_global(hass).repository, Crop, data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names) if ATTR_CROP in data else None
        if crop is None or not data.get(ATTR_PHASE):
            raise _service_error("phase_reminder_incomplete")
        # The phase is named by its key or its name and stored as its key (developer decision 8): the phases of the
        # crop and of its varieties (a variety with own phases names them for its plantings).
        phase = _resolve_phase(_crop_phases(_global(hass).repository, crop), data[ATTR_PHASE])
        trigger = ReminderTrigger(kind=TriggerKind.PHASE, crop_id=crop.id, phase_id=phase, care_rule=data[ATTR_CARE_RULE])
    elif ATTR_HOURS_THRESHOLD in data:
        light = _resolve(entry.runtime_data.repository, GrowLight, data[ATTR_GROW_LIGHT])
        subject_id = light.id
        trigger = ReminderTrigger(kind=TriggerKind.OPERATING_HOURS, hours_threshold=data[ATTR_HOURS_THRESHOLD])
    else:
        trigger = ReminderTrigger(kind=TriggerKind.INTERVAL, interval_days=data[ATTR_INTERVAL_DAYS])
    reminder = Reminder(
        name=data[ATTR_NAME],
        trigger=trigger,
        subject_id=subject_id,
        notify_target=data.get(ATTR_NOTIFY_TARGET),
        todo_entity_id=data.get(ATTR_TODO_ENTITY),
        next_due=data.get(ATTR_FIRST_DUE),
        escalation=tuple(EscalationStep.from_days(s[ATTR_AFTER_DAYS], s[ATTR_NOTIFY_TARGET]) for s in data.get(ATTR_ESCALATION, ())),
    )
    reminder.validate()
    entry.runtime_data.repository.add(reminder)
    _commit(hass, entry)
    return {"reminder_id": reminder.id}


async def _async_update_reminder(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Change a reminder after it was created: title, interval or operating hours, phase and care rule, first due time,
    targets and the escalation steps (the complete new list; empty removes them). A field left out stays as it is.

    The scheduler of the automatic reminders escalates an overdue reminder by these steps (after the given days the
    reminder also goes to the step's target), through the existing notifier and outside the quiet hours.
    """
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    data = call.data
    repo = entry.runtime_data.repository
    reminder = _resolve(repo, Reminder, data[ATTR_REMINDER])
    fields = (
        ATTR_NAME, ATTR_INTERVAL_DAYS, ATTR_HOURS_THRESHOLD, ATTR_PHASE, ATTR_CARE_RULE, ATTR_FIRST_DUE, ATTR_NOTIFY_TARGET,
        ATTR_TODO_ENTITY, ATTR_ESCALATION,
    )
    if not any(f in data for f in fields) and not data[ATTR_CLEAR]:
        raise _service_error("reminder_update_empty")
    given_names = {
        name for name, attr in (("notify_target", ATTR_NOTIFY_TARGET), ("todo_entity_id", ATTR_TODO_ENTITY), ("next_due", ATTR_FIRST_DUE),
                                ("escalation", ATTR_ESCALATION)) if attr in data
    }
    if both := sorted(given_names & set(data[ATTR_CLEAR])):
        raise _service_error("value_set_and_cleared", field=both[0])
    phase = data.get(ATTR_PHASE)  # a phase on another kind of reminder is refused by the core
    if ATTR_PHASE in data and reminder.trigger.kind is TriggerKind.PHASE:
        crop = _resolve(_global(hass).repository, Crop, reminder.trigger.crop_id or "", id_prefixes=("crop:",), names=_crop_names)
        phase = _resolve_phase(_crop_phases(_global(hass).repository, crop), data[ATTR_PHASE])
    steps = [(s[ATTR_AFTER_DAYS], s[ATTR_NOTIFY_TARGET]) for s in data[ATTR_ESCALATION]] if ATTR_ESCALATION in data else None
    updated = edited_reminder(
        reminder, name=data.get(ATTR_NAME), interval_days=data.get(ATTR_INTERVAL_DAYS), hours_threshold=data.get(ATTR_HOURS_THRESHOLD),
        phase_id=phase, care_rule=data.get(ATTR_CARE_RULE), next_due=data.get(ATTR_FIRST_DUE),
        notify_target=data.get(ATTR_NOTIFY_TARGET), todo_entity_id=data.get(ATTR_TODO_ENTITY), escalation=steps,
        clear=tuple(data[ATTR_CLEAR]),
    )
    repo.update(updated)
    _commit(hass, entry)
    return {
        "reminder_id": reminder.id, "name": updated.name, "interval_days": updated.trigger.interval_days,
        "next_due": updated.next_due.isoformat() if updated.next_due else None,
        "escalation": [{"after_days": s.after_days, "notify_target": s.recipient} for s in updated.escalation],
    }


async def _async_due_reminders(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return _module_response(hass, entry, "F", "list_due", dt_util.utcnow())


async def _deliver(hass: HomeAssistant, entry: HydroponicsConfigEntry, reminder_ids: Iterable[str]) -> ServiceResponse:
    """Send the reminders through Home Assistant (notify services, to-do lists) and return one result each.

    The notifier blocks on service calls, so the module runs in an executor thread.
    """
    notifier = HassNotifier(hass, await async_load_message_templates(hass))
    context = ModuleContext(
        repository=entry.runtime_data.repository,
        interfaces=Interfaces(notifier=notifier),
        global_repository=_global(hass).repository,
    )
    module, now = ALL_MODULES["F"](context), dt_util.utcnow()
    results = []
    for reminder_id in reminder_ids:
        result = await hass.async_add_executor_job(module.deliver, reminder_id, now)
        results.append(
            {
                "reminder_id": reminder_id,
                "status": result.status.value,
                "value": result.value,
                "assumptions": list(result.assumptions),
                "causes": list(result.causes),
            }
        )
    return {"results": results}


async def _async_deliver_reminder(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    reminder = _resolve(entry.runtime_data.repository, Reminder, call.data[ATTR_REMINDER])
    return await _deliver(hass, entry, [reminder.id])


async def _async_deliver_due(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    due = _module_response(hass, entry, "F", "list_due", dt_util.utcnow())
    return await _deliver(hass, entry, [item["reminder_id"] for item in due["value"] or []])


async def _async_mark_reminder_done(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    reminder = _resolve(entry.runtime_data.repository, Reminder, call.data[ATTR_REMINDER])
    response = _module_response(hass, entry, "F", "mark_done", reminder.id, call.data.get(ATTR_AT) or dt_util.utcnow())
    _commit(hass, entry)
    return response


async def _async_phase_tasks(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    planting = _get_active(entry.runtime_data.repository, Planting, call.data[ATTR_PLANTING_ID])
    return _module_response(hass, entry, "F", "derive_phase_tasks", planting.id, dt_util.utcnow())


async def _async_get_automation_settings(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    from ..automation import settings_response  # noqa: PLC0415 - ha/automation.py imports this package

    return settings_response(_get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE))


async def _async_set_automation_settings(hass: HomeAssistant, call: ServiceCall) -> None:
    """Replace the automatic-reminder settings of a greenhouse. Saving never sends anything (the next run may)."""
    from ..automation import set_settings  # noqa: PLC0415

    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    set_settings(entry, dict(call.data))
    _commit(hass, entry)


async def _async_automation_preview(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    from ..automation import async_preview  # noqa: PLC0415

    return await async_preview(hass, _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE))


async def _async_send_test_notification(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    from ..automation import async_send_test  # noqa: PLC0415

    entry = _get_entry(hass, call.data[ATTR_ENTRY_ID], ENTRY_TYPE_GREENHOUSE)
    return await async_send_test(hass, entry, call.data[ATTR_TARGET])
