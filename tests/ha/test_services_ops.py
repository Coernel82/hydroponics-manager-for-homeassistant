"""Service actions of the operating modules: reminders (F), phase changes, valves and the irrigation check (G).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI or the live instance.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]

PAST = "2026-01-01T00:00:00+00:00"


async def test_interval_reminder_is_due_and_mark_done_moves_it(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """An interval reminder with a past start is due; marking it done sets the next due time in the future."""
    reminder = await call_service(
        "create_reminder",
        {"entry_id": greenhouse.entry_id, "name": "Tank change", "interval_days": 14, "first_due": PAST},
        response=True,
    )
    due = await call_service("due_reminders", {"entry_id": greenhouse.entry_id}, response=True)
    assert due["status"] in ("valid", "estimated")
    assert [item["reminder_id"] for item in due["value"]] == [reminder["reminder_id"]]

    done = await call_service(
        "mark_reminder_done", {"entry_id": greenhouse.entry_id, "reminder": reminder["reminder_id"]}, response=True
    )
    assert done["status"] == "valid"
    due = await call_service("due_reminders", {"entry_id": greenhouse.entry_id}, response=True)
    assert due["value"] == []


async def test_reminder_needs_exactly_one_trigger(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Interval and care rule together are rejected with a translated error."""
    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "create_reminder",
            {"entry_id": greenhouse.entry_id, "name": "x", "interval_days": 7, "care_rule": "prune"},
        )
    assert error.value.translation_key == "reminder_one_trigger"


async def test_phase_tasks_are_unknown_until_a_phase_change_is_recorded(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """Without a phase change the current phase is unknown; with one the result is an (empty) estimate.

    Stage D1 (developer decision 8): the phase must be one of the crop's phases; it is stored as its key.
    """
    await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id},
        response=True,
    )
    crop = await call_service("create_crop", {"name": "Bench basil", "scientific_name": "Ocimum basilicum"}, response=True)
    await call_service("set_crop_phases", {"crop": crop["crop_id"], "phases": [{"name": "Flowering", "duration_days": 20}]})
    planted = await call_service(
        "plant",
        {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": crop["crop_id"], "spot": "Tower 1", "start": PAST},
        response=True,
    )
    args = {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}
    before = await call_service("phase_tasks", args, response=True)
    assert before["status"] == "unknown"

    with pytest.raises(ServiceValidationError) as error:  # not a phase of the crop
        await call_service("record_phase_change", {**args, "phase": "ripening"}, response=True)
    assert error.value.translation_key == "phase_unknown"
    changed = await call_service("record_phase_change", {**args, "phase": "Flowering"}, response=True)
    assert changed["event_id"] and changed["phase"] == "flowering"  # given by name, stored as the key
    after = await call_service("phase_tasks", args, response=True)
    assert after["status"] == "estimated"
    assert after["value"] == []


async def test_record_phase_change_unknown_planting(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """An unknown planting is a translated not_found error and nothing is stored."""
    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "record_phase_change", {"entry_id": greenhouse.entry_id, "planting_id": "nope", "phase": "x"}
        )
    assert error.value.translation_key == "not_found"


async def test_create_valve_and_irrigation_check_without_recorder(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A valve is stored; the check is unknown (never an alarm) because the recorder is not loaded in tests."""
    await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id},
        response=True,
    )
    circuit = await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    valve = await call_service(
        "create_valve",
        {
            "entry_id": greenhouse.entry_id,
            "name": "Tower valve",
            "entity_id": "switch.tower_valve",
            "circuit": "Main",
            "spots": ["Tower 1"],
            "interval_min": 30,
            "open_s": 60,
            "flow_entity_id": "sensor.tower_flow",
            "flow_unit": "l/min",
            "min_flow_l_min": 1.0,
        },
        response=True,
    )
    assert valve["valve_id"]
    assert circuit["circuit_id"]

    result = await call_service(
        "irrigation_check", {"entry_id": greenhouse.entry_id, "circuit": "Main", "spot": "Tower 1"}, response=True
    )
    assert result["status"] == "unknown"
    assert result["value"] is None


async def test_create_valve_flow_sensor_needs_a_unit(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A flow sensor without its unit is rejected, because the unit decides the conversion."""
    await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id},
        response=True,
    )
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service(
            "create_valve",
            {
                "entry_id": greenhouse.entry_id,
                "name": "v",
                "entity_id": "switch.v",
                "circuit": "Main",
                "spots": ["Tower 1"],
                "flow_entity_id": "sensor.f",
            },
        )
    assert error.value.translation_key == "flow_unit_required"


async def test_overview_counts_spots_and_never_invents_self_sufficiency(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """The overview counts the spots; unknown parts stay null, and a circuit without a flow check is unknown."""
    await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id},
        response=True,
    )
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    result = await call_service("overview", {"entry_id": greenhouse.entry_id}, response=True)
    assert result["status"] == "estimated"
    assert result["value"]["spot_count"] == 1
    assert result["value"]["self_sufficiency"] is None
    assert result["value"]["surplus_warnings"] is None
    assert [c["state"] for c in result["value"]["circuits"]] == ["unknown"]


async def test_upcoming_tasks_list_a_due_reminder(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """An interval reminder with a known start appears among the upcoming tasks."""
    reminder = await call_service(
        "create_reminder",
        {"entry_id": greenhouse.entry_id, "name": "Tank change", "interval_days": 14, "first_due": PAST},
        response=True,
    )
    result = await call_service("upcoming_tasks", {"entry_id": greenhouse.entry_id, "limit": 5}, response=True)
    assert [t["task_id"] for t in result["value"]] == [f"reminder:{reminder['reminder_id']}"]


async def test_maintenance_lock_needs_a_declared_device_release(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Without a configured lock entity and device auto-off no lock is requested; nothing is switched."""
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    result = await call_service(
        "request_maintenance_lock", {"entry_id": greenhouse.entry_id, "circuit": "Main", "minutes": 10}, response=True
    )
    assert result["status"] == "unknown"
    assert result["value"] is None


async def test_maintenance_lock_switches_the_entity_within_the_auto_off(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    """A configured lock is switched on for a time within the device auto-off and off again on release."""
    hass.states.async_set("input_boolean.lock", "off")
    calls = async_mock_service(hass, "homeassistant", "turn_on")
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    await call_service(
        "configure_maintenance_lock",
        {"entry_id": greenhouse.entry_id, "circuit": "Main", "lock_entity_id": "input_boolean.lock", "auto_off_min": 30},
        response=True,
    )
    too_long = await call_service(
        "request_maintenance_lock", {"entry_id": greenhouse.entry_id, "circuit": "Main", "minutes": 31}, response=True
    )
    assert too_long["status"] == "unknown"
    assert not calls
    await call_service(
        "request_maintenance_lock", {"entry_id": greenhouse.entry_id, "circuit": "Main", "minutes": 20}, response=True
    )
    assert [c.data["entity_id"] for c in calls] == ["input_boolean.lock"]


async def test_yield_comparison_without_harvests_is_unknown(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A crop without recorded harvests gives unknown, not a zero yield."""
    await call_service("create_crop", {"name": "Bench basil", "scientific_name": "Ocimum basilicum"}, response=True)
    result = await call_service(
        "yield_comparison", {"entry_id": greenhouse.entry_id, "crop": "Bench basil", "year": 2026}, response=True
    )
    assert result["status"] == "unknown"
    assert result["value"] is None


async def test_record_harvest_needs_an_amount_and_is_stored(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A harvest without weight and piece count is rejected when no yield estimate can be made (own crop without an
    expected yield, no plant count; stage P2: otherwise the estimate applies); a weighed one is stored."""
    await call_service(
        "create_spot",
        {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id},
        response=True,
    )
    crop = await call_service("create_crop", {"name": "Bench basil", "scientific_name": "Ocimum basilicum"}, response=True)
    planted = await call_service(
        "plant",
        {"start_event": "transplanting", "entry_id": greenhouse.entry_id, "crop": crop["crop_id"], "spot": "Tower 1", "start": PAST},
        response=True,
    )
    args = {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}
    with pytest.raises(ServiceValidationError) as error:
        await call_service("record_harvest", args)
    assert error.value.translation_key == "harvest_amount_required"
    stored = await call_service("record_harvest", {**args, "weight_kg": 0.4}, response=True)
    assert stored["harvest_id"]


async def test_household_demand_and_self_sufficiency(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Without a household the actual self-sufficiency is unknown; with household and demand it is an estimate."""
    args = {"entry_id": greenhouse.entry_id, "year": 2026, "month": 6}
    assert (await call_service("self_sufficiency", args, response=True))["status"] == "unknown"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_demand", {"amount_per_person_per_week": 1.0, "unit": "kg"})
    assert error.value.translation_key == "demand_target_required"
    await call_service("create_crop", {"name": "Bench basil", "scientific_name": "Ocimum basilicum"}, response=True)
    await call_service("set_household", {"person_count": 2}, response=True)
    await call_service("set_demand", {"crop": "Bench basil", "amount_per_person_per_week": 0.5, "unit": "kg"}, response=True)
    result = await call_service("self_sufficiency", args, response=True)
    assert result["status"] == "estimated"
    assert result["value"]["covered_fraction"] == 0.0


async def test_forecast_self_sufficiency_is_unknown_without_a_household(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """No household (or no usable planting) gives unknown, never a percentage."""
    result = await call_service(
        "forecast_self_sufficiency", {"entry_id": greenhouse.entry_id, "year": 2026}, response=True
    )
    assert result["status"] == "unknown"
    assert result["value"] is None


async def test_set_level_sensor_and_tank_forecast_without_recorder(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """The level sensor is stored; the forecast is unknown (not infinite) because the recorder is not loaded in tests."""
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    stored = await call_service(
        "set_level_sensor",
        {"entry_id": greenhouse.entry_id, "circuit": "Main", "level_entity_id": "sensor.tank", "level_unit": "l"},
        response=True,
    )
    assert stored["assignment_id"]
    result = await call_service(
        "tank_forecast", {"entry_id": greenhouse.entry_id, "circuit": "Main", "window_days": 3}, response=True
    )
    assert result["status"] == "unknown"
    assert result["value"] is None


async def test_tanks_and_the_circuit_level_sensor_exclude_each_other(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A circuit's own level sensor and tank records must not mix: either would silently drop the other."""
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Own"}, response=True)
    await call_service(
        "set_level_sensor",
        {"entry_id": greenhouse.entry_id, "circuit": "Own", "level_entity_id": "sensor.own", "level_unit": "l"},
        response=True,
    )
    with pytest.raises(ServiceValidationError):
        await call_service("add_tank", {"entry_id": greenhouse.entry_id, "circuit": "Own", "name": "T"}, response=True)
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Multi"}, response=True)
    added = await call_service(
        "add_tank",
        {"entry_id": greenhouse.entry_id, "circuit": "Multi", "name": "A", "volume_l": 300, "level_entity_id": "sensor.a", "level_unit": "l"},
        response=True,
    )
    assert added["tank_id"]
    with pytest.raises(ServiceValidationError):
        await call_service(
            "set_level_sensor",
            {"entry_id": greenhouse.entry_id, "circuit": "Multi", "level_entity_id": "sensor.x", "level_unit": "l"},
            response=True,
        )


async def test_oversupply_warnings_are_unknown_without_a_target(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """No planting or target: unknown, never an empty list that reads as 'no warning'."""
    result = await call_service("oversupply_warnings", {"entry_id": greenhouse.entry_id, "year": 2026}, response=True)
    assert result["status"] == "unknown"
    assert result["value"] is None


async def test_year_calendar_and_self_sufficiency_use_local_dates(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Times are stored in UTC; days, months and years are those of the site time zone (here Europe/Berlin)."""
    entry_id = greenhouse.entry_id
    await call_service("set_greenhouse_location", {"entry_id": entry_id, "timezone": "Europe/Berlin"})
    await call_service("create_spot", {"entry_id": entry_id, "name": "B1", "container_type": "bucket"}, response=True)
    await call_service("create_crop", {"name": "Local herb", "scientific_name": "Herba localis"}, response=True)
    # 1 January 2027, 00:30 in Berlin is still 2026 in UTC
    planted = await call_service(
        "plant", {"start_event": "transplanting", "entry_id": entry_id, "crop": "Local herb", "spot": "B1", "start": "2026-12-31T23:30:00+00:00"}, response=True
    )
    assert (await call_service("year_calendar", {"entry_id": entry_id, "year": 2026}, response=True))["value"] == []
    calendar = await call_service("year_calendar", {"entry_id": entry_id, "year": 2027}, response=True)
    assert calendar["value"][0]["occupied_from"] == "2027-01-01"
    await call_service("set_household", {"person_count": 1}, response=True)
    await call_service("set_demand", {"crop": "Local herb", "amount_per_person_per_week": 1.0, "unit": "kg"}, response=True)
    await call_service(
        "record_harvest",
        {"entry_id": entry_id, "planting_id": planted["planting_id"], "weight_kg": 2.0, "at": "2027-01-31T23:30:00+00:00"},
        response=True,
    )  # 1 February, 00:30 in Berlin
    february = await call_service("self_sufficiency", {"entry_id": entry_id, "year": 2027, "month": 2}, response=True)
    assert february["value"]["harvested_kg"] == 2.0
